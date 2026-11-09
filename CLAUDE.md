# CLAUDE.md

Guidance for Claude Code when working in this repository.

## Project

Meridian is a self-hosted, single-owner, multi-agent personal assistant (Gmail, Calendar, Contacts, Tasks,
docs). Backend in `backend/` (Python 3.12, FastAPI, SQLAlchemy async, Alembic), frontend in `frontend/`
(React 19, Vite, TypeScript strict, Tailwind v4, TanStack Router/Query). Architecture decisions live in
`docs/adr/`.

## Commands

```bash
make up / make down            # full stack via docker compose (creates .env with secrets on first run)
make test-unit                 # backend unit tests, no Docker
make test                      # backend unit + integration (testcontainers Postgres) + frontend
make lint types                # ruff + ruff format --check + Biome; mypy + tsc
cd backend && uv run pytest -q tests/unit/test_security.py::test_password_round_trip   # one test
scripts/node.sh npm test -- login-page                                                # one web test file
```

Node is not required on the host: `scripts/node.sh <cmd>` runs any npm/npx command in a node:22 container.

## Conventions

- **Commits:** Conventional Commits with module scopes (`feat(auth):`, `chore(infra):`). One logical change
  per commit, containing exactly its own files and tests. Stage files by path; never `git add -A`. Never
  commit `.env`, keys or OAuth credentials (a pre-commit hook refuses them).
- **Migrations** are explicit (`alembic upgrade head`, run by the compose `migrate` service), never at app
  startup. Add a new revision for every schema change.
- **Errors** returned to clients are `AppError` → RFC 9457 problem+json.
- **Logging** uses structlog; sensitive keys (tokens, passwords, message bodies, snippets) are redacted by
  `core/logging.py`. Never log email or document content.
- **Unsafe HTTP methods** require the session-bound CSRF header; the frontend `api()` client adds it.
- **Tests:** backend integration tests are marked `integration` and use the `client`/`database` fixtures in
  `tests/conftest.py`. Frontend tests use Vitest + Testing Library with `fetch` mocked.

## Safety rules for agents working here

- Do not spend on paid model APIs or touch a real Google account without the owner's explicit go-ahead.
- Outward-facing actions (sending mail, creating events) must always go through a proposal that the owner
  approves; never add a code path that performs them directly.
