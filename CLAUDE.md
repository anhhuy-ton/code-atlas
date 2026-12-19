# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## How to work in this repo

This is the user's AI Engineer learning/portfolio project. **The user implements features themselves.**
Explain concepts, review their code, and answer questions. Don't write feature code, add
dependencies, or scaffold new modules unless explicitly asked. Keep changes small.

## What it is

Monorepo with two apps:
- `apps/web`: Next.js 16 (App Router, TypeScript, Tailwind, pnpm). Next 16 differs from older
  versions (e.g. `middleware.ts` is now `proxy.ts`; `cacheComponents` is on, so request-bound
  reads must sit inside `<Suspense>`). Check `apps/web/node_modules/next/dist/docs/` before
  writing Next code (see `apps/web/AGENTS.md`).
- `apps/api`: FastAPI (Python 3.12, uv, src layout, package `app`).

Planned features: codebase Q&A with RAG, context-aware PR code review, a GitHub Action for
integration, and full + incremental codebase indexing.

## Layout

Folders exist but are mostly empty; the user fills them in.

```
apps/api/src/app/
  main.py, config.py   # app entrypoint, settings
  api/routes/          # HTTP endpoints
  core/                # auth/security, logging
  db/                  # models, session
  llm/                 # OpenAI SDK client for Ollama (chat + embeddings), prompts
  indexing/            # repo cloning, chunking, embeddings, incremental indexing
  rag/                 # retrieval + answer generation
  review/              # PR review pipeline
  github/              # GitHub App integration
apps/web/src/
  app/                 # routes (App Router)
  components/, lib/
action/                # the GitHub Action users add to their repos
evals/                 # retrieval + answer-quality evals
.github/workflows/     # this repo's CI
```

## Commands

```bash
pnpm install && (cd apps/api && uv sync)                  # install deps
docker compose up -d --wait                               # Postgres (pgvector) + Redis
ollama pull qwen2.5-coder:7b && ollama pull bge-m3       # base models
(cd apps/api && ollama create qwen2.5-coder-16k -f ollama/chat.Modelfile)   # chat model, 16K context
cd apps/api && uv run alembic upgrade head                # apply migrations
cd apps/api && uv run alembic revision --autogenerate -m "msg"   # new migration
cd apps/api && uv run fastapi dev src/app/main.py --port 8000    # API on :8000
cd apps/web && pnpm dev                                   # web on :3000
cd apps/api && uv run pytest                              # tests
cd apps/api && uv run ruff check . && uv run ruff format --check .   # lint API
cd apps/web && pnpm lint                                  # lint web

cd apps/api && uv run pytest tests/test_health.py::test_health_ok   # single test
cd apps/web && pnpm typecheck
```

## Agreed tech direction

Decided with the user. Use these when they ask for help; don't add them ahead of time.
- **DB:** Postgres + pgvector for metadata, vectors and full-text (no separate vector DB).
  Accessed with SQLAlchemy 2 (async) + psycopg 3. Migrations: Alembic in `apps/api/migrations/`
  (autogenerate from `app/db/models.py`; new revisions are auto-fixed by ruff via a post-write hook).
- **Jobs:** Redis-backed worker for indexing and reviews.
- **LLM:** local Ollama, chat model `qwen2.5-coder:7b`, run as `qwen2.5-coder-16k`
  (`num_ctx` 16384, from `apps/api/ollama/chat.Modelfile`). **Embeddings:** Ollama `bge-m3` (1024 dims).
  Called with the `openai` SDK against Ollama's OpenAI-compatible endpoint (`/v1`).
  No LangChain or LlamaIndex: retrieval is hand-written.
- **Auth:** bear-tech-id, the user's Supabase OAuth 2.1 server (issuer
  `https://<ref>.supabase.co/auth/v1`). Constraints:
  - `aud` is always `authenticated`, so the API must also check the `client_id` claim against an allow-list.
  - No custom scopes, so permissions live in the app DB.
  - No `client_credentials` grant, so the GitHub Action uses per-repo API keys.
  - Use ES256/RS256 signing keys and verify tokens via JWKS.
- **GitHub:** a GitHub App for repo access; the Action only triggers jobs.
