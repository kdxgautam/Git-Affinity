# GitAffinity

GitAffinity helps developers find open-source organisations and repositories to
contribute to. This repository currently contains **M1: organisation and repository
ingestion**. It discovers organisation-owned repositories through the official GitHub
REST API, applies an eligibility policy, normalises metadata and README text, and stores
the results in PostgreSQL (local or Neon), idempotently and resumably.

Milestone report: [`docs/milestones/M1.md`](docs/milestones/M1.md).
Spec: [`.kiro/specs/m1-repository-ingestion/`](.kiro/specs/m1-repository-ingestion/).

## Requirements

- Python 3.12 and [uv](https://docs.astral.sh/uv/)
- Docker with Compose (local PostgreSQL for development and integration tests)
- A GitHub token (read access to public data is enough)

## Setup

```bash
uv sync                                   # install dependencies (uses uv.lock)
cp .env.example .env                      # then fill in GITHUB_TOKEN and database URLs
docker compose up -d --wait postgres      # local PostgreSQL on 127.0.0.1:55432
```

Configuration is read from the environment, then `.env.local`, then `.env`. For a purely
local setup:

```env
DATABASE_URL=postgresql://git_affinity:git_affinity@localhost:55432/git_affinity
DATABASE_DIRECT_URL=postgresql://git_affinity:git_affinity@localhost:55432/git_affinity
```

For Neon, use the pooled URL for `DATABASE_URL` and the direct (non-`-pooler`) URL for
`DATABASE_DIRECT_URL`. Migrations and ingestion use the direct URL because ingestion
holds session-level advisory locks. TLS is verified (certificate and hostname).

## Commands

```bash
uv run git-affinity db migrate                               # apply migrations (additive)
uv run git-affinity db status                                # revision + row counts

uv run git-affinity ingest discover --limit 100              # partitioned search discovery
uv run git-affinity ingest discover --limit 1000 --max-requests 2500
uv run git-affinity ingest discover --limit 50 --domain databases --language rust
uv run git-affinity ingest organization livekit --limit 50   # one organisation
uv run git-affinity ingest resume --run-id RUN_ID            # continue partial/failed/cancelled run
uv run git-affinity ingest runs                              # recent runs and counters

uv run git-affinity dataset report                           # JSON + Markdown in reports/
```

Useful options: `--dry-run` (calls GitHub, writes nothing), `--max-requests`,
`--max-partitions`, `--max-organizations`, `--max-org-expansions`,
`--max-repos-per-org`, `--max-readme-fetches`, `--refresh` (re-scan partitions completed
by earlier runs). Exit codes: `0` completed, `1` failed, `3` partial (budget or
rate-limit cap reached; resumable), `130` cancelled (resumable).

## Tests and checks

```bash
uv run ruff check src tests migrations
uv run ruff format --check src tests migrations
uv run mypy                      # strict
uv run pytest                    # unit + integration (integration needs the Compose DB)
uv run pytest tests/unit         # offline only
```

Integration tests use `GIT_AFFINITY_TEST_DATABASE_URL` (default
`postgresql://git_affinity:git_affinity@localhost:55432/git_affinity_test`). They refuse
any non-local host or a database name that does not end in `_test`, and they never read
`DATABASE_URL`.

## Layout

```text
src/git_affinity/
  config.py, errors.py, logging_config.py   shared configuration, errors, redacting logs
  schemas/      GitHub payloads, domain models, run models, module protocols
  github/       async REST client: budgets, rate limits, retries, pagination, README cap
  discovery/    partitions, eligibility, README sanitising, normalisation (pure)
  quality/      dataset quality report
  db/           SQLAlchemy models, engine/TLS, Alembic helpers, PostgreSQL store
  ingestion/    pipeline (discover / organisation / resume), in-memory store
  cli/          Typer app (`git-affinity`)
migrations/     Alembic environment and revisions
tests/          unit/, integration/, fixtures/
docs/           milestones/M1.md, research/historical-datasets.md
```

Secrets stay in `.env` / `.env.local`, which `.gitignore` excludes. M1 does not read
the OpenAI, OAuth or Google Cloud variables in those files.
