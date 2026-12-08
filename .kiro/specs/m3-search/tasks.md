# M3: Tasks

Goal: a working end-to-end search library and CLI as early as possible, then the
measurements. Each task ends with a runnable demo or test. Tasks 1–7 use local
PostgreSQL only (no Neon, no paid API). Requirement references in brackets.

Prerequisites (done): `m3-search` rebased on `main`, which contains
`0003_discovery_provenance` and the lock helper `db/locks.py`.

## Local build

- [x] 1. Token map and parsing. `search/tokenmap.py` (`tokenmap-v1`, pinned hash),
  `search/query.py` (lexical `any`/`all`, name normalisation and gating). Unit goldens
  for every rule, alias pair and boundary in design §4 and §6.1.
  Demo: `search normalise "C++ and Node.js on K8s, see livekit/agents"` prints the
  document and query forms. [R4, R5.1]

- [x] 2. Migration and lexical index. `0004_search_index` (design §3) and
  `db/search_models.py`; up/down test on top of 0003; refresh job (design §5.2) under
  the lock helper with idempotency, resume, metadata-drift, concurrent-change and
  token-map-invalidation tests.
  Demo: `search refresh-lexical` on a local fixture; the second run writes 0 rows.
  [R1, R3.1–R3.4, R3.8, R8.1]

- [x] 3. First end-to-end search (lexical + names). Filters (`search/filters.py`),
  lexical, exact-name and fuzzy-name statements, `SearchService` with the result
  contract (no pagination yet). Tests: technical-token matches, typo table at 0.3,
  filters before limit, freshness, uniqueness, ordering ties, round trips.
  Demo: `search query "nodejs cli" --sources lexical,exact_name,fuzzy_name --json`.
  [R3.5–R3.7, R4.5, R5, R7, R8.4, R9, R11]

- [x] 4. Semantic source. Capabilities, exact (non-indexable order expression, EXPLAIN
  test), `hnsw_iterative_strict`, `hnsw_overfetch`, `exact_fallback`; query cache with
  one `get_query_vectors` call and `cache_only`. Tests on synthetic 768-dim vectors:
  path matrix, semantic freshness on both paths, round trips with cache hit/miss and
  fallback.
  Demo: `search query "<cached query>" --sources all --cache-only --json` returns all
  four sources side by side. [R2, R6, R8.2, R8.5, R11]

- [x] 5. Pagination. Cursors, keyset per source, depth limit, `as_of`,
  `index_changed`, `strict_snapshot`, `order_by`. Tests: pages concatenate to the full
  exact order on an unchanged fixture; cursor rejected after a filter change;
  `index_changed` after a refresh. Demo: `search query … --cursor <c>`. [R10, R9.5]

- [x] 6. Measurements harness. `search coverage` (per source, reasons, duplicates,
  `profile_title_drift`, intersection and evaluation-population hash), `search
  ann-recall`, `eval_data/search-bench-v1.json` and `search bench` (`--check-cache`).
  Run all three on the local fixture. [R12, R13, R14, R8.3]

- [x] 7. Gates and report draft. ruff, mypy, full pytest; `docs/milestones/M3.md` with
  local results, BM25 limitations, the M2 follow-up and the deferred items; local
  commit on `m3-search` (no push). [R17]

## Neon (each step needs approval; only after Stage 4 ingestion has completed)

- [x] N1. Read-only check: `pg_available_extensions` for `pg_trgm`, `pg_extension`
  versions, confirm no ingestion run is `running`. Then apply 0004 and verify with
  `db status`. [R1.3]
- [x] N2. `search refresh-lexical` for all eligible repositories; `search coverage`
  records lexical ≈ eligible and semantic = 1,297 (minus any changed manifest
  repositories). [R12]
- [x] N3. Embed the benchmark queries missing from the query cache in one budgeted
  batch (expected well under $0.01). [R2.2]
- [x] N4. `search ann-recall`, `search bench` (cold, warm, EXPLAIN), coverage over the
  evaluation population; complete M3.md with the measured numbers. [R13, R14, R17.3]

Status (2026-12-08): all tasks done; results in `docs/milestones/M3.md`. The
measurements harness shipped as `search benchmark` (resumable, migration `0006`,
in-region Cloud Run Job) and `search api-benchmark`; ANN recall is part of
`search benchmark`. N2 ran over the full 4,846-repository catalogue, not 1,297.

Final corrections (2026-12-08): HNSW `ef_search=100` default with measured
selective-filter routing, planner-setting leak and index-use tests, M2 recall
correction, MLflow tracking, resume-test root-cause fix, deployment of revision
`git-affinity-00002-ll9`. See M3.md §11.

## Not in M3

Hybrid fusion, reranking, `similar_to` implementation, recommendations, FastAPI,
frontend, embedding repositories added after `prod-20261208`, provenance filters,
`tokenmap-v2`, changes to M2 freshness.

## Decisions for approval

Defaults D1–D12 are listed in design §20. Approving this specification approves them.
