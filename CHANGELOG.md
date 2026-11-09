# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- Containerised stack: pgvector Postgres, migration job, FastAPI API, Caddy-served SPA, with healthchecks.
- Owner setup and sign-in with argon2id, httpOnly session cookies, session-bound CSRF tokens and login
  rate limiting.
- Redacting structured logging and RFC 9457 error responses.
- Design system (dark and light), app shell and sign-in/setup screens.
- CI for lint, type-check, tests and image builds; pre-commit hooks with secret scanning.
