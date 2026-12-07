# M1 — Organisation and Repository Ingestion: Design

## 1. Overview

A single-process, asyncio-based ingestion engine:

```
CLI (typer) ──► IngestionPipeline ──► GitHubClient ──► api.github.com (REST only)
                      │   uses discovery/* (pure functions: partitions, eligibility,
                      │                     README processing, normalisation)
                      └──► PostgresIngestionStore ──► PostgreSQL (local Docker / Neon)
dataset report ──► store reads ──► quality.build_quality_report ──► JSON + Markdown
```

Design principles: page-sized units of work, one transaction per page (records +
checkpoint), pure/side-effect-free domain logic, protocols between layers so the pipeline
is testable with in-memory fakes, no message brokers or workers.

## 2. Shared contracts (primary agent owns; subagents must not edit)

| File | Contents |
|---|---|
| `src/git_affinity/config.py` | `Settings` (pydantic-settings), `DEFAULT_LICENSE_ALLOWLIST`, `get_settings()` |
| `src/git_affinity/errors.py` | Exception hierarchy (permanent vs transient vs budget) |
| `src/git_affinity/logging_config.py` | `configure_logging`, `redact`, `RedactingFilter` |
| `src/git_affinity/schemas/github.py` | `GitHubOwner`, `GitHubLicense`, `GitHubRepository`, `GitHubOrganization` |
| `src/git_affinity/schemas/domain.py` | Enums, `ReadmeFetchResult`, `ProcessedReadme`, `NormalizedOrganization`, `NormalizedRepository`, `RepositorySnapshot`, `BatchWriteResult`, `RepositoryReportRow` |
| `src/git_affinity/schemas/runs.py` | `RunType/RunStatus/PartitionStatus/PartitionSource`, `SearchPartition`, `PartitionCheckpoint`, `PartitionState`, `RunParams`, `RunCounters`, `RunFailure`, `RunRecord`, `RequestStats` |
| `src/git_affinity/schemas/protocols.py` | `SearchPage`, `RepositoryListPage`, `GitHubClientProtocol`, `IngestionStoreProtocol`, `ReportInputs` |
| `tests/conftest.py`, `tests/fixtures/factories.py` | `make_settings` fixture (no real secrets), payload factories |
| `pyproject.toml`, `uv.lock`, `compose.yaml`, `.env.example` | Dependencies and tooling |

If a subagent needs a contract change it reports it; the primary agent applies it.

## 3. Module design

### 3.1 `github/` (Subagent 2)

- `client.py` — `GitHubClient(settings, *, transport=None, sleep=asyncio.sleep,
  clock=time.time, budget: RequestBudget | None = None)`; async context manager;
  implements `GitHubClientProtocol`. One `httpx.AsyncClient` with
  `httpx.Timeout(settings.github_request_timeout_seconds, connect=10)`, limits sized to
  `github_max_concurrency`, `follow_redirects=True` (GitHub uses 301/307 for renamed repos).
  Headers: `Authorization: Bearer <token>`, `Accept: application/vnd.github+json`,
  `X-GitHub-Api-Version`, `User-Agent: git-affinity/0.1`.
- `rate_limit.py` — `RequestBudget(limit)` (`consume()` raises `BudgetExhaustedError`),
  `RateLimitTracker` (per-resource remaining/reset from `x-ratelimit-resource`,
  `x-ratelimit-remaining`, `x-ratelimit-reset`; `wait_time(resource, now)`), search pacing.
- `retry.py` — `classify(response) -> None | GitHubError` and
  `backoff_delay(attempt, base, cap, rng)` = `min(cap, base * 2**attempt) * uniform(0.5, 1.0)`
  (equal-jitter style; deterministic with an injected `random.Random`).

Request flow per attempt: acquire global semaphore (and search semaphore + min spacing for
`/search/*`) → wait for known resource reset if `remaining == 0` (cap → raise
`RateLimitExhaustedError`) → `budget.consume()` → send → update tracker → classify.

Classification:

| Response | Class | Retry |
|---|---|---|
| 2xx / 304 | success | — |
| 401 | `AuthenticationError` | no |
| 403/429 with `retry-after` | `RateLimitedError(secondary=True)` | wait `retry-after` |
| 403/429 with `x-ratelimit-remaining: 0` | `RateLimitedError` (primary) | wait until reset |
| 403/429 with body mentioning "secondary rate limit"/"abuse" | `RateLimitedError(secondary=True)` | wait ≥60 s, ×2 per repeat |
| 429 otherwise | `RateLimitedError(secondary=True)` | wait ≥60 s |
| other 403, 400 | `PermanentGitHubError` | no |
| 404, 410 | `NotFoundError` | no |
| 422 | `ValidationFailedError` | no |
| 451 | `PermanentGitHubError` | no |
| 5xx | `TransientGitHubError` | backoff |
| `httpx.TimeoutException`, `httpx.TransportError` | `TransientGitHubError` | backoff |
| JSON/schema parse error | `MalformedResponseError` | no |

Rate-limit waits count as retries (bounded by `GITHUB_MAX_RETRIES`); any single wait over
`GITHUB_MAX_RATE_LIMIT_WAIT_SECONDS` raises `RateLimitExhaustedError`.

Search items and org-listing items are validated one by one; an invalid item increments
`malformed_items` rather than failing the page. `has_next` comes from the `Link` header.

README: `GET /repos/{o}/{r}/readme` with `Accept: application/vnd.github.raw+json`,
streamed; reading stops after `readme_max_bytes` (status `TRUNCATED`). If the server
returns JSON (`content` + `encoding: base64`) the client base64-decodes it. 404 →
`ReadmeFetchResult(status=MISSING)`.

Never log the `Authorization` header or URLs with query strings containing secrets;
exceptions carry the URL path only.

### 3.2 `discovery/` (Subagent 3) — pure, synchronous, no I/O

- `domains.py` — `DOMAINS: dict[str, DomainSpec]` (`topics: tuple[str,...]`,
  `keywords: tuple[str,...]`) for the 11 domains; `LANGUAGES` (8, as GitHub
  `language:` qualifiers: `python, javascript, typescript, go, rust, java, c, cpp`).
- `partitions.py`
  - `plan_search_partitions(*, now: datetime, seed: int, max_partitions: int,
    domains: Sequence[str] | None = None, languages: Sequence[str] | None = None)
    -> list[SearchPartition]` — deterministic for equal inputs. Dimensions: domain term
    (topic `topic:x` or keyword `"x" in:name,description,topics`), language, creation
    window (yearly windows from 2010, plus last-365-days and last-90-days windows),
    sort (`None` best-match or `updated`). Order is a seeded shuffle interleaving domains,
    with recent windows boosted to the front. Every query includes
    `is:public fork:false archived:false`.
  - Partition key format: `search:v1:<domain>:<term>:<lang>:<YYYY-MM-DD>..<YYYY-MM-DD>:<sort>`.
  - `split_partition(p) -> list[SearchPartition]` — bisect `created` window into two
    children (`depth+1`), keys derived deterministically; returns `[]` when the window is a
    single day (cannot split).
  - `SEARCH_RESULT_CAP = 1000`, `needs_split(total_count) -> bool`.
- `eligibility.py` — `EligibilityPolicy(allowlist: Iterable[str], min_text_chars: int)`:
  - `classify_license(lic) -> tuple[str | None, RejectionReason | None]` (case-insensitive
    SPDX matching, returns canonical SPDX id).
  - `check_metadata(repo: GitHubRepository) -> tuple[RejectionReason, ...]` (all reasons,
    stable order; no README needed).
  - `check_content(description, readme: ProcessedReadme) -> tuple[RejectionReason, ...]`.
  - `is_organization_owned(repo) -> bool`.
- `readme.py` — `decode_readme_bytes(data: bytes) -> str`;
  `process_readme(result: ReadmeFetchResult, *, max_retained_chars: int) -> ProcessedReadme`;
  `sanitize_markdown(text) -> str` (regex/stdlib only, never renders HTML).
- `normalize.py` — `normalize_topics`, `compute_content_hash(description, topics,
  readme_text) -> str | None` (`sha256("gitaffinity-content-v1\x1f" + …)`, `None` when all
  empty), `organization_from_owner(owner, observed_at)`, `organization_from_api(org,
  fetched_at)`, `normalize_repository(repo, *, readme, source, fetched_at,
  rejection_reasons) -> NormalizedRepository` (raises `ValueError` for non-org owners).

### 3.3 `quality/` (Subagent 3)

- `report.py` — `QualityReport` (pydantic) and `build_quality_report(inputs: ReportInputs)
  -> QualityReport`; `render_markdown(report) -> str`. Pure functions over
  `ReportInputs`. Buckets: age (<90d, 90d–1y, 1–3y, 3–5y, >5y), last push activity
  (≤30d, ≤90d, ≤1y, >1y, unknown), stars (0, 1–9, 10–99, 100–999, 1k–9.9k, ≥10k,
  unknown), repos per org (1, 2–5, 6–10, 11–30, >30). "Recently created" = created within
  90 days of `generated_at`. Includes a coverage disclaimer string.

### 3.4 `db/` (Subagent 1)

- `engine.py` — `prepare_async_url(url: str) -> tuple[sqlalchemy.URL, dict[str, Any]]`:
  driver → `postgresql+asyncpg`; strips libpq-only params (`sslmode`, `channel_binding`,
  `sslrootcert`, …) and maps them to asyncpg `connect_args`: `sslmode=require|verify-ca|
  verify-full` or a `*.neon.tech` host → `ssl=ssl.create_default_context()` (certificate
  and hostname verified); `sslmode=disable` → no TLS; no sslmode and local host → no TLS;
  no sslmode and remote host → verified TLS. Pooler hosts (`-pooler.`) get
  `statement_cache_size=0`. `create_engine(url, **kw) -> AsyncEngine`.
  `channel_binding` is dropped (asyncpg does not implement libpq's flag); TLS with
  hostname verification still protects the connection.
- `models.py` — SQLAlchemy 2.x declarative models (section 4).
- `store.py` — `PostgresIngestionStore(engine)` implementing `IngestionStoreProtocol`
  using `sqlalchemy.dialects.postgresql.insert(...).on_conflict_do_update(...)`.
- `migrate.py` — `upgrade_to_head(database_url: str) -> None` (programmatic Alembic,
  used by `git-affinity db migrate`); `alembic.ini` + `migrations/env.py` (async) read the
  URL from `Settings.ingestion_database_url()` unless `sqlalchemy.url` is overridden via
  `-x dburl=...` or `config.attributes["database_url"]`.

### 3.5 `ingestion/` and `cli/` (Subagent 4)

- `ingestion/pipeline.py` — `IngestionPipeline(settings, client, store, policy, *,
  now=lambda: datetime.now(UTC))` with `run_discover(params) -> RunRecord`,
  `run_organization(params) -> RunRecord`, `resume(run_id) -> RunRecord`.
- `ingestion/memory_store.py` — `InMemoryIngestionStore` implementing
  `IngestionStoreProtocol` (used by `--dry-run` and unit tests).
- `cli/app.py` — Typer app; `main()` is the console-script entry point.

## 4. Database schema (Alembic revision `0001_initial`)

`organizations`
- `github_id BIGINT PK`, `login TEXT NOT NULL` (index on `lower(login)`, not unique:
  logins can be released and reused), `html_url TEXT NOT NULL`, `display_name TEXT`,
  `description TEXT`, `github_created_at TIMESTAMPTZ`, `first_seen_at`, `last_seen_at`,
  `last_verified_at TIMESTAMPTZ NOT NULL`, `details_verified_at TIMESTAMPTZ`.

`repositories`
- `github_id BIGINT PK`, `organization_id BIGINT NOT NULL FK → organizations.github_id`
  (`ON DELETE RESTRICT`, indexed), `organization_login TEXT NOT NULL`, `name`, `full_name`
  (index on `lower(full_name)`, not unique), `description`, `readme_text`,
  `readme_status TEXT NOT NULL` (CHECK enum), `readme_size_bytes INT`, `readme_truncated
  BOOL NOT NULL`, `primary_language`, `license_spdx_id`, `html_url`, `default_branch`,
  `stargazers_count INT NULL`, `forks_count INT NULL`, `open_issues_count INT NULL`
  (CHECK ≥ 0 when not null), `github_created_at`, `github_updated_at`, `github_pushed_at`,
  `visibility TEXT NOT NULL`, `is_archived`, `is_disabled`, `is_fork BOOL NOT NULL`,
  `eligibility_status TEXT NOT NULL` (CHECK enum, indexed), `rejection_reasons TEXT[] NOT
  NULL DEFAULT '{}'`, `ingestion_source TEXT NOT NULL` (CHECK enum), `content_hash
  CHAR(64)`, `first_seen_at`, `last_seen_at`, `last_verified_at TIMESTAMPTZ NOT NULL`,
  `last_ingestion_run_id UUID NULL FK → ingestion_runs.id ON DELETE SET NULL`.
  CHECK: `eligibility_status = 'eligible'` ⇒ `rejection_reasons = '{}'`.

`repository_topics`
- `repository_id BIGINT FK → repositories.github_id ON DELETE CASCADE`, `topic TEXT NOT
  NULL`, `PRIMARY KEY (repository_id, topic)`, index on `topic`.

`ingestion_runs`
- `id UUID PK`, `run_type`, `status` (CHECK enums), `params JSONB`, `started_at`,
  `completed_at`, `heartbeat_at`, counters as `INT NOT NULL DEFAULT 0` columns
  (`request_count, search_request_count, core_request_count, retry_count,
  failed_request_count, discovered_count, accepted_count, rejected_count, inserted_count,
  updated_count, failed_count, duplicate_count, stale_skipped_count, readme_fetch_count`),
  `counters JSONB` (full `RunCounters`, includes rejection counts and partition counts),
  `failure_summary JSONB NOT NULL DEFAULT '[]'`.

`sync_state`
- `partition_key TEXT PK`, `source TEXT` (CHECK `search|org`), `status TEXT` (CHECK
  enum), `checkpoint JSONB NOT NULL`, `last_attempted_at`, `last_successful_at`,
  `run_id UUID FK → ingestion_runs.id ON DELETE SET NULL` (last run that touched it),
  `lease_owner_run_id UUID NULL`, `lease_expires_at TIMESTAMPTZ NULL`, `attempts INT`,
  `updated_at`.

Upsert semantics:
- Organisations: identity fields (`login`, `html_url`, `last_verified_at`) update only if
  incoming `last_verified_at >= stored`; detail fields update only when incoming
  `details_verified_at` is not null and `>= stored details_verified_at` (or stored null).
  `last_seen_at = GREATEST(...)`.
- Repositories: `ON CONFLICT (github_id) DO UPDATE ... WHERE repositories.last_verified_at
  <= EXCLUDED.last_verified_at RETURNING github_id, (xmax = 0) AS inserted`. Rows not
  returned are `stale_skipped`. `first_seen_at` is never overwritten. Topics are replaced
  (delete + insert) only for returned ids.
- Batch is de-duplicated by `github_id` before the statement (Postgres cannot update the
  same row twice in one `ON CONFLICT` statement).

Coordination:
- `run_lock(run_id)`: `pg_try_advisory_lock(hashtextextended('git_affinity.run:'||id, 0))`
  on a dedicated connection held for the run; unlocked in `finally`. Requires the
  direct (non-pooled) URL.
- `claim_partition`: `INSERT ... ON CONFLICT (partition_key) DO UPDATE SET
  lease_owner_run_id = :run, lease_expires_at = now() + lease, attempts = attempts + 1,
  last_attempted_at = now() WHERE sync_state.lease_owner_run_id IS NULL OR
  sync_state.lease_owner_run_id = :run OR sync_state.lease_expires_at < now()
  RETURNING *`. No row returned → held by another live run.
- `save_partition` / checkpoint inside `persist_batch`: `UPDATE ... WHERE partition_key =
  :k AND lease_owner_run_id = :run` and also refreshes `lease_expires_at`; 0 rows →
  `LeaseLostError` (transaction rolled back, so no records are persisted without their
  checkpoint either).

## 5. Pipeline semantics

Discover run:

1. `create_run` (PENDING) → `run_lock` → status RUNNING.
2. Plan partitions with `plan_search_partitions(now=<run started_at>, seed=params.seed)`
   (deterministic re-plan on resume).
3. Work loop alternating: one search page, then (if queued) one org-expansion page,
   until limits stop it. For each search partition: `claim_partition`; skip when
   COMPLETED (unless `refresh`) or SPLIT (enqueue its deterministic children instead);
   fetch page `checkpoint.next_page`.
   - Page 1 with `total_count > 1000`: if splittable → save status SPLIT with `children`,
     enqueue children (counted against `max_partitions`); else mark `truncated=True` and
     continue paging the accessible 1,000.
   - `incomplete_results=True` → `incomplete_results_seen=True` (reported).
4. Per page (≤100 items): dedupe within run (`duplicates`), `check_metadata` on each item;
   non-org-owned items are counted (reasons) but not stored (FK requires an org).
   For org-owned items passing metadata: load `RepositorySnapshot`s; reuse stored README
   when `pushed_at` is unchanged and README was previously fetched, else
   `client.get_readme` concurrently (bounded by `asyncio.Semaphore(github_max_concurrency)`,
   collected with a `TaskGroup` whose tasks catch `GitHubError` and return outcomes).
   Then `process_readme` → `check_content` → `normalize_repository`.
5. `persist_batch(orgs, repos, partition_key, status, checkpoint)` in one transaction:
   - all items handled → `next_page += 1` (or COMPLETED when `has_next` is false, the
     page cap is reached, or the 1,000-result window is exhausted);
   - some items failed transiently → persist successes, status FAILED, `next_page`
     unchanged, `last_error` set; the run continues with other partitions.
6. After each page: counters (merged with `client.stats`) → `update_run` (heartbeat).
7. Org expansion: orgs with ≥1 eligible repo, first seen in this run, up to
   `max_org_expansions`; partition key `org:v1:<org_github_id>`; first fetch
   `/orgs/{login}` (detail upsert) unless details were verified in the last 7 days; then
   list `/orgs/{login}/repos?type=public&sort=pushed` pages up to `max_repos_per_org`.
8. Stop conditions: `accepted >= limit` → COMPLETED; plan exhausted → COMPLETED (or
   FAILED if any partition failed); `BudgetExhaustedError` / `RateLimitExhaustedError` →
   PARTIAL; `AuthenticationError` or unexpected exception → FAILED;
   `CancelledError` → CANCELLED (written under `asyncio.shield`) and re-raised.
   The page in flight is never checkpointed unless its transaction committed. `limit`
   is checked between pages, so a run can exceed it by up to one page (≤ batch size).

Organization run (`ingest organization LOGIN --limit N`): `get_organization` (404 →
clear error), upsert details, single org partition (always re-scanned), stop at `N`
accepted.

Resume: `get_run` → must exist and be resumable → `run_lock` (fails if another process is
live) → RUNNING → same plan → claimed partitions resume from `next_page`; FAILED partitions
are retried. Counters continue from stored values.

Dry run: same pipeline with `InMemoryIngestionStore`; GitHub reads only, no DB writes.

## 6. Security

- Tokens only in `Authorization` headers; `SecretStr` everywhere; `RedactingFilter` on
  all log handlers; exceptions carry URL paths, never headers.
- README/description text is untrusted: stored as plain text, never rendered or executed;
  HTML is stripped with regexes, not parsed by a browser engine.
- Integration tests use `GIT_AFFINITY_TEST_DATABASE_URL` and refuse non-local hosts and
  database names not ending in `_test`. They never read `DATABASE_URL`.
- No destructive operations against Neon: migrations are additive; no `downgrade` is run
  by tooling.

## 7. Testing strategy

| Area | Location | Approach |
|---|---|---|
| GitHub client | `tests/unit/github/` | `httpx.MockTransport`, injected fake `sleep`/`clock` |
| Discovery/eligibility/README/normalise | `tests/unit/discovery/` | factories, golden values |
| Quality report | `tests/unit/quality/` | synthetic `ReportInputs` |
| Pipeline | `tests/unit/ingestion/` | fake client + `InMemoryIngestionStore` |
| DB | `tests/integration/db/` | real PostgreSQL via Docker Compose |
| End-to-end pipeline + DB | `tests/integration/test_pipeline_postgres.py` | fake client + real store |

## 8. Decisions and alternatives

- **REST search + org listing, no per-repo detail call**: search and listing items already
  contain owner type, license, archived/disabled, visibility and topics, so the only
  per-repository request is the README. Saves ~50% of core requests.
- **GitHub id as PK** (not a surrogate): renames/transfers cannot duplicate; ids are the
  stable external identity.
- **Page = batch = transaction**: simplest unit that makes checkpoints exact.
- **Direct URL for ingestion**: session advisory locks don't work through a
  transaction-mode pooler.
- **Global partition state** (not per run): later runs reuse earlier work (Stage 3).
- **Historical datasets**: investigated (see `docs/research/historical-datasets.md`);
  not adopted for M1 unless shown to provide reliable ids and ownership cheaply.
