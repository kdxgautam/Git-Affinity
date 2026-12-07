# M2: Hosted Embeddings and Retrieval Evaluation (Requirements)

Status: approved with revisions (2026-12-07). Decisions: Vertex AI uses Application
Default Credentials; evaluation uses a known-item proxy plus curated judgments; audit
items R1–R3 (discovery provenance, planner rebalancing, expansion cap) are deferred to
milestone M1.1.

## Introduction

M2 embeds the M1 catalogue with two hosted models into separate pgvector indexes on Neon,
compares single-vector and multi-vector repository representations, turns the M1 audit
findings into stored quality features, and builds an evaluation harness that scores both
providers with identical queries and relevance labels. Experiments run on a 150-repository
subset; embedding the full catalogue requires explicit approval.

Out of scope: recommendation algorithms, GitHub OAuth, user profiles, lexical/hybrid
search, ranking with quality features, FastAPI, frontend, deployment, Stage 4 ingestion,
audit R1–R3.

Glossary:
- **Embedding space**: (provider, model id, dimensions, format version). Vectors from
  different spaces are never compared.
- **Document**: provider-independent text produced by a versioned builder for one
  subject (a catalogue repository or an external repository) and one representation.
- **Formatted input**: the exact string sent to a provider (document or query after
  provider formatting and token-limit enforcement).
- **Cache**: content-addressed store of vectors keyed by (space, sha256 of formatted input).
- **Index entry**: membership of one current document in one space's searchable index.

## Requirements

### R1 Provider-independent interface
1. THE system SHALL define one `EmbeddingProvider` protocol with `embed_documents`,
   `embed_queries`, `prepare_document`, `prepare_query` and space metadata; callers SHALL
   NOT use provider SDKs directly.
2. THE Gemini provider SHALL use the Google Gen AI SDK against Vertex AI with ADC,
   `gemini-embedding-2`, `output_dimensionality=768`, and send each input as a separate
   `Content` object (a list of plain strings is merged into one embedding).
3. THE OpenAI provider SHALL use the official OpenAI SDK, `text-embedding-3-large`,
   `dimensions=768`.
4. Gemini formatting SHALL follow the documented asymmetric retrieval format: queries
   `task: search result | query: {q}`, documents `title: {title} | text: {content}`.
   OpenAI SHALL use the raw text for both. Formatting rules SHALL carry a format version.

### R2 Token validation and truncation
1. Before sending, each formatted input SHALL be validated against the provider limit
   using a provider-appropriate tokenizer: `tiktoken` (`cl100k_base`) for OpenAI; the
   Vertex `count_tokens` API for Gemini inputs whose length makes the limit reachable.
2. Inputs over the limit SHALL be truncated by the system (never silently by the provider),
   and the cache SHALL record `truncated`, the original token count and the sent token count.
3. Provider-reported token counts SHALL be stored; where only per-request totals are
   reported, per-input counts SHALL be marked estimated.

### R3 Content-addressed cache separated from membership
1. Vectors SHALL be cached by (space, sha256 of the exact formatted input) only. Identical
   READMEs with different metadata produce different formatted inputs and SHALL NOT share
   a vector.
2. Searchable index entries SHALL be a separate table keyed by (space, document) carrying
   representation, subject and builder version; they reference cached vectors and copy the
   vector for indexing. Each (space, representation) SHALL have its own partial HNSW index.
3. A persisted vector SHALL never be requested again for the same space and formatted
   input. External calls MAY repeat after a crash between a provider response and the
   database commit; such calls SHALL be accounted for by the budget ledger.

### R4 Staleness
1. WHEN a repository's `content_hash`, the builder version or a space's format version
   changes THEN superseded documents and their index entries SHALL be deactivated in the
   same transaction that registers the replacement, so stale vectors are never searchable.
2. Retrieval SHALL only return active entries whose document `source_content_hash` equals
   the repository's current `content_hash`.

### R5 Canonical repository vector and external subjects
1. Every embedded subject SHALL have exactly one canonical `profile` vector per space,
   kept regardless of which retrieval strategy evaluates best (future content-based
   recommendations).
2. THE schema SHALL support external repositories (for example a user's starred
   repositories) as embedding subjects that are never part of the searchable catalogue.

### R6 Retrieval isolation
1. Every retrieval SHALL filter by space (model, dimensions, format version), active
   representation and active builder version, and SHALL return eligible catalogue
   repositories only. Query vectors SHALL be produced in the same space.

### R7 Batching, concurrency, retries, resumability
1. Per-provider batch sizes and concurrency limits; bounded in-memory work.
2. Retry transient failures (429/RESOURCE_EXHAUSTED, 500, 503, timeouts, connection errors)
   with bounded jittered backoff honouring `retry-after`; do not retry 400/401/403/404.
   SDK built-in retries SHALL be disabled so every attempt is budgeted.
3. Runs SHALL be resumable (work = documents in scope without a cached vector) and
   exclusive per space (advisory lock). Cancellation SHALL propagate.

### R8 Global budget
1. A persistent ledger SHALL hold atomic cost reservations across both providers,
   serialised by a database lock and checked against `EMBED_MAX_COST_USD_TOTAL` and the
   per-run limit before any request is sent.
2. Reservations SHALL be settled as `committed` (actual cost from reported usage),
   `released` (provably not billed, e.g. rejected before processing) or `unknown`
   (timeout, connection loss, cancellation, crash). `unknown` and stale `reserved` rows
   SHALL count as spent at their estimate.

### R9 Accounting
1. Each request SHALL record space, model version, SDK version, inputs, tokens (reported or
   estimated), cost, latency, attempts, status and error type; runs SHALL aggregate them
   with p50/p95 latency. Each vector SHALL reference the content hash and run that
   produced it.

### R10 Documents and chunking
1. Profile document: repository name, organisation, description, topics, language,
   license and the cleaned README, prioritising introduction and contribution sections.
2. Chunks: heading-based sections of about 1,600 characters, at most 8 per repository,
   with repository name and section heading in each chunk. Boilerplate (license text,
   badges, changelog, contributor lists, sponsors, acknowledgements) SHALL be dropped.
   Getting started, installation, development setup, building, testing and contribution
   guideline sections SHALL be preserved and prioritised.

### R11 Quality features
1. A deterministic, API-free job SHALL compute a versioned feature row per repository
   from the M1 audit: same-day creation burst membership and size, shared-content count,
   pushed-within-one-day-of-creation, star/age/activity buckets, README length,
   description presence, topic count, organisation eligible count and share, ingestion
   source, organisation expanded, topic-inferred domains. Features are stored, not used
   to filter.

### R12 Evaluation
1. Known-item retrieval and natural-language discovery SHALL be evaluated and reported
   separately.
2. Known-item: query = repository description; the searched documents SHALL be built by a
   hold-out builder that excludes the description and README lines that near-duplicate it,
   so the description cannot leak into the corpus.
3. Discovery: a curated query set including contribution-oriented queries (good first
   issues, setup documentation, beginner-friendly projects) with graded labels 0–3 and
   explicitly labelled hard negatives (topically close but wrong language, stack or
   intent). Labels from the agent are provisional until a human reviews them.
4. Strategies: profile only; max chunk; mean of top-two chunks; weighted profile + max
   chunk. Metrics SHALL be computed on unique repositories (chunk hits collapsed).
5. Metrics: known-item MRR, Recall@1/5/10; discovery nDCG@10, P@5, Recall@10,
   hard-negative rate@5; per-stratum breakdowns (stars, age, source, language).
6. Each evaluation run SHALL record space, format and builder versions, index type and
   parameters (exact or HNSW m/ef_construction/ef_search), subset and query-set hashes,
   judgment snapshot hash and git commit, sufficient to reproduce the result. HNSW
   recall@10 against exact search SHALL be reported.

### R13 Subset first
1. A seeded, stratified 150-repository subset (≤3 per organisation, including
   shared-content and burst examples) SHALL be stored; embedding the full catalogue SHALL
   require `--scope all` and approval.

### R14 Configuration and security
1. New settings in `Settings`; API keys as `SecretStr`; ADC for Vertex; redaction of
   OpenAI and Google key formats; `.env.example` placeholders only.

### R15 Testing
1. Mocked-provider unit tests (formatting, batching, token validation, truncation,
   retries, budget, cancellation, cache, staleness); PostgreSQL integration tests
   (migration, pgvector, cache/membership separation, staleness, ledger concurrency,
   resume, retrieval isolation); live smoke tests marked `live`, skipped by default.

### R16 Reporting
1. `docs/milestones/M2.md` SHALL report actual subset metrics, expenditure, latency,
   reliability tests and a recommended production embedding configuration.
