import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import psycopg
import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings
from app.db.models import EMBEDDING_DIM, Repo
from app.indexing.pipeline import index_folder
from app.llm import client as llm
from app.rag.search import Hit, drop_overlaps, keywords, rrf, search, text_search, vector_search

# Unit tests: plain Python, no database.


def test_keywords_drop_question_words_and_repeats() -> None:
    assert keywords("Where is get_settings defined? Where?") == ["get_settings", "defined"]
    assert keywords("what is it") == []


# Integration tests: real Postgres, fake embeddings, skipped when the database is down.


def db_running() -> bool:
    url = get_settings().database_url.replace("postgresql+psycopg://", "postgresql://")
    try:
        psycopg.connect(url, connect_timeout=1).close()
    except psycopg.OperationalError:
        return False
    return True


needs_db = pytest.mark.skipif(not db_running(), reason="Postgres is not running")


def axis(i: int) -> list[float]:
    vector = [0.0] * EMBEDDING_DIM
    vector[i] = 1.0
    return vector


async def fake_embed(texts: list[str]) -> list[list[float]]:
    # Anything that mentions "parser" points one way, everything else another, so the
    # nearest neighbour of a question about parsing is known in advance.
    return [axis(0) if "parser" in text.lower() else axis(1) for text in texts]


@pytest.fixture
async def session() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(get_settings().database_url)
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        yield s
    await engine.dispose()


@pytest.fixture
async def indexed_repo(
    session: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[str]:
    monkeypatch.setattr(llm, "embed", fake_embed)
    (tmp_path / "parser.py").write_text("def parse(text):\n    return text.split()\n")
    (tmp_path / "settings.py").write_text("def get_settings():\n    return Settings()\n")
    (tmp_path / "notes.md").write_text("# Notes\n\nNothing to see here.\n")
    repo_name = f"test-{uuid.uuid4().hex[:8]}"

    await index_folder(session, tmp_path, repo_name)
    yield repo_name

    await session.rollback()
    await session.execute(delete(Repo).where(Repo.name == repo_name))
    await session.commit()


@needs_db
@pytest.mark.anyio
async def test_text_search_matches_identifiers(session: AsyncSession, indexed_repo: str) -> None:
    hits = await text_search(session, indexed_repo, "where is get_settings defined?", k=5)

    assert [h.path for h in hits] == ["settings.py"]


@needs_db
@pytest.mark.anyio
async def test_vector_search_ranks_nearest_first(session: AsyncSession, indexed_repo: str) -> None:
    hits = await vector_search(session, indexed_repo, axis(0), k=5)

    assert hits[0].path == "parser.py"
    assert len(hits) == 3  # every chunk has a distance, so all of them come back


def hit(chunk_id: int, path: str = "a.py", start: int = 1, end: int = 60) -> Hit:
    return Hit(chunk_id=chunk_id, path=path, start_line=start, end_line=end, content="")


def test_rrf_rewards_hits_found_by_both_modes() -> None:
    a, b, c = hit(1), hit(2), hit(3)

    fused = rrf([[a, b], [c, b]], k=60)

    assert [h.chunk_id for h, _ in fused] == [2, 1, 3]
    assert fused[0][1] == pytest.approx(1 / 62 + 1 / 62)
    assert fused[1][1] == pytest.approx(1 / 61)


def test_drop_overlaps_keeps_the_better_ranked_chunk() -> None:
    ranked = [
        (hit(1, "a.py", 46, 100), 0.03),
        (hit(2, "a.py", 1, 60), 0.02),  # shares lines 46-60 with the first: dropped
        (hit(3, "b.py", 1, 60), 0.01),  # same lines, other file: kept
        (hit(4, "a.py", 101, 150), 0.01),  # same file, no shared lines: kept
    ]

    assert [h.chunk_id for h, _ in drop_overlaps(ranked)] == [1, 3, 4]


@needs_db
@pytest.mark.anyio
async def test_hybrid_finds_vector_and_text_matches(
    session: AsyncSession, indexed_repo: str
) -> None:
    # Vector search ranks parser.py first and lists the other two after it: it always fills its
    # list, even with weak matches. Text search finds only settings.py ("parser" isn't in any
    # file's text). settings.py is in both lists, so its two RRF scores add up and it wins.
    results = await search(session, indexed_repo, "parser or get_settings", k=3)

    assert [h.path for h, _ in results] == ["settings.py", "parser.py", "notes.md"]


@needs_db
@pytest.mark.anyio
async def test_unknown_repo_returns_nothing(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(llm, "embed", fake_embed)

    assert await search(session, f"missing-{uuid.uuid4().hex[:8]}", "anything") == []


async def no_embed(texts: list[str]) -> list[list[float]]:
    raise AssertionError("text mode must not embed the question")


@needs_db
@pytest.mark.anyio
async def test_single_modes_use_one_ranking(
    session: AsyncSession, indexed_repo: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    by_vector = await search(session, indexed_repo, "parser or get_settings", k=3, mode="vector")
    assert by_vector[0][0].path == "parser.py"

    monkeypatch.setattr(llm, "embed", no_embed)
    by_text = await search(session, indexed_repo, "parser or get_settings", k=3, mode="text")
    assert [h.path for h, _ in by_text] == ["settings.py"]
