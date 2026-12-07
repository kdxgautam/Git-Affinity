# M1 — Organisation and Repository Ingestion: Tasks

Owners: **P** = primary agent, **S1** database, **S2** GitHub client, **S3** discovery &
quality, **S4** ingestion & CLI, **S5** QA audit. Requirement references in brackets.

## Phase A — Foundations (P)

- [x] 1. Inspect workspace and environment (variable names only, no values) [R1.3]
- [x] 2. Initialise uv project, Python 3.12, dependencies, Ruff/mypy/pytest config [R1.1]
- [x] 3. `.gitignore`, `.env.example`, `compose.yaml` (+ test DB init) [R1.4, R6.8]
- [x] 4. Shared contracts: `config.py`, `errors.py`, `logging_config.py`, `schemas/*` [R1–R7]
- [x] 5. Shared test fixtures: `tests/conftest.py`, `tests/fixtures/factories.py` [R10.1]
- [x] 6. Requirements, design and tasks specs

## Phase B — Parallel components

- [x] 7. (S1) Database layer [R6]
  - [x] 7.1 `db/engine.py`: URL conversion, TLS, pooler handling; unit tests for conversion
  - [x] 7.2 `db/models.py`: five tables, constraints, indexes (no vector objects)
  - [x] 7.3 `alembic.ini`, async `migrations/env.py`, revision `0001_initial`, `db/migrate.py`
  - [x] 7.4 `db/store.py`: `PostgresIngestionStore` (runs, run lock, partition lease,
        fenced checkpoints, transactional `persist_batch`, snapshots, report rows)
  - [x] 7.5 `tests/integration/db/`: safety guard, migrations, FKs, upserts, rollback,
        idempotency, rename/transfer, stale protection, checkpoints, leases, run lock
- [x] 8. (S2) GitHub client [R2]
  - [x] 8.1 `github/rate_limit.py`: budget, per-resource tracker, search pacing
  - [x] 8.2 `github/retry.py`: classification + jittered backoff
  - [x] 8.3 `github/client.py`: endpoints, pagination (`Link`), README streaming cap,
        bounded concurrency, cancellation, cleanup, stats
  - [x] 8.4 `tests/unit/github/`: pagination, primary/secondary limits, retry-after,
        retry exhaustion, timeouts, cancellation, budget exhaustion, malformed responses,
        README missing/oversized/base64, no credential leakage
- [x] 9. (S3) Discovery and quality [R3, R4, R5, R9]
  - [x] 9.1 `discovery/domains.py`, `discovery/partitions.py` (+ split, truncation)
  - [x] 9.2 `discovery/eligibility.py`
  - [x] 9.3 `discovery/readme.py`, `discovery/normalize.py` (content hash)
  - [x] 9.4 `quality/report.py` (JSON model + Markdown)
  - [x] 9.5 Unit tests under `tests/unit/discovery/`, `tests/unit/quality/`
  - [x] 9.6 `docs/research/historical-datasets.md` (no large downloads)

## Phase C — Integration (S4, after 7–9)

- [x] 10. `ingestion/memory_store.py` (protocol-complete fake) [R7]
- [x] 11. `ingestion/pipeline.py`: discover, organization, resume; checkpoints, failures,
      cancellation, budgets, org expansion, README reuse [R7]
- [x] 12. `cli/app.py`: `db migrate`, `ingest discover|organization|resume`,
      `dataset report`; `--dry-run`, `--max-requests`, validation [R8]
- [x] 13. `tests/unit/ingestion/`: checkpoint correctness, interruption + resume, partial
      batch failure, budget exhaustion, repeated ingestion, cancellation [R7, R10]

## Phase D — Validation

- [x] 14. (S5, performed by P after subagents were disabled) Audit + pipeline-on-Postgres integration tests
- [x] 15. (P) Integrate, run Ruff/mypy/pytest, fix findings [R10.3]
- [x] 16. (P) Migrate Neon (additive), bounded live smoke test ≤100 repos [R11.1]
- [x] 17. (P) Dataset report from real data; `README.md`; `docs/milestones/M1.md` [R9, R11.2]

## Closure

- [x] 18. (P) Dataset distribution and bias audit, documented in `docs/milestones/M1-dataset-audit.md`. No rows were deleted.
