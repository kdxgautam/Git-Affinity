# M3: Search Engine (Requirements)

Status: revised for approval (2026-12-08). Branch `m3-search`, rebased on `main`
(includes `0003_discovery_provenance` and the heartbeat advisory lock). No M3 code,
migration or paid API call has been made while writing this specification. Every
decision marked **(for approval)** is the proposed default; the alternatives are listed
in design §20.

## Introduction

M3 turns the M1 catalogue and the M2 production profile index into a search library
(Python API plus CLI; no HTTP service) with four independent candidate sources:

- `semantic`: pgvector over the production Gemini profile vectors;
- `lexical`: PostgreSQL weighted full-text search over a separate, versioned search
  document table;
- `exact_name`: case-insensitive equality on repository name and full name;
- `fuzzy_name`: `pg_trgm` similarity on repository name and full name.

Every source applies the same SQL metadata filters before its `LIMIT`, returns unique
repositories in a deterministic order with keyset pagination, and reports the index
versions and execution path that served it. Scores are reported side by side and never
combined. M3 also measures index coverage per source, approximate-vs-exact semantic
recall, and per-source latency.

Out of scope: hybrid fusion of sources, learned or advanced reranking, recommendation
logic (only the `similar_to` contract is defined), FastAPI, frontend, deployment,
embedding repositories that are not yet embedded, changes to M2 profile vectors,
builders or freshness rules.

## Glossary

- **Source**: one candidate generator (`semantic`, `lexical`, `exact_name`,
  `fuzzy_name`) with its own score scale. Scores of different sources are not comparable.
- **Production profile index**: space `gemini-embedding-2:768:f1`, builder `v1`,
  representation `profile` (M2 §9).
- **Search document**: one row per repository in `repository_search_documents`, holding
  a weighted `tsvector` built by lexical document version `lx1` with token map
  `tokenmap-v1`.
- **Eligible**: `repositories.eligibility_status = 'eligible'`.
- **Indexed (per source)**: the source's index has a row for the repository. Name
  sources read `repositories` directly, so every repository is indexed for them.
- **Fresh (per source)**: indexed and passing that source's freshness rule (R8).
- **Search population (per source)**: eligible and fresh repositories. Only these can
  be returned by that source.
- **Evaluation population**: eligible AND semantically fresh AND lexically fresh
  repositories, restricted to manifest `prod-20261208` (R12.3).
- **Lock helper**: `held_advisory_lock` / `LockGuard` in `src/git_affinity/db/locks.py`
  (heartbeat, connection-loss detection, `LockLostError`). Earlier drafts called it
  `HeldLock`.

## Requirements

### R1 Prerequisites, migration and coordination
1. THE migration `0004_search_index` SHALL declare
   `down_revision = "0003_discovery_provenance"` (already on `main` and Neon).
2. M3 implementation SHALL happen on branch `m3-search`. During development 0004 SHALL
   be applied only to local databases (`git_affinity`, `git_affinity_test`).
3. 0004 SHALL be applied to Neon only after Stage 4 ingestion has completed (its
   indexes on `repositories` block writes to that table while they build) and only with
   operator approval.
4. 0004 SHALL be additive and scoped to search: it creates the `pg_trgm` extension, two
   new tables and new indexes. It SHALL NOT alter, drop or add constraints to existing
   tables, and SHALL NOT touch M2 tables (`embedding_*`, `query_cache`,
   `repository_quality_features`) **(for approval)**.
5. WHEN an M3 job holds a lock for longer than one transaction (lexical refresh, query
   preparation for benchmarks) THEN it SHALL use the lock helper. M3 SHALL NOT add
   another lock implementation.

### R2 Reuse of the production semantic index
1. Semantic retrieval SHALL use only space `gemini-embedding-2:768:f1`, builder `v1`,
   representation `profile`, active entries.
2. Query vectors SHALL be read with one batched `get_query_vectors` call per search
   request or benchmark batch. Cache misses SHALL be embedded through the M2 provider
   path with spend-ledger reservation and settlement, then stored with one batched
   `put_query_vectors` call.
3. THE system SHALL support a cache-only mode in which a cache miss makes the semantic
   source return no hits with status `query_not_cached` and no provider call.
   Cache-only SHALL be the default for benchmarks and tests.
4. M3 SHALL NOT modify profile document text, builder `v1`, format `f1`, the space key,
   vector normalisation, HNSW build parameters or M2 freshness rules.

### R3 Lexical index
1. Lexical data SHALL live in `repository_search_documents`, one row per repository,
   carrying `lexical_version`, `tokenmap_version`, the freshness key it was built from
   (R8.1), a weighted `tsvector`, and build metadata. No columns SHALL be added to
   `repositories`.
2. THE search document SHALL weight fields: A = repository name, owner and name parts;
   B = topics and organisation login; C = description; D = README sections kept by the
   M2 section classifier plus primary language. Field text SHALL pass through the token
   map (R4) before `to_tsvector('english', …)`.
3. A refresh job SHALL (re)build only eligible repositories whose search document is
   missing or not fresh, in batches of one transaction each. It SHALL be idempotent
   (a second run writes 0 rows), incremental and resumable, and SHALL record counts
   (built, unchanged, failed) and duration.
4. THE refresh job SHALL read only committed rows and SHALL read each batch's source
   fields, topics and freshness key in one statement, so a document is always labelled
   with the key of the data it was built from. WHEN ingestion changes a repository
   after its document was built THEN that document SHALL be not fresh (and not
   returned) until the next refresh. The refresh SHALL NOT lock `repositories` rows
   and SHALL NOT take the ingestion lock. Running it concurrently with ingestion is
   therefore safe; the planned Neon run is after Stage 4 completes.
5. Lexical scoring SHALL be `ts_rank_cd` (cover density) with weights
   `{0.1, 0.2, 0.4, 1.0}` (D, C, B, A) and normalisation `1|32`. Ranking is NOT BM25.
6. Lexical matching SHALL support mode `any` (default, OR of the query's positive
   terms) and mode `all` (`websearch_to_tsquery` semantics: AND, quoted phrases, `or`,
   `-term`) **(for approval)**. Each hit SHALL report whether it matched all terms.
7. THE documentation SHALL list the limitations against BM25: no inverse document
   frequency, no term-frequency saturation, length normalisation by log length rather
   than relative to the average document length, no corpus statistics, scores not
   comparable across queries, and no principled penalty for missing terms in `any` mode.
8. Changing `lexical_version` or `tokenmap_version` SHALL make every existing search
   document not fresh until rebuilt.

### R4 Technical-token normalisation
1. A versioned token map `tokenmap-v1` SHALL rewrite technical terms that PostgreSQL's
   default parser splits, drops or merges (design §2.1) into canonical alphanumeric
   tokens. One rule table and one matching function SHALL be applied to search
   documents and to lexical queries.
2. `tokenmap-v1` SHALL contain only these rules **(for approval)**:
   `c++`/`cpp`/`cxx` → `cplusplus`; `c#`/`c-sharp`/`csharp` → `csharp`; standalone
   `.net`/`dotnet` → `dotnet`; `node.js`/`nodejs`/`node-js` → `nodejs`;
   `next.js`/`nextjs` → `nextjs`; `ci/cd`/`ci-cd`/`cicd` → `cicd`;
   `k8s`/`kubernetes` → `kubernetes`; `github.com/owner/repository` URLs and
   `owner/repository` paths → `owner repository`. Other terms (F#, ASP.NET, other
   `*.js` names, language abbreviations) are deferred to `tokenmap-v2`.
3. Query side: canonical forms only. Document side: canonical form plus the original
   surface form where that form does not collide with another term (`k8s`, `node.js`,
   `next.js`, URLs). Originals that parse to a single letter or a common word (`c++`,
   `c#` → `c`; `.net` → `net`) SHALL NOT be kept. This is the consistent application
   of R4.1 **(for approval)**: both sides share the rules, so every alias on either side
   maps to the same canonical lexeme, and matching depends only on canonical lexemes
   (design §4.3).
4. THE token map SHALL carry its version and the SHA-256 of its rule table; a test SHALL
   fail if the rule table changes without a version change.
5. Tests SHALL show, for C++, C#, .NET, Node.js, Next.js, CI/CD, K8s and owner/repository
   queries, that every listed alias in a document matches every listed alias in a query,
   that `C` does not match a document that mentions only C++ or C#, and that `net` does
   not match a document that mentions only `.NET`.
6. Name sources SHALL NOT apply the token map: they compare the name-normalised query
   (R5.1) with the stored repository names, so both sides stay untransformed.

### R5 Exact-name and fuzzy-name sources
1. Name normalisation: strip whitespace, a `http(s)://(www.)github.com/` prefix, and a
   trailing `.git` or `/`; lower-case.
2. THE exact-name source SHALL match `owner/name` against `lower(full_name)` (score 1.0)
   and a bare `name` against `lower(name)` (score 0.5). It SHALL run only for
   identifier-like queries (design §6.3); otherwise status `not_name_like` and no SQL.
3. THE fuzzy-name source SHALL score `greatest(similarity(lower(name), q),
   similarity(lower(full_name), q))` with `pg_trgm` and return candidates at or above
   threshold 0.3 (default, per-request override in 0.1..1.0) **(for approval)**. It SHALL
   run only for name-like queries of at most 100 characters and at most 4 words;
   otherwise status `not_name_like`.
4. A test SHALL pin the measured typo behaviour at 0.3: `livekit/agnets` finds
   `livekit/agents` (0.579), `kafka-conect` finds `kafka-connect-ai` (0.667),
   `secret-swep` finds `secret-sweep` (0.769), while bare short-name transpositions do
   not (`agnets`/`agents` 0.273, `raect`/`react` 0.200) and are found at 0.25 or 0.2.
5. Exact-name and fuzzy-name SHALL be separate sources with separate scores, match
   reasons and cursors.
6. Name indexes SHALL be expression indexes on `repositories` (`lower(name)` btree and
   trigram GIN on `lower(name)` and `lower(full_name)`), so name sources need no
   refresh and are never stale **(for approval)**.

### R6 Semantic source and execution modes
1. THE semantic source SHALL support modes `exact` (index and bitmap scans disabled for
   the transaction), `hnsw` (with `ef_search`) and `auto` (default, R6.3).
2. THE system SHALL detect once per process the installed `vector` and `pg_trgm`
   versions (from `pg_extension.extversion`) and the presence of the production HNSW
   index. `hnsw.iterative_scan` SHALL be used only when `vector` ≥ 0.8.0, because older
   versions accept the setting as a placeholder and silently ignore it.
3. Path selection in `auto`:
   - HNSW index missing: `exact`.
   - `vector` ≥ 0.8.0: `hnsw_iterative_strict` with `hnsw.iterative_scan =
     strict_order`, `hnsw.ef_search = min(1000, max(configured ef_search, depth))`,
     `hnsw.max_scan_tuples` bounded.
   - `vector` < 0.8.0: `exact` when any filter is set or the depth exceeds 1000;
     otherwise `hnsw_overfetch` (LIMIT and `ef_search` raised to the over-fetch depth).
4. WHEN an HNSW page returns fewer hits than requested THEN the source SHALL re-run
   that page with `exact` (served by `exact_fallback`) by default **(for approval)**;
   with `fallback_exact=false` it SHALL mark the page `underfilled` instead.
5. Every semantic page SHALL record its serving path (`exact`, `hnsw_iterative_strict`,
   `hnsw_overfetch`, `exact_fallback`), effective `ef_search`, `max_scan_tuples` and
   whether it was underfilled.
6. Semantic results SHALL cover only repositories with a fresh production profile.
   Repositories ingested after manifest `prod-20261208` are not embedded and SHALL NOT
   appear in semantic results; coverage SHALL show the gap (R12).

### R7 Metadata filters
1. Supported filters: languages (any of), licenses (SPDX, any of), topics any-of and
   all-of, organisations (login or id), stars range, created range, pushed range,
   ingestion sources, and `repository_quality_features` columns (bulk-created burst,
   pushed within one day of creation, shared content, star/age/activity bucket, has
   description, organisation expanded, inferred domains any-of).
2. Filters SHALL be compiled to bind-parameterised SQL predicates inside each source's
   statement, before `ORDER BY … LIMIT`. Results SHALL never be filtered in Python
   after the limit.
3. WHEN a quality-feature filter is set THEN only repositories with a feature row of
   the current `feature_version` SHALL pass, and the response SHALL report that version.
4. Invalid filters (unknown keys, inverted ranges, lists over 50 items) SHALL be
   rejected before any SQL runs.
5. Discovery-provenance filters over `repository_discoveries` are deferred to a later
   milestone **(for approval)**.

### R8 Freshness
1. A search document is fresh WHEN `lexical_version` and `tokenmap_version` equal the
   current constants AND its freshness key equals the repository's current values:
   `content_hash` (description, topics, README), `full_name`, `organization_login`,
   `primary_language` and `license_spdx_id`. The last four are not covered by
   `content_hash` but are indexed, so they are part of the key **(for approval)**.
2. A semantic entry is servable only under the unchanged M2 rules: active entry,
   current document, `source_content_hash` equal to the repository's `content_hash`,
   eligible repository, production space, builder and representation.
3. M2 profile gap: profile text includes the full name, language and license, which
   `content_hash` does not cover, so a renamed repository keeps a servable profile
   with the old name. M3 SHALL NOT change M2 semantics; coverage SHALL report the
   number of production profiles whose title differs from the current `full_name`, and
   the gap SHALL be recorded as an M2 follow-up in `docs/milestones/M3.md`
   **(for approval)**.
4. Name sources SHALL read current `repositories` rows and return eligible
   repositories only.
5. Tests SHALL show that stale lexical documents (content-hash mismatch, each metadata
   field drift, old token map, old lexical version) and outdated embeddings (inactive,
   not current, content-hash mismatch) are never returned, on exact and HNSW paths, and
   that ineligible repositories are never returned by any source.

### R9 Result contract
1. A search response SHALL contain, per requested source, an ordered hit list
   `(repository_id, score, rank, match_reasons)`, status, serving path and parameters,
   next-page cursor, statement count and timing.
2. It SHALL contain one de-duplicated map of repository cards: full name, URL,
   description, language, license, stars, forks, open issues, topics, created and
   pushed timestamps, ingestion source, quality features, and structured per-source
   scores (`semantic`, `lexical`, `exact_name`, `fuzzy_name`; null where the repository
   was not retrieved by that source on this page) with match reasons.
3. Each source's hit list SHALL contain each repository at most once.
4. THE response SHALL carry index metadata: space key, builder version, representation,
   lexical version, token map version and hash, lexical ranking parameters, feature
   version, `vector` and `pg_trgm` versions, and the `as_of` token (R10.4).
5. An optional `order_by` source SHALL produce a single list in that source's order.
   M3 SHALL NOT combine scores across sources.

### R10 Ordering and pagination
1. Within a source, hits SHALL be ordered by score descending (semantic: distance
   ascending), then `repository_id` ascending.
2. Pagination SHALL be keyset-based per source with an opaque cursor holding the last
   `(score or distance, repository_id)`, the depth and a hash of the normalised query,
   filters, source parameters and index metadata. A cursor used with a different
   request SHALL be rejected.
3. Maximum depth: 500 hits per source (`depth_limit` status beyond it).
4. Each response SHALL include an `as_of` token derived from the latest completed
   lexical refresh run and the production index entries. WHEN a later page's cursor
   carries a different `as_of` THEN the response SHALL set `index_changed = true`
   (or fail with `strict_snapshot=true`). `as_of` does not track ingestion edits.
5. Documented limitations (docstrings, CLI help, M3.md):
   - Approximate retrieval: HNSW pages can miss results that exact search returns, and
     consecutive pages are not guaranteed monotonic against exact order; depth is
     bounded by `ef_search` and `max_scan_tuples`.
   - Changing catalogue: pages are not a snapshot. Repositories added, refreshed,
     re-embedded or made ineligible between pages can appear, disappear, repeat or move
     across page boundaries.

### R11 Database round trips
1. A search request SHALL use at most: one `get_query_vectors` call (only when semantic
   is requested), then one transaction with at most one settings statement, one
   statement per executed source, and at most one extra statement per semantic
   `exact_fallback`. Query-cache misses add the M2 embedding round trips, reported
   separately.
2. Capability detection SHALL run once per process.
3. Tests SHALL count executed statements with a `before_cursor_execute` listener and
   assert R11.1 for each source combination, cache hit and miss, and fallback.

### R12 Coverage and populations
1. `search coverage` SHALL report, separately for lexical and semantic: eligible,
   indexed, fresh, and not-fresh counts by reason; and the size and SHA-256 of the
   intersection of the two search populations.
2. During development the semantic population is the 1,297 repositories of manifest
   `prod-20261208`; the eligible catalogue grows (about 4,000 now, 5,000 or more after
   Stage 4). Lexical and name sources cover all eligible repositories after a lexical
   refresh; semantic covers only indexed repositories.
3. Quality comparisons (between sources, modes or configurations) SHALL use the
   evaluation population with identical filters and SHALL report its size and SHA-256.
   It starts as the 1,297 manifest repositories and shrinks if manifest repositories
   change content or eligibility.

### R13 Approximate-vs-exact evaluation
1. ANN recall SHALL be measured at repository level: Recall@K = |HNSW top-K ∩ exact
   top-K| / |exact top-K| for K = 10 and 50, both runs using the identical population
   predicate and filters and differing only in execution mode.
2. THE evaluation SHALL report mean and minimum recall, queries below 1.0, underfilled
   pages, serving path and latency per mode, for unfiltered and filtered query sets
   and `ef_search` ∈ {40, 100, 200}.

### R14 Latency benchmarks
1. `search bench` SHALL run a versioned query set in cache-only mode per source and
   mode, reporting p50, p95 and p99 client latency for cold (new connection) and warm
   runs, plus server execution time and buffers from `EXPLAIN (ANALYZE, BUFFERS,
   FORMAT JSON)` in a separate pass.
2. Cells with fewer than 100 samples SHALL be marked low-confidence. Reports SHALL go to
   `reports/` with git commit, host class (local or Neon), extension versions and index
   metadata.

### R15 Future recommendations compatibility
1. THE design SHALL define, without implementing, `similar_to(repository_id)` over the
   production profile space using the repository's own fresh profile vector, excluding
   the repository, with the same filters, ordering, pagination and contract.
2. M3 SHALL NOT change the canonical profile vector per repository (M2 R5.1).

### R16 Interfaces and configuration
1. Library entry point `SearchService.search(...)`; CLI group `search` with `normalise`,
   `query`, `refresh-lexical`, `coverage`, `ann-recall`, `bench`; JSON or table output.
2. New settings SHALL live in `Settings` with bounds (design §17). No secrets are added.

### R17 Testing and reporting
1. Unit tests: token map, query parsing, name normalisation, filter validation and
   compilation, cursor encoding and validation, path selection, result assembly.
2. Integration tests (local PostgreSQL 17 + pgvector, synthetic vectors, no provider
   calls): migration, every source, filters before limit, freshness exclusions,
   uniqueness, ordering ties, pagination, iterative-scan detection and fallback, round
   trips, coverage, refresh idempotency, concurrent-change staleness, token-map
   invalidation.
3. `docs/milestones/M3.md` SHALL report measured coverage, ANN recall, latency, token
   behaviour, BM25 limitations and the M2 follow-up (R8.3).
