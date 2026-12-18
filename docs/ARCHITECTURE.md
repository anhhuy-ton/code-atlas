# Code Atlas: High-level architecture

Code Atlas indexes GitHub repositories and uses that index for two things:

1. **Codebase Q&A**: ask questions about a repo and get answers grounded in its code (RAG).
2. **Context-aware PR review**: review a pull request using the diff *plus* related code
   retrieved from the index, then post the review back to GitHub.

This document describes the logical components and how they interact. Deployment is out of
scope for now (TBD).

---

## 1. System context

Who and what Code Atlas talks to.

```mermaid
flowchart LR
    dev(["Developer<br/>(browser)"])
    gh_user(["Repo maintainer"])

    subgraph atlas["Code Atlas"]
        web["Web app<br/>Next.js"]
        api["API<br/>FastAPI"]
        worker["Worker<br/>indexing + reviews"]
    end

    idp["bear-tech-id<br/>Supabase OAuth 2.1"]
    github["GitHub<br/>GitHub App + Actions"]
    ollama["Ollama (local)<br/>qwen2.5-coder:7b + bge-m3"]

    dev --> web
    web -- "OAuth 2.1 + PKCE" --> idp
    web -- "REST / SSE, Bearer JWT" --> api
    api -- "JWKS" --> idp

    gh_user -- "installs App, adds Action" --> github
    github -- "webhooks" --> api
    github -- "Action: POST /reviews, API key" --> api
    worker -- "clone, read PRs, post reviews" --> github

    api -- "chat + embed" --> ollama
    worker -- "chat + embed" --> ollama
```

---

## 2. Containers

The runtime pieces inside Code Atlas and the stores they share.

```mermaid
flowchart TB
    browser(["Browser"])
    action(["GitHub Action<br/>in user's repo"])
    ghapp(["GitHub App<br/>webhooks"])

    subgraph web_box["apps/web (Next.js 16)"]
        ui["UI: repos, chat, reviews"]
        oauth["OAuth client<br/>login, token refresh"]
    end

    subgraph api_box["apps/api (FastAPI)"]
        routes["api/routes<br/>HTTP endpoints"]
        auth["core/auth<br/>JWT + API key checks"]
        rag["rag/<br/>retrieve + answer"]
        ghmod["github/<br/>webhook verify, App tokens"]
    end

    subgraph worker_box["Worker (same app package, separate process)"]
        indexing["indexing/<br/>clone, chunk, embed"]
        review["review/<br/>PR review pipeline"]
    end

    pg[("Postgres + pgvector<br/>metadata, vectors, full-text")]
    redis[("Redis<br/>job queue")]
    ollama["Ollama :11434<br/>qwen2.5-coder:7b (chat)<br/>bge-m3 (embeddings)"]

    browser --> ui
    ui --> oauth
    ui -- "Bearer JWT" --> routes
    action -- "X-API-Key" --> routes
    ghapp -- "signed webhook" --> routes

    routes --> auth
    routes --> rag
    routes --> ghmod
    routes -- "enqueue job" --> redis
    redis -- "dequeue" --> indexing
    redis -- "dequeue" --> review

    auth --> pg
    rag --> pg
    indexing --> pg
    review --> pg

    rag --> ollama
    indexing --> ollama
    review --> ollama
```

**Responsibilities**

| Component | Does | Does not |
|---|---|---|
| Web | Login, repo list, chat UI, show review history | Hold secrets other than the user's own tokens |
| API | Auth, permissions, sync Q&A (streamed), accept jobs, receive webhooks | Long-running work (cloning, embedding a whole repo, full reviews) |
| Worker | Full + incremental indexing, PR reviews | Serve HTTP |
| Postgres | Source of truth: users, repos, permissions, chunks, embeddings, jobs | |
| Redis | Queue (and short-lived locks, e.g. one index job per repo) | Durable state |
| Ollama | Local inference: `qwen2.5-coder:7b` for answers and reviews, `bge-m3` for embeddings | Store anything |

### Models

| Role | Model | Notes |
|---|---|---|
| Chat (Q&A, PR review) | `qwen2.5-coder:7b` | 32K context, but Ollama's default context length is much smaller. The OpenAI-compatible API cannot set `num_ctx` per request, so set it server-side (`OLLAMA_CONTEXT_LENGTH` or a Modelfile with `PARAMETER num_ctx`). A 7B model has a tight budget, so retrieval must be selective. Use `response_format` (JSON schema) for structured review findings. |
| Embeddings | `bge-m3` | 1024-dim dense vectors, inputs up to 8K tokens. Same model for documents and queries (no query/document input type). |

Both run in Ollama and are called through `app/llm/` with the `openai` Python SDK pointed at
Ollama's OpenAI-compatible endpoint (`base_url=http://localhost:11434/v1`, any non-empty
`api_key`). Model names
and the Ollama URL come from settings, so a model can be swapped without touching callers.
Changing the embedding model means re-embedding every chunk.

---

## 3. Authentication and authorization

Two kinds of callers, two mechanisms.

### 3a. Users (web → API)

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant W as Web (Next.js)
    participant IdP as bear-tech-id (Supabase)
    participant A as API (FastAPI)
    participant DB as Postgres

    U->>W: Click "Sign in"
    W->>IdP: /authorize (code + PKCE challenge)
    IdP-->>U: Login + consent
    IdP-->>W: Redirect with auth code
    W->>IdP: /token (code + PKCE verifier)
    IdP-->>W: access_token (JWT, ES256/RS256) + refresh_token

    U->>W: Ask a question
    W->>A: GET/POST with Authorization: Bearer JWT
    A->>IdP: Fetch JWKS (cached)
    A->>A: Verify signature, iss, exp, aud = authenticated
    A->>A: Check client_id claim is in allow-list
    A->>DB: Upsert user by sub, load repo permissions
    alt allowed
        A-->>W: 200 + data
    else not a member of the repo
        A-->>W: 403
    end
```

Why the extra checks: `aud` is always `authenticated` for every client of bear-tech-id, so it
does not prove the token was issued to Code Atlas. The `client_id` allow-list does. There are no
custom scopes, so what a user may do lives in the app DB (`repo_members.role`).

### 3b. GitHub Action (CI → API)

bear-tech-id has no `client_credentials` grant, so the Action uses a **per-repo API key**:

- A repo admin creates a key in the web UI. The API stores only a hash (plus a short prefix for
  display) and shows the plaintext once.
- The user saves it as a GitHub Actions secret (e.g. `CODE_ATLAS_API_KEY`).
- The Action sends `X-API-Key`. The API hashes it, looks it up, and checks that the key's repo
  matches the repo in the request.

### 3c. GitHub webhooks (GitHub → API)

Verified with the GitHub App's webhook secret (`X-Hub-Signature-256`, HMAC-SHA256). No user
token involved.

### 3d. Code Atlas → GitHub

The worker and API act as the **GitHub App**: sign a short-lived JWT with the App's private key,
exchange it for an **installation access token** (1 hour), then clone / read PRs / post reviews
with that token.

---

## 4. Repo onboarding and full indexing

```mermaid
sequenceDiagram
    autonumber
    actor M as Maintainer
    participant GH as GitHub
    participant A as API
    participant Q as Redis
    participant Wk as Worker
    participant V as Ollama bge-m3
    participant DB as Postgres

    M->>GH: Install Code Atlas GitHub App on repos
    GH->>A: webhook: installation / installation_repositories
    A->>A: Verify signature
    A->>DB: Upsert installation + repos (status = pending)

    M->>A: (via Web) Connect repo
    A->>DB: Link repo to user as admin
    A->>Q: enqueue index_full(repo_id)
    A-->>M: 202 Accepted, job id

    Q->>Wk: index_full(repo_id)
    Wk->>GH: Installation token, shallow clone default branch @ HEAD sha
    Wk->>Wk: Walk files, skip ignored/binary/vendor/huge files
    Wk->>Wk: Chunk by syntax (functions, classes) with file path + symbol metadata
    loop batches of chunks
        Wk->>V: embeddings.create (batch of chunks)
        V-->>Wk: vectors
        Wk->>DB: Insert chunks (text, tsvector, embedding)
    end
    Wk->>DB: repo.indexed_sha = HEAD, status = ready
```

---

## 5. Incremental indexing (on push)

```mermaid
sequenceDiagram
    autonumber
    participant GH as GitHub
    participant A as API
    participant Q as Redis
    participant Wk as Worker
    participant V as Ollama bge-m3
    participant DB as Postgres

    GH->>A: webhook: push to default branch (before, after)
    A->>A: Verify signature, ignore other branches
    A->>Q: enqueue index_incremental(repo_id, after)
    A-->>GH: 202

    Q->>Wk: index_incremental(repo_id, after)
    Wk->>DB: Read repo.indexed_sha
    Wk->>GH: Compare indexed_sha...after (changed file list)
    alt history rewritten or too many changes
        Wk->>Q: enqueue index_full(repo_id)
    else normal
        Wk->>DB: Delete chunks of removed + modified files
        Wk->>GH: Fetch content of added + modified files
        Wk->>Wk: Re-chunk those files
        Wk->>V: embeddings.create (new chunks)
        Wk->>DB: Insert chunks, repo.indexed_sha = after
    end
```

Notes:
- Diff against the stored `indexed_sha`, not the webhook's `before`, so missed or out-of-order
  webhooks heal themselves.
- A per-repo lock (Redis) keeps two index jobs for the same repo from running at once.
- Optional: skip re-embedding unchanged chunks by storing a content hash per chunk.

---

## 6. Codebase Q&A (RAG)

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant W as Web
    participant A as API
    participant V as Ollama bge-m3
    participant DB as Postgres
    participant C as Ollama qwen2.5-coder

    U->>W: "Where do we validate API keys?"
    W->>A: POST /repos/{id}/ask (Bearer JWT)
    A->>A: Auth + check user can read repo
    A->>V: embeddings.create (question)
    V-->>A: query vector
    par hybrid retrieval
        A->>DB: Vector search (cosine, top k)
        A->>DB: Full-text search (tsvector, top k)
    end
    A->>A: Merge with reciprocal rank fusion, dedupe, fit context token budget
    A->>C: chat.completions.create (stream) with system prompt + chunks (path, lines) + question
    C-->>A: Streamed answer with citations
    A-->>W: SSE stream (tokens, then cited chunks)
    W-->>U: Answer with links to file:line
```

Retrieval is hand-written (no LangChain / LlamaIndex): one SQL query per search mode, fused in
Python. `evals/` measures retrieval (recall@k against labeled questions) and answer quality.

---

## 7. PR review

```mermaid
sequenceDiagram
    autonumber
    participant GH as GitHub
    participant Act as GitHub Action
    participant A as API
    participant Q as Redis
    participant Wk as Worker
    participant DB as Postgres
    participant C as Ollama qwen2.5-coder

    GH->>Act: pull_request opened / synchronize
    Act->>A: POST /reviews (repo, pr number, head sha) + X-API-Key
    A->>DB: Verify key hash, key.repo == repo
    A->>DB: Create review (status = queued), skip if same head sha already reviewed
    A->>Q: enqueue review_pr(review_id)
    A-->>Act: 202 + review id
    Note over Act: Action exits. Results arrive on the PR.

    Q->>Wk: review_pr(review_id)
    Wk->>GH: Installation token, get PR diff + metadata
    Wk->>DB: For each changed hunk, retrieve related chunks<br/>(callers, callees, similar code, tests)
    Wk->>C: chat.completions.create with response_format = findings JSON schema<br/>(diff + retrieved context + review guidelines)
    C-->>Wk: Findings JSON (file, line, severity, comment)
    Wk->>Wk: Drop findings not on changed lines
    Wk->>GH: Create PR review with inline comments
    Wk->>DB: review.status = done, store findings
```

The index tracks the default branch, so PR context comes from the base branch plus the diff
itself. That's usually what you want: "how does this change fit the existing code?"

With a 7B local model the context is small, so large PRs are reviewed file by file (or hunk group
by hunk group), each call getting only its own diff plus the top related chunks.

---

## 8. Jobs

All long work goes through one queue with the same lifecycle.

```mermaid
stateDiagram-v2
    [*] --> queued: API enqueues
    queued --> running: worker picks up
    running --> succeeded
    running --> failed: error
    failed --> queued: retry with backoff (max N)
    failed --> dead: retries exhausted
    succeeded --> [*]
    dead --> [*]
```

Job types: `index_full`, `index_incremental`, `review_pr`. Job status is mirrored in Postgres so
the web UI can show progress without reading Redis.

---

## 9. Data model (first cut)

```mermaid
erDiagram
    USER ||--o{ REPO_MEMBER : has
    REPO ||--o{ REPO_MEMBER : has
    INSTALLATION ||--o{ REPO : covers
    REPO ||--o{ API_KEY : has
    REPO ||--o{ FILE : contains
    FILE ||--o{ CHUNK : split_into
    REPO ||--o{ JOB : runs
    REPO ||--o{ REVIEW : has
    REVIEW ||--o{ REVIEW_FINDING : has

    USER {
        uuid id
        string idp_sub "JWT sub"
        string email
    }
    INSTALLATION {
        bigint github_installation_id
        string account_login
    }
    REPO {
        uuid id
        bigint github_repo_id
        string full_name
        string default_branch
        string indexed_sha
        string status "pending, indexing, ready, error"
    }
    REPO_MEMBER {
        uuid user_id
        uuid repo_id
        string role "admin, member"
    }
    API_KEY {
        uuid id
        uuid repo_id
        string prefix
        string key_hash
        timestamp revoked_at
    }
    FILE {
        uuid id
        uuid repo_id
        string path
        string language
        string blob_sha
    }
    CHUNK {
        uuid id
        uuid file_id
        int start_line
        int end_line
        string symbol
        text content
        tsvector tsv
        vector embedding "1024 dims"
    }
    JOB {
        uuid id
        string type
        string status
        int attempts
        text error
    }
    REVIEW {
        uuid id
        int pr_number
        string head_sha
        string status
    }
    REVIEW_FINDING {
        uuid id
        string path
        int line
        string severity
        text body
    }
```

Indexes worth planning for: HNSW on `chunk.embedding`, GIN on `chunk.tsv`, and `repo_id` on
everything that is queried per repo (denormalize `repo_id` onto `chunk` for fast filtering).

---

## 10. Code layout map

| Concern | Where |
|---|---|
| HTTP endpoints (ask, repos, api keys, reviews, webhooks) | `apps/api/src/app/api/routes/` |
| JWT/JWKS verification, API key check, logging | `apps/api/src/app/core/` |
| SQL models, sessions, migrations | `apps/api/src/app/db/` |
| OpenAI SDK client for Ollama (chat + embeddings), prompts | `apps/api/src/app/llm/` |
| Clone, chunk, embed, incremental diff | `apps/api/src/app/indexing/` |
| Hybrid retrieval, answer generation | `apps/api/src/app/rag/` |
| PR review pipeline | `apps/api/src/app/review/` |
| GitHub App auth, webhook verification, REST calls | `apps/api/src/app/github/` |
| Web UI and OAuth client | `apps/web/src/` |
| The Action users add to their repos | `action/` |
| Retrieval and answer evals | `evals/` |

---

## 11. Open decisions

- **Queue library** for the Redis worker (e.g. arq, RQ, Dramatiq).
- **Chunking**: tree-sitter syntax chunks vs. fixed-size line windows as a first version.
- **Reranking** after fusion (e.g. bge-reranker-v2-m3, or let the LLM pick) once evals show it helps.
- **Branches**: index only the default branch (current plan) or also long-lived branches.
- **Deployment**: where web, API, worker, Postgres, Redis and Ollama run (Ollama needs a GPU
  or Apple Silicon to be usable for reviews).
- **Model quality**: whether `qwen2.5-coder:7b` is good enough for reviews, or a larger local
  model is needed. `evals/` should answer this.
