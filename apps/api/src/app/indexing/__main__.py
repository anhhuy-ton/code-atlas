"""CLI: uv run python -m app.indexing <path> --repo <name>"""

import argparse
import asyncio
import time
from pathlib import Path

from app.db.session import SessionLocal, engine
from app.indexing.pipeline import IndexStats, index_folder
from app.llm.client import get_client


async def run(root: Path, repo_name: str) -> IndexStats:

    try:
        async with SessionLocal() as session:
            return await index_folder(session, root, repo_name)
    finally:
        await engine.dispose()
        await get_client().close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Index a local folder into Postgres database.")
    parser.add_argument("path", type=Path, help="folder to index")
    parser.add_argument("--repo", required=True, help="name to store the index under")
    args = parser.parse_args()

    root = args.path.resolve()
    if not root.is_dir():
        parser.error(f"not a folder: {root}")

    started = time.perf_counter()
    stats = asyncio.run(run(root, args.repo))
    seconds = time.perf_counter() - started

    print(
        f"Indexed {stats.files} files, {stats.chunks} chunks "
        f"into repo '{args.repo}' in {seconds:.1f}s"
    )


if __name__ == "__main__":
    main()
