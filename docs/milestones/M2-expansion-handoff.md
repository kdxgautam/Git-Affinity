# Production embedding expansion and M3: handoff (paused 2026-12-08 on request)

> **Superseded:** completed on 2026-12-08. Results are in `M2.md` §10.

No process is running and no spend reservation is open. Nothing has been pushed.

## Workstream A: production embedding expansion (main)

| Step | Status |
|---|---|
| Profile freshness fix (`a0640e2`) | Done. Source key `sk1` covers content_hash + full name + organisation + language + license; Python and SQL keys are tested to match |
| Quality features (4,846 eligible) | Done |
| Manifest `prod-20261208b` | Frozen: 4,846 repositories, sha256 `d65aa554…5f2f5d` |
| Document registration (`v1`) | Done in 2,346 s: 4,846 profiles, 25,575 chunks (chunks registered, never embedded) |
| Fresh estimate | Done in 1,927 s: 3,581 profiles to embed, **1,265 cache hits**, 7.96M tokens, **$1.5914** (cap $2.50), 16 truncated |
| Embedding run `51759d88…` | **Did not embed anything.** Lock was lost before the first batch (see below) |
| Spend | **$0.00 added.** Ledger is unchanged at $0.8491, 106 committed entries, 0 unknown |

### Production semantic index is currently empty

Re-registering the 1,297 existing profiles with the new freshness key superseded the
old documents and deactivated their index entries. The new profile documents have no
active index entries yet. `embed verify` reports `eligible_with_fresh_active_profile:
0`, so **semantic search returns nothing until the run completes**. The vectors are not
lost: 1,265 of the new inputs are byte-identical to cached vectors and will be
re-indexed without API calls.

### Lock-loss false positive (a genuine reliability issue)

The embedding run held the space lock while preparing inputs for about 30 minutes,
before reaching the first batch. Preparation ran token counting over 4,846 profiles of
up to 24,000 characters each. The cl100k fallback is synchronous CPU work, and it
starved the event loop, so the heartbeat's 15 s timeout fired (`heartbeat failed:
TimeoutError`). The guard then stopped the run as designed, so no writes or spend
happened.

The cause is client-side event-loop starvation, not Neon. Proposed fix, not
implemented:
- run tiktoken counting in a worker thread (`asyncio.to_thread`) in
  `embeddings/tokens.py`;
- optionally, do input preparation (no database writes) **before** taking the space
  lock, and re-check `unindexed_documents` inside the lock.

The run row `51759d88` is still `running` because nothing writes after a lost lock. The
next run on the same space is not blocked: the session lock went with the dropped
connection.

## Workstream B: M3 (branch `m3-search`, worktree `../Git-Affinity-m3`)

| Commit | Content |
|---|---|
| `1dc7a5a` | Migration `0004_search_index`, token map (C++/C++17, C#, .NET/ASP.NET, Node.js, Next.js, CI/CD, K8s), lexical documents and refresh, name and lexical sources |
| `54a5ad2` | Semantic source (exact, HNSW iterative/overfetch, exact fallback, forced index use), license in the lexical key |
| `7c0a829` | `search` CLI (`refresh`, `query`, `coverage`, `benchmark`, `smoke`), `eval_data/search-benchmark-v1.json` |

- **Local tests:** 718 passed, 2 skipped. Ruff and strict mypy are clean.
- **Not done:**
  - Neon steps: `pg_trgm` check, `0004`, lexical refresh, benchmark (query embeddings capped at $0.05) and smoke.
  - `M3.md`.
  - Merging `m3-search` into `main`.

## Resume order

1. **Fix the false positive:** move tiktoken counting to a thread, add a test, commit
   on main.
2. **Re-run the expansion** (the estimate stays valid unless content changed):

   ```bash
   uv run git-affinity embed run --provider gemini --builder v1 --representation profile \
       --scope subset:prod-20261208b --max-cost-usd 2.50
   uv run git-affinity embed verify --provider gemini --builder v1 --manifest prod-20261208b
   uv run git-affinity embed run ... (same arguments: incremental rerun, expect 0 requests)
   ```

   Then update `M2.md` §10 with the measured results.
3. **Rebase `m3-search` onto main, then do the Neon steps:**

   ```bash
   uv run git-affinity db migrate                     # applies 0004 (additive)
   uv run git-affinity search refresh
   uv run git-affinity search coverage --manifest prod-20261208b
   uv run git-affinity search benchmark --manifest prod-20261208b --max-cost-usd 0.05
   uv run git-affinity search smoke --manifest prod-20261208b
   ```

4. Write `M3.md`, merge `m3-search` into main, and commit locally.
