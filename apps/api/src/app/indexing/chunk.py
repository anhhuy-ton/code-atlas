"""Chunker v0: fixed windows of lines that overlap. Syntax-aware chunking comes in P17."""

from dataclasses import dataclass

CHUNK_LINES = 60
CHUNK_OVERLAP = 15


@dataclass(frozen=True)
class LineChunk:
    start_line: int  # 1-based
    end_line: int  # 1-based
    content: str


def chunk_lines(
    text: str, size: int = CHUNK_LINES, overlap: int = CHUNK_OVERLAP
) -> list[LineChunk]:
    """Split the text into windows of `size` lines, each sharing `overlap` lines with the last."""
    if not 0 <= overlap < size:
        raise ValueError("overlap must be at least 0 and smaller than size")

    # Split on newlines only, like editors and git. str.splitlines() also breaks on form feeds,
    # \u2028 and others, which would shift every line number after them.
    lines = text.replace("\r\n", "\n").split("\n")
    if lines[-1] == "":
        lines.pop()  # a trailing newline ends the last line, it doesn't start a new one
    step = size - overlap
    chunks: list[LineChunk] = []

    for start in range(0, len(lines), step):
        end = min(start + size, len(lines))
        content = "\n".join(lines[start:end])

        if content.strip():
            chunks.append(LineChunk(start_line=start + 1, end_line=end, content=content))
        if end == len(lines):
            break

    return chunks
