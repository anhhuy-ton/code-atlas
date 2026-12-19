# Code Atlas: Implementation plan

How to get from an empty skeleton to the system in [ARCHITECTURE.md](ARCHITECTURE.md), one
small step at a time.

## Principles

- **Value first, platform later.** Get a working Q&A loop on a local folder before auth,
  queues or GitHub. Seeing an answer come back early keeps momentum going.
- **Every phase ends in something you can run.** A command, a curl call, or a page, with a
  clear "done when". No phase ends with "the code exists but nothing uses it yet".
- **Small phases.** Each one should take roughly 1 to 3 sessions. If a phase drags past that,
  split it.
- **Measure before tuning.** An eval baseline comes right after retrieval, so later changes
  (chunking, reranking, prompts) show up as numbers, not hunches.

## Milestones

| Milestone | After phase | What you can show |
|---|---|---|
| **M1: Local Q&A** | 6 | Ask a question about a local repo in the browser, get a cited answer |
| **M2: Local PR review** | 8 | Review a local branch diff with repo context, findings printed as JSON |
| **M3: Hosted platform** | 13 | Sign in, install the GitHub App, connect a repo, and it gets indexed from GitHub |
| **M4: Automated review** | 16 | Open a PR in a test repo, a review appears on it automatically |

## Dependency graph

```mermaid
flowchart TD
    P0["P0 DB + settings"] --> P1["P1 LLM client"]
    P0 --> P2
    P1 --> P2["P2 Index local folder"]
    P2 --> P3["P3 Retrieval"]
    P3 --> P4["P4 Eval baseline"]
    P3 --> P5["P5 Ask endpoint"]
    P5 --> P6["P6 Web chat"]
    P6 --> M1(["M1 Local Q&A"])

    P3 --> P7["P7 Review core, local diff"]
    P7 --> P8["P8 Review output + eval"]
    P8 --> M2(["M2 Local PR review"])

    P5 --> P9["P9 Auth: API side"]
    P9 --> P10["P10 Auth: web login"]
    P2 --> P11["P11 Jobs + worker"]
    P11 --> P12["P12 GitHub App: clone + webhooks"]
    P10 --> P13["P13 Repo connect + permissions"]
    P12 --> P13
    P13 --> M3(["M3 Hosted platform"])

    P12 --> P14["P14 Incremental indexing"]
    P8 --> P15["P15 Post review to GitHub"]
    P12 --> P15
    P15 --> P16["P16 API keys + Action"]
    P13 --> P16
    P16 --> M4(["M4 Automated review"])

    P4 -.-> P17["P17 Quality upgrades"]
    M4 -.-> P18["P18 Deployment"]
```

Solid arrows are blockers. P4 (evals) blocks nothing, but do it early anyway: it's what tells you
whether later quality work helped.

Each lane can run on its own once its blockers are done: for example, P7 to P8 (review) and P9 to
P10 (auth) don't depend on each other.

---

## Phase 0: DB and settings ✅

**Goal:** the API can talk to Postgres and Ollama, and the schema for indexing exists.

- [x] Settings in `config.py`: `DATABASE_URL`, `OLLAMA_BASE_URL`, chat and embedding model names
- [x] Pick DB access and a migration tool: SQLAlchemy 2 (async) + psycopg 3, Alembic
- [x] First migration: `CREATE EXTENSION vector`, tables `repo`, `file`, `chunk`
      (`embedding vector(1024)`, `tsv tsvector` generated from `content` with the `simple` config)
- [x] `/health` reports DB and Ollama reachability (503 if either is down)

**Done when:** `docker compose up` then the migration runs cleanly, `\d chunk` in psql shows the vector
column, and `/health` returns ok for both.

**Blocked by:** nothing.

---

## Phase 1: LLM client ✅

**Goal:** one small module that every other part uses to call Ollama.

- [x] `app/llm/`: an `openai` client with `base_url=.../v1`
- [x] `embed(texts: list[str]) -> list[list[float]]` with batching
- [x] `chat(messages)` and a streaming variant, `chat_stream(messages)`
- [x] Set the Ollama context length server-side: `apps/api/ollama/chat.Modelfile` (16K)
- [x] A test that skips when Ollama isn't running

**Done when:** a test embeds two strings and gets two 1024-length vectors, and a chat call
returns text.

**Blocked by:** P0 (settings).

---

## Phase 2: Index a local folder ✅

**Goal:** turn a folder on disk into chunks with embeddings in Postgres. No GitHub, no queue.

- [x] Walk files, skip `.git`, `node_modules`, binaries, lockfiles and very large files
- [x] Chunker v0: fixed line windows with overlap (syntax-aware chunking comes in P17)
- [x] Store `file` rows (path, language, content hash) and `chunk` rows (lines, content, tsv)
- [x] Embed in batches, write vectors
- [x] CLI: `uv run python -m app.indexing <path> --repo <name>`
- [x] Re-running replaces that repo's chunks rather than duplicating them

**Done when:** indexing this repo prints a file and chunk count, and the counts match what is
in the DB.

**Blocked by:** P0, P1.

---

## Phase 3: Retrieval ✅

**Goal:** given a question, return the most relevant chunks.

- [x] Vector search: cosine distance, top k, filtered by repo
- [x] Full-text search: `tsvector` with `websearch_to_tsquery`, top k
- [x] Merge with reciprocal rank fusion, dedupe overlapping chunks
- [x] HNSW index on `embedding`, GIN on `tsv`
- [x] CLI: `uv run python -m app.rag.search --repo <name> "question"`

**Done when:** the CLI prints ranked `path:start-end` results, and for a few questions you know
the answer to, the right file shows up in the top 5.

**Blocked by:** P2.

---

## Phase 4: Eval baseline ✅

**Goal:** a number for retrieval quality, so later changes can be compared.

- [x] `evals/`: 20 to 30 questions about this repo, each with the file(s) that answer it
- [x] Script computing recall@5 and recall@10 for vector-only, FTS-only and hybrid
- [x] Save results to a file, so each run can be compared with the last

**Done when:** one command prints a small table of recall numbers for the three modes.

How to run it: [evals/retrieval/README.md](../evals/retrieval/README.md). The corpus is this
repo frozen at `7617641` (indexed as `code-atlas-eval`), so only retrieval changes move the
numbers. Baseline (25 questions, 60-line chunks, bge-m3):

| Mode | recall@5 | recall@10 |
|---|---|---|
| vector | 0.840 | 0.960 |
| text | 0.680 | 0.800 |
| hybrid | 0.860 | 0.940 |

Found by the baseline, for P17: the `simple` text config splits `get_settings` into `get` and
`settings`, and turns `func.websearch_to_tsquery(` into the token `func.websearch`, so FTS can
miss exact identifiers.

**Blocked by:** P3.

---

## Phase 5: Ask endpoint

**Goal:** a full RAG answer over HTTP.

- [ ] Prompt: system instructions, numbered chunks with `path:lines`, the question
- [ ] Fit chunks into the context budget (count tokens, drop the lowest ranked first)
- [ ] `POST /repos/{id}/ask` streaming over SSE: tokens, then the cited chunks
- [ ] Ask the model to cite chunk numbers, and map them back to `path:lines`

**Done when:** `curl -N` streams an answer that cites real files from the repo.

**Blocked by:** P3.

---

## Phase 6: Web chat

**Goal:** the M1 demo.

- [ ] Page: pick a repo, ask a question
- [ ] Render the streamed answer, with citations as `path:lines` links
- [ ] CORS on the API for the web origin

**Done when:** you ask a question in the browser and get a cited, streamed answer. **This is M1.**

**Blocked by:** P5.

---

## Phase 7: Review core on a local diff

**Goal:** the review pipeline without GitHub, using `git diff` on a locally indexed repo.

- [ ] Parse a unified diff into files and hunks with new-side line numbers
- [ ] For each hunk: retrieve related chunks (the hunk text as the query, plus the symbols it touches)
- [ ] Group hunks into calls that fit the context, one file at a time for large diffs
- [ ] CLI: `uv run python -m app.review --repo <name> --base main --head my-branch`

**Done when:** the CLI shows, for each hunk, the diff plus the related chunks it found.
(No LLM call yet: check the context looks right first.)

**Blocked by:** P3.

---

## Phase 8: Review output and eval

**Goal:** structured findings you can trust enough to post.

- [ ] Findings JSON schema (path, line, severity, body), requested with `response_format`
- [ ] Validate with Pydantic, retry once on invalid output
- [ ] Drop findings that are not on changed lines
- [ ] A handful of diffs with planted bugs in `evals/`, scored by how many get caught

**Done when:** the CLI prints valid findings JSON for a real branch, and the planted-bug eval
prints a score. **This is M2.**

**Blocked by:** P7, P1.

---

## Phase 9: Auth, API side

**Goal:** the API only serves valid bear-tech-id tokens.

- [ ] JWKS fetch with caching, verify ES256/RS256 signature, `iss`, `exp`, `aud`
- [ ] Check `client_id` against an allow-list from settings
- [ ] `user` table, upserted by `sub` on first request
- [ ] FastAPI dependency `current_user`, applied to all routes except health and webhooks
- [ ] Tests with locally signed tokens (your own test key, a fake JWKS)

**Done when:** no token gives 401, a token from another `client_id` gives 401, a valid token
returns data.

**Blocked by:** P5 (needs a route to protect).

---

## Phase 10: Auth, web login

**Goal:** sign in from the web app.

- [ ] Register the web app as an OAuth client in bear-tech-id
- [ ] Authorization code + PKCE login, callback, token storage, refresh
- [ ] Send `Authorization: Bearer` on API calls, handle 401 by refreshing or logging out
- [ ] Remember: request-bound reads go inside `<Suspense>` (Next 16, `cacheComponents`)

**Done when:** signed out you see a login page, after login the chat from P6 works, and refresh
keeps you signed in after the access token expires.

**Blocked by:** P9.

---

## Phase 11: Jobs and worker

**Goal:** long work runs outside the request.

- [ ] Pick the queue library (arq, RQ or Dramatiq)
- [ ] `job` table mirroring status (queued, running, succeeded, failed, dead)
- [ ] Worker process running `index_full` (reusing P2's code)
- [ ] Retries with backoff, and a per-repo Redis lock
- [ ] A command to start the worker
- [ ] `POST /repos/{id}/index` returns 202 + job id, `GET /jobs/{id}` returns status

**Done when:** triggering indexing over HTTP returns at once, and the job goes from queued to
succeeded while the worker logs progress.

**Blocked by:** P2.

---

## Phase 12: GitHub App, clone and webhooks

Split into two if it feels big.

**12a: App auth and clone**
- [ ] Create the GitHub App (repo contents read, pull requests read/write, metadata)
- [ ] Sign the App JWT, exchange for an installation token
- [ ] `index_full` clones over HTTPS with the installation token instead of reading a local path

**12b: Webhooks**
- [ ] `POST /webhooks/github` checks `X-Hub-Signature-256` and rejects bad signatures
- [ ] Handle `installation` and `installation_repositories`: upsert installation and repos
- [ ] Local delivery with a tunnel or smee.io for testing

**Done when:** installing the App on a test repo creates the repo row, and triggering indexing
clones it from GitHub and indexes it.

**Blocked by:** P11.

---

## Phase 13: Repo connect and permissions

**Goal:** the multi-user part.

- [ ] `repo_member` table (user, repo, role)
- [ ] Web: list the repos from your installations, "Connect" one, which makes you admin
- [ ] Every repo route checks membership (403 otherwise)
- [ ] Repo page shows index status from the `job` table

**Done when:** user A connects a repo and can ask about it, and user B gets a 403 on that repo.
**This is M3.**

**Blocked by:** P10, P12.

---

## Phase 14: Incremental indexing

**Goal:** the index follows the default branch automatically.

- [ ] Handle `push` webhooks for the default branch only, enqueue `index_incremental`
- [ ] Compare `indexed_sha...after` with the GitHub API to get changed files
- [ ] Delete chunks of removed and modified files, re-chunk and embed added and modified ones
- [ ] Fall back to `index_full` on force-push or very large diffs
- [ ] Update `indexed_sha`

**Done when:** you push a commit that renames a function, and a search for the new name finds
it within a minute while the old one is gone.

**Blocked by:** P12.

---

## Phase 15: Post review to GitHub

**Goal:** review a real PR and post it.

- [ ] Fetch the PR diff and metadata with the installation token
- [ ] Reuse P7 and P8 on that diff
- [ ] Create a PR review with inline comments
- [ ] `review` and `review_finding` tables, skip a head sha that was already reviewed
- [ ] `review_pr` job, plus a manual trigger endpoint for testing

**Done when:** hitting the trigger endpoint for a PR in your test repo posts inline review
comments on it.

**Blocked by:** P8, P12.

---

## Phase 16: API keys and the GitHub Action

**Goal:** M4, reviews with no manual step.

- [ ] `api_key` table: store a hash and a display prefix, show the plaintext once
- [ ] Web: create and revoke keys on the repo page (admins only)
- [ ] `POST /reviews` with `X-API-Key`: check the hash and that the key's repo matches
- [ ] `action/`: a small Action (composite or JS) that reads the PR event and calls `POST /reviews`
- [ ] Docs in `action/README.md`: add the secret, add the workflow

**Done when:** you open a PR in a test repo that has the Action, and the review appears on it
without you doing anything. **This is M4.**

**Blocked by:** P13, P15.

---

## Phase 17: Quality upgrades (any time after P4)

Pick one at a time, and run the evals before and after each:

- [ ] Syntax-aware chunking with tree-sitter (functions, classes, plus symbol metadata)
- [ ] Reranking after fusion (e.g. `bge-reranker-v2-m3`)
- [ ] Skip re-embedding unchanged chunks using content hashes
- [ ] Try a larger local chat model if review quality is the bottleneck
- [ ] Answer-quality eval (LLM-as-judge on a fixed question set)

---

## Phase 18: Deployment (after M4)

- [ ] Decide where web, API, worker, Postgres, Redis and Ollama run
- [ ] CI in `.github/workflows/`: lint, typecheck, tests
- [ ] Secrets: GitHub App private key, webhook secret, DB URL

---

## If you get stuck

- A phase taking much longer than planned: cut it in half and ship the first half.
- Bored with a lane: switch to an unblocked phase in another lane (see the graph).
- Not sure the quality work is helping: run P4/P8 evals instead of judging by feel.
