from pathlib import Path

import pytest

from app.evals.retrieval import (
    EVALS_DIR,
    Question,
    format_table,
    load_questions,
    recall_at_k,
    score,
)


def question(id: str, files: list[str], kind: str = "concept") -> Question:
    return Question(id=id, question=f"question {id}", files=frozenset(files), kind=kind)


def test_recall_counts_expected_files_in_the_first_k() -> None:
    retrieved = ["a.py", "b.py", "a.py", "c.py"]  # one path per chunk: a file can repeat

    assert recall_at_k(retrieved, frozenset({"a.py"}), k=1) == 1.0
    assert recall_at_k(retrieved, frozenset({"a.py", "c.py"}), k=3) == 0.5
    assert recall_at_k(retrieved, frozenset({"a.py", "c.py"}), k=4) == 1.0
    assert recall_at_k([], frozenset({"a.py"}), k=5) == 0.0


def test_score_averages_overall_and_per_kind() -> None:
    questions = [
        question("q1", ["a.py"], "identifier"),
        question("q2", ["b.py"]),
        question("q3", ["c.py", "d.py"]),
    ]
    paths = {
        "q1": ["a.py"],
        "q2": ["x.py"] * 5 + ["b.py"],  # 6th: misses recall@5, makes recall@10
        "q3": ["c.py"],  # half of its files
    }

    scores = score(questions, paths)

    assert scores["all"]["recall@5"] == pytest.approx((1 + 0 + 0.5) / 3)
    assert scores["all"]["recall@10"] == pytest.approx((1 + 1 + 0.5) / 3)
    assert scores["identifier"] == {"recall@5": 1.0, "recall@10": 1.0}
    assert scores["concept"] == {"recall@5": 0.25, "recall@10": 0.75}


def test_load_questions_checks_rows(tmp_path: Path) -> None:
    path = tmp_path / "questions.jsonl"
    row = '{"id": "a", "kind": "concept", "question": "Why?", "files": ["a.py"]}'

    path.write_text(row + "\n\n")
    assert load_questions(path) == [Question("a", "Why?", frozenset({"a.py"}), "concept")]

    path.write_text(row + "\n" + row + "\n")
    with pytest.raises(ValueError, match="duplicate"):
        load_questions(path)

    path.write_text(row.replace('["a.py"]', "[]"))
    with pytest.raises(ValueError, match="no files"):
        load_questions(path)


def test_the_real_question_set_loads() -> None:
    questions = load_questions(EVALS_DIR / "questions.jsonl")

    assert 20 <= len(questions) <= 30
    assert {q.kind for q in questions} == {"identifier", "concept"}


def test_format_table_shows_the_change_since_the_previous_run() -> None:
    now = {"hybrid": {"all": {"recall@5": 0.6, "recall@10": 0.8}}}
    before = {"hybrid": {"all": {"recall@5": 0.5, "recall@10": 0.8}}}

    table = format_table(now, before)

    assert "0.600 (+0.100)" in table
    assert "0.800 (+0.000)" in table
    assert "(" not in format_table(now)  # no previous run, no changes
