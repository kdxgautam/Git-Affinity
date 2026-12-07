# M1 — Organisation and Repository Ingestion: Requirements

## Introduction

GitAffinity helps developers find open-source organisations and repositories to
contribute to. M1 builds the ingestion engine that discovers organisation-owned
open-source repositories on GitHub through the official REST API, enforces an
eligibility policy, normalises metadata and README content, and persists it to
PostgreSQL (local or Neon) idempotently and resumably. It also produces a measured
dataset quality report.

Out of scope for M1: embeddings, pgvector, search, ranking, recommendations, users,
OAuth, FastAPI, frontend, deployment, schedulers, distributed workers.

Glossary:
- **Partition**: one bounded GitHub search query (domain topic/keyword, language,
  creation window, sort) or one organisation repository listing.
- **Checkpoint**: durable per-partition progress (`next_page`, status) in `sync_state`.
- **Run**: one invocation of an ingestion command, tracked in `ingestion_runs`.
- **Eligible**: passes every hard eligibility rule in R4.

## Requirements

### R1 — Project, configuration and secrets

**User story:** As an engineer, I want a reproducible project with typed configuration so
that I can run M1 locally or against Neon without leaking credentials.

1. THE project SHALL install with `uv sync` on Python 3.12 and expose a `git-affinity` CLI.
2. THE system SHALL load configuration from the environment, `.env.local` and `.env`
   (that precedence), ignoring unrelated keys (OpenAI, OAuth, Google Cloud).
3. THE system SHALL hold `GITHUB_TOKEN`, `DATABASE_URL` and `DATABASE_DIRECT_URL` as
   secret values that are masked in reprs and redacted from logs and error messages.
4. THE repository SHALL contain `.env.example` and `.gitignore` rules that exclude every
   real `.env*` file.
5. WHEN a numeric limit is configured outside its valid range THEN the system SHALL
   reject the configuration at start-up with a validation error.

### R2 — GitHub API client

**User story:** As the ingestion pipeline, I need a reliable GitHub client that respects
rate limits so that runs make progress without being banned or wasting budget.

1. THE client SHALL reuse one HTTP connection pool per run, authenticate with
   `GITHUB_TOKEN`, send `X-GitHub-Api-Version`, and apply explicit connect/read timeouts.
2. THE client SHALL bound in-flight requests globally (`GITHUB_MAX_CONCURRENCY`) and for
   search separately (`GITHUB_SEARCH_CONCURRENCY`, minimum spacing between searches).
3. THE client SHALL track `x-ratelimit-*` headers per resource (`core`, `search`) and,
   WHEN `remaining` is 0, wait until `reset` before calling that resource again.
4. WHEN a response has `retry-after` THEN the client SHALL wait at least that long.
   WHEN a 403/429 indicates a secondary limit without `retry-after` THEN it SHALL wait
   at least 60 s, increasing exponentially on repeats.
5. IF a required wait exceeds `GITHUB_MAX_RATE_LIMIT_WAIT_SECONDS` THEN the client SHALL
   raise `RateLimitExhaustedError` instead of sleeping.
6. THE client SHALL retry only transient failures (timeouts, connection errors, 5xx,
   rate limits) with exponential backoff and jitter, at most `GITHUB_MAX_RETRIES` times,
   then raise `RetryExhaustedError`.
7. THE client SHALL NOT retry permanent errors (400, 401, 403 without rate-limit signals,
   404, 410, 422, 451) and SHALL classify them with distinct exception types.
8. THE client SHALL count every HTTP attempt (including retries) against a per-run
   request budget and SHALL raise `BudgetExhaustedError` before sending once it is spent.
9. THE client SHALL propagate `asyncio.CancelledError` unchanged and close its resources.
10. THE client SHALL never log or include credentials in exceptions.
11. WHEN a README request returns 404 THEN the client SHALL report `missing`, not raise.
12. THE client SHALL stop downloading a README after `README_MAX_BYTES` and report
    `truncated` with the retained prefix.

### R3 — Discovery

**User story:** As a product owner, I want broad, diverse discovery, including small and new
organisations, so that the catalogue is not limited to famous repositories.

1. THE system SHALL generate deterministic, seeded search partitions across the 11
   configured domains, the 8 configured languages, and creation-date windows, including
   windows covering the last 90 days.
2. THE system SHALL use more than one sort order (best match and `updated`) and SHALL NOT
   rely exclusively on star-sorted queries.
3. WHEN a search reports `total_count` > 1,000 THEN the system SHALL subdivide the
   partition by bisecting its creation window and process the children instead.
4. IF a partition cannot be subdivided further and still exceeds 1,000 results, or
   GitHub reports `incomplete_results`, THEN the system SHALL record the partition as
   truncated/incomplete in `sync_state` and in the quality report.
5. THE system SHALL extract organisation owners (`owner.type == "Organization"`) from
   results and SHALL enumerate repositories of a bounded number of discovered
   organisations (`INGEST_MAX_ORG_EXPANSIONS`, `INGEST_MAX_REPOS_PER_ORG`).
6. THE system SHALL enforce limits on partitions, organisations, repositories per
   organisation, accepted repositories, API requests, README fetches and concurrency.

### R4 — Eligibility

**User story:** As a contributor, I only want to see repositories I can legally and
practically contribute to.

1. THE system SHALL mark a repository eligible only IF it is public, owned by an
   organisation (verified via owner metadata), not archived, not disabled, not a fork,
   has an SPDX license on the configurable OSI allowlist, and has at least
   `ELIGIBILITY_MIN_TEXT_CHARS` of usable text (description + README).
2. WHEN the license is missing THEN the reason SHALL be `license_missing`; WHEN it is
   `NOASSERTION`, unknown or ambiguous THEN `license_unverified`; WHEN it is a known
   SPDX id outside the allowlist THEN `license_not_open_source`.
3. WHEN archived/disabled status is not reported THEN the repository SHALL be rejected as
   `metadata_incomplete` (never assumed eligible).
4. THE system SHALL NOT reject repositories for low stars, contributors, age or recent
   commit activity.
5. THE system SHALL store all rejection reasons for every rejected organisation-owned
   repository and count rejection reasons for every evaluated repository per run.

### R5 — Normalisation and README handling

1. THE system SHALL produce typed repository records with every field listed in the
   M1 brief, UTC-aware timestamps, and `None` (not 0) for unreported counts.
2. THE system SHALL record provenance (`ingestion_source`, `last_verified_at`).
3. THE system SHALL decode README bytes (UTF-8, UTF-8/UTF-16 BOM, base64 JSON) and fall back
   to lossy decoding without failing.
4. THE system SHALL strip HTML tags, scripts, styles, comments, images and badge markup
   without rendering, keep headings, prose and code blocks, and bound retained text to
   `README_MAX_RETAINED_CHARS`.
5. THE content hash SHALL be a deterministic SHA-256 over a versioned canonical form of
   description, sorted topics and processed README text.
6. THE system SHALL never execute or render repository content.

### R6 — Persistence

1. THE database SHALL contain `organizations`, `repositories`, `repository_topics`,
   `ingestion_runs` and `sync_state`, created by Alembic migrations, with GitHub numeric
   ids as primary keys for organisations and repositories.
2. THE system SHALL upsert organisations before dependent repositories in the same
   transaction; IF any statement fails THEN the whole batch SHALL roll back.
3. WHEN a repository is renamed or transferred THEN the system SHALL update the existing
   row (same GitHub id) rather than create a duplicate.
4. IF the stored `last_verified_at` is newer than the incoming record THEN the system SHALL
   leave the row unchanged (stale protection).
5. Re-ingesting identical data SHALL NOT change row counts (idempotency).
6. THE system SHALL NOT create vector tables or indexes.
7. THE system SHALL use the direct URL for migrations and ingestion, convert URLs to
   `postgresql+asyncpg`, and use verified TLS for Neon / `sslmode=require` URLs.
8. Integration tests SHALL refuse to run against any non-local host.

### R7 — Pipeline, checkpoints and recovery

1. THE pipeline SHALL execute Discovery → Normalisation → Eligibility → Enrichment →
   Persistence → Checkpoint → Reporting with bounded concurrency and page-sized batches.
2. THE system SHALL advance a partition checkpoint only in the same transaction that
   persisted that page's records.
3. WHEN a run is interrupted (crash, SIGINT, budget, rate-limit cap) THEN unfinished pages
   SHALL be re-processed on resume, never skipped.
4. WHEN some repositories in a page fail transiently THEN the successful ones SHALL be
   persisted, the partition SHALL be marked `failed` at the same page, and the run SHALL
   continue with other partitions.
5. `ingest resume --run-id` SHALL continue a non-completed run from its checkpoints and
   retry its failed partitions, accumulating counters.
6. THE system SHALL prevent two processes from driving the same run (advisory lock) and
   two runs from modifying the same partition checkpoint (fenced lease).
7. THE run SHALL end in an explicit status: `completed`, `partial`, `failed` or `cancelled`.
8. Partitions completed by earlier runs SHALL be skipped unless `--refresh` is given, and
   stored README content SHALL be reused when `pushed_at` is unchanged.

### R8 — CLI

1. THE CLI SHALL provide `db migrate`, `ingest discover --limit N`,
   `ingest organization LOGIN --limit N`, `ingest resume --run-id ID`, `dataset report`.
2. THE CLI SHALL validate arguments, provide `--help`, and accept `--max-requests`
   overrides. `--dry-run` SHALL perform GitHub reads but no database writes.

### R9 — Dataset quality report

1. `dataset report` SHALL write a JSON report and a human-readable Markdown summary with
   the measured statistics listed in the M1 brief, computed from stored data and run
   records only.
2. THE report SHALL NOT claim comprehensive GitHub coverage.

### R10 — Testing and quality gates

1. Deterministic unit tests with mocked HTTP SHALL cover the scenarios listed in the brief.
2. Integration tests against Docker Compose PostgreSQL SHALL cover migrations, FKs,
   transactional upserts, rollback, idempotency, checkpoints, resume and concurrent
   coordination.
3. `ruff check`, `ruff format --check`, `mypy --strict` and `pytest` SHALL pass.

### R11 — Live validation and documentation

1. A bounded live smoke test (≤100 eligible repositories) SHALL be run and its real API
   consumption recorded, if credentials and network allow.
2. `docs/milestones/M1.md` SHALL report actual commands, test results and live results,
   distinguishing implementation, live-validation and catalogue-size completion.
