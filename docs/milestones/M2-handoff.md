# M2 handoff (paused 2026-12-08 at a safe point)

> **Superseded:** M2 was resumed and completed the same day. Results are in `M2.md`.

M2 was paused on request (low credit) after the subset embedding stage and before the
evaluation stage. Every external call made so far is persisted and settled in the
ledger. No run is in progress, no reservation is open, and nothing has been pushed.

## State

| Item | Status |
|---|---|
| Spec (`.kiro/specs/m2-embeddings/`) | Revised with all required changes; approved |
| Live provider probe | Done (facts in `design.md` §1) |
| Contracts, config, migration `0002_embeddings` | Done; applied to Neon (additive) and local |
| Providers, token validation, retries | Done; mocked tests plus 2 live smoke tests pass |
| Documents (v1, v1-ki hold-out), features, subset | Done; features reproduce every M1 audit figure |
| Pipeline, ledger, cache, staleness, retrieval isolation | Done; PostgreSQL integration tests pass |
| Subset embedding (150 repositories × 2 providers × 2 builders) | **Done** |
| Known-item evaluation | Started when paused; query vectors are cached; **rerun it** |
| Discovery query set and labels (`eval_data/discovery-v1.json`) | **Not started** |
| HNSW recall check, `M2.md`, recommendation | **Not started** |
| Full-catalogue embedding | Not run (needs approval) |

Tests at the pause point: ruff and strict mypy are clean, and 670+ unit and
integration tests pass (`uv run pytest -q`). The live tests run with
`GIT_AFFINITY_LIVE=1 uv run pytest -m live tests/live`.

## Measured so far (real runs on Neon)

| Run | Inputs embedded | Cache hits | Requests | Tokens | Cost | p50 / p95 latency per request |
|---|---|---|---|---|---|---|
| Gemini v1 | 1,018 | 0 | 32 | 632,359 | $0.1265 | 2.0 s / 3.0 s |
| Gemini v1-ki | 215 | 801 | 7 | 387,627 | $0.0775 | 2.7 s / 4.2 s |
| OpenAI v1 | 1,018 | 0 | 16 | 602,167 | $0.0783 | 1.2 s / 4.6 s |
| OpenAI v1-ki | 215 | 801 | 4 | 369,035 | $0.0480 | 2.6 s / 7.9 s |
| Known-item query embeddings | — | — | — | — | ~$0.0009 | — |

- **Total spend:** $0.3312, all `committed`, with 0 `unknown` and 0 open reservations.
  There were 0 retries and 0 failed requests.
- **Ledger estimates** came out conservative: actual cost was 0.82× the estimate for
  Gemini and 0.91× for OpenAI.
- **Cache:** 801 of the 1,016 v1-ki inputs per provider were byte-identical to v1 inputs,
  so they were served from the cache without being sent again.
- **Truncation:** client-side truncation hit 4 Gemini inputs and 2 OpenAI inputs (all
  very long profiles). The provider truncated 0 inputs, and every truncation is
  recorded in `embedding_cache`.
- **Indexes:** 8 partial HNSW indexes exist, one per (space, builder, representation).

## Findings worth keeping

- **Batch format:** Gemini Embedding 2 merges a list of plain strings into one
  embedding. Batches must be lists of `Content` objects, up to 250 per request. That is
  how the provider is implemented.
- **Gemini token counting:**
  - `count_tokens` for `gemini-embedding-2` returns an intermittent 400 ("not yet
    enabled"), about 57% of calls.
  - The counter retries, then falls back to cl100k tokens × 1.30. The measured
    Gemini/cl100k ratio was 0.67–1.22.
- **Gemini limit:** Gemini does not reject inputs over 8,192 tokens. It truncates them
  silently (a 12,007-token input was accepted with `truncated=True`). The pipeline
  therefore enforces the limit itself.
- **Locations:** `global` and `us` work; `us-central1` and `asia-south1` return 404.
- **Hold-out leakage:** 26 of the 1,016 v1-ki documents still have a description-overlap
  score of at least 0.5 (against 216 of 1,018 in v1). The overlap comes from repository
  names in headers and topics, for example `jenkinsci/mask-passwords-plugin`.
  Known-item scores are therefore slightly optimistic; report this alongside them.

## Resume commands (in order)

```bash
docker compose up -d --wait postgres          # local tests only
uv run pytest -q                               # sanity

# 1. Known-item evaluation (query vectors cached: ~$0, no document re-embedding)
uv run git-affinity eval known-item --subset m2-150 --providers gemini,openai

# 2. Write eval_data/discovery-v1.json: ~30 queries (>=10 contribution-oriented,
#    tagged), each {"key","text","intent","tags"}; top-level {"name":"disc-m2-v1",
#    "description":..., "queries":[...], "judgments":[]}. Then:
uv run git-affinity eval discovery --file eval_data/discovery-v1.json
uv run git-affinity eval pool --query-set disc-m2-v1 --depth 5   # export pool
#    Add graded judgments (0-3, hard_negative) to the JSON (provisional) or use
uv run git-affinity eval label --query-set disc-m2-v1 --judge <name>  # human labels
uv run git-affinity eval discovery --file eval_data/discovery-v1.json  # rescore

# 3. HNSW recall vs exact
uv run git-affinity eval hnsw-recall --query-set ki-m2-150 --builder v1-ki
uv run git-affinity embed status

# 4. Write docs/milestones/M2.md (metrics from reports/m2-*.json, spend above,
#    recommendation), tick tasks 7-9 in tasks.md, commit locally.
```

Evaluation reruns are idempotent with respect to spend: query vectors are cached in
`query_cache`, and each rerun inserts a new `eval_runs` row with full reproducibility
metadata. Expected remaining API cost is under $0.01.

## Do not

- Embed the full catalogue (`--scope all --confirm-all`, about $1.75 at measured rates)
  without approval.
- Run Stage 4 ingestion.
- Push to GitHub.
