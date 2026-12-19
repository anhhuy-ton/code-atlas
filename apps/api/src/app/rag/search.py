"""Hybrid retrieval: vector search + full-text search, merged with reciprocal rank fusion.

CLI: uv run python -m app.rag.search --repo <name> "question"
"""

import argparse
import asyncio
import re
from dataclasses import dataclass
from typing import Literal, get_args

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Chunk, File, Repo
from app.db.session import SessionLocal, engine
from app.llm import client as llm

# Words that say what kind of question it is, not what it is about. The 'simple' text config
# keeps every word, so without this list "where is X" would also match every chunk with "is".
STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for", "from",
    "how", "i", "in", "is", "it", "of", "on", "or", "the", "this", "that", "to", "we",
    "what", "when", "where", "which", "who", "why", "with",
}  # fmt: skip

TOP_K = 10
# How many results each search mode hands to fusion. More than TOP_K, so a chunk ranked
# 15th by one mode and 3rd by the other can still win.
CANDIDATES = 30
# The constant in 1 / (RRF_K + rank). 60 is the value from the original RRF paper.
RRF_K = 60

# Which rankings go into fusion. Single modes exist so evals can compare them with hybrid.
Mode = Literal["vector", "text", "hybrid"]


@dataclass(frozen=True)
class Hit:
    chunk_id: int
    path: str
    start_line: int
    end_line: int
    content: str

    def overlaps(self, other: "Hit") -> bool:
        return (
            self.path == other.path
            and self.start_line <= other.end_line
            and other.start_line <= self.end_line
        )


def hits_in_repo(repo_name: str) -> Select:
    """The columns a Hit needs, for the chunks of one repo."""
    return (
        select(Chunk.id, File.path, Chunk.start_line, Chunk.end_line, Chunk.content)
        .select_from(Chunk)
        .join(File)
        .join(Repo)
        .where(Repo.name == repo_name)
    )


def keywords(question: str) -> list[str]:
    """The words of the question that are worth matching, in order, without repeats."""
    words = re.findall(r"\w+", question.lower())
    return list(dict.fromkeys(w for w in words if w not in STOPWORDS))


async def text_search(session: AsyncSession, repo_name: str, question: str, k: int) -> list[Hit]:
    """The k chunks that best match the question's keywords (Postgres full-text search)."""
    terms = keywords(question)
    if not terms:
        return []

    # "or" between the words: a chunk needs any of them, not all. Ranking then favours
    # chunks that contain more of them, closer together.
    query = func.websearch_to_tsquery("simple", " or ".join(terms))
    rank = func.ts_rank_cd(Chunk.tsv, query)
    stmt = (
        hits_in_repo(repo_name)
        .where(Chunk.tsv.bool_op("@@")(query))
        .order_by(rank.desc(), Chunk.id)
        .limit(k)
    )
    rows = await session.execute(stmt)
    return [Hit(*row) for row in rows]


async def vector_search(
    session: AsyncSession, repo_name: str, query_vector: list[float], k: int
) -> list[Hit]:
    """The k chunks whose embeddings are closest to the query vector (cosine distance)."""
    distance = Chunk.embedding.cosine_distance(query_vector)
    stmt = hits_in_repo(repo_name).where(Chunk.embedding.is_not(None)).order_by(distance).limit(k)
    rows = await session.execute(stmt)

    return [Hit(*row) for row in rows]


def rrf(rankings: list[list[Hit]], k: int = RRF_K) -> list[tuple[Hit, float]]:
    """Reciprocal rank fusion: each list adds 1 / (k + rank) to every hit it contains."""
    scores: dict[int, float] = {}
    hits: dict[int, Hit] = {}

    for ranking in rankings:
        for rank, hit in enumerate(ranking, start=1):
            scores[hit.chunk_id] = scores.get(hit.chunk_id, 0.0) + 1 / (k + rank)
            hits[hit.chunk_id] = hit

    ordered = sorted(scores, key=lambda chunk_id: scores[chunk_id], reverse=True)
    return [(hits[chunk_id], scores[chunk_id]) for chunk_id in ordered]


def drop_overlaps(ranked: list[tuple[Hit, float]]) -> list[tuple[Hit, float]]:
    """Keep a hit only if it shares no lines with a better-ranked hit from the same file."""
    kept: list[tuple[Hit, float]] = []

    for hit, score in ranked:
        if not any(hit.overlaps(other) for other, _ in kept):
            kept.append((hit, score))
    return kept


async def search(
    session: AsyncSession,
    repo_name: str,
    question: str,
    k: int = TOP_K,
    mode: Mode = "hybrid",
) -> list[tuple[Hit, float]]:
    """The k best chunks for the question, best first, with their RRF scores."""
    rankings: list[list[Hit]] = []

    # One after the other: an AsyncSession runs one query at a time.
    if mode in ("vector", "hybrid"):
        [query_vector] = await llm.embed([question])
        rankings.append(await vector_search(session, repo_name, query_vector, CANDIDATES))
    if mode in ("text", "hybrid"):
        rankings.append(await text_search(session, repo_name, question, CANDIDATES))

    # With one ranking, RRF keeps its order, so every mode is deduped and cut the same way.
    return drop_overlaps(rrf(rankings))[:k]


async def run(repo_name: str, question: str, k: int, mode: Mode) -> list[tuple[Hit, float]]:
    try:
        async with SessionLocal() as session:
            return await search(session, repo_name, question, k, mode)
    finally:
        await engine.dispose()
        await llm.get_client().close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Search an indexed repo.")
    parser.add_argument("question", help="what to look for, in plain words")
    parser.add_argument("--repo", required=True, help="the name the repo was indexed under")
    parser.add_argument("-k", type=int, default=TOP_K, help="how many results to print")
    parser.add_argument("--mode", choices=get_args(Mode), default="hybrid", help="which search")
    args = parser.parse_args()

    results = asyncio.run(run(args.repo, args.question, args.k, args.mode))
    if not results:
        print(f"No results. Is '{args.repo}' indexed?")

    for i, (hit, score) in enumerate(results, start=1):
        print(f"{i:>2}. {hit.path}:{hit.start_line}-{hit.end_line}  ({score:.4f})")


if __name__ == "__main__":
    main()
