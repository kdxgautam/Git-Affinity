# M23 · Stage 1 Dark-Deploy Rollout Checklist

**Status:** Release branch prepared locally (NOT pushed, merged, migrated, or deployed). Explicit user authorization is required before any push, production database migration, flag change, or Cloud Run deployment.

Matches the production architecture in [deployment.md](deployment.md) and [deploy.yml](../.github/workflows/deploy.yml): GCP Cloud Run `git-affinity` (`asia-southeast1`, `concurrency=12`, `max-instances=2`), Neon PostgreSQL (`DATABASE_DIRECT_URL` for migrations, pooled `DATABASE_URL` for serving), Secret Manager, and GitHub Actions WIF.

---

## 0. Hard preconditions (stop if any item is unchecked)

- [ ] **Explicit user authorization** for: (a) branch push/PR, (b) Neon production migration `0014_m23_profiles_and_policy`, and (c) Cloud Run deployment.
- [ ] **Clean release branch:** PR comes from `release/m23-stage1` branched directly from `main` — containing only M23 implementation, tests, and this checklist (no research reports, local demo/benchmark scripts, `.env*`, credentials, or unnecessary dependencies).
- [ ] **Record current rollback baseline** before any change:
  ```bash
  gcloud run revisions list --service git-affinity --region asia-southeast1 --limit 5
  # Save active 100% traffic revision name as PREV_REV
  ```
- [ ] **Verify Neon snapshot / restore point** exists before running schema migration `0014_m23_profiles_and_policy`.
- [ ] **Confirm zero paid/OpenAI risk:** no OpenAI calls added; no repository re-embedding scheduled; all M23 flags default off/safe.

---

## 1. CI gates (must pass before merging to `main`)

`.github/workflows/ci.yml` runs on PRs to `main` (and blocks `deploy.yml` on `main` until green):

- [ ] `ruff check src tests migrations scripts` passes.
- [ ] `ruff format --check src tests migrations scripts` passes.
- [ ] `mypy` passes cleanly (`strict = true`).
- [ ] `pytest -q` passes (including `test_migrations.py`, `test_user_preferences.py`, `test_launch.py`, `test_m23_integration.py`, `test_recommend_jobs.py`, `test_m23_features.py`, and `test_auth.py`).
- [ ] `frontend`: `npm ci && npm run build && npm run test:e2e` passes (including flags-off parity check).
- [ ] Migration `0013_abuse → 0014_m23_profiles_and_policy` verified against isolated PostgreSQL, and previous `main` application compatibility verified against the `0014` schema.

---

## 2. Database migration (additive, run *before* traffic switches)

Run from a protected operator environment using the **direct** Neon URL (`DATABASE_DIRECT_URL`). Never grant the public Cloud Run API migration privileges.

- [ ] Confirm current Neon Alembic revision is `0013_abuse`.
- [ ] Apply additive migration `0014_m23_profiles_and_policy`:
  ```bash
  uv run git-affinity db migrate
  ```
  *(Adds default-valued columns on `user_preferences`, nullable attribution columns on `launch_events`, and new empty tables `developer_profiles` and `repository_contribution_policy`. Zero row rewrites, zero drops, zero changes to `repositories` or `embedding_index_entries`. Safe while the previous revision continues serving.)*
- [ ] Verify post-migration state read-only:
  - `alembic_version = '0014_m23_profiles_and_policy'`
  - Active V1 `catalog` embedding count unchanged (`embedding_index_entries`)
  - `spend_ledger` has `0` unexpected `reserved`/`unknown` rows
  - Previous revision continues returning `200` on `/api/health`, `/api/ready`, and `/api/search`
- [ ] Leave `repository_contribution_policy` empty during Stage 1; it is only queried when `RECOMMEND_CONTRIB_POLICY_VERSION` is switched away from `m20`.

---

## 3. Dark deploy with all M23 flags defaulted off

Merge the approved PR to `main` (triggers `.github/workflows/deploy.yml`) **or** run the manual deploy command using `--update-env-vars` (**never** `--set-env-vars` or `--set-secrets`, which drop mounted secrets).

Confirm all runtime flags remain at safe defaults on the deployed revision:

| Env var | Stage 1 value | Effect |
| --- | --- | --- |
| `RECOMMEND_ELIGIBILITY_POLICY` | `off` | Existing candidate pool unchanged |
| `RECOMMEND_CONTRIB_POLICY_VERSION` | `m20` | Existing policy behavior unchanged; sidecar not queried |
| `RECOMMEND_DEV_PROFILE_MODE` | `off` | Developer profile endpoints return disabled; zero profile synthesis or UI panel |
| `RECOMMEND_SECTIONS` | `default` | Existing single `For You` feed |
| `RECOMMEND_FEEDBACK_RERANK` | `false` | Existing feedback suppression unchanged |
| `PUBLIC_SEMANTIC_EMBEDDING` | *(unchanged)* | Emergency kill switch stays available |
| `PUBLIC_DAILY_EXTERNAL_EMBED_USD` | *(unchanged, `$0.50` cap)* | Existing durable daily cap intact |

Verify worker job images updated cleanly by `deploy.yml`:
- [ ] `git-affinity` serving new revision at `100%`
- [ ] `git-affinity-drain` updated to matching `<short-sha>` image
- [ ] `git-affinity-catalogue` updated to matching `<short-sha>` image

---

## 4. Stage 1 smoke checks & 24-hour observation

Run against the production origin immediately after deploy:

- [ ] `/api/health` → `200 {"status":"ok"}`
- [ ] `/api/ready` → `200 {"status":"ready"}`
- [ ] `/api/search?q=voice%20agents&limit=3` → `200` with unchanged general search results
- [ ] `/api/me/profile` and `/api/me/feedback` unauthenticated → `401`
- [ ] `/privacy.html`, `/terms.html`, `/robots.txt`, `/sitemap.xml` → `200`
- [ ] Sign in with a disposable/operator GitHub account:
  - [ ] Existing `For You` single feed loads normally (`sections` null, `variant` null, no `contribution_policy` or `section` fields on cards)
  - [ ] `/api/me/profile` returns `200 {"mode_flag": "off", "enabled": false, "profile": null, "enrichment": null}` and `developer_profiles` remains empty
  - [ ] `POST /api/me/profile/refresh` returns `404`
  - [ ] Developer profile panel, `Learning goals`, `Dismissed topics`, and `Policy:` pills remain hidden
  - [ ] Edit and save interests/languages/topics → reload persists cleanly (`corrections_version` increments)
  - [ ] `Interested` / `Not interested` / `Hide` / `Undo` (`DELETE /api/recommendations/feedback/{id}`) works cleanly
  - [ ] Account deletion on disposable test account wipes `developer_profiles`, `user_preferences`, `github_user_profiles`, `recommend_jobs`, sessions, and feedback
- [ ] Observe Cloud Monitoring for **24 hours**:
  - `5xx` error rate `< 1%`
  - Pool timeouts (`503`) = `0`
  - Recommendation warm p95 unchanged vs pre-deploy baseline
  - `spend_ledger` velocity normal (zero unexpected Vertex calls, zero OpenAI calls)
  - `git-affinity-drain` hourly schedule succeeding cleanly

---

## 5. Rollback plan (instant, zero data loss)

- **Flag rollback (for Stage 2+ later, seconds, no redeploy):**
  ```bash
  gcloud run services update git-affinity --region asia-southeast1 \
    --update-env-vars="RECOMMEND_ELIGIBILITY_POLICY=off,RECOMMEND_CONTRIB_POLICY_VERSION=m20,RECOMMEND_DEV_PROFILE_MODE=off,RECOMMEND_SECTIONS=default,RECOMMEND_FEEDBACK_RERANK=false"
  ```
- **Image/revision rollback (if Stage 1 code itself misbehaves):**
  ```bash
  gcloud run services update-traffic git-affinity --region asia-southeast1 \
    --to-revisions="$PREV_REV"=100
  ```
  - Leave additive `0014` tables and nullable/defaulted columns intact — **do not run `downgrade` in production** (previous revision ignores the new tables/columns safely).
  - Restore `git-affinity-drain` and `git-affinity-catalogue` images to the prior `<short-sha>` if worker behavior regressed.
  - Note: after pinning traffic to `$PREV_REV`, remember later deploys receive `0%` traffic until `update-traffic --to-latest` is run.
- **Cost / Vertex kill switch:**
  ```bash
  gcloud run services update git-affinity --region asia-southeast1 \
    --update-env-vars="PUBLIC_SEMANTIC_EMBEDDING=false,PUBLIC_DAILY_EXTERNAL_EMBED_USD=0"
  ```
  Then pause `git-affinity-drain-hourly` and check `git-affinity embed status` for any `reserved`/`unknown` rows.

### Immediate rollback triggers
- `/api/ready` failing or sustained `5xx > 1%`
- Any database `pool_timeout` (`503`) spike
- Sustained recommendation p95 `> 750 ms`
- Unexpected `spend_ledger` increase or any `unknown` reservation spike
- Auth/CSRF/deletion regression on disposable account check

---

## 6. Exit criteria to begin Stage 2 (internal canary)

Only after Stage 1 passes 24h observation cleanly **and** the user approves separately:
1. Build and run a separately reviewed, dry-runnable production loader for `repository_contribution_policy` (`m22-contribution-policy-v2.1`, keeping `unknown != closed`).
2. Test `RECOMMEND_ELIGIBILITY_POLICY=stars30`, `RECOMMEND_CONTRIB_POLICY_VERSION=v2.1`, `RECOMMEND_DEV_PROFILE_MODE=deterministic`, `RECOMMEND_SECTIONS=profile_aware`, `RECOMMEND_FEEDBACK_RERANK=false` on a single canary revision and verify the developer profile panel renders honestly without proficiency scores.
