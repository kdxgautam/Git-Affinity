# M3: Search Engine (Design)

Requirement references are `R<n>.<m>` in `requirements.md`. Proposed defaults awaiting
approval are collected in §20.

## 1. Scope, dependencies and coordination

- Reuses: M2 production profile index (`gemini-embedding-2:768:f1`, `v1`, `profile`),
  `PostgresEmbeddingStore.get_query_vectors` / `put_query_vectors`, the spend ledger and
  provider path (`eval.harness.embed_queries`), `repository_quality_features` (`f1`),
  the M2 README section classifier (`documents/sections.py`), `percentile`, the
  manifest `prod-20261208` (rows in `embedding_subsets`), and the lock helper
  `held_advisory_lock` / `LockGuard` (`db/locks.py`).
- Migration order: `0003_discovery_provenance` is on `main` and Neon. `0004_search_index`
  (`down_revision = "0003_discovery_provenance"`) is written and tested on `m3-search`
  against local databases only. It is applied to Neon after Stage 4 ingestion finishes
  and with approval (R1.3), because `CREATE INDEX` on `repositories` takes a `SHARE`
  lock that blocks ingestion upserts while it builds (expected seconds at ~5,000 rows).
- New package `src/git_affinity/search/`: `tokenmap.py`, `query.py` (lexical query
  parsing, name normalisation), `documents.py` (search document builder), `refresh.py`,
  `filters.py`, `sources.py` (one SQL statement per source), `capabilities.py`,
  `cursor.py`, `service.py` (`SearchService`), `coverage.py`, `ann.py`, `bench.py`;
  `db/search_models.py`; CLI `cli/m3.py` (`search` group). No HTTP layer.

### 1.1 Populations during development

| Population | Size now | Definition |
|---|---|---|
| Eligible catalogue | ~4,000, growing to 5,000+ (Stage 4) | `eligibility_status = 'eligible'` |
| Lexical / name search population | all eligible after a lexical refresh | name: eligible; lexical: eligible and fresh document (§8) |
| Semantic search population | 1,297 (manifest `prod-20261208`) | eligible and fresh production profile (§8) |
| Evaluation population | ≤ 1,297 | manifest ∩ eligible ∩ semantically fresh ∩ lexically fresh |

Repositories added by Stage 4 are not embedded (R6.6). Every quality comparison uses the
evaluation population and records its size and SHA-256 of sorted ids (R12.3).
Integration tests use synthetic fixtures; real-catalogue measurements run on Neon after
approval (tasks N1–N4).

## 2. Measured PostgreSQL facts (local, 2026-12-08)

Local container `pgvector/pgvector:pg17`: PostgreSQL 17.12, `vector` 0.8.7, `pg_trgm`
1.6 available and trusted, `default_text_search_config = pg_catalog.english`. Neon
reported pgvector 0.8.7 earlier; `pg_trgm` availability on Neon is checked read-only at
apply time (task N1).

### 2.1 Default parser on technical terms

| Input | `english` tsvector | Consequence |
|---|---|---|
| `C++` | `'c'` | C++ = C |
| `C#` | `'c'` | C# = C = C++ |
| `.NET` | `'net'` | matches the word "net" |
| `Node.js`, `Next.js` | `'node.js'`, `'next.js'` (host token) | query `node` does not match; `nodejs` stems to `'nodej'` and does not match |
| `CI/CD` | `'ci/cd'` (file token) | query `ci` or `cicd` does not match |
| `K8s` | `'k8s'` | query `kubernetes` (`'kubernet'`) does not match |
| `livekit/agents` | `'livekit/agents'` | query `livekit` or `agents` does not match |
| `https://github.com/livekit/agents` | `'github.com'`, `'github.com/livekit/agents'`, `'/livekit/agents'` | owner and name are not lexemes |
| `docker-compose` | `'docker-compos' 'docker' 'compos'` | works on both sides |
| `the` | empty query (NOTICE) | lexical source must handle empty queries |

Measured: `'C++ library' @@ 'C'` true; `'C# library' @@ 'C++'` true; `'.NET runtime' @@
'net'` true; `'Built with Node.js' @@ 'node'` false; `'ci/cd pipeline' @@ 'ci'` false;
`'livekit/agents' @@ 'livekit'` false. `websearch_to_tsquery` binds AND tighter than
`or`: `'rust nodejs or node.js cli'` → `('rust' & 'nodej') | ('node.js' & 'cli')`.

### 2.2 `ts_rank_cd` normalisation (query `kafka connector`)

| Document | flags 0 | 1 | 2 | 32 | 1\|32 |
|---|---|---|---|---|---|
| name only (A) | 1.0 | 0.910 | 0.5 | 0.5 | 0.477 |
| name + 900-word README (D) | 1.0 | 0.151 | 0.0013 | 0.5 | 0.131 |
| README only (D) | 0.1 | 0.091 | 0.05 | 0.091 | 0.083 |

Flag 2 (divide by length) nearly removes long READMEs; flag 1 (log length) is milder.
M3 uses `1|32` (= 33).

### 2.3 pgvector

- `hnsw.iterative_scan` (`off|relaxed_order|strict_order`), `hnsw.max_scan_tuples`
  (20000), `hnsw.ef_search` (40) exist in 0.8.7, registered only once the library loads
  in a session. `set_config('hnsw.iterative_scan', …)` is accepted as a placeholder
  before load, so on pgvector < 0.8.0 it would be silently ignored. Detection therefore
  uses `pg_extension.extversion`.
- Synthetic test (5,000 random 32-dim vectors, partial HNSW m=16, ef_construction=64,
  `ef_search=40`):

  | Setting | Requested | Returned |
  |---|---|---|
  | `iterative_scan=off`, filter keeps 2% | 50 | 2 |
  | `strict_order`, filter 2% | 50 | 50 |
  | `strict_order`, `max_scan_tuples=500`, filter 2% | 50 | 14 |
  | `iterative_scan=off`, no filter, `LIMIT 100` | 100 | 40 (capped by ef_search) |
  | `strict_order`, no filter, `LIMIT 100` | 100 | 100 |

- `ORDER BY embedding <=> $q, id LIMIT n` uses the HNSW index plus Incremental Sort on
  PostgreSQL 17 / pgvector 0.8.7, so the `repository_id` tie-break keeps the index scan.
  The query vector must be a bind parameter; a vector from a joined row or CTE produced
  a sequential scan.

### 2.4 `pg_trgm.similarity` (measured in a rolled-back transaction)

| Stored | Query | similarity | at 0.3 |
|---|---|---|---|
| `livekit/agents` | `livekit/agnets` | 0.579 | match |
| `kafka-connect-ai` | `kafka-conect` | 0.667 | match |
| `kafka-connect-ai` | `kafka connect` | 0.824 | match |
| `secret-sweep` | `secret-swep` | 0.769 | match |
| `tabularis` | `tabularsi` | 0.538 | match |
| `python-sdks` | `pyhton-sdks` | 0.500 | match |
| `livekit` | `livekti` | 0.455 | match |
| `agents` | `agent` | 0.625 | match |
| `kuery` | `query` | 0.333 | match |
| `agents` | `agnets` | 0.273 | no match |
| `react` | `raect` | 0.200 | no match |
| `c++` | `c` | 1.0 | match (trigrams ignore `+`) |

## 3. Schema: Alembic `0004_search_index`

Additive and search-only (R1.4). No change to existing tables, constraints or M2 tables.

```sql
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE search_refresh_runs (
  id                UUID PRIMARY KEY,
  lexical_version   TEXT NOT NULL,
  tokenmap_version  TEXT NOT NULL,
  tokenmap_sha256   CHAR(64) NOT NULL,
  status            TEXT NOT NULL CHECK (status IN ('running','completed','failed')),
  counters          JSONB NOT NULL DEFAULT '{}',   -- selected, built, unchanged, failed
  git_commit        TEXT NULL,
  started_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
  heartbeat_at      TIMESTAMPTZ NULL,
  completed_at      TIMESTAMPTZ NULL);

CREATE TABLE repository_search_documents (
  repository_id        BIGINT PRIMARY KEY REFERENCES repositories(github_id) ON DELETE CASCADE,
  lexical_version      TEXT NOT NULL,          -- 'lx1'
  tokenmap_version     TEXT NOT NULL,          -- 'tokenmap-v1'
  -- freshness key: values read in the same statement as the field texts (§5.2)
  source_content_hash  CHAR(64) NULL,
  source_full_name     TEXT NOT NULL,
  source_org_login     TEXT NOT NULL,
  source_language      TEXT NULL,
  source_license       TEXT NULL,
  input_sha256         CHAR(64) NOT NULL,      -- sha256 of the four token-mapped field texts
  document             TSVECTOR NOT NULL,
  lexeme_count         INT NOT NULL,
  built_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
  refresh_run_id       UUID NULL REFERENCES search_refresh_runs(id) ON DELETE SET NULL);
CREATE INDEX ix_repository_search_documents_document
  ON repository_search_documents USING gin (document);

-- name sources read repositories directly (never stale)
CREATE INDEX ix_repositories_name_lower ON repositories (lower(name));
CREATE INDEX ix_repositories_name_trgm ON repositories USING gin (lower(name) gin_trgm_ops);
CREATE INDEX ix_repositories_full_name_trgm ON repositories USING gin (lower(full_name) gin_trgm_ops);
-- ix_repositories_full_name_lower (btree lower(full_name)) already exists (0001)
```

Downgrade drops the indexes and both tables. It does not drop `pg_trgm` (other objects
may depend on it; the extension is harmless). Plain `CREATE INDEX` (not `CONCURRENTLY`)
is used because 0004 is applied only when no ingestion writes are running.

## 4. Token map `tokenmap-v1`

### 4.1 Rules

| # | Aliases (case-insensitive) | Canonical | Original kept in documents |
|---|---|---|---|
| 1 | `c++`, `c++NN` (two digits), `cpp`, `cxx` | `cplusplus` | no (`c++` → `c`) |
| 2 | `c#`, `c-sharp`, `csharp` | `csharp` | no (`c#` → `c`) |
| 3 | `.net`, `dotnet` | `dotnet` | no (`.net` → `net`) |
| 4 | `node.js`, `nodejs`, `node-js` | `nodejs` | yes (`node.js`) |
| 5 | `next.js`, `nextjs` | `nextjs` | yes (`next.js`) |
| 6 | `ci/cd`, `ci-cd`, `cicd` | `cicd` | no |
| 7 | `k8s`, `kubernetes` | `kubernetes` | yes (`k8s`) |
| P1 | `http(s)://(www.)github.com/{o}/{r}` (optional `.git`, `/…` suffix dropped) | `{o} {r}` | no |
| P2 | `{o}/{r}`, `{o}` = `[A-Za-z0-9][A-Za-z0-9-]{0,38}`, `{r}` = `[A-Za-z0-9._-]{1,100}` | `{o} {r}` | no |

Justification for the aliases: `cpp`, `csharp`, `dotnet`, `nodejs`, `nextjs` and
`kubernetes` are the GitHub topic spellings of these technologies, so topics (weight B)
and prose (C, D) must meet at one lexeme; `cxx`, `c-sharp`, `node-js`, `ci-cd` are common
spellings in repository names. Deferred to `tokenmap-v2`: `f#`, `asp.net` (stays the
host lexeme `asp.net` in v1, so it does not match `.NET` queries), other `*.js`
libraries, `golang`/`go`, `py`, `js`, `ts`, and C++ version suffixes as separate lexemes
(v1 maps `c++17` to `cplusplus` and drops the `17`).

### 4.2 Matching

`apply_tokenmap(text, side: Literal["document", "query"]) -> str`, two passes, each a
single compiled alternation regex (longest alias first), left to right, replaced text
not rescanned within a pass:
1. Path pass: P1, then P2. A P2 match that is exactly a rule-6 alias (`ci/cd`) is left
   for pass 2. P2 requires that the match is not followed by `[A-Za-z0-9._/-]`, so
   `src/main/java` (three segments) is not split.
2. Term pass: rules 1–7. Left boundary: start of text or a character not in
   `[A-Za-z0-9.+#]`; right boundary: end of text or a character not in
   `[A-Za-z0-9+#]`, where a `.` counts as a boundary only when followed by a
   non-alphanumeric character or the end. Hyphen, underscore and slash are boundaries,
   so `json-cpp` → `json-cplusplus`; `asp.net` and `example.net` are untouched because
   `.` before `net` is preceded by a letter.

Document side appends each kept original after its canonical form (`k8s` →
`kubernetes k8s`); query side emits the canonical form only. `TOKENMAP_VERSION =
"tokenmap-v1"`; `TOKENMAP_SHA256` is the SHA-256 of the canonical JSON rule table and is
pinned by a unit test.

### 4.3 Why canonical-only queries are the consistent application

Matching depends only on canonical lexemes, which both sides produce from the same rules,
so any alias in a query matches any alias in a document. Kept originals never create a
match that the query side could not produce (queries never emit them); they exist for
match-reason display and for debugging with raw `to_tsquery`. Originals are kept only when
"safe": `c++`, `c#` and `.net` would add `c` or `net`, which would make the query `C` or
`net` match C++/C#/.NET documents. Emitting originals on the query side too would break
`all` mode: `Node.js` → `nodejs node.js` → `'nodej' & 'node.js'` would not match a
document that wrote `NodeJS`, and rewriting in place as `nodejs or node.js` changes the
precedence of the whole query (§2.1).

Known v1 side effect: P2 turns `and/or` into `and or`; in `all` mode, `x and/or y`
therefore becomes `x | y`. A unit test pins this.

## 5. Lexical source

### 5.1 Document build (`lx1`)

Per eligible repository, Python builds four field texts, applies
`apply_tokenmap(…, "document")`, and computes `input_sha256`. SQL computes:

```sql
setweight(to_tsvector('english', :a), 'A') ||  -- name, owner, name split on - _ .
setweight(to_tsvector('english', :b), 'B') ||  -- topics, organisation login
setweight(to_tsvector('english', :c), 'C') ||  -- description
setweight(to_tsvector('english', :d), 'D')     -- README sections kept by the M2 classifier, primary language
```

README input is the stored sanitised `readme_text` (≤ 32,000 characters) minus the
sections M2 drops (license, badges, changelog, contributors, sponsors, acknowledgements,
citation, table of contents). This keeps tsvectors far below PostgreSQL's 1 MB limit;
positions above 16,383 are clamped, which only affects cover density in long READMEs.

### 5.2 Refresh (`search refresh-lexical [--batch-size 200] [--limit N] [--all]`)

Runs under `held_advisory_lock(engine, "git_affinity.search.lexical", …)`. This is not
the ingestion lock, so refresh and ingestion do not exclude each other.

1. Work list (one statement): ids of eligible repositories with no document or a
   not-fresh document (§8), ordered by id; `--all` selects every eligible repository.
2. Per batch, one transaction (READ COMMITTED):
   a. One `SELECT` returns, for the batch ids, every field text input and the freshness
      key (`content_hash`, `full_name`, `organization_login`, `primary_language`,
      `license_spdx_id`) plus `array_agg` of topics from `repository_topics`. Because
      it is one statement, all values come from one snapshot of committed rows. Rows
      that are no longer eligible are skipped.
   b. Python builds texts and `input_sha256`.
   c. One `INSERT … ON CONFLICT (repository_id) DO UPDATE … WHERE` the stored
      `input_sha256`, versions or freshness key differ (unchanged rows are not
      rewritten). `guard.ensure()` is called before the write.
   d. Update the run's counters and `heartbeat_at`.
3. On `LockLostError` the run stops (the current batch either committed or rolled back)
   and the run is marked `failed` only if the guard still allows a final write; a rerun
   resumes because the work list is recomputed from freshness.

Concurrency with ingestion (R3.4): the refresh never uses `FOR UPDATE` and writes only
`repository_search_documents`. The FK check takes `FOR KEY SHARE` on the referenced
`repositories` row, which does not conflict with ingestion upserts that leave
`github_id` unchanged. If ingestion commits a change after step 2a, the stored
freshness key no longer matches, so the document is hidden by §8 until the next
refresh picks it up. A document is never served with a key that differs from the data
it was built from. Documents of repositories that become ineligible are kept and
excluded at query time.

### 5.3 Query parsing and scoring

`parse_lexical(text, mode)`:
- `normalised = apply_tokenmap(text, "query")`;
- `all`: `q = websearch_to_tsquery('english', :normalised)`;
- `any` (default): positive terms and quoted phrases joined with ` or ` →
  `websearch_to_tsquery('english', :any_text)`, then `&& websearch_to_tsquery(
  'english', :neg_text)` when the query has `-term`s; user `or` tokens are dropped.
- `q_all` (for the `all_terms` flag) is always the `all` form.

One statement; the `LEFT JOIN LATERAL` always returns the query node count, so a
stop-word-only query yields status `no_lexemes` without a second round trip:

```sql
WITH q AS (SELECT websearch_to_tsquery('english', :q_text) [&& …neg] AS q,
                  websearch_to_tsquery('english', :q_all_text)      AS q_all)
SELECT numnode(q.q) AS q_nodes, p.*
FROM q LEFT JOIN LATERAL (
  SELECT s.repository_id, s.score,
         s.document @@ q.q_all                         AS all_terms,
         ts_filter(s.document, '{a}') @@ q.q           AS hit_name,
         ts_filter(s.document, '{b}') @@ q.q           AS hit_topics_org,
         ts_filter(s.document, '{c}') @@ q.q           AS hit_description,
         ts_filter(s.document, '{d}') @@ q.q           AS hit_readme,
         <card columns from r and f>
  FROM (
    SELECT d.repository_id, d.document,
           ts_rank_cd('{0.1,0.2,0.4,1.0}', d.document, q.q, 33)::float8 AS score
    FROM repository_search_documents d
    JOIN repositories r ON r.github_id = d.repository_id
    WHERE d.document @@ q.q AND <lexical freshness §8> AND <filters §7> AND <keyset §11>
    ORDER BY score DESC, d.repository_id ASC
    LIMIT :limit) s
  JOIN repositories r ON r.github_id = s.repository_id
  LEFT JOIN repository_quality_features f ON f.repository_id = s.repository_id
  ) p ON true
ORDER BY p.score DESC, p.repository_id ASC
```

Note: `ts_filter` on a phrase query component can differ from the full-document match;
match reasons are explanatory only and do not affect ranking. Match reasons:
`lexical:name`, `lexical:topics_org`, `lexical:description`, `lexical:readme`,
`lexical:all_terms`. Ranking label: `ts_rank_cd:w=0.1,0.2,0.4,1.0:n=33`.

GIN evaluates `@@`; `ts_rank_cd` runs for every matching row before the sort, so cost
grows with match count (acceptable at ~10⁴ documents; the benchmark reports it).

Not BM25 (R3.7): no IDF (a match on `library` counts as much as one on `kafka`), no
term-frequency saturation, log-length normalisation not relative to the average
document length, no corpus statistics, scores not comparable across queries, and `any`
mode ranks partial matches without a principled penalty for missing terms (`all_terms`
is reported so callers can see it). A BM25 extension or precomputed IDF is a later
milestone.

## 6. Name sources

### 6.1 Normalisation and gating

`normalise_name(text)`: strip whitespace, `http(s)://(www.)github.com/`, trailing `.git`
and `/`; lower-case. No token map (R4.6).
- Identifier-like (exact-name): `^[a-z0-9._-]{1,100}(/[a-z0-9._-]{1,100})?$`.
- Name-like (fuzzy-name): ≤ 100 characters, ≤ 4 whitespace-separated words, characters
  in `[a-z0-9._/ -]`. `c++`, `c#` and natural-language sentences are not name-like, so
  the trigram `c++` = `c` artefact cannot occur.

### 6.2 Exact name

```sql
SELECT r.github_id,
       CASE WHEN lower(r.full_name) = :full THEN 1.0 ELSE 0.5 END::float8 AS score, <card>
FROM repositories r LEFT JOIN repository_quality_features f ON …
WHERE r.eligibility_status = 'eligible'
  AND (lower(r.full_name) = :full OR lower(r.name) = :bare) AND <filters> AND <keyset>
ORDER BY score DESC, r.github_id ASC LIMIT :limit
```
`owner/name`: `:full = input`, `:bare = name part`. Bare input: `:full = NULL`,
`:bare = input`. Reasons `exact_name:full_name` or `exact_name:name`. `full_name` is not
unique (renames), so several rows may match.

### 6.3 Fuzzy name

```sql
SELECT r.github_id,
       greatest(similarity(lower(r.name), :q), similarity(lower(r.full_name), :q))::float8 AS score, <card>
FROM repositories r LEFT JOIN repository_quality_features f ON …
WHERE r.eligibility_status = 'eligible'
  AND (lower(r.name) % :q OR lower(r.full_name) % :q) AND <filters> AND <keyset>
ORDER BY score DESC, r.github_id ASC LIMIT :limit
```
`pg_trgm.similarity_threshold` is set in the request's settings statement (§12); the
`%` operator uses it and the trigram GIN indexes. Reasons `fuzzy_name:name` or
`fuzzy_name:full_name` with the similarity. Exact matches also appear here (1.0);
sources are not de-duplicated against each other.

## 7. Filters

`SearchFilters` (pydantic, `extra="forbid"`, lists ≤ 50 items, ranges validated):
`languages`, `licenses`, `topics_any`, `topics_all`, `organizations` (logins,
case-insensitive, or ids), `stars_min/max`, `created_from/to`, `pushed_from/to`,
`ingestion_sources`, `quality: {bulk_created_burst, pushed_within_1d_of_creation,
shared_content, star_buckets, age_buckets, activity_buckets, has_description,
org_expanded, inferred_domains_any}`.

`compile_filters(filters, r) -> list[ColumnElement[bool]]` returns bind-parameterised
SQLAlchemy Core predicates on alias `r` (`repositories`): topics via `EXISTS` (any) and
`(SELECT count(DISTINCT topic) … ) = n` (all) on `repository_topics`; quality via
`EXISTS` on `repository_quality_features` with `feature_version = :fv`. The same
predicates go into every source's inner `WHERE`, before `ORDER BY … LIMIT`. Provenance
filters over `repository_discoveries` are deferred (R7.5).

## 8. Freshness predicates

- Lexical: `d.lexical_version = :lx AND d.tokenmap_version = :tm
  AND d.source_content_hash IS NOT DISTINCT FROM r.content_hash
  AND d.source_full_name = r.full_name AND d.source_org_login = r.organization_login
  AND d.source_language IS NOT DISTINCT FROM r.primary_language
  AND d.source_license IS NOT DISTINCT FROM r.license_spdx_id
  AND r.eligibility_status = 'eligible'`.
- Semantic (unchanged M2): `e.space_key = :space AND e.builder_version = :builder AND
  e.representation = 'profile' AND e.is_active AND d.is_current AND
  e.subject_kind = 'catalog' AND r.eligibility_status = 'eligible' AND
  r.content_hash IS NOT DISTINCT FROM d.source_content_hash`.
- Names: `r.eligibility_status = 'eligible'`.

## 9. Semantic source

```sql
SELECT s.repository_id, s.distance, 1.0 - s.distance AS score, <card> FROM (
  SELECT e.repository_id, (e.embedding <=> :q)::float8 AS distance
  FROM embedding_index_entries e
  JOIN embedding_documents d ON d.id = e.document_id
  JOIN repositories r ON r.github_id = e.repository_id
  WHERE <semantic freshness §8> AND <filters> AND <keyset on (distance, repository_id)>
  ORDER BY <order expression>, e.repository_id
  LIMIT :limit) s
JOIN repositories r … LEFT JOIN repository_quality_features f …
ORDER BY s.distance, s.repository_id
```

- `:q` is a bind parameter; space, builder and representation are bound with
  `plan_cache_mode = force_custom_plan` so the partial HNSW predicate matches (as in M2).
- HNSW paths order by `e.embedding <=> :q`. The exact path orders by
  `(e.embedding <=> :q) + 0`, which the HNSW index cannot serve, so no
  `enable_indexscan = off` is needed and the other sources' GIN and btree indexes stay
  usable in the same transaction. A test asserts via `EXPLAIN` that the exact plan has
  no HNSW index scan. If that test fails on some version, the fallback design is to run
  the semantic statement last, preceded by its own `set_config('enable_indexscan',
  'off', true)` (one extra statement).
- `hnsw_iterative_strict` settings: `hnsw.iterative_scan = strict_order`,
  `hnsw.ef_search = E = min(1000, max(SEARCH_HNSW_EF_SEARCH, depth))`,
  `hnsw.max_scan_tuples = SEARCH_HNSW_MAX_SCAN_TUPLES`, `depth = page offset + limit`.
- `hnsw_overfetch` (pgvector < 0.8.0, no filters, depth ≤ 1000): `ef_search = LIMIT =
  min(1000, depth × SEARCH_OVERFETCH_FACTOR)`; extra rows beyond the page are discarded
  (no filter runs after the limit because this path is used only without filters).
- Underfilled page (`rows < limit` on an HNSW path): with `fallback_exact=true`
  (default) the same statement is re-run with the exact order expression, served by
  `exact_fallback`. If exact also returns fewer rows, the population is exhausted and
  the page is not underfilled.
- Uniqueness relies on the M2 invariant (one active profile per repository and space;
  0 duplicates in `embed verify`). M3 adds no constraint (R1.4). Coverage reports the
  duplicate count; result assembly drops and logs any duplicate, and the page is then
  marked `underfilled` rather than refetched.

Capabilities (`capabilities.py`), one statement per process: `pg_extension` versions for
`vector` and `pg_trgm`, plus `pg_indexes` presence of the production HNSW index
(`hnsw_index_name(...)`), the search document GIN index and the trigram indexes. Missing
`pg_trgm` or trigram indexes → fuzzy status `unavailable`; missing search table →
lexical `unavailable`; missing HNSW index → semantic `exact`.

## 10. Result contract

```python
class SourceName(StrEnum): SEMANTIC, LEXICAL, EXACT_NAME, FUZZY_NAME
class SourceStatus(StrEnum):
    OK, NO_LEXEMES, NOT_NAME_LIKE, QUERY_NOT_CACHED, UNAVAILABLE, UNDERFILLED, DEPTH_LIMIT
class MatchReason(BaseModel): source: SourceName; field: str; detail: str | None; value: float | None
class SourceHit(BaseModel): repository_id: int; score: float; rank: int; match_reasons: list[MatchReason]
class SourcePage(BaseModel):
    source: SourceName; status: SourceStatus; served_by: str | None
    params: dict[str, object]   # mode, ef_search, max_scan_tuples, threshold, lexical_mode
    hits: list[SourceHit]; next_cursor: str | None; depth: int
    timing_ms: float; statements: int
class RepositoryCard(BaseModel):
    repository_id: int; full_name: str; html_url: str; description: str | None
    primary_language: str | None; license_spdx_id: str | None
    stargazers_count: int | None; forks_count: int | None; open_issues_count: int | None
    topics: list[str]; github_created_at: datetime | None; github_pushed_at: datetime | None
    ingestion_source: str; quality: dict[str, object] | None
    scores: dict[SourceName, float | None]; match_reasons: list[MatchReason]
class IndexMetadata(BaseModel):
    space_key; builder_version; representation; lexical_version; tokenmap_version
    tokenmap_sha256; lexical_rank; feature_version; vector_version; pg_trgm_version; as_of
class SearchResponse(BaseModel):
    query: str; normalised_query: str; filters: SearchFilters
    sources: dict[SourceName, SourcePage]; repositories: dict[int, RepositoryCard]
    ordered: list[int] | None          # order_by source only
    index: IndexMetadata; index_changed: bool
    query_embedding: QueryEmbeddingInfo  # cache_hit, cost_usd, statements
```

```python
SearchService.search(
    query: str, *, sources: set[SourceName] = ALL, filters: SearchFilters | None = None,
    limit: int = 20,                      # 1..100
    semantic_mode: Literal["auto", "exact", "hnsw"] = "auto", ef_search: int | None = None,
    fallback_exact: bool = True, lexical_mode: Literal["any", "all"] = "any",
    fuzzy_threshold: float = 0.3, order_by: SourceName | None = None,
    cursors: dict[SourceName, str] | None = None, cache_only: bool = False,
    strict_snapshot: bool = False,
) -> SearchResponse
```

Cards come from the source statements' joined columns (no extra query); topics are
aggregated in the same statements.

## 11. Pagination

- Cursor = base64url(JSON `{v:1, source, after:[key_text, repository_id], depth,
  request_sha256, as_of}`). `request_sha256` covers the normalised query, filters,
  source parameters and index metadata (except `as_of`). Mismatch →
  `InvalidCursorError`. Cursors are validated and bounded, not signed (no authorisation
  depends on them).
- Keyset predicates: lexical and names `(score < :s OR (score = :s AND id > :id))`;
  semantic `(distance > :d OR (distance = :d AND id > :id))`. Keys are float8 computed in
  SQL and carried as PostgreSQL's shortest exact text form, so equality is exact.
- `SEARCH_MAX_PAGE_DEPTH = 500`; beyond it status `depth_limit`.
- `as_of` = SHA-256 of (id of the latest completed `search_refresh_runs` row; count,
  `max(created_at)` and `max(deactivated_at)` of production index entries). Computed by
  scalar subqueries in the first source statement (no extra round trip). It does not
  track ingestion edits to `repositories`; that is covered by the changing-catalogue
  limitation (R10.5).

## 12. Round-trip budget

1. `get_query_vectors` (only if semantic is requested; one statement).
2. One transaction: at most one settings statement
   `SELECT set_config('plan_cache_mode','force_custom_plan',true), set_config(
   'hnsw.iterative_scan',:it,true), set_config('hnsw.ef_search',:ef,true),
   set_config('hnsw.max_scan_tuples',:mst,true), set_config(
   'pg_trgm.similarity_threshold',:thr,true)` (only the needed pairs, bind
   parameters); one statement per executed source; at most one `exact_fallback`
   statement.

Measured revision (M3.md §5, 2026-12-08): the HNSW paths add one `set_config(
'enable_seqscan','off'), set_config('enable_sort','off')` statement immediately before
the semantic statement (plus a reset before an exact fallback), and lexical runs last
after one `set_config` of `enable_seqscan=off, enable_indexscan=off, enable_sort=on`.
Without these the production planner served HNSW requests with an exact bitmap scan +
sort and never used the lexical GIN index. Execution order: exact name, fuzzy name,
semantic, lexical.

Sources that need no SQL (`not_name_like`, `query_not_cached`, `unavailable`) issue
none. Cache misses (not `cache_only`) go through the M2 path (run row, reservation,
provider call, settlement, request log, `put_query_vectors`, run update) and are counted
in `query_embedding.statements`. Tests attach a `before_cursor_execute` listener and
assert the counts for each source combination, cache hit and miss, and fallback.

## 13. Coverage (`search coverage [--json]`)

One statement per source:
- Lexical: eligible; with document; fresh; not fresh by reason (`missing`,
  `content_hash`, `metadata_drift`, `old_lexical_version`, `old_tokenmap_version`).
- Semantic: eligible; with an active production profile; fresh; not fresh by reason
  (`missing`, `inactive_only`, `document_not_current`, `content_hash`); diagnostics:
  duplicate active profiles, and `profile_title_drift` (profile `title` ≠ current
  `full_name`, the M2 gap of R8.3; such profiles are still served under M2 rules).
- Intersection of the two fresh populations; the evaluation population (intersection ∩
  manifest `prod-20261208`); sizes and SHA-256 of sorted ids.

## 14. ANN recall (`search ann-recall`)

For each query in the fixed set (unfiltered and filtered variants) over the evaluation
population (an `EXISTS` on `embedding_subsets` for the manifest is part of the filter
for both runs), run semantic `exact` and `hnsw_iterative_strict` with identical SQL
apart from the order expression and settings, K ∈ {10, 50}, `ef_search` ∈ {40, 100,
200}, `fallback_exact=false`. Recall@K = |HNSW top-K ∩ exact top-K| / |exact top-K| over
repository ids (queries with an empty exact result are skipped and counted). Report mean,
minimum, queries below 1.0, underfilled pages, serving path and per-mode latency. This
replaces the M2 `hnsw_recall` subset assertion.

## 15. Benchmarks (`search bench`)

- Query set `eval_data/search-bench-v1.json` (versioned, hashed): technical-token
  queries (C++, C#, .NET, Node.js, Next.js, CI/CD, K8s), owner/name and bare names,
  typos, the M2 smoke and discovery queries, and filtered variants (language, topic,
  stars, pushed range, quality flag).
- Query vectors: `search bench` runs `cache_only`. `search bench --check-cache` reports
  missing vectors and their estimated cost. Embedding them is one budgeted batch through
  the ledger and needs approval (task N3).
- Per source × mode: cold = first execution on a new connection; warm = repeats; client
  time = wall time around `execute`. A separate pass runs `EXPLAIN (ANALYZE, BUFFERS,
  FORMAT JSON)` for server time and buffers. p50/p95/p99 via M2 `percentile`; fewer than
  100 samples → `low_confidence`. Output `reports/m3-bench-<host>-<ts>.json` with git
  commit, host class, extension versions and index metadata.

## 16. `similar_to(repository_id)` (defined, not implemented)

Load the repository's fresh production profile vector (§8 semantic predicate); if none,
status `not_indexed`. Run the §9 statement with that vector as a bind parameter, plus
`e.repository_id <> :rid`, with the same filters, ordering, pagination and contract
(source `similar`). Two statements, because a vector taken from a joined row caused a
sequential scan (§2.3). No new vectors and no change to profile semantics.

## 17. Configuration (`Settings`)

```
SEARCH_DEFAULT_LIMIT=20       (1..100)   SEARCH_MAX_PAGE_DEPTH=500     (1..1000)
SEARCH_SEMANTIC_MODE=auto                SEARCH_HNSW_EF_SEARCH=40      (1..1000)
SEARCH_HNSW_MAX_SCAN_TUPLES=20000 (1000..1000000)
SEARCH_OVERFETCH_FACTOR=4     (1..10)    SEARCH_FALLBACK_EXACT=true
SEARCH_LEXICAL_MODE=any                  SEARCH_FUZZY_THRESHOLD=0.3    (0.1..1.0)
SEARCH_REFRESH_BATCH_SIZE=200 (1..1000)  SEARCH_CACHE_ONLY=false
```
Constants: `LEXICAL_VERSION = "lx1"`, `TOKENMAP_VERSION = "tokenmap-v1"`, production
space, builder and representation, evaluation manifest `prod-20261208`.

## 18. Testing

Unit (no database): token map goldens per rule and side, boundaries (`example.net`,
`asp.net`, `c++17`, `json-cpp`, `src/main/java`, `and/or`, URLs with `.git` and
subpaths), pinned rule hash; lexical parsing (`any`/`all`, quotes, `-term`, `or`); name
normalisation and gating; filter validation and compilation (rendered SQL has bind
parameters only); cursor round trip, tampering and mismatch; path-selection matrix
(pgvector 0.7.4 / 0.8.0 / 0.8.7 × filters × depth × index present); result assembly
(dedupe, ordering ties, null per-source scores).

Integration (local PostgreSQL 17 + pgvector, `git_affinity_test`, deterministic
synthetic 768-dim vectors, no provider calls):
- 0004 up/down on top of 0003; `pg_trgm` present; indexes exist; M2 tables unchanged;
- lexical: every alias pair for C++, C#, .NET, Node.js, Next.js, CI/CD, K8s and
  owner/repository matches; `C` ≠ C++/C#; `net` ≠ .NET; stop-word query → `no_lexemes`;
  `any` vs `all`; a name hit outranks a README hit;
- exact-name (case, URL, `.git`, bare name, duplicate full names after rename) and
  fuzzy-name (the §2.4 typo table at 0.3 and the same short typos found at a lower
  override threshold; `c++` not name-like);
- filters before the limit: a filter excluding the top N unfiltered hits still returns
  `limit` hits, for every source and filter type, including `topics_all` and quality
  filters with feature version;
- freshness: every lexical staleness reason and every semantic one excluded on exact
  and HNSW paths; ineligible excluded everywhere;
- concurrent change: update a repository between refresh step 2a and query → document
  hidden; next refresh rebuilds it;
- uniqueness per source; equal scores ordered by id; keyset pages concatenate to the
  exact result without repeats or gaps on an unchanged catalogue; cursor rejected after
  a filter change; `index_changed` after a refresh between pages; depth limit;
- iterative-scan path on 0.8.7; simulated old versions via the capability object;
  underfilled → `exact_fallback`; exact plan has no HNSW scan (`EXPLAIN`);
- round-trip counts (§12); capability detection once per process;
- refresh: idempotent (second run writes 0 rows), resumable after a failed batch,
  token-map version bump invalidates all documents, lock loss stops the run;
- coverage on a fixture with every staleness reason and a renamed profile;
- ANN recall harness on a fixture (identical populations, repository-id recall).

No new live tests. Benchmarks run manually: local first, Neon after approval.

## 19. Risks

- Lexical quality is limited by `ts_rank_cd` (§5.3); M3 reports it rather than fixing
  it.
- `any` mode on long natural-language queries can match many documents; `ts_rank_cd`
  cost grows with matches. The benchmark measures this at ~5,000 documents.
- Profile title drift (R8.3) stays until the M2 follow-up.

## 20. Decisions for approval (resolved open questions)

| # | Question | Proposed default | Alternative not chosen |
|---|---|---|---|
| D1 | Query-side token emission | Canonical only on queries; canonical + safe original in documents (§4.3) | Originals on both sides (breaks `all` mode) |
| D2 | Where name search reads | Expression and trigram indexes on `repositories`; never stale | Names in search documents (depends on refresh) |
| D3 | Unique active-profile index | Not added; 0004 touches no M2 table; coverage reports duplicates | Partial unique index on `embedding_index_entries` |
| D4 | M2 profile freshness gap | Lexical key includes full name, org login, language, license; profile gap recorded as M2 follow-up, reported as `profile_title_drift` | Change M2 freshness (re-embeds renamed repositories) |
| D5 | Token map v1 scope | Only the listed terms and their topic/name spellings (§4.1); the rest in v2 | Generic `*.js` and language abbreviations now |
| D6 | Default lexical mode | `any`, with `all` available and `all_terms` reported | `all` |
| D7 | Provenance filters | Deferred | Filters over `repository_discoveries` in M3 |
| D8 | Fuzzy threshold | 0.3 with per-request override; typo behaviour pinned by test (§2.4) | 0.25 default (more noise) |
| D9 | Underfilled HNSW pages | Re-run exact once (`exact_fallback`), path recorded | Mark `underfilled` only |
| D10 | Name sources and token map | No token map on names; fuzzy only for name-like queries | Token-mapped fuzzy queries against raw names (inconsistent) |
| D11 | Exact semantic mode | Non-indexable order expression, no planner settings | `enable_indexscan = off` (would disable GIN for lexical in the same transaction) |
| D12 | Refresh vs ingestion | Safe concurrently (§5.2); planned Neon run after Stage 4 | Block on the ingestion lock |
