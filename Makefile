.PHONY: install up down api web test lint

install:   ## Install all dependencies
	cd apps/api && uv sync
	pnpm install

up:        ## Start Postgres (pgvector) + Redis
	docker compose up -d --wait

down:
	docker compose down

api:       ## FastAPI on :8000 (reload)
	cd apps/api && uv run fastapi dev src/app/main.py --port 8000

web:       ## Next.js on :3000
	cd apps/web && pnpm dev

test:
	cd apps/api && uv run pytest

lint:
	cd apps/api && uv run ruff check . && uv run ruff format --check .
	cd apps/web && pnpm lint
