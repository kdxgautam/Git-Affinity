# M3: Tasks

Each task ends with something runnable or measurable. Requirement references in
brackets. No task calls a paid API or touches Neon unless it says so and is approved.

## Gate 0: prerequisites (blocking)

- [ ] 0.1 Workstream A merges `0003_discovery_provenance` and `HeldLock` to `main`;
  rebase `m3-search` on `main`; full test suite green. [R1.1, R1.3]
- [ ] 0.2 Read-only Neon check (approval needed): `pg_available_extensions` for
  `pg_trgm`, `pg_extension` versions, `SELECT '[1]'::vector; SHOW hnsw.iterative_scan`.
  Record results in `docs/milestones/M3.md`. [R6.2]

## Build (local PostgreSQL only)

- [ ] 1. Token map `search/tokenmap.py` (`tokenmap-v1`, pinned rule hash) and query
  parsing `search/query.py`; unit goldens for C++, C#, F#, .NET, ASP.NET, Node.js,
  Next.js, CI/CD, K8s, owner/repo, GitHub URLs, boundary cases. Demo: `search
  normalise "<text>"` prints both sides. [R4]
- [ ] 2. Migration `0004_search_index` + `db/search_models.py` (search documents,
  refresh runs, name indexes, `pg_trgm`; optional unique active-profile index per Q3);
  up/down test on local DB on top of 0003. [R1.4, R3.1]
- [ ] 3. Lexical document builder (`lx1`) and `search refresh-lexical` under `HeldLock`;
  integration tests for idempotency, resume, metadata drift, token-map invalidation,
  lock loss. Demo: refresh a local fixture, rerun writes 0 rows. [R3.2, R3.3, R3.7, R8.1]
- [ ] 4. Filters `search/filters.py` (validation + SQLAlchemy predicates) with unit tests
  and an integration test per filter proving filters apply before the limit. [R7]
- [ ] 5. Capability detection `search/capabilities.py` and semantic source (exact,
  hnsw iterative strict, overfetch, exact fallback) on synthetic 768-dim vectors;
  path-selection matrix tests; freshness exclusions on both paths. [R2.1, R6, R8.2]
- [ ] 6. Lexical source (`any`/`all`, `ts_rank_cd` weights and flags, match reasons,
  `no_lexemes`) with the technical-token and owner/repo integration tests. [R3.4–R3.6, R4.5]
- [ ] 7. Exact-name and fuzzy-name sources with tests (case, URL, `.git`, bare name,
  duplicate full names, threshold, typo). [R5, R8.3]
- [ ] 8. `SearchService`, result contract, cursor/pagination, `as_of`,
  `index_changed`, depth limit; query-cache path with `cache_only`; round-trip counting
  tests. Demo: `search query "<q>" --sources all --json` on the local fixture. [R2.2,
  R2.3, R9, R10, R11]
- [ ] 9. `search coverage` (per-source eligible/indexed/fresh, reasons, intersection
  hash). [R12, R16]
- [ ] 10. `search ann-recall` (Recall@10/@50, identical populations, filtered and
  unfiltered, ef_search 40/100/200, latency); replaces the M2 subset assertion. [R13]
- [ ] 11. Benchmark query set `eval_data/search-bench-v1.json`, `search prepare-queries`
  (cache-only check, reports how many vectors are missing and their estimated cost) and
  `search bench`; run locally on the fixture. [R14]
- [ ] 12. Review, full gates (ruff, mypy, pytest), `docs/milestones/M3.md` draft with local
  results, local commit (no push). [R18]

## Neon (each step needs approval; after Stage 4 ingestion finishes)

- [ ] 13. Apply 0004 to Neon (indexes on `repositories` block writes while building;
  ~10⁴ rows, expected seconds). Verify with `db status`.
- [ ] 14. `search refresh-lexical` on Neon for all eligible repositories, including Stage 4.
  Stage 4 repositories then become lexically, exact-name and fuzzy-name searchable;
  they stay semantically unindexed until a separately approved embedding run.
  `search coverage` records the gap. [R16]
- [ ] 15. Embed the benchmark/eval queries missing from the query cache (one budgeted
  batch, expected well under $0.01 at $0.20/M tokens). Approval required.
- [ ] 16. On Neon: `search ann-recall`, `search bench` (cold/warm, EXPLAIN ANALYZE),
  coverage; complete M3.md with measured numbers and BM25 limitations. [R13, R14, R18.3]

## Not in M3

Hybrid fusion, reranking, `similar_to` implementation, recommendations, FastAPI,
frontend, embedding Stage 4 repositories.

## Open questions for approval

1. **Query-side emission.** The token map uses one rule table and matcher for documents
   and queries, but documents also keep safe original forms (`k8s`, `node.js`) while
   queries emit canonical forms only (design §4.3, measured AND-precedence problem).
   Acceptable reading of "applied identically"?
2. **Name indexes on `repositories`.** Exact/fuzzy-name read `repositories` directly
   with new expression indexes (`lower(name)` btree, two trigram GIN), so they need no
   refresh and are never stale. Alternative: keep everything in
   `repository_search_documents` (no new indexes on `repositories`, but name search then
   depends on refresh freshness).
3. **Unique active-profile index** on `embedding_index_entries` (partial, profile only).
   It enforces an existing M2 invariant (0 duplicates on Neon today) and does not change
   vector semantics, but touches an M2 table. Include in 0004 or skip?
4. **M2 profile freshness gap.** `content_hash` excludes full name, language and
   license, which the profile text contains, so a rename leaves a profile vector
   "fresh" with the old name. M3 handles this for lexical documents only. Fix in M2 rules
   later (would re-embed renamed repositories), or accept?
5. **Token map scope for v1.** Add `golang`→`go`, `py`, `js`, `ts` aliases or a generic
   `*.js` rule now, or keep the explicit list and extend in `tokenmap-v2`?
6. **Default lexical mode.** `any` (OR of terms, better for natural-language queries,
   reports `all_terms`) or `all` (`websearch_to_tsquery` AND semantics)?
7. **Discovery-provenance filters.** Add filters over Workstream A's 0003 tables in M3
   once merged, or defer?
8. **Fuzzy threshold.** 0.3 default misses simple typos (`agnets` vs `agents` = 0.273).
   Keep 0.3 or lower to 0.25 at the cost of more noise?
9. **Exact fallback.** Re-run exact for underfilled filtered HNSW pages by default
   (one extra statement, correct results) or only mark them `underfilled`?
