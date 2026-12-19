"""Retrieval eval: recall@k of each search mode over a fixed set of labelled questions.

CLI: uv run python -m app.evals.retrieval
"""

import argparse
import asyncio
import hashlib
import json
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from statistics import fmean
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import Chunk, File, Repo
from app.db.session import SessionLocal, engine
from app.indexing.chunk import CHUNK_LINES, CHUNK_OVERLAP
from app.llm import client as llm
from app.rag.search import CANDIDATES, RRF_K, Mode, search

# <repo>/apps/api/src/app/evals/retrieval.py -> <repo>/evals/retrieval
EVALS_DIR = Path(__file__).resolve().parents[5] / "evals" / "retrieval"
KS = (5, 10)
MODES: tuple[Mode, ...] = ("vector", "text", "hybrid")


@dataclass(frozen=True)
class Question:
    id: str
    question: str
    files: frozenset[str]  # the files that answer it, as paths from the repo root
    kind: str  # "identifier" or "concept"


def load_questions(path: Path) -> list[Question]:
    """Read the labelled questions, one JSON object per line. Blank lines are skipped."""
    questions: list[Question] = []

    for line_no, line in enumerate(path.read_text().splitlines(), start=1):
        if not line.strip():
            continue
        row = json.loads(line)
        if not row["files"]:
            raise ValueError(f"{path}:{line_no}: question {row['id']!r} has no files")
        questions.append(Question(row["id"], row["question"], frozenset(row["files"]), row["kind"]))

    ids = [q.id for q in questions]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{path}: duplicate question ids")
    return questions


def recall_at_k(retrieved: list[str], expected: frozenset[str], k: int) -> float:
    """The share of the expected files found among the first k retrieved paths."""
    return len(expected & set(retrieved[:k])) / len(expected)


def score(questions: list[Question], paths: dict[str, list[str]]) -> dict[str, dict[str, float]]:
    """Mean recall@k over all questions, and over each kind of question."""
    groups: dict[str, list[Question]] = {"all": list(questions)}
    for q in questions:
        groups.setdefault(q.kind, []).append(q)

    return {
        group: {f"recall@{k}": fmean(recall_at_k(paths[q.id], q.files, k) for q in qs) for k in KS}
        for group, qs in groups.items()
    }


async def indexed_paths(session: AsyncSession, repo_name: str) -> set[str]:
    rows = await session.scalars(select(File.path).join(Repo).where(Repo.name == repo_name))
    return set(rows)


async def chunk_count(session: AsyncSession, repo_name: str) -> int:
    stmt = (
        select(func.count()).select_from(Chunk).join(File).join(Repo).where(Repo.name == repo_name)
    )
    return await session.scalar(stmt) or 0


async def evaluate(
    session: AsyncSession, repo_name: str, questions: list[Question]
) -> dict[str, Any]:
    """Run every question through every mode. Returns scores and the questions each mode missed."""
    known = await indexed_paths(session, repo_name)
    if not known:
        raise SystemExit(f"Repo '{repo_name}' is not indexed. See evals/retrieval/README.md.")
    # A label the corpus doesn't have can never be found: it would quietly score 0.
    unknown = sorted({f for q in questions for f in q.files} - known)
    if unknown:
        raise SystemExit("Labelled files missing from the index:\n  " + "\n  ".join(unknown))

    scores: dict[str, Any] = {}
    misses: dict[str, list[dict[str, Any]]] = {}

    for mode in MODES:
        paths: dict[str, list[str]] = {}
        for q in questions:
            hits = await search(session, repo_name, q.question, k=max(KS), mode=mode)
            paths[q.id] = [hit.path for hit, _ in hits]

        scores[mode] = score(questions, paths)
        misses[mode] = [
            {"id": q.id, "missing": sorted(q.files - set(paths[q.id])), "top5": paths[q.id][:5]}
            for q in questions
            if not q.files <= set(paths[q.id])
        ]

    return {
        "repo": repo_name,
        "files": len(known),
        "chunks": await chunk_count(session, repo_name),
        "scores": scores,
        "misses": misses,
    }


async def run(repo_name: str, questions: list[Question]) -> dict[str, Any]:
    try:
        async with SessionLocal() as session:
            return await evaluate(session, repo_name, questions)
    finally:
        await engine.dispose()
        await llm.get_client().close()


def current_config() -> dict[str, Any]:
    """What the numbers depend on, so two runs can be told apart later."""
    return {
        "embedding_model": get_settings().embedding_model,
        "chunk_lines": CHUNK_LINES,
        "chunk_overlap": CHUNK_OVERLAP,
        "candidates": CANDIDATES,
        "rrf_k": RRF_K,
    }


def git_sha() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return out.stdout.strip()


def latest_report(results_dir: Path) -> dict[str, Any] | None:
    runs = sorted(results_dir.glob("*.json"))  # names are UTC timestamps, so sorted = by time
    return json.loads(runs[-1].read_text()) if runs else None


def save_report(report: dict[str, Any], results_dir: Path) -> Path:
    results_dir.mkdir(parents=True, exist_ok=True)
    path = results_dir / f"{report['created_at'].replace(':', '')}.json"
    path.write_text(json.dumps(report, indent=2) + "\n")
    return path


def format_table(scores: dict[str, Any], previous: dict[str, Any] | None = None) -> str:
    """One row per mode and kind of question. With a previous run, each cell shows the change."""
    previous = previous or {}
    names = [f"recall@{k}" for k in KS]
    lines = [f"{'mode':<8} {'subset':<11}" + "".join(f"{n:>18}" for n in names)]

    for mode, groups in scores.items():
        for group, values in groups.items():
            cells = ""
            for n in names:
                cell = f"{values[n]:.3f}"
                before = previous.get(mode, {}).get(group, {}).get(n)
                if before is not None:
                    cell += f" ({values[n] - before:+.3f})"
                cells += f"{cell:>18}"
            lines.append(f"{mode:<8} {group:<11}{cells}")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure retrieval recall on labelled questions.")
    parser.add_argument("--repo", default="code-atlas-eval", help="the indexed eval corpus")
    parser.add_argument("--questions", type=Path, default=EVALS_DIR / "questions.jsonl")
    parser.add_argument("--results", type=Path, default=EVALS_DIR / "results")
    parser.add_argument("--no-save", action="store_true", help="print the table only")
    args = parser.parse_args()

    questions = load_questions(args.questions)
    questions_sha = hashlib.sha256(args.questions.read_bytes()).hexdigest()[:12]
    previous = latest_report(args.results)

    report = {
        "created_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "git_sha": git_sha(),
        "questions_sha": questions_sha,
        "config": current_config(),
        **asyncio.run(run(args.repo, questions)),
    }

    print(format_table(report["scores"], previous["scores"] if previous else None))
    if previous:
        print(f"\nChanges since {previous['created_at']} ({previous['git_sha']}).")
        if previous.get("questions_sha") != questions_sha:
            print("Warning: the questions changed since then, so the changes mean little.")
    missed = len(report["misses"]["hybrid"])
    print(f"Hybrid missed a labelled file on {missed} of {len(questions)} questions.")

    if not args.no_save:
        print(f"Saved {save_report(report, args.results)}")


if __name__ == "__main__":
    main()
