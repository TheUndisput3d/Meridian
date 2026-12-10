.DEFAULT_GOAL := help
SHELL := /bin/bash
COMPOSE := docker compose
NODE := scripts/node.sh
UV := cd backend && uv run
comma := ,
# make up MODE=open-local        -> also starts Ollama and pulls the local model. Uses the NVIDIA GPU
#                                   (with a CPU failover) when Docker can reach it, else the CPU.
# make up MODE=open-local GPU=0  -> CPU only, even with a GPU
ifeq ($(MODE),open-local)
export COMPOSE_PROFILES := local-llm
GPU ?= $(shell docker info 2>/dev/null | grep -q 'Runtimes:.*nvidia' && nvidia-smi -L >/dev/null 2>&1 && echo 1 || echo 0)
endif
# make up TRACING=1               -> also starts Phoenix (http://localhost:6006) and sends traces to it
ifeq ($(TRACING),1)
export COMPOSE_PROFILES := $(if $(COMPOSE_PROFILES),$(COMPOSE_PROFILES)$(comma))tracing
export TRACING_ENDPOINT := http://phoenix:6006
endif
ifeq ($(GPU),1)
COMPOSE := docker compose -f compose.yaml -f compose.gpu.yaml
endif

.PHONY: help env up up-demo down logs ps build test test-unit test-backend test-web lint format types check clean eval eval-rag eval-report

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

env: ## Create .env from .env.example with freshly generated secrets (never overwrites)
	@if [ -f .env ]; then echo ".env already exists; leaving it alone"; exit 0; fi; \
	secret=$$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))'); \
	pgpass=$$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))'); \
	mcptoken=$$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))'); \
	enckey=$$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))'); \
	approvalkey=$$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))'); \
	searxsecret=$$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))'); \
	sed -e "s|^SECRET_KEY=.*|SECRET_KEY=$$secret|" -e "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$$pgpass|" \
	    -e "s|^MCP_SERVICE_TOKEN=.*|MCP_SERVICE_TOKEN=$$mcptoken|" \
	    -e "s|^TOKEN_ENCRYPTION_KEY=.*|TOKEN_ENCRYPTION_KEY=$$enckey|" \
	    -e "s|^APPROVAL_SIGNING_KEY=.*|APPROVAL_SIGNING_KEY=$$approvalkey|" \
	    -e "s|^SEARXNG_SECRET=.*|SEARXNG_SECRET=$$searxsecret|" .env.example > .env; \
	chmod 600 .env; echo "Wrote .env with generated secrets"

up-demo: ## Start with the built-in demo Google account (no OAuth needed)
	GOOGLE_MODE=demo $(MAKE) up

up: env ## Build and start the stack at http://localhost:8080
	$(COMPOSE) up -d --build --wait
	@if [ "$(MODE)" = "open-local" ]; then echo "Local models: $(if $(filter 1,$(GPU)),NVIDIA GPU with CPU failover,CPU only)"; fi
	@echo "Meridian is running at http://localhost:$${MERIDIAN_PORT:-8080}"

down: ## Stop the stack (data is kept)
	COMPOSE_PROFILES=local-llm,tracing $(COMPOSE) down  # includes optional profiles

logs: ## Follow logs
	$(COMPOSE) logs -f --tail=100

ps: ## Show service status
	$(COMPOSE) ps

test: test-backend test-web ## Run all tests

test-unit: ## Backend unit tests only (no Docker needed)
	$(UV) pytest -q tests/unit

test-backend: ## Backend unit + integration tests (integration needs Docker)
	$(UV) pytest -q

test-web: ## Frontend tests
	$(NODE) npm test

lint: ## Lint backend and frontend
	$(UV) ruff check .
	$(UV) ruff format --check .
	$(NODE) npx biome check .

format: ## Auto-format backend and frontend
	$(UV) ruff check --fix .
	$(UV) ruff format .
	$(NODE) npx biome check --write .

types: ## Type-check backend and frontend
	$(UV) mypy src
	$(NODE) npm run typecheck

check: lint types test ## Everything CI runs

EVAL_MODE ?= open-local
BUDGET ?= 0
eval: ## Run the agent eval suite in one mode: make eval EVAL_MODE=open-local [BUDGET=2.00 for paid modes]
	mkdir -p evals/results
	$(COMPOSE) run --rm --no-deps --user "$$(id -u):$$(id -g)" -v "$(CURDIR)/evals/results:/results" worker \
		python -m meridian.evals run --mode $(EVAL_MODE) --budget $(BUDGET) --out-dir /results $(EVAL_ARGS)

eval-rag: ## Measure document retrieval (recall@k, MRR, citations) on a throwaway database
	mkdir -p evals/results/rag
	$(COMPOSE) run --rm --no-deps --user "$$(id -u):$$(id -g)" -v "$(CURDIR)/evals/results/rag:/results" \
		-v "$(CURDIR)/demo/documents:/docs:ro" worker python -m meridian.evals rag --docs /docs --out-dir /results

eval-report: ## Write docs/evals.md from evals/results/*.json
	cd backend && uv run --frozen python -m meridian.evals report

clean: ## Remove local build artifacts
	rm -rf frontend/dist backend/.pytest_cache backend/.ruff_cache backend/.mypy_cache
