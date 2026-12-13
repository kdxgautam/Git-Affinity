<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="branding/gitaffinity-wordmark-dark.svg">
    <img src="branding/gitaffinity-wordmark-light.svg" alt="GitAffinity" width="420">
  </picture>
</p>

# GitAffinity

Find open-source repositories worth contributing to: semantic search over
organisation-owned, openly licensed GitHub repositories, plus personalised
recommendations built from your public GitHub activity after sign-in.

**Production domain:** [https://gitaffinity.kdxgautam.tech](https://gitaffinity.kdxgautam.tech) · [Cloud Run access](https://git-affinity-765180907510.asia-southeast1.run.app) · [Domain rollout](docs/deployment.md#production-domain)

| Search | For You |
|---|---|
| ![Repository search](docs/images/search.png) | ![GitHub sign-in for personalised discovery](docs/images/recommendations.png) |
| ![Similar repositories](docs/images/similar.png) | ![Mobile](docs/images/mobile.png) |

<details>
<summary>How to contribute</summary>

![GitHub issue searches and contribution instructions for livekit/agents-js](docs/images/contributing.png)
</details>

Screenshots show the current interface with representative repository data.

## What it does

- **Search:** one search box across the public catalogue. It uses
  semantic retrieval by default, promotes verified `owner/name` and GitHub URL matches,
  and falls back to keyword retrieval when semantic retrieval is unavailable. Filter by
  language, minimum stars, license and recent activity. Copy the address to share a
  search or select **Load more** to see the next page. The API retains explicit semantic, hybrid and
  keyword modes for programmatic use and evaluation.
- **For You:** sign in with GitHub to automatically discover repositories based on your
  own public activity and saved interests, languages and topics. Refresh reuses cached
  profile data when available. Open **Edit interests** to update preferences. Saving
  or changing the language filter updates your matches automatically.
  - The API uses the authenticated session for recommendations and enrichment; callers
    cannot select another user's profile.
  - Every result is explained by real signals: *"Similar to torvalds/linux (you own) and
    subsurface/subsurface (you starred); written in C, like 8 of your repositories."*
- **Explore** lets anyone find similar repositories by GitHub URL or `owner/name`
  and browse popular projects by language.
- **How to contribute** opens a guide on any repository card, including public Search
  and Explore results. Read excerpts from the saved README and search GitHub for
  open issues labelled `good first issue` or `help wanted`. Labels vary by project.
  GitAffinity does not track issue availability.
- **Cold start:** signed-in users can save interests, languages and topics when their
  GitHub activity provides too little signal.

## Public beta

Read the [privacy notice](frontend/privacy.html) and [terms](frontend/terms.html).
Use **Contact & feedback** in the footer for private suggestions and bug reports.
Signed-in users can delete their data from the footer. **Interested** records
a preference. **Not interested** and **Hide repository** suppress the project
in For You. These choices do not train a model.

Operator-only reporting uses database credentials. Run
`uv run git-affinity launch report` for anonymous and signed-in activity, or
`uv run git-affinity launch feedback --limit 100` for private JSON Lines.
See [deployment and incident response](docs/deployment.md) before publishing.

## Architecture

```mermaid
flowchart LR
  U[Browser<br/>React + Vite] -->|/api, /auth| API[FastAPI on Cloud Run<br/>git-affinity service]
  API -->|pooled SQL| DB[(Neon PostgreSQL<br/>pgvector HNSW, GIN, pg_trgm)]
  API -->|query + repository embeddings| V[Vertex AI<br/>Gemini Embedding 2, 768-d]
  API -->|public stars / repos / READMEs| GH[GitHub REST API]
  API -->|OAuth code exchange| GHO[GitHub OAuth]
  SCH[Cloud Scheduler<br/>hourly] --> DR[Cloud Run job<br/>git-affinity-drain]
  DR --> DB
  DR --> V
  DR --> GH
  CI[GitHub Actions<br/>CI + deploy via WIF] -->|image| AR[Artifact Registry]
  AR --> API
  SM[Secret Manager] -.-> API
  SM -.-> DR
```

- **Data:** repositories are ingested from the GitHub REST API (M1) and pass an
  eligibility policy: organisation-owned, public, not archived or a fork, an accepted
  licence.
- **Representation:** each repository gets a profile document (metadata plus sanitised
  README), embedded with Gemini Embedding 2 (M2).
- **Embedding guards:** every embedding goes through a content-addressed cache and a
  durable spend ledger. The ledger reserves before each call and settles after, under a
  per-run cap and a global cap.
- **Indexes (M3):** a pgvector HNSW index (with an exact fallback when filters are
  selective), a weighted `tsvector` GIN index, and exact and trigram name indexes.

### Search pipeline

1. **Query embedding:** the query is embedded once. Vectors are cached, and new
   embeddings are limited per day and by the ledger.
2. **Sources:** the default API request uses semantic (HNSW, with metadata filters inside
   the SQL) and looks up exact names for explicit repository identifiers. If semantic retrieval is unavailable, it uses lexical
   (`ts_rank_cd`) with the same filters and exact-name lookup. Explicit API modes also
   expose lexical and hybrid retrieval; hybrid fuses sources with weighted RRF (`k=10`,
   semantic 1.0, lexical 0.25). All retrieval engines and evaluation artifacts remain.
3. **Results:** a verified full-name match is shown first, followed by repository cards.
   The UI shows each repository once and keeps retrieval details out of result summaries.

For `/api/search`, use `language`, `stars_min`, `license_id` (SPDX) and `pushed_from`
(ISO 8601, UTC by default). For another page, pass `next_cursor` as `cursor` with
the same query and filters. Use `mode=keyword` when the previous response reports
`lexical`. Hybrid search returns a single page.

### Contribution guides

Opening a guide requests `GET /api/repositories/{repository_id}/contributing`.
The public endpoint reads one eligible repository from the catalogue. It uses the
existing README heading classifier to select up to three excerpts, prioritising
contribution instructions, development and tests. The response includes
`readme_status` so the interface can flag missing or truncated text. The guide
makes no model calls and fetches no GitHub data. Follow the links to check
current instructions and issues on GitHub.

### Recommendation pipeline

1. **Access and activity:** a valid GitHub session is required. The user's public
   activity (≤ 300 recent stars with `starred_at`, ≤ 100
   owned non-fork repositories) is fetched with bounded pagination and cached for 24 h.
   GitHub OAuth only supplies the login; the token is revoked immediately and never
   stored.
2. **Repository vectors:**
   - Catalogue repositories reuse their index vectors.
   - Other repositories get the same kind of profile document. They are embedded
     through the same cache and ledger, never block the request, and can never appear
     in search.
3. **First response** uses existing repository vectors. If none are available, For You
   prioritises explicit interests, languages and topics. Without preferences it uses
   GitHub activity metadata. If preferences are unavailable because of a budget or
   provider error, a cached activity vector can still supply matches.
4. **Enrichment:** repositories without a vector are queued in a durable job (one per
   user; concurrent requests share it).
   - Each authenticated poll of `/api/recommendations/status` processes one bounded
     batch for the session's user under a transaction-scoped advisory lock.
   - The hourly drain job finishes abandoned jobs.
   - A ledger-based daily cap applies across all instances.
5. **User vector:** a weighted mean of normalised repository vectors (starred 1.0, owned
   0.5, 365-day recency half-life). Explicit interests are blended in at 0.3.
6. **Retrieval and explanations:** retrieval uses the same HNSW index, with the user's
   own and starred repositories excluded and filters applied. Explanations come from the
   most similar profile repositories, shared topics and languages, and exact matches
   to the preferences used for the request.

## Evaluation results and trade-offs

Protocols and caveats are in `docs/milestones/` (M2–M6 and M13). Results are
recorded in a local MLflow server (`scripts/mlflow_server.sh`). Relevance labels are
provisional: they come from LLM judges, with AI-assisted human review of 39 pairs.

| Area | Result | Trade-off / caveat |
|---|---|---|
| Relevance labels (M4.1) | 5,116 pool pairs labelled for **$2.82**. GPT-6 Luna judges every pair, Gemini models verify selectively, and 2.9% of pairs go to a human. A 234-pair human queue is preserved | 96% of labels are AI reference labels; the human grades used ChatGPT assistance |
| Search (validation, nDCG@10) | semantic **0.817**; lexical 0.377; equal-weight RRF 0.664–0.677; weighted RRF 0.813 | Fusion never beat semantic, so semantic stays the default. The judges may favour semantic-like relevance |
| Query-aware routing / star reranking (M4.3) | routing ties semantic; star prior −0.079 nDCG | Neither was adopted |
| Search latency (production) | semantic p50 **96 ms** / p95 115 ms server-side; hybrid 140 / 188 ms | Hybrid adds a second source |
| Recommendations (M6; 47 users, temporal star hold-out) | weighted + recency Recall@20 0.19, MRR 0.091, 10.6% catalogue coverage; popularity Recall@20 0.34, MRR 0.090, 0.5% coverage | Small sample, biased towards popular-friendly users. Popularity is offered separately, not blended in |
| [Recommendations M13](docs/milestones/M13.md) (81 users with at least three catalogue stars) | Catalogue recency Recall@20 0.183 across 627 distinct recommendations, popularity 0.272 across 23 | 17 of 20 targets recovered by recency fell outside the popular top 20. Paired uncertainty remains wide |
| Recommendation latency (production) | cached profile ≈ 0.3–0.6 s; new user's first response 7–12 s; full enrichment in ~4 polls of 2–5 s | The first response is dominated by GitHub (up to 4 pages) and one metadata embedding |

## Local setup

Requirements: Python 3.12 with [uv](https://docs.astral.sh/uv/), Node 22, and Docker with
Compose.

```bash
uv sync                                   # Python dependencies (uv.lock)
cp .env.example .env.local                # fill in GITHUB_TOKEN, DATABASE_URL, ...
docker compose up -d --wait postgres      # local PostgreSQL + pgvector on 127.0.0.1:55432
uv run git-affinity db migrate            # apply migrations (additive)
uv run uvicorn git_affinity.api.app:app --reload --port 8080
cd frontend && npm ci && npm run dev      # http://localhost:5173 (proxies /api and /auth)
```

Configuration is read from the environment, then `.env.local`, then `.env`; see
`.env.example`.

- **Search:** needs an ingested and embedded catalogue (`git-affinity ingest …`,
  `embed …`, `search refresh`; see the milestone docs) and Google Cloud credentials for
  Vertex AI.
- **Sign-in:** needs `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, `GITHUB_REDIRECT_URI`
  and `SESSION_SECRET`.

Useful commands:

```bash
uv run git-affinity recommend user torvalds         # recommendations from the CLI
uv run git-affinity recommend similar livekit/agents
uv run git-affinity recommend drain                 # process queued profile enrichment
uv run git-affinity relevance review --reviewer <name>   # human adjudication queue (Streamlit)
```

Tests and checks (the same as CI):

```bash
uv run ruff check src tests migrations scripts && uv run ruff format --check src tests migrations scripts
uv run mypy                        # strict
uv run pytest -q                   # unit + integration (integration needs the Compose DB)
cd frontend && npm run build && npm run test:e2e   # tsc + vite, Playwright with mocked API
```

Integration tests only accept a local database whose name ends in `_test`
(`GIT_AFFINITY_TEST_DATABASE_URL`).

## Production deployment

Details: [`docs/deployment.md`](docs/deployment.md).

**Cloud Run service `git-affinity`** (asia-southeast1):

- Runs FastAPI and the built frontend; max 2 instances, 60 s timeout.
- Secrets are mounted from Secret Manager: database URL, GitHub token, OAuth client
  secret, session secret.

**Neon PostgreSQL:** pgvector stores data, vectors, caches, the spend ledgers and jobs.

**Vertex AI:** embeddings (Gemini Embedding 2).

**CI/CD (GitHub Actions):**

- **CI on every push:** lint, strict typing, the test suite against a pgvector service
  container, the frontend build and Playwright tests.
- **Deploy:** after CI succeeds on `main`, the deploy workflow authenticates with
  Workload Identity Federation (no keys), builds and pushes the image, updates the
  service and smoke-tests it.
- **Rollback:** `gcloud run services update-traffic git-affinity --to-revisions=<rev>=100`.

**Cloud Run job `git-affinity-drain`:** finishes queued profile enrichment, triggered
hourly by Cloud Scheduler.

**Cloud Run job `git-affinity-catalogue`** runs daily at 08:45 IST. It checks up to 200 older
repositories and screens up to five additions from live GitHub searches and the reviewed
list. Live discovery continues after the list runs out.

See the [M17 public beta report](docs/milestones/M17.md) for the launch checklist,
privacy review, cost estimates and measured capacity. The 20-request burst used
11 of 12 database connections on one instance. Keep rollout small and monitored.

**[Production operations](docs/milestones/M15.md)** covers the monitoring dashboard,
incident policy, scaling limits and rollback. Check `/api/health` for process liveness
and `/api/ready` for database readiness. The service accepts up to 12 concurrent
requests per instance and scales to two instances.

**Guards:**

- **Rate limits:** 30 requests per minute per client, plus per-user recommendation
  and progress-polling limits for signed-in sessions.
- **Embedding spend:**
  - shared query count cap plus local guards and a $0.10 daily query spend ceiling;
  - daily ledger limits for external profile enrichment ($0.50) and catalogue updates ($0.10);
  - global ledger total cap (`EMBED_MAX_COST_USD_TOTAL`), enforced atomically.
- **Cost control:** bounded GitHub requests per call; the scale-to-zero service, with
  `maxScale=2`, bounds load.

## Known limitations

- **Labels:** relevance labels are mostly AI-generated. The human review queue (234
  pairs) and the pending $0.999 judging-ledger adjustment are preserved but unresolved.
- **Search quality:** fusion and query routing did not beat plain semantic search on
  these labels. That may partly reflect judge bias towards topical, semantic relevance.
- **Recommendation evaluation** uses public stars from sampled fork owners. The
  [M13 evaluation](docs/milestones/M13.md) measures catalogue coverage and separates
  sparse profiles from users with more history. It cannot measure satisfaction with
  saved interests or infer the preferences of all signed-in users.
- **Catalogue scope:** public organisation repositories only. The [daily catalogue job](docs/milestones/M14.md)
  [discovers projects on GitHub](docs/milestones/M16.md), rechecks older entries and fills missing Gemini
  profiles within a $0.10 daily budget. Exact and keyword search can find
  new projects while they await a matching vector. See `/api/stats` for current coverage.
- **First-time users:** the first response still waits for the GitHub activity fetch
  (several seconds for large accounts). Enrichment completes while the page polls or via
  the hourly drain.
- **Sign-in:** the GitHub OAuth app's callback URL must point at the production
  `/auth/github/callback`; otherwise personalised recommendations are unavailable.
- **Usage limits:** the early client limiter is per instance. PostgreSQL enforces shared
  quotas for expensive calls, OAuth callbacks, feedback and analytics. Shared addresses
  can encounter limits together. A daily budget can reduce available features.

## Repository layout

```text
src/git_affinity/
  api/          FastAPI app (search, recommendations, similar, popular), GitHub OAuth sessions
  search/       sources, filters, HNSW routing, hybrid RRF, query routing (evaluated)
  recommend/    activity + profile cache, external embeddings, engine, jobs, preferences
  embeddings/   providers (Gemini/Vertex, OpenAI), budgeted pipeline, token counting
  eval/         relevance dataset, pooling, LLM judging, consensus, metrics, recommendation eval
  github/ discovery/ ingestion/ documents/ db/ cli/ tracking/ review/
frontend/       React app, Playwright e2e (mocked) and production checks (e2e-prod)
migrations/     Alembic revisions (additive)
docs/           milestones/, deployment.md, images/
```
