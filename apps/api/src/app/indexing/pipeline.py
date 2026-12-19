"""Index a folder: walk it, chunk each file, embed the chunks, store everything."""

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Chunk, File, Repo
from app.indexing.chunk import chunk_lines
from app.indexing.walk import walk
from app.llm import client as llm


@dataclass
class IndexStats:
    files: int = 0
    chunks: int = 0


def embedding_text(path: str, content: str) -> str:
    # The path tells the embedding model where the code lives ("the auth module", "a test").
    # It is only embedded: `content` and `tsv` stay exactly the file's lines.
    return f"{path}\n\n{content}"


async def get_or_create_repo(session: AsyncSession, name: str) -> Repo:
    repo = await session.scalar(select(Repo).where(Repo.name == name))

    if repo is None:
        repo = Repo(name=name)
        session.add(repo)
        await session.flush()

    return repo


async def index_folder(session: AsyncSession, root: Path, repo_name: str) -> IndexStats:
    """Replace everything stored for repo_name with a fresh index of root.

    Commits once, at the end: if anything fails, the previous index stays as it was.
    """
    repo = await get_or_create_repo(session, repo_name)
    await session.execute(delete(File).where(File.repo_id == repo.id))

    stats = IndexStats()

    for source in walk(root):
        pieces = chunk_lines(source.text)

        if not pieces:
            continue

        vectors = await llm.embed([embedding_text(source.path, p.content) for p in pieces])

        file = File(
            repo_id=repo.id,
            path=source.path,
            language=source.language,
            content_hash=source.content_hash,
        )

        session.add(file)
        await session.flush()

        session.add_all(
            Chunk(
                file_id=file.id,
                start_line=p.start_line,
                end_line=p.end_line,
                content=p.content,
                embedding=v,
            )
            for p, v in zip(pieces, vectors, strict=True)
        )
        await session.flush()

        stats.files += 1
        stats.chunks += len(pieces)
    await session.commit()

    return stats
