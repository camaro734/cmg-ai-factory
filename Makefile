.PHONY: help install check lint typecheck test up down preflight

help:
	@grep -E '^[a-z-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-12s %s\n", $$1, $$2}'

install: ## Instala dependencias de backend y frontend
	cd backend && uv sync
	cd frontend && npm install

check: lint typecheck test ## Todas las comprobaciones

lint: ## Lint de backend y frontend
	cd backend && uv run ruff check . && uv run ruff format --check .
	cd frontend && npm run lint

typecheck: ## Comprobación de tipos
	cd backend && uv run mypy app scripts
	cd frontend && npm run typecheck

test: ## Tests de backend y frontend
	cd backend && uv run pytest
	cd frontend && npm run test

up: ## Levanta el entorno de desarrollo
	docker compose -f infra/docker-compose.yml up --build

down: ## Detiene el entorno de desarrollo
	docker compose -f infra/docker-compose.yml down

preflight: ## Control de seguridad sobre un worktree: make preflight P=/ruta
	./scripts/preflight.sh $(P)
