# M3: Search Engine (Design)

## 1. Scope and dependencies

- Reuses: M2 production profile index (`gemini-embedding-2:768:f1`, `v1`, `profile`),
  `query_cache` (`get_query_vectors` / `put_query_vectors`), spend ledger and provider
  path (`eval.harness.embed_queries`), `repository_quality_features` (`f1`), the M2
  README section classifier (`documents/sections.py`), `percentile`.
- Depends on Workstream A: migration `0003_discovery_provenance` and the shared
  `HeldLock` (M1.1). Order: A merges to `main` → `m3-search` rebases → 0004 is written
  with `down_revision = "0003_discovery_provenance"` → tested locally → applied to Neon
  only after Stage 4 ingestion finishes (0004 builds indexes on `repositories`, which
  blocks writes to that table while they build) and after approval.
- New package `src/git_affinity/search/`: `tokenmap.py`, `lexical.py` (document builder
  and refresh), `query.py` (query parsing), `filters.py`, `sources.py` (SQL per source),
  `capabilities.py`, `cursor.py`, `service.py`, `coverage.py`, `ann.py`, `bench.py`;
  `db/search_store.py`; `db/search_models.py`; CLI `cli/m3.py` (`search` group).

## 2. Measured PostgreSQL facts (local, 2026-12-08)

Local container `pgvector/pgvector:pg17`: PostgreSQL 17.12, `vector` 0.8.7 installed,
`pg_trgm` 1.6 available and trusted (not installed), `unaccent` 1.1 and
`fuzzystrmatch` 1.2 available, `default_text_search_config = pg_catalog.english`. Neon
reported pgvector 0.8.7 earlier; `pg_trgm` availability on Neon must be checked
read-only before 0004 is applied (task 1).

### 2.1 Default parser on technical terms (`ts_debug`, `to_tsvector`, `websearch_to_tsquery`)

| Input | Parser tokens | `english` tsvector | Consequence |
|---|---|---|---|
| `C++` | asciiword `C`, blank `+`, blank `+` | `'c'` | C++ = C |
| `C#` | asciiword `C`, blank `#` | `'c'` | C# = C = C++ |
| `F#` | asciiword `F`, blank `#` | `'f'` | |
| `.NET` | blank `.`, asciiword `NET` | `'net'` | matches the word "net" |
| `ASP.NET Core` | host `ASP.NET`, `Core` | `'asp.net' 'core'` | |
| `Node.js` | host `Node.js` | `'node.js'` | query `node` does not match; `nodejs` stems to `'nodej'` and does not match |
| `Next.js` | host | `'next.js'` | same as Node.js |
| `CI/CD` | file `CI/CD` | `'ci/cd'` | query `ci` or `cicd` does not match |
| `K8s` | numword | `'k8s'` | query `kubernetes` (`'kubernet'`) does not match |
| `livekit/agents` | file `livekit/agents` | `'livekit/agents'` | query `livekit` or `agents` does not match |
| `https://github.com/livekit/agents` | url, host, url_path | `'github.com'`, `'github.com/livekit/agents'`, `'/livekit/agents'` | owner and name are not separate lexemes |
| `docker-compose` | hyphenated word + parts | `'docker-compos' 'docker' 'compos'` | works on both sides (phrase query) |
| `x86_64` | `x86`, `64` | | |
| `IT security` | | query `'secur'` | `it` is a stop word |
| `the` | | empty query (NOTICE "only stop words") | lexical source must handle empty queries |

Measured matches: `'C++ library' @@ 'C'` → true; `'C# library' @@ 'C++'` → true;
`'.NET runtime' @@ 'net'` → true; `'Built with Node.js' @@ 'node'` → false;
`'ci/cd pipeline' @@ 'ci'` → false; `'livekit/agents' @@ 'livekit'` → false.

`websearch_to_tsquery` binds AND tighter than `or`: `'rust nodejs or node.js cli'` →
`('rust' & 'nodej') | ('node.js' & 'cli')`. Expanding a query term to "canonical or
original" in place therefore changes the query's meaning; this is why the query side
emits canonical forms only (§4.3).

### 2.2 `ts_rank_cd` normalisation (same match, query `kafka connector`)

| Document | flags 0 | 1 | 2 | 32 | 1\|32 |
|---|---|---|---|---|---|
| name only (weight A) | 1.0 | 0.910 | 0.5 | 0.5 | 0.477 |
| name + 900-word README (D) | 1.0 | 0.151 | 0.0013 | 0.5 | 0.131 |
| README only (D) | 0.1 | 0.091 | 0.05 | 0.091 | 0.083 |

Flag 2 (divide by length) all but removes long READMEs; flag 1 (log length) is milder.
M3 uses `1|32` (§5.3).

### 2.3 pgvector settings

- `hnsw.iterative_scan` (enum `off|relaxed_order|strict_order`, default `off`),
  `hnsw.max_scan_tuples` (20000), `hnsw.scan_mem_multiplier` (1), `hnsw.ef_search` (40)
  exist in 0.8.7. They are registered only after the `vector` library loads in a
  session: `SHOW hnsw.iterative_scan` fails on a fresh connection, while
  `set_config('hnsw.iterative_scan', …)` is accepted as a placeholder before load and
  validated at load. On a pgvector < 0.8.0 the placeholder would be accepted and silently
  ignored, so detection uses `pg_extension.extversion`, never the success of `SET`.
- Synthetic test (TEMP table, 5,000 random 32-dim vectors, partial HNSW m=16,
  ef_construction=64, filter keeping 2% of rows, `ef_search=40`):

  | Setting | Requested | Returned |
  |---|---|---|
  | `iterative_scan=off`, filter 2% | 50 | 2 |
  | `strict_order`, filter 2% | 50 | 50 |
  | `relaxed_order`, filter 2% | 50 | 50 |
  | `strict_order`, `max_scan_tuples=500`, filter 2% | 50 | 14 |
  | `iterative_scan=off`, no filter, `LIMIT 100` | 100 | **40** (capped by ef_search) |
  | `strict_order`, no filter, `LIMIT 100` | 100 | 100 |

- `ORDER BY embedding <=> $q, id LIMIT n` uses the HNSW index followed by an
  Incremental Sort on PostgreSQL 17 / pgvector 0.8.7, so the `repository_id`
  tie-break does not prevent an index scan (the M2 `_search_sql` comment assumed it
  would). The query vector must be a parameter or literal: a vector taken from a joined
  row or CTE produced a sequential scan.
- `pg_trgm` (in a rolled-back transaction): `similarity('livekit/agents','agents')` 0.467,
  `word_similarity` 1.0; `'agents'` vs typo `'agnets'` 0.273 (below the 0.3 default);
  `'kafka-connect-ai'` vs `'kafka connect'` 0.824; `'python-sdks'` vs `'python sdk'`
  0.769; `'c'` vs `'c++'` 1.0 (trigrams ignore `+`, so the token map is applied to
  fuzzy queries too). Defaults: `similarity_threshold` 0.3, `word_similarity_threshold` 0.6.

## 3. Schema (Alembic `0004_search_index`, additive)

```sql
CREATE EXTENSION IF NOT EXISTS pg_trgm;

repository_search_documents(
  repository_id        BIGINT PRIMARY KEY REFERENCES repositories(github_id) ON DELETE CASCADE,
  lexical_version      TEXT NOT NULL,          -- 'lx1'
  tokenmap_version     TEXT NOT NULL,          -- 'tokenmap-v1'
  source_content_hash  CHAR(64) NULL,          -- repositories.content_hash at build time
  source_full_name     TEXT NOT NULL,          -- content_hash does not cover these three
  source_language      TEXT NULL,
  source_license       TEXT NULL,
  input_sha256         CHAR(64) NOT NULL,      -- sha256 of the normalised weighted field texts
  document             TSVECTOR NOT NULL,
  lexeme_count         INT NOT NULL,
  built_at             TIMESTAMPTZ NOT NULL DEFAULT now(),
  refresh_run_id       UUID NULL)
CREATE INDEX ix_rsd_document ON repository_search_documents USING gin (document);
CREATE INDEX ix_rsd_versions ON repository_search_documents (lexical_version, tokenmap_version);

-- name sources read repositories directly (fresh by construction)
CREATE INDEX ix_repositories_name_lower ON repositories (lower(name));
CREATE INDEX ix_repositories_name_trgm ON repositories USING gin (lower(name) gin_trgm_ops);
CREATE INDEX ix_repositories_full_name_trgm ON repositories USING gin (lower(full_name) gin_trgm_ops);
-- ix_repositories_full_name_lower (btree lower(full_name)) already exists (0001)

-- optional (Q3): enforce the M2 invariant "one active profile per repository"
CREATE UNIQUE INDEX ux_eie_active_profile ON embedding_index_entries
  (space_key, builder_version, repository_id)
  WHERE is_active AND representation = 'profile' AND subject_kind = 'catalog';

search_refresh_runs(id UUID PK, lexical_version, tokenmap_version, status, counters JSONB,
  git_commit, started_at, completed_at, heartbeat_at)
```

`content_hash` (M1 `compute_content_hash`) covers description, topics and README only.
A rename or a language/license change does not change it, so the search document also
stores `source_full_name`, `source_language` and `source_license` and the freshness rule
compares them. The M2 profile text contains the same fields and has the same gap (Q4);
M3 does not change M2.

## 4. Token map `tokenmap-v1`

### 4.1 Rules

Ordered, case-insensitive rules, matched on token boundaries: the left boundary is the
start of text, whitespace or one of `([{"'<,;:!?`; the right boundary is the end of text,
whitespace or one of `)]}"'>,;:!?.` followed by a boundary. `.net` additionally requires a
left boundary that is not a letter or digit, so `example.net` stays a host.

| # | Aliases | Canonical | Keep original (documents) |
|---|---|---|---|
| 1 | `c++`, `cpp`, `cxx` | `cplusplus` | no (`c++` → `c`) |
| 2 | `c#`, `c-sharp`, `csharp` | `csharp` | no |
| 3 | `f#`, `fsharp` | `fsharp` | no |
| 4 | `asp.net` | `aspnet dotnet` | yes |
| 5 | `.net`, `dotnet` | `dotnet` | no (`.net` → `net`) |
| 6 | `node.js`, `nodejs`, `node-js` | `nodejs` | yes (`node.js`) |
| 7 | `next.js`, `nextjs` | `nextjs` | yes |
| 8 | `vue.js`, `nuxt.js`, `three.js`, `express.js`, `nest.js`, `d3.js`, `react.js` (and the bare `…js` forms) | `vuejs`, `nuxtjs`, … | yes |
| 9 | `ci/cd`, `ci-cd`, `cicd` | `cicd` | no |
| 10 | `k8s`, `kubernetes` | `kubernetes` | yes (`k8s`) |
| 11 | `https?://(www.)?github.com/{o}/{r}` | `{o} {r}` | yes (URL) |
| 12 | `{o}/{r}` (`[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9._-]+`, after rules 1–11) | `{o} {r}` | no |

`go`/`golang`, `py`/`python`, `js`/`javascript`, `ts`/`typescript` and a generic `*.js`
rule are not in v1 (Q5).

### 4.2 Function

`apply_tokenmap(text, side: Literal["document", "query"]) -> str` performs one
left-to-right pass with a single compiled alternation regex built from the rule table
(longest alias first). Replaced text is not rescanned. Both sides use the same rules and
matcher; `side` only controls whether keep-original surface forms are appended (document
side). `TOKENMAP_VERSION = "tokenmap-v1"` and `TOKENMAP_SHA256` (hash of the canonical
JSON rule table) are constants; a unit test pins the hash.

### 4.3 Why the query side emits canonical forms only

With original forms kept on both sides, the query `Node.js` would become
`nodejs node.js` → `'nodej' & 'node.js'`, and a document that wrote `NodeJS` (lexemes
`'nodej'` only) would not match. Rewriting in place as `nodejs or node.js` changes the
precedence of the whole query (§2.1). Documents therefore carry canonical + safe
original; queries carry canonical, so any alias in a query matches any alias in a
document.

## 5. Lexical source

### 5.1 Document build (`lx1`)

Python builds four field texts per eligible repository, applies
`apply_tokenmap(…, "document")`, hashes them (`input_sha256`), and SQL computes:

```sql
setweight(to_tsvector('english', :a), 'A') ||   -- name, full_name parts (owner/name split)
setweight(to_tsvector('english', :b), 'B') ||   -- topics (hyphens kept), organisation login
setweight(to_tsvector('english', :c), 'C') ||   -- description
setweight(to_tsvector('english', :d), 'D')      -- README sections kept by the M2 classifier, primary language
```

README input is the stored, sanitised `readme_text` (≤ 32,000 characters from M1), with
the M2 dropped sections (license, badges, changelog, contributors, sponsors,
acknowledgements, citation, table of contents) removed. This keeps tsvectors far below
PostgreSQL's 1 MB limit; positions above 16,383 are clamped by PostgreSQL, which only
affects cover density inside very long READMEs.

### 5.2 Refresh

`search refresh-lexical [--batch-size 200] [--limit N] [--all]` under
`HeldLock("git_affinity.search.lexical")`:
1. Select the work list (one statement): eligible repositories with no document or a
   not-fresh document (`--all` rebuilds every eligible repository).
2. Per batch (one transaction): load the batch's source fields and topics, build texts in
   Python, `INSERT … ON CONFLICT (repository_id) DO UPDATE … WHERE
   repository_search_documents.input_sha256 IS DISTINCT FROM EXCLUDED.input_sha256 OR
   versions differ OR source fields differ` (unchanged rows are not rewritten).
3. Heartbeat the run row each batch; on `HeldLock` loss, stop after the current batch
   and mark the run `failed` (batches are idempotent; rerun resumes).
Documents of repositories that become ineligible are kept and excluded at query time
(additive; no deletes).

### 5.3 Query and scoring

`parse_query(text)` → `normalised = apply_tokenmap(text, "query")`, then
- mode `all`: `q = websearch_to_tsquery('english', :normalised)`;
- mode `any` (default, Q6): positive terms (quoted phrases kept as phrases, `-term` and
  `or` dropped) joined with ` or `, then `websearch_to_tsquery`.

```sql
WITH q AS (SELECT websearch_to_tsquery('english', :qtext) AS q,
                  websearch_to_tsquery('english', :qtext_all) AS q_all)
SELECT s.repository_id, s.score, s.all_terms, <metadata columns>,
       -- matched lexemes per weight class, computed only for the page rows
       ARRAY(SELECT l FROM unnest(tsvector_to_array(ts_filter(d.document, '{a}'))) l
             WHERE l = ANY(:qlexemes)) AS hit_a, … hit_b, hit_c, hit_d,
       numnode((SELECT q FROM q)) AS q_nodes
FROM (
  SELECT d.repository_id,
         ts_rank_cd('{0.1,0.2,0.4,1.0}', d.document, q.q, 33)::float8 AS score,
         d.document @@ q.q_all                                      AS all_terms
  FROM repository_search_documents d CROSS JOIN q
  JOIN repositories r ON r.github_id = d.repository_id
  WHERE d.document @@ q.q AND <freshness §8> AND <filters §7> AND <keyset §9>
  ORDER BY score DESC, d.repository_id ASC
  LIMIT :limit) s
JOIN repository_search_documents d ON d.repository_id = s.repository_id
JOIN repositories r ON … LEFT JOIN repository_quality_features f ON …
ORDER BY s.score DESC, s.repository_id ASC
```

`:qlexemes` are the query's positive lexemes, computed in the same statement from
`tsvector_to_array(to_tsvector('english', :qtext))`. Empty queries (`q_nodes = 0`,
stop words only) return status `no_lexemes` (a one-row `LEFT JOIN LATERAL` sentinel
carries `q_nodes` when there are no hits). Match reasons: `lexical:name`,
`lexical:topics_org`, `lexical:description`, `lexical:readme` with matched lexemes, and
`lexical:all_terms`.

Score: weights and flags are recorded as `lexical_rank = "ts_rank_cd:w=0.1,0.2,0.4,1.0:n=33"`.
GIN filters on `@@`; `ts_rank_cd` is computed for every matching row before sorting, so
cost grows with the number of matches (fine at ~10⁴ documents; benchmark reports it).

Not BM25: no IDF (a match on `library` counts as much as a match on `kafka`), no
term-frequency saturation, log-length normalisation not relative to the average
document length, no corpus statistics, and scores are not comparable between queries.
`any` mode also ranks partial matches without a principled penalty for missing terms.
These are reasons to revisit lexical scoring (for example a BM25 extension or
precomputed IDF) in a later milestone.

## 6. Name sources

### 6.1 Exact name

```sql
SELECT r.github_id, CASE WHEN lower(r.full_name) = :full THEN 1.0 ELSE 0.5 END AS score, …
FROM repositories r
WHERE r.eligibility_status = 'eligible'
  AND (lower(r.full_name) = :full OR lower(r.name) = :bare) AND <filters> AND <keyset>
ORDER BY score DESC, r.github_id ASC LIMIT :limit
```
For `owner/name` input: `:full = lower(input)`, `:bare = lower(name part)`. For bare
input: `:full = NULL`, `:bare = lower(input)`. Reasons: `exact_name:full_name` or
`exact_name:name`. `full_name` is not unique (renames), so several rows may match.

### 6.2 Fuzzy name

```sql
-- the threshold is part of the single SET LOCAL statement of §9 (validated float)
SET LOCAL pg_trgm.similarity_threshold = <threshold>;
SELECT r.github_id, greatest(similarity(lower(r.name), :q), similarity(lower(r.full_name), :q))::float8 AS score, …
WHERE r.eligibility_status = 'eligible'
  AND (lower(r.name) % :q OR lower(r.full_name) % :q) AND <filters> AND <keyset>
ORDER BY score DESC, r.github_id ASC LIMIT :limit
```
`:q = lower(apply_tokenmap(stripped, "query"))`. Reasons: `fuzzy_name:name` or
`fuzzy_name:full_name` with the similarity. Exact matches also appear here (similarity
1.0); sources are not deduplicated against each other.

### 6.3 Name-like queries

Name-like: after stripping, matches `^[A-Za-z0-9._-]{1,100}(/[A-Za-z0-9._-]{1,100})?$`.
Exact-name runs only for name-like queries; fuzzy-name runs for any query of ≤ 100
characters.

## 7. Filters

`SearchFilters` (pydantic, `extra="forbid"`, list fields ≤ 50 items, ranges validated):
`languages`, `licenses`, `topics_any`, `topics_all`, `organizations` (logins,
case-insensitive, or ids), `stars_min/max`, `created_from/to`, `pushed_from/to`,
`ingestion_sources`, `quality: {bulk_created_burst, pushed_within_1d_of_creation,
shared_content, star_buckets, age_buckets, activity_buckets, has_description,
org_expanded, inferred_domains_any}`.

`compile_filters(filters, repo_alias) -> list[ColumnElement]` produces bind-parameterised
SQLAlchemy Core predicates on `repositories` (topics via `EXISTS` / `GROUP BY … HAVING
count(DISTINCT topic) = n` subqueries on `repository_topics`; quality via `EXISTS` on
`repository_quality_features` with `feature_version = :fv`). The same predicates are
inserted into every source's inner `WHERE`, before `ORDER BY … LIMIT`. Discovery
provenance filters from 0003 are deferred until Workstream A's tables are merged (Q7).

## 8. Freshness predicates

- Lexical: `d.lexical_version = :lx AND d.tokenmap_version = :tm AND
  d.source_content_hash IS NOT DISTINCT FROM r.content_hash AND d.source_full_name =
  r.full_name AND d.source_language IS NOT DISTINCT FROM r.primary_language AND
  d.source_license IS NOT DISTINCT FROM r.license_spdx_id AND r.eligibility_status = 'eligible'`.
- Semantic: the M2 predicate (`e.space_key`, `e.builder_version`, `e.representation`,
  `e.is_active`, `d.is_current`, `e.subject_kind = 'catalog'`, eligible,
  `r.content_hash IS NOT DISTINCT FROM d.source_content_hash`).
- Names: `r.eligibility_status = 'eligible'`.

## 9. Semantic source

```sql
SELECT s.repository_id, s.score, <metadata> FROM (
  SELECT e.repository_id, 1.0 - (e.embedding <=> :q) AS score, e.embedding <=> :q AS distance
  FROM embedding_index_entries e
  JOIN embedding_documents d ON d.id = e.document_id
  JOIN repositories r ON r.github_id = e.repository_id
  WHERE <semantic freshness §8> AND <filters> AND <keyset on (distance, repository_id)>
  ORDER BY e.embedding <=> :q, e.repository_id
  LIMIT :limit) s
JOIN … ORDER BY s.distance, s.repository_id
```
The vector is a bind parameter; space/builder/representation are bound with
`plan_cache_mode = force_custom_plan` so the partial HNSW predicate matches (as in M2).
The keyset uses `distance` (float8 from SQL, carried exactly in the cursor). Uniqueness
relies on the M2 invariant (one active profile per repository and space), verified by
`embed verify` (0 duplicates on Neon) and optionally enforced by `ux_eie_active_profile`
(Q3); result assembly also drops and logs any duplicate repository.

Settings, sent as one statement at the start of the search transaction (values are
validated integers and enum members, so they are inlined):
- `exact`: `SET LOCAL enable_indexscan = off; SET LOCAL enable_bitmapscan = off`.
- `hnsw_iterative_strict`: `SET LOCAL plan_cache_mode = force_custom_plan;
  SET LOCAL hnsw.iterative_scan = strict_order; SET LOCAL hnsw.ef_search = E;
  SET LOCAL hnsw.max_scan_tuples = T` with `E = min(1000, max(ef_search, depth))`,
  `T = SEARCH_HNSW_MAX_SCAN_TUPLES` (default 20000), `depth = page depth + limit`.
- `hnsw_overfetch` (pgvector < 0.8.0, no filters, depth ≤ 1000): `ef_search = LIMIT =
  min(1000, depth × SEARCH_OVERFETCH_FACTOR)`, rows trimmed to the page in Python (no
  filter is applied after the limit because this path is used only without filters).
- `exact` is chosen in `auto` when pgvector < 0.8.0 and filters are set, or when the
  production HNSW index is missing.
- Underfilled HNSW page (`rows < limit`): with `fallback_exact=true` (default for
  filtered queries) the source re-runs `exact` once (one extra statement, recorded as
  `exact_fallback`); otherwise the page is marked `underfilled`.

Capabilities (`capabilities.py`), detected once per process in one statement:
`SELECT extname, extversion FROM pg_extension WHERE extname IN ('vector','pg_trgm')`
joined with `pg_indexes` for the production HNSW index name (`hnsw_index_name(...)`),
`ix_rsd_document` and the trigram indexes. Missing `pg_trgm` disables the fuzzy source
(status `unavailable`); a missing search table disables lexical.

## 10. Result contract

```python
class SourceName(StrEnum): SEMANTIC, LEXICAL, EXACT_NAME, FUZZY_NAME
class SourceStatus(StrEnum): OK, NO_LEXEMES, NOT_NAME_LIKE, QUERY_NOT_CACHED, UNAVAILABLE, UNDERFILLED
class SourceHit(BaseModel): repository_id: int; score: float; rank: int; match_reasons: list[MatchReason]
class MatchReason(BaseModel): source: SourceName; field: str; detail: str | None; value: float | None
class SourcePage(BaseModel):
    source; status; served_by: str; params: dict  # ef_search, max_scan_tuples, mode, threshold
    hits: list[SourceHit]; next_cursor: str | None; depth: int; timing_ms: float; statements: int
class RepositoryCard(BaseModel):
    repository_id; full_name; html_url; description; primary_language; license_spdx_id;
    stargazers_count; forks_count; open_issues_count; topics; github_created_at;
    github_pushed_at; ingestion_source; quality: dict | None
    scores: dict[SourceName, float | None]; match_reasons: list[MatchReason]
class IndexMetadata(BaseModel):
    space_key; builder_version; representation; lexical_version; tokenmap_version;
    tokenmap_sha256; lexical_rank; feature_version; vector_version; pg_trgm_version; as_of
class SearchResponse(BaseModel):
    query; normalised_query; filters; sources: dict[SourceName, SourcePage];
    repositories: dict[int, RepositoryCard]; ordered: list[int] | None  # order_by source
    index: IndexMetadata; index_changed: bool; query_embedding: {cache_hit, cost_usd}
```

`SearchService.search(query, *, sources, filters, limit (1..100, default 20),
semantic_mode, ef_search, lexical_mode, fuzzy_threshold, order_by, cursors,
cache_only, strict_snapshot) -> SearchResponse`.

## 11. Pagination

- Cursor = base64url(JSON `{v:1, source, after:[score_or_distance_text, repository_id],
  depth, request_sha256, as_of}`); `request_sha256` covers normalised query, filters,
  source mode/params and index metadata. Mismatch → `InvalidCursorError`. Cursors are not
  signed (no authorisation depends on them); they are validated and bounded.
- Keyset predicates: lexical/names `(score < :s OR (score = :s AND id > :id))`; semantic
  `(distance > :d OR (distance = :d AND id > :id))`. Scores are float8 computed in SQL;
  the cursor carries PostgreSQL's shortest exact text form, so equality is exact.
- `SEARCH_MAX_PAGE_DEPTH` (default 500): later pages are refused with status
  `depth_limit`.
- `as_of` = hash of (`max(built_at)` and count of fresh lexical documents, `max(created_at,
  deactivated_at)` and count of active production entries, `max(last_verified_at)` of
  eligible repositories). Computed by a subquery inside the first source statement (no
  extra round trip); compared on later pages.
- Limitations (documented in the CLI help, docstrings and M3.md): HNSW pages are
  approximate (a later page can contain a repository scoring higher than one on an
  earlier page relative to exact order; depth is bounded by `ef_search` /
  `max_scan_tuples`); pages are not a snapshot of the catalogue (inserts, refreshes,
  re-embedding or eligibility changes between pages can skip, repeat or move results;
  keyset prevents repeats only for unchanged scores).

## 12. Round-trip budget

One transaction per search: `BEGIN` (driver), at most one `SET LOCAL` statement, one
statement per executed source, `COMMIT`; plus one `get_query_vectors` call before the
transaction when semantic is requested. Sources that need no SQL (`not_name_like`,
`query_not_cached`, `unavailable`) issue none. Cache misses go through the M2 path
(create run, reserve, provider call, settle, log, put, update run) and are reported in
`query_embedding`. Tests attach a `before_cursor_execute` listener to the engine and
assert the counts for each source combination, cache hit and miss, and fallback.

## 13. Coverage (`search coverage [--json]`)

One statement per source:
- Lexical: eligible; with document; fresh; not fresh by reason (`missing`,
  `content_hash`, `metadata_drift`, `old_lexical_version`, `old_tokenmap_version`).
- Semantic: eligible; with an active production profile; fresh; not fresh by reason
  (`missing`, `inactive_only`, `document_not_current`, `content_hash`).
- Intersection of fresh populations, its size and sha256 of sorted ids.
Comparisons between sources (§14, evaluation reruns) restrict both to this
intersection and record its hash.

## 14. ANN recall (`search ann-recall`)

For each query in a fixed set (unfiltered and filtered variants), run semantic `exact`
and `hnsw_iterative_strict` with identical SQL, filters and population, K ∈ {10, 50}.
Recall@K = |HNSW top-K ∩ exact top-K| / |exact top-K| over repository ids (queries with
an empty exact result are skipped and counted). Report mean, minimum, number of queries
below 1.0, underfilled pages, serving path and per-mode latency, for `ef_search` ∈
{40, 100, 200}. Replaces the M2 `hnsw_recall` approach (document ids, unfiltered only).

## 15. Benchmarks (`search bench`)

- Query set `eval_data/search-bench-v1.json` (versioned, hashed): technical-token
  queries (C++, C#, .NET, Node.js, Next.js, CI/CD, K8s), owner/name and bare names,
  typos, the M2 smoke and discovery queries, and filtered variants (language, topic,
  stars, pushed range, quality flag). Vectors are prepared once with
  `search prepare-queries` (one budgeted batch through the ledger; approval needed for
  Neon) and benchmarks run `cache_only`.
- Per source × mode: cold = first execution of each statement on a newly opened
  connection; warm = 5 repeats; client time = wall time around `execute`. A separate
  pass runs `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` for server execution/planning time
  and shared hit/read buffers. p50/p95/p99 via M2 `percentile`; fewer than 100 samples →
  `low_confidence`. Output `reports/m3-bench-<host>-<ts>.json` with git commit, host
  class, extension versions and index metadata. Neon compute auto-suspend cold starts are
  reported separately if observed, not forced.

## 16. `similar_to(repository_id)` (defined, not implemented)

Load the repository's active, fresh production profile vector (same predicate as §8);
if none, return status `not_indexed`. Run the §9 statement with that vector, an extra
`e.repository_id <> :rid`, the same filters, ordering, pagination and contract
(source `similar`). Requires no new vectors and no change to profile semantics; it can be
done as one statement with the vector selected in a scalar subquery only if benchmarks
show the HNSW index is still used (§2.3 found a joined vector caused a sequential scan),
otherwise two statements.

## 17. Configuration

```
SEARCH_DEFAULT_LIMIT=20            SEARCH_MAX_LIMIT=100           SEARCH_MAX_PAGE_DEPTH=500
SEARCH_SEMANTIC_MODE=auto          SEARCH_HNSW_EF_SEARCH=40       SEARCH_HNSW_MAX_SCAN_TUPLES=20000
SEARCH_OVERFETCH_FACTOR=4          SEARCH_FALLBACK_EXACT=true     SEARCH_LEXICAL_MODE=any
SEARCH_FUZZY_THRESHOLD=0.3         SEARCH_REFRESH_BATCH_SIZE=200  SEARCH_CACHE_ONLY=false
```
Constants (not settings): `LEXICAL_VERSION="lx1"`, `TOKENMAP_VERSION="tokenmap-v1"`,
production space/builder/representation.

## 18. Testing

Unit (no database): token map goldens for every rule and side, boundary cases
(`example.net`, `c++17`, `C++/CLI`, URLs, `owner/repo.git`), pinned rule hash; query
parsing (`any`/`all`, quotes, `-term`, stop words); filter validation and compilation
(rendered SQL has bind parameters only); cursor round trip, tampering and mismatch;
path selection matrix (pgvector 0.7.4 / 0.8.0 / 0.8.7 × filters × depth × index
present); result assembly (dedupe, ordering ties, null per-source scores).

Integration (local PostgreSQL 17 + pgvector, `git_affinity_test`, deterministic
synthetic 768-dim vectors, no provider calls):
- migration 0004 up/down on top of 0003; `pg_trgm` installed; indexes exist;
- lexical: C++, C#, .NET, Node.js, Next.js, CI/CD, K8s and owner/repository documents
  and queries match across aliases; `C` ≠ C++/C#; `net` ≠ .NET; stop-word query →
  `no_lexemes`; `all` vs `any`; weights (name hit outranks README hit);
- exact-name (case, URL, `.git`, bare name, renamed duplicate full names) and fuzzy-name
  (threshold, typo, token-mapped query);
- filters applied before the limit (a filter that excludes the top N unfiltered hits
  still returns `limit` hits) for every source and filter type, including
  `topics_all` and quality filters with feature version;
- freshness: lexical content-hash mismatch, metadata drift, old token map, old lexical
  version; semantic inactive entry, non-current document, content-hash mismatch; all
  excluded on exact and HNSW paths; ineligible repositories excluded everywhere;
- uniqueness per source; equal scores ordered by repository id; keyset pages cover the
  exact result without repeats or gaps when the catalogue is unchanged; cursor rejected
  after a filter change; `index_changed` after a refresh between pages; depth limit;
- iterative-scan path on 0.8.7; forced fallback paths (simulated old version via the
  capability object) return `served_by` correctly; underfilled → `exact_fallback`;
- round-trip counts (§12); capability detection once per process;
- refresh: idempotent (second run writes 0 rows), resumable after a failed batch,
  token-map version bump invalidates all documents, `HeldLock` loss stops the run;
- coverage counts and intersection on a fixture with every staleness reason;
- ANN recall harness on a fixture (exact vs HNSW identical population; recall computed
  on repository ids).
Live tests: none new. Benchmarks are run manually (local first, Neon after approval).

## 19. Open questions

See the final section of `tasks.md`.
