import pytest

from app.indexing.chunk import chunk_lines


def numbered(n: int) -> str:
    return "\n".join(f"line {i}" for i in range(1, n + 1))


def spans(text: str) -> list[tuple[int, int]]:
    return [(c.start_line, c.end_line) for c in chunk_lines(text, size=60, overlap=15)]


def test_windows_overlap() -> None:
    assert spans(numbered(100)) == [(1, 60), (46, 100)]
    assert spans(numbered(150)) == [(1, 60), (46, 105), (91, 150)]


def test_line_numbers_match_content() -> None:
    second = chunk_lines(numbered(100), size=60, overlap=15)[1]

    assert second.content.splitlines()[0] == "line 46"
    assert second.content.splitlines()[-1] == "line 100"


def test_short_empty_and_blank() -> None:
    assert spans(numbered(10)) == [(1, 10)]
    assert spans("") == []
    assert spans("\n" * 100) == []


def test_only_newlines_count_as_line_breaks() -> None:
    # A form feed on line 10 must not shift the line numbers after it.
    text = numbered(100).replace("line 10\n", "line 10\x0c\n").replace("\n", "\r\n") + "\r\n"
    second = chunk_lines(text, size=60, overlap=15)[1]

    assert (second.start_line, second.end_line) == (46, 100)
    assert second.content.splitlines()[0] == "line 46"


def test_overlap_must_be_smaller_than_size() -> None:
    with pytest.raises(ValueError):
        chunk_lines("a", size=10, overlap=10)
