import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import psycopg
import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings
from app.db.models import EMBEDDING_DIM, Chunk, File, Repo
from app.indexing.pipeline import index_folder
from app.llm import client as llm


def db_running() -> bool:
    url = get_settings().database_url.replace("postgresql+psycopg://", "postgresql://")
    try:
        psycopg.connect(url, connect_timeout=1).close()
    except psycopg.OperationalError:
        return False
    return True


needs_db = pytest.mark.skipif(not db_running(), reason="Postgres is not running")


@pytest.fixture
async def session() -> AsyncIterator[AsyncSession]:
    # A fresh engine per test: async connections belong to the event loop that opened them.
    engine = create_async_engine(get_settings().database_url)
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        yield s
    await engine.dispose()


async def fake_embed(texts: list[str]) -> list[list[float]]:
    return [[0.1] * EMBEDDING_DIM for _ in texts]


@needs_db
@pytest.mark.anyio
async def test_reindex_replaces_instead_of_duplicating(
    session: AsyncSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(llm, "embed", fake_embed)
    (tmp_path / "a.py").write_text("\n".join(f"x = {i}" for i in range(100)))  # 2 chunks
    (tmp_path / "b.md").write_text("# Title\n\nSome docs.\n")  # 1 chunk
    repo_name = f"test-{uuid.uuid4().hex[:8]}"

    try:
        first = await index_folder(session, tmp_path, repo_name)
        second = await index_folder(session, tmp_path, repo_name)

        files_in_db = await session.scalar(
            select(func.count()).select_from(File).join(Repo).where(Repo.name == repo_name)
        )
        chunks_in_db = await session.scalar(
            select(func.count())
            .select_from(Chunk)
            .join(File)
            .join(Repo)
            .where(Repo.name == repo_name)
        )
        assert first.files == second.files == files_in_db == 2
        assert first.chunks == second.chunks == chunks_in_db == 3
    finally:
        await session.rollback()  # in case index_folder failed mid-transaction
        await session.execute(delete(Repo).where(Repo.name == repo_name))
        await session.commit()
