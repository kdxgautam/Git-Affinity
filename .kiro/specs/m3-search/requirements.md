# M3: Search Engine (Requirements)

Status: draft for approval (2026-12-08). Branch `m3-search`. No M3 code, migration or
paid API call has been made while writing this specification.

## Introduction

M3 turns the M1 catalogue and the M2 production profile index into a search engine with
four independent candidate sources: semantic (pgvector, production Gemini profile
vectors), lexical (PostgreSQL full-text search over a separate, versioned search
document table), exact name and fuzzy name (`pg_trgm`). Every source applies the same
SQL metadata filters before its limit, returns unique repositories with deterministic
ordering and keyset pagination, and reports which index versions and execution path
served it. M3 measures approximate-search recall against exact search, index coverage,
and per-source latency. Fusing the sources is left to a later milestone; M3 only
exposes their scores side by side.

Out of scope: hybrid fusion of sources, learned or advanced reranking, recommendations
(only the `similar_to` contract is defined), FastAPI, frontend, deployment, embedding
the Stage 4 repositories, changes to M2 profile vectors or builders.

Glossary:
- **Source**: one candidate generator (`semantic`, `lexical`, `exact_name`,
  `fuzzy_name`) with its own score scale. Scores of different sources are not comparable.
- **Production profile index**: space `gemini-embedding-2:768:f1`, builder `v1`,
  representation `profile` (M2 §9).
- **Search document**: one row per repository in `repository_search_documents`, holding
  a weighted `tsvector` built by lexical document version `lx1` with token map
  `tokenmap-v1`.
- **Eligible**: `repositories.eligibility_status = 'eligible'`.
- **Indexed (per source)**: a row exists in the source's index for the repository.
- **Fresh (per source)**: indexed and passing that source's freshness rule (R8).
- **Search population (per source)**: eligible and fresh repositories. Only these can
  be returned.
- **HeldLock**: the shared advisory-lock helper with heartbeat and connection-loss
  detection delivered by Workstream A (M1.1).

## Requirements

### R1 Prerequisites and coordination
1. THE `0004_search_index` migration SHALL declare `down_revision = "0003_discovery_provenance"`.
   Workstream A SHALL merge 0003 to `main` first; `m3-search` SHALL then be rebased on
   `main` before any M3 migration code is committed.
2. Migration 0004 SHALL NOT be applied to Neon until Stage 4 ingestion has finished and
   the operator approves it.
3. WHEN an M3 job holds a lock for longer than one transaction (lexical refresh,
   benchmark data preparation, any future embedding run started from M3 code) THEN it
   SHALL use Workstream A's `HeldLock`. M3 SHALL NOT add another lock implementation.
   Further large-scale embedding SHALL NOT start before `HeldLock` is merged.
4. THE migration SHALL be additive: it creates tables, indexes and the `pg_trgm`
   extension, and SHALL NOT alter or drop existing columns, tables or M2 indexes.

### R2 Reuse of the production semantic index
1. Semantic retrieval SHALL use only space `gemini-embedding-2:768:f1`, builder `v1`,
   representation `profile`, active entries.
2. Query vectors SHALL be obtained through the M2 query cache with one batched
   `get_query_vectors` call per search request (or per benchmark batch). Cache misses
   SHALL be embedded through the M2 provider path with spend-ledger reservation and
   settlement, then stored with one batched `put_query_vectors` call.
3. THE system SHALL support a cache-only mode in which a query-cache miss makes the
   semantic source return no hits with status `query_not_cached` instead of calling the
   provider.
4. M3 SHALL NOT modify profile document text, builder `v1`, format `f1`, the space key,
   vector normalisation or the HNSW build parameters. Any such change requires a new
   builder version or space key in a later, separately approved milestone.

### R3 Lexical index
1. Lexical data SHALL live in a separate table `repository_search_documents`, one row
   per repository, carrying `lexical_version`, `tokenmap_version`,
   `source_content_hash`, the source metadata it was built from, a weighted
   `tsvector`, and build timestamps. `repositories` columns SHALL NOT be added or
   changed for lexical search.
2. THE search document SHALL weight fields: A = repository name and name parts,
   B = topics and organisation login, C = description, D = README sections kept by the
   M2 section classifier plus primary language. Field text SHALL pass through the token
   map (R4) before `to_tsvector('english', …)`.
3. A refresh job SHALL (re)build only repositories whose search document is missing or
   not fresh (R8.1), in batches of one transaction each, and SHALL be idempotent and
   resumable. It SHALL record counts (built, unchanged, skipped ineligible, failed) and
   duration.
4. Lexical scoring SHALL be PostgreSQL weighted full-text ranking with
   `ts_rank_cd` (cover density) using explicit weights `{0.1, 0.2, 0.4, 1.0}` (D, C, B, A)
   and normalisation flags `1|32` (divide by 1 + log(document length), then map to
   [0, 1)). THE documentation SHALL state that this is not BM25 (R3.6).
5. Lexical matching SHALL support two modes: `all` (`websearch_to_tsquery` semantics:
   AND of terms, quoted phrases, `or`, `-term`) and `any` (OR of the query's positive
   terms). Each hit SHALL report whether it matched all terms.
6. THE specification and milestone report SHALL list the limitations against BM25: no
   inverse document frequency, no term-frequency saturation, length normalisation by
   log length rather than relative to the average document length, no corpus
   statistics, and scores that are not comparable across queries.
7. Changing `lexical_version` or `tokenmap_version` SHALL make every existing search
   document not fresh until rebuilt.

### R4 Technical-token normalisation
1. A versioned token map (`tokenmap-v1`) SHALL rewrite technical terms that PostgreSQL's
   default parser splits, drops or merges (measured behaviour in design §2) into
   canonical alphanumeric tokens. The same rule table and matching function SHALL be
   applied to search documents and to lexical and fuzzy-name queries.
2. Rules SHALL at least cover: `c++`/`cpp` → `cplusplus`; `c#`/`c-sharp` → `csharp`;
   `f#` → `fsharp`; standalone `.net`/`dotnet` → `dotnet`; `asp.net` → `aspnet dotnet`;
   `node.js`/`nodejs`/`node-js` → `nodejs`; `next.js`/`nextjs` → `nextjs` (plus a fixed list
   of other `*.js` names); `ci/cd`/`ci-cd`/`cicd` → `cicd`; `k8s` → `kubernetes`;
   `owner/repository` paths and `github.com/owner/repository` URLs → `owner repository`.
3. WHERE a rule is marked keep-original, the document side SHALL also emit the original
   surface form when it does not collide with another term (for example `k8s`,
   `node.js`); the query side SHALL emit the canonical form only, so an AND query never
   requires a surface form that a document spelled differently. Rules whose original
   collides (`c++`, `c#`, `f#` all parse to a single letter) SHALL NOT keep the original.
4. THE token map SHALL carry its version and a SHA-256 of its rule table; a test SHALL
   fail if the rule table changes without a version change.
5. Tests SHALL show, for C++, C#, .NET, Node.js, Next.js, CI/CD, K8s and owner/repository
   queries, that every listed alias in a document matches every listed alias in a query,
   and that `C` does not match a document that only mentions C++ or C#, and `net` does
   not match a document that only mentions `.NET`.

### R5 Exact-name and fuzzy-name sources
1. THE exact-name source SHALL match case-insensitively `owner/name` against
   `repositories.full_name` and a bare `name` against `repositories.name`, after
   stripping whitespace, a `https://github.com/` prefix and a trailing `.git` or `/`.
   A full-name match scores 1.0 and a bare-name match 0.5.
2. WHEN the query is not name-like (design §6.3) THEN the exact-name source SHALL return
   no hits with status `not_name_like` and SHALL NOT execute SQL.
3. THE fuzzy-name source SHALL score `greatest(similarity(lower(name), q),
   similarity(lower(full_name), q))` with `pg_trgm`, return candidates at or above a
   configured threshold (default 0.3), and run only for queries of at most 100 characters.
4. Exact-name and fuzzy-name SHALL be separate sources with separate scores, match
   reasons and cursors. M3 SHALL NOT merge them with each other or with other sources.

### R6 Semantic source and execution modes
1. THE semantic source SHALL support mode `exact` (index and bitmap scans disabled for
   the transaction) and mode `hnsw(ef_search)`, plus `auto` (default) which selects a
   path by R6.3.
2. THE system SHALL detect at start-up, once per process, the installed `vector` and
   `pg_trgm` extension versions and the presence of the production partial HNSW index.
   `hnsw.iterative_scan` SHALL be used only when the installed `vector` version is
   ≥ 0.8.0, because on older versions an unknown `hnsw.*` setting is accepted as a
   placeholder and silently ignored (design §2.3).
3. Path selection in `auto`:
   - pgvector ≥ 0.8.0: HNSW with `hnsw.iterative_scan = strict_order`,
     `hnsw.ef_search = max(configured ef_search, requested depth)` capped at 1000, and
     a bounded `hnsw.max_scan_tuples`.
   - pgvector < 0.8.0 or HNSW index missing: exact search when any filter is set or the
     requested depth exceeds the effective `ef_search`; otherwise HNSW with
     over-fetch (`LIMIT` and `ef_search` raised to the over-fetch depth) and post-filter.
   - WHEN an HNSW path returns fewer hits than requested and the search population is
     not known to be exhausted THEN the system SHALL either re-run exact (if
     `fallback_exact=true`) or mark the page `underfilled`.
4. Every semantic response SHALL record the path that served it (`exact`,
   `hnsw_iterative_strict`, `hnsw_overfetch`, `exact_fallback`), the effective
   `ef_search`, `max_scan_tuples`, and whether the page was underfilled.

### R7 Metadata filters
1. THE system SHALL support filters: languages (any of), licenses (SPDX, any of),
   topics any-of and all-of, organisations (login or id), stars range, created range,
   pushed range, ingestion sources, and quality-feature columns of
   `repository_quality_features` (bulk-created burst, pushed within one day of creation,
   shared content, star/age/activity bucket, has description, organisation expanded,
   inferred domains any-of).
2. Filters SHALL be compiled into bind-parameterised SQL predicates applied inside each
   source's statement before `ORDER BY … LIMIT`. Results SHALL never be filtered in
   Python after the limit.
3. WHEN a quality-feature filter is set THEN only repositories with a feature row of the
   current `feature_version` SHALL pass it, and the response SHALL report the feature
   version used.
4. Invalid filters (unknown keys, inverted ranges, over-long lists) SHALL be rejected
   with a validation error before any SQL runs.

### R8 Freshness
1. A search document is fresh WHEN `lexical_version` and `tokenmap_version` equal the
   current constants, `source_content_hash IS NOT DISTINCT FROM repositories.content_hash`,
   and the stored source metadata (full name, primary language, license) equals the
   repository's current values. Only fresh documents of eligible repositories SHALL be
   returned by the lexical source.
2. A semantic entry is servable only under the M2 rules: active entry, current
   document, `source_content_hash` equal to the repository's `content_hash`, eligible
   repository, production space, builder and representation.
3. Exact-name and fuzzy-name sources SHALL read current `repositories` rows and return
   eligible repositories only.
4. Tests SHALL show that stale lexical documents (content-hash mismatch, old token map
   version, old lexical version, metadata drift) and outdated embeddings (inactive, not
   current, content-hash mismatch) are never returned, including on HNSW paths.

### R9 Result contract
1. A search response SHALL contain, per requested source, an ordered list of hits
   `(repository_id, score, rank, match_reasons)`, a status, the serving path, a next-page
   cursor, and timing; and one de-duplicated map of repositories with metadata (full
   name, URL, description, language, license, stars, forks, open issues, topics,
   created and pushed timestamps, ingestion source, quality features) and per-source
   scores (`semantic`, `lexical`, `exact_name`, `fuzzy_name`; null where the
   repository was not retrieved by that source on this page).
2. Each source's hit list SHALL contain each repository at most once.
3. THE response SHALL carry index metadata: space key, builder version, representation,
   lexical version, token map version, ranking parameters, feature version, pgvector
   and pg_trgm versions, and the index state token (R10.4).
4. An optional `order_by` source SHALL produce a single ordered list equal to that
   source's order. M3 SHALL NOT combine scores across sources.

### R10 Ordering and pagination
1. Within a source, hits SHALL be ordered by score descending, then `repository_id`
   ascending.
2. Pagination SHALL be keyset-based per source, with an opaque cursor that encodes the
   last `(score, repository_id)`, page depth and a hash of the query, filters, mode and
   index metadata. A cursor used with a different query, filters, mode or index
   versions SHALL be rejected.
3. THE documentation and API docstrings SHALL state these limitations:
   - Approximate retrieval: HNSW pages may miss results an exact search would return and
     consecutive pages are not guaranteed to be globally monotonic against exact order;
     depth is bounded by `ef_search`/`max_scan_tuples` (HNSW) or the over-fetch depth;
     a maximum page depth (default 500 hits per source) applies.
   - Changing catalogue contents: pages are not a snapshot. Repositories added,
     refreshed, re-embedded or made ineligible between pages can appear, disappear or
     move across page boundaries.
4. Each response SHALL include an `as_of` index state token. WHEN a later page is
   requested with a cursor whose `as_of` differs from the current state THEN the
   response SHALL set `index_changed = true` (default) or fail (`strict_snapshot=true`).

### R11 Database round trips
1. A search request SHALL use at most: one query-cache lookup (only when the semantic
   source is requested), one statement per executed source with metadata and filters
   joined in, at most one combined `SET LOCAL` statement for search settings, and one
   transaction. Query-cache misses add the M2 embedding path round trips, which SHALL be
   counted and reported separately.
2. Capability detection SHALL run once per process, not per search.
3. Tests SHALL count executed statements with a SQLAlchemy cursor-execute listener and
   assert the bound in R11.1 for each source combination.

### R12 Coverage
1. A `search coverage` command SHALL report, separately for the lexical and the semantic
   source: eligible, indexed, fresh, and not-fresh counts broken down by reason, plus the
   size of the intersection of the two search populations.
2. WHEN retrieval quality is compared between sources or configurations THEN the
   comparison SHALL use the identical eligible-and-fresh population (the intersection
   for cross-source comparisons) with identical filters, and the report SHALL state the
   population size and its hash.

### R13 Approximate-vs-exact evaluation
1. ANN recall SHALL be measured at repository level as Recall@K = |HNSW top-K ∩ exact
   top-K| / |exact top-K| for K = 10 and 50, where both runs use the identical SQL
   population predicate and filters and differ only in execution mode. M3 SHALL NOT
   assert that HNSW results are a subset of exact results.
2. THE evaluation SHALL report mean and minimum recall, the count of underfilled HNSW
   pages, the serving path, and latency per mode, for unfiltered and filtered query sets.

### R14 Latency benchmarks
1. A benchmark command SHALL run fixed, versioned query sets with precomputed query
   vectors (cache-only), per source and mode, reporting p50, p95 and p99 client-side
   latency for cold (first statement on a new connection) and warm (repeated) runs,
   and server-side execution time and buffers from `EXPLAIN (ANALYZE, BUFFERS,
   FORMAT JSON)` in a separate pass.
2. Each latency cell SHALL have at least 100 samples, or the report SHALL mark the
   percentile as low-confidence. Results SHALL be written to `reports/` with git commit,
   database host class (local or Neon), extension versions and index metadata.

### R15 Future recommendations compatibility
1. THE design SHALL define, without implementing, `similar_to(repository_id)` over the
   production profile space using the repository's own active, fresh profile vector,
   excluding the repository itself, with the same filters, ordering, pagination and
   result contract.
2. THE canonical profile vector per repository (M2 R5.1) SHALL remain unchanged by M3.

### R16 Stage 4 repositories
1. Repositories ingested in Stage 4 SHALL become lexically, exact-name and fuzzy-name
   searchable after a lexical refresh, and SHALL remain semantically unindexed until a
   separately approved embedding run. `search coverage` SHALL show this gap.

### R17 Interfaces and configuration
1. A `search` CLI group SHALL provide `query`, `refresh-lexical`, `coverage`,
   `ann-recall` and `bench`. Output SHALL be JSON or a table.
2. New settings SHALL live in `Settings` with bounds (design §11). No secrets are added.

### R18 Testing and reporting
1. Unit tests SHALL cover the token map, query parsing, filter compilation, cursor
   encoding and validation, path selection, and result assembly.
2. PostgreSQL integration tests (local PostgreSQL 17 + pgvector) SHALL cover the
   migration, every source, filters before limit, freshness exclusions, uniqueness,
   ordering ties, pagination, iterative-scan detection and fallback, round-trip counts,
   coverage, refresh idempotency and token-map invalidation.
3. `docs/milestones/M3.md` SHALL report measured coverage, ANN recall, latency and
   tokenizer behaviour, and the BM25 limitations.
