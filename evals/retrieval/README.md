# Retrieval eval

Measures recall@5 and recall@10 of each search mode (vector, text, hybrid) over
`questions.jsonl`.

## Corpus

The questions are about this repo **at commit `7617641`**, indexed as `code-atlas-eval`.
A fixed corpus means a change in the numbers comes from retrieval, not from new code.
Re-index it whenever chunking or embedding changes:

```bash
mkdir -p ~/.cache/code-atlas/eval-corpus
git archive 7617641 | tar -x -C ~/.cache/code-atlas/eval-corpus
cd apps/api && uv run python -m app.indexing ~/.cache/code-atlas/eval-corpus --repo code-atlas-eval
```

## Run

```bash
cd apps/api && uv run python -m app.evals.retrieval
```

Each run is saved in `results/` and compared with the previous one. Commit the results.
Use `--no-save` to only print the table.

## Labelling rules

- `files`: paths from the repo root, as they are at `7617641`.
- Only the files that answer the question, not tests or docs that mention it.
- `kind`: `identifier` if the question names something in the code, otherwise `concept`.
- Changing questions makes old results incomparable: start a new baseline.
