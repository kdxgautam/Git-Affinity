# M2: Hosted Embeddings and Retrieval Evaluation (Design)

## 1. Verified provider facts (live probe, 2026-12-07)

| | Gemini Embedding 2 (Vertex AI) | OpenAI text-embedding-3-large |
|---|---|---|
| SDK | `google-genai` 1.x, `genai.Client(vertexai=True, project, location)` | `openai` 2.x `AsyncOpenAI(max_retries=0)` |
| Locations | `global` and `us` work; `us-central1`, `asia-south1` → 404 | n/a |
| 768-dim output | `EmbedContentConfig(output_dimensionality=768)`, L2 norm 1.0 | `dimensions=768`, norm 1.0001 |
| Batching | **list of `str` is merged into ONE embedding**; list of `Content` → one embedding each, bit-identical to single calls; max 250 per request | list input, one embedding each |
| Usage | per request `usage_metadata.total_token_count`; per-item `statistics.token_count`/`truncated` only on single-item requests | `usage.prompt_tokens` per request; `x-ratelimit-*` headers |
| Over limit | 12,007-token input accepted with `truncated=True` (silent unless inspected) | 400 "maximum context length is 8192 tokens" |
| Token counting | `models.count_tokens` works for `gemini-embedding-2` | `tiktoken` `cl100k_base` |
| Determinism | identical input → identical vector | identical within float tolerance |
| Price (online) | $0.20 / 1M text tokens (Vertex pricing, Preview SKU); batch $0.10 | $0.13 / 1M tokens |

Consequences: Gemini batches are lists of `Content`; per-item tokens in a Gemini batch are
estimated (proportional to `count_tokens`/character share) and marked `usage_estimated`;
truncation is enforced client-side for both providers.

## 2. Architecture

```
            ┌──────────── no API ────────────┐
repositories ─► documents.builder (v1, v1-ki) ─► embedding_documents (membership, versioned)
            └► quality.features ─► repository_quality_features
embedding_documents ─► embeddings.pipeline ─┬─► provider.prepare_document (format + token cap)
                                            ├─► cache lookup (space, input_sha256)
                                            ├─► budget.reserve ─► provider.embed ─► budget.settle
                                            └─► one tx: embedding_cache + embedding_index_entries + request log
eval.harness ─► provider.prepare_query/embed_queries (query_cache) ─► retrieval.search (space+repr+builder isolated)
             ─► repository-level aggregation ─► metrics ─► eval_runs/eval_results (+ reproducibility metadata)
```

Packages: `embeddings/` (protocol impls, formatting, tokens, retry, budget, pipeline),
`documents/` (builder, chunker), `quality/features.py`, `retrieval/` (isolated search),
`eval/` (query sets, judgments, metrics, harness), CLI groups `embed`, `features`, `eval`.

## 3. Shared contracts (primary agent owns)

- `config.py`: embedding settings (section 7).
- `schemas/embeddings.py`: `SpaceSpec`, `Representation`, `SubjectKind`, `SectionKind`,
  `DocumentSpec`, `PreparedInput`, `EmbeddingResult`, `EmbedBatchResult`,
  `LedgerStatus`, `EmbeddingRunRecord`.
- `schemas/protocols.py` additions: `EmbeddingProvider`, `EmbeddingStoreProtocol`.
- `errors.py`: `EmbeddingProviderError` hierarchy (transient/permanent/rate-limited,
  `ContextLengthError`), `SpendLimitExceededError`.

## 4. Schema (Alembic `0002_embeddings`, additive)

```sql
CREATE EXTENSION IF NOT EXISTS vector;

embedding_spaces(space_key PK,          -- 'gemini-embedding-2:768:g1'
  provider, model_id, dimensions, format_version, distance='cosine',
  max_input_tokens, price_per_mtok_usd NUMERIC(10,4), active BOOL, created_at)

external_repositories(github_id PK, full_name, owner_login, owner_type, description,
  topics TEXT[], primary_language, license_spdx_id, readme_text, content_hash,
  source TEXT, last_verified_at)         -- never joined into catalogue search

embedding_documents(id BIGSERIAL PK,
  subject_kind CHECK IN ('catalog','external'),
  repository_id BIGINT NULL FK repositories, external_repository_id BIGINT NULL FK external_repositories,
  CHECK exactly one subject set,
  builder_version TEXT, representation CHECK IN ('profile','chunk'),
  chunk_index INT, section_kind TEXT, section_title TEXT,
  title TEXT, text TEXT, text_sha256 CHAR(64), source_content_hash CHAR(64),
  char_count INT, is_current BOOL, created_at, superseded_at,
  UNIQUE (subject, builder_version, representation, chunk_index, text_sha256))
  -- partial unique: one current row per (subject, builder_version, representation, chunk_index)

embedding_cache(space_key FK, input_sha256 CHAR(64), embedding vector(768) NOT NULL,
  input_tokens INT, tokens_estimated BOOL, original_tokens INT, truncated BOOL,
  model_version TEXT, run_id UUID, created_at,
  PRIMARY KEY (space_key, input_sha256))        -- content-addressed, NOT searched

embedding_index_entries(space_key FK, document_id FK embedding_documents,
  representation, builder_version, subject_kind, repository_id NULL, external_repository_id NULL,
  input_sha256, embedding vector(768) NOT NULL, is_active BOOL, created_at, deactivated_at,
  PRIMARY KEY (space_key, document_id),
  FOREIGN KEY (space_key, input_sha256) REFERENCES embedding_cache)
-- one partial HNSW per (space, representation, builder_version):
CREATE INDEX ... USING hnsw (embedding vector_cosine_ops) WITH (m=16, ef_construction=64)
  WHERE space_key='…' AND representation='…' AND builder_version='…' AND is_active;

embedding_runs(id UUID PK, space_key, builder_version, scope, status, params JSONB,
  counters JSONB, cost_usd, latency_p50_ms, latency_p95_ms, failure_summary JSONB,
  git_commit, started_at, completed_at, heartbeat_at)
embedding_requests(id BIGSERIAL PK, run_id, space_key, n_inputs, input_tokens,
  tokens_estimated, cost_usd, latency_ms, attempts, status, error_type, sdk_version,
  model_version, ledger_id, created_at)
spend_ledger(id BIGSERIAL PK, run_id, space_key, status CHECK IN
  ('reserved','committed','released','unknown'), estimated_usd, actual_usd, tokens,
  created_at, settled_at)
query_cache(space_key, query_sha256, query_text, embedding vector(768), input_tokens, created_at,
  PRIMARY KEY (space_key, query_sha256))
embedding_subsets(name, repository_id, stratum JSONB, PRIMARY KEY (name, repository_id))
repository_quality_features(repository_id PK, feature_version, computed_at, … R11 columns)
eval_query_sets(name PK, kind CHECK IN ('known_item','discovery'), content_sha256, description, created_at)
eval_queries(id BIGSERIAL PK, query_set FK, query_key, text, intent, target_repository_id NULL,
  tags TEXT[], UNIQUE(query_set, query_key))
eval_judgments(query_id FK, repository_id FK, grade SMALLINT 0..3, hard_negative BOOL,
  judge TEXT, provisional BOOL, rationale TEXT, labeled_at, PRIMARY KEY (query_id, repository_id, judge))
eval_runs(id UUID PK, query_set, space_key, builder_version, strategy, index_kind,
  index_params JSONB, subset_name, subset_sha256, query_set_sha256, judgments_sha256,
  git_commit, metrics JSONB, created_at)
eval_results(eval_run_id FK, query_id FK, rank INT, repository_id, score REAL,
  PRIMARY KEY (eval_run_id, query_id, rank))
```

Cache vs membership: the cache answers "has this exact string been embedded in this
space?"; index entries answer "which current document of which subject is searchable in
this space and representation?". The same cached vector may back several entries (e.g.
the hold-out builder's README chunks are byte-identical to production chunks). Indexes
are built over index entries, so representation-specific HNSW does not depend on cache
identity.

Staleness: `register_documents(subject, builder_version, docs)` runs in one transaction:
documents for that subject and builder whose text or `source_content_hash` changed are
marked `is_current=false, superseded_at=now()`, their index entries `is_active=false`;
new documents are inserted. A space whose `format_version` changes is a new `space_key`;
the old space is set `active=false`. Retrieval joins
`index_entries → documents (is_current) → repositories (eligible AND content_hash =
documents.source_content_hash)`.

## 5. Budget ledger

`reserve(run_id, space_key, estimated_usd)`: one transaction taking
`pg_advisory_xact_lock(hashtext('git_affinity.spend'))`, computing
`spent = sum(actual_usd for committed) + sum(estimated_usd for reserved, unknown)`,
rejecting with `SpendLimitExceededError` if `spent + estimated > total_limit` or the run's
share exceeds the per-run limit, else inserting a `reserved` row. Settlement:
`committed` with `actual_usd` from reported tokens; `released` only for responses that
prove no processing (HTTP 400/401/403/404 before processing, client-side validation);
`unknown` for timeouts, connection resets, cancellation, 5xx after send. At run start,
`reserved` rows older than 10 minutes whose run is not live are converted to `unknown`.
Estimates use tokens from `tiktoken` / `count_tokens` / chars÷3 (Gemini short inputs) with a
10% margin.

Exactly-once statement: a vector persisted for (space, input) is never requested again
(at-most-once persistence, lookup before reserve). A crash after a provider response but
before commit causes one repeated call on resume; the ledger records the first as
`unknown`, so spend is never under-counted.

## 6. Documents

Builder `v1` (production) and `v1-ki` (known-item hold-out). Both:
- sanitise with M1 `sanitize_markdown` output (already stored `readme_text`);
- split README by Markdown headings; classify sections:
  `intro, overview, features, install, getting_started, usage, development, building,
  testing, contributing, architecture, api, examples, faq, other` kept; `license, badges,
  changelog, contributors, sponsors, acknowledgements, citation, toc` dropped;
- chunk ≈1,600 chars (paragraph boundaries), ≤8 per repository, priority: intro/overview
  first, then contributing/development/getting_started/install/building/testing, then the
  rest in document order;
- chunk text: `"{full_name} · {section_title}\n\n{body}"`, title `full_name`;
- profile text: header lines (name, organisation, description, topics, language, license)
  then prioritised sections, capped at 24,000 chars before token enforcement.
`v1-ki` removes the description line, and README lines/sentences whose token-set Jaccard
with the description ≥ 0.5, from profile and chunks. Unaffected chunks are byte-identical
to `v1` chunks and are served from the cache.

## 7. Configuration

```
EMBED_GEMINI_MODEL=gemini-embedding-2      EMBED_GEMINI_LOCATION=global
EMBED_OPENAI_MODEL=text-embedding-3-large  EMBED_DIMENSIONS=768
EMBED_GEMINI_PRICE_PER_MTOK=0.20           EMBED_OPENAI_PRICE_PER_MTOK=0.13
EMBED_MAX_COST_USD_PER_RUN=1.00            EMBED_MAX_COST_USD_TOTAL=5.00
EMBED_GEMINI_CONCURRENCY=4                 EMBED_OPENAI_CONCURRENCY=4
EMBED_GEMINI_BATCH_SIZE=32                 EMBED_OPENAI_BATCH_SIZE=64
EMBED_MAX_INPUT_TOKENS_MARGIN=192          EMBED_MAX_RETRIES=5
EMBED_REQUEST_TIMEOUT_SECONDS=60           EMBED_CHUNK_TARGET_CHARS=1600
EMBED_MAX_CHUNKS=8                         EMBED_PROFILE_MAX_CHARS=24000
```
Vertex project from `GOOGLE_CLOUD_PROJECT`; credentials from ADC. `OPENAI_API_KEY` as
`SecretStr`.

## 8. Retrieval and strategies

`search(space, builder_version, representation, query_vec, k, exact|hnsw, ef_search)`
always filters space, representation, builder and activity. Strategies operate on
repository-level scores:
- `profile`: cosine(query, profile)
- `max_chunk`: max over the repository's chunk similarities
- `top2_mean`: mean of the two best chunks (single chunk → that chunk)
- `weighted`: 0.5·profile + 0.5·max_chunk (α grid 0.3/0.5/0.7 reported on known-item)
Chunk candidates are fetched with depth k·8 then collapsed to unique repositories.

## 9. Evaluation

- Known-item set `ki-m2-150`: one query per subset repository with a description of
  ≥ 30 characters; target = that repository; corpus = the subset under builder `v1-ki`.
  Metrics: MRR, Recall@1/5/10, broken down by star/age/source/language strata. Hard
  negatives arise naturally (same-organisation siblings, shared-content groups included
  in the subset); reported as "target outranked by same-org sibling" rate.
- Discovery set `disc-m2-v1`: ~30 curated queries (≥10 contribution-oriented), corpus =
  subset under `v1`. Pool = union of top-5 from all (space × strategy) runs. Labels 0–3
  with hard negatives flagged; agent labels are `provisional=true`; `eval label` CLI lets a
  human grade/override. Metrics: nDCG@10, P@5, Recall@10 (relevant = grade ≥2),
  hard-negative rate@5, plus per-provider "unjudged@10".
- Reproducibility metadata per eval run (R12.6).

## 10. Testing

Unit (no network): formatting goldens, `Content` batching, token validation and
truncation, retry classification, `retry-after`, budget reserve/settle, cache hit path,
cancellation, chunker/section classification, hold-out leakage removal, features,
metrics. Integration (local pgvector Postgres): migration, extension, partial HNSW
indexes, cache/membership separation, staleness deactivation, retrieval isolation across
spaces/representations/builders, external subjects excluded, ledger under concurrent
reservations, resume after crash. Live (`-m live`): 2–3 inputs per provider.
