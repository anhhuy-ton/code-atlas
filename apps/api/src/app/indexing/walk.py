"""Find the files in a folder that are worth indexing."""

import hashlib
import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

# Folders that hold dependencies, build output or caches, never the project's own code.
SKIP_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".next",
    "dist",
    "build",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
}

# Generated files: long, repetitive, and never the answer to a question.
SKIP_FILES = {
    "uv.lock",
    "pnpm-lock.yaml",
    "package-lock.json",
    "yarn.lock",
    "poetry.lock",
    "Cargo.lock",
    "go.sum",
    ".DS_Store",
}

# Credentials that are plain text, so the binary check alone would let them through.
SECRET_FILES = {"id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", ".npmrc", ".pypirc", ".netrc"}
SECRET_SUFFIXES = {".pem", ".key", ".p12", ".pfx"}

MAX_FILE_BYTES = 200_000
# Minified or generated files have huge lines: one 60-line chunk would blow past bge-m3's
# 8K-token input, so its vector would only reflect the start of the chunk.
MAX_LINE_CHARS = 1_000

LANGUAGES = {
    ".py": "python",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".js": "javascript",
    ".jsx": "javascript",
    ".mjs": "javascript",
    ".md": "markdown",
    ".sql": "sql",
    ".toml": "toml",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".json": "json",
    ".css": "css",
    ".html": "html",
    ".sh": "shell",
}


@dataclass(frozen=True)
class SourceFile:
    path: str
    text: str
    content_hash: str
    language: str | None


def is_secret(name: str) -> bool:
    if name == ".env" or (name.startswith(".env.") and name != ".env.example"):
        return True
    return name in SECRET_FILES or Path(name).suffix.lower() in SECRET_SUFFIXES


def decode(raw: bytes) -> str | None:
    """Return the text or None for binary or non-UTF8 content."""
    if b"\x00" in raw[:8192]:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def walk(root: Path) -> Iterator[SourceFile]:
    """Yield the indexable files under root, in a stable order."""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)

        for name in sorted(filenames):
            if name in SKIP_FILES or is_secret(name):
                continue
            path = Path(dirpath) / name
            try:
                if path.is_symlink() or path.stat().st_size > MAX_FILE_BYTES:
                    continue
                raw = path.read_bytes()
            except OSError:
                continue  # unreadable, or deleted since os.walk listed it

            text = decode(raw)
            if text is None or not text.strip():
                continue
            if max(len(line) for line in text.split("\n")) > MAX_LINE_CHARS:
                continue

            yield SourceFile(
                path=path.relative_to(root).as_posix(),
                text=text,
                content_hash=hashlib.sha256(raw).hexdigest(),
                language=LANGUAGES.get(path.suffix.lower()),
            )
