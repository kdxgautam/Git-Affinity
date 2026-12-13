# Deployment

## Architecture

All resources are in GCP project `project-2d06ae6e-1f76-495e-809` (number 765180907510), region `asia-southeast1`.

- **Cloud Run service `git-affinity`**: one container (see `Dockerfile`) that serves the FastAPI API under `/api/*` and the compiled React app. It runs as `git-affinity-run@project-2d06ae6e-1f76-495e-809.iam.gserviceaccount.com`. Production domain [GitAffinity](https://gitaffinity.kdxgautam.tech). The [original endpoint](https://git-affinity-765180907510.asia-southeast1.run.app) stays enabled for clients and probes.
- **Cloud Run job `git-affinity-bench`**: runs `git-affinity search benchmark` from the same image. The job `git-affinity-embed` runs embedding batches. CI/CD does not update either job. Their image is changed by hand when needed (`gcloud run jobs update <job> --image=...`).
- **Cloud Run job `git-affinity-drain`**: runs `git-affinity recommend drain` to finish queued profile enrichment, with a ledger-based daily cap of $0.50. Cloud Scheduler job `git-affinity-drain-hourly` (`17 * * * *`, asia-southeast1) triggers it as `git-affinity-run`. The deploy workflow updates its image together with the service.
- **Artifact Registry**: `asia-southeast1-docker.pkg.dev/project-2d06ae6e-1f76-495e-809/git-affinity/app`, tagged with the 7-character commit SHA.
- **Secret Manager**: the secrets are mounted as environment variables on the service and jobs. They are configured on the service, not in CI.
  - `git-affinity-database-url` → `DATABASE_URL`
  - `git-affinity-github-token` → `GITHUB_TOKEN`
  - `git-affinity-session-secret` → `SESSION_SECRET` (signs session cookies)
  - `git-affinity-github-client-secret` → `GITHUB_CLIENT_SECRET` (`GITHUB_CLIENT_ID` and `GITHUB_REDIRECT_URI` are plain env vars)
  - `git-affinity-database-direct-url`
  - `git-affinity-openai-key`
- **GitHub OAuth app**: after the domain switch the callback URL must be `https://gitaffinity.kdxgautam.tech/auth/github/callback`, matching `GITHUB_REDIRECT_URI`. No scopes are requested, and access tokens are revoked right after reading the user's id and login.
- **Neon PostgreSQL** with pgvector is the production database, reached through `DATABASE_URL`.
- **Vertex AI** (Gemini embeddings) is called with the runtime service account's credentials (`GOOGLE_CLOUD_PROJECT`, `EMBED_GEMINI_LOCATION`). No API key is needed.
- **Workload Identity Federation**: GitHub Actions authenticates to GCP with OIDC. No JSON keys exist.
  - Pool `github`, provider `github-actions`: `projects/765180907510/locations/global/workloadIdentityPools/github/providers/github-actions`. Its issuer is `https://token.actions.githubusercontent.com` and it only accepts tokens with `assertion.repository == "kdxgautam/Git-Affinity"`.
  - The deployer service account is `github-deployer@project-2d06ae6e-1f76-495e-809.iam.gserviceaccount.com`. It has `roles/run.developer` on the project, `roles/artifactregistry.writer` on the `git-affinity` repository, and `roles/iam.serviceAccountUser` on `git-affinity-run` only.
  - `principalSet://iam.googleapis.com/projects/765180907510/locations/global/workloadIdentityPools/github/attribute.repository/kdxgautam/Git-Affinity` has `roles/iam.workloadIdentityUser` on the deployer service account.

## CI/CD

- `.github/workflows/ci.yml` runs on pushes and pull requests to `main`. Newer runs on the same ref cancel older ones.
  - The `python` job starts a `pgvector/pgvector:pg17` service container with database `git_affinity_test` on `localhost:55432`. The migrations create the extensions. The job then runs `uv sync --frozen`, `ruff check`, `ruff format --check`, `mypy` and `pytest -q`. The unit tests use dummy settings and never read `.env*`. The `live` tests are skipped. No secrets are used.
  - The `frontend` job runs `npm ci`, `npm run build`, installs Playwright Chromium and runs `npm run test:e2e`. The e2e tests mock every API route.
- `.github/workflows/deploy.yml` runs after a successful CI run for a push to `main` (`workflow_run`). It can also be started by hand (`workflow_dispatch`). It checks out the commit that CI tested and authenticates through WIF. It then builds and pushes `app:<short-sha>` and runs `gcloud run services update git-affinity --image=... --update-env-vars=GIT_COMMIT=<short-sha>`, with concurrency 12 and max instances 2. It also updates the drain and catalogue job images. Finally it checks that `/api/health`, `/api/ready`, the policy pages and `/api/search?q=voice%20agents&limit=3` return 200. Deployments are serialized and never cancelled.

### Repository variables

These values are not secrets. Set them with `gh variable set`:

| Variable | Value |
|---|---|
| `GCP_WIF_PROVIDER` | `projects/765180907510/locations/global/workloadIdentityPools/github/providers/github-actions` |
| `GCP_DEPLOY_SA` | `github-deployer@project-2d06ae6e-1f76-495e-809.iam.gserviceaccount.com` |

## Manual deployment

```sh
TAG=$(git rev-parse --short=7 HEAD)
IMG=asia-southeast1-docker.pkg.dev/project-2d06ae6e-1f76-495e-809/git-affinity/app:$TAG
docker build -t "$IMG" . && docker push "$IMG"
gcloud run services update git-affinity --region asia-southeast1 \
  --image="$IMG" --update-env-vars=GIT_COMMIT=$TAG
```

Never use `--set-env-vars` or `--set-secrets`. They replace the whole set and would drop the mounted secrets.

## Rollback

```sh
gcloud run revisions list --service git-affinity --region asia-southeast1
gcloud run services update-traffic git-affinity --region asia-southeast1 --to-revisions=<rev>=100
```

After a rollback, traffic stays pinned to that revision. Later deployments, from CI or by hand, create new revisions that receive 0% of traffic, and the smoke test then checks the pinned revision. When the fix is deployed, send traffic to the newest revision again with `gcloud run services update-traffic git-affinity --region asia-southeast1 --to-latest`.


## Public beta rollout and operations

Use the direct connection from an operator environment and run
`uv run git-affinity db migrate` before switching traffic. M17 adds tables
in 0012_launch and 0013_abuse. The web service uses pooled SQL. Do not
grant the public API database migration privileges just to automate this step.
Old cookies require a new sign-in. Keep the GitHub callback, public origin
and canonical URL aligned. Follow the [production domain procedure](#production-domain).

The daily catalogue job runs at 03:15 UTC with `ingest maintain --apply
--gemini-daily-usd 0.10`. It also cleans up expired data. Keep the daily
schedule independent of the hourly drain. Check last successful executions,
scheduler attempts, coverage_gap and the spend ledger after deploying.

The dashboard and policies in ops/monitoring scope to the production region.
Attach the existing verified email channel when provisioning the policies.
The beta policy watches dependency and quota events and incomplete indexing.
The latency policy watches sustained p95 latency. A service-specific exclusion
on the default logging sink drops new API, OAuth and query-bearing Cloud Run
request records. Retain structured timings. Check other sinks separately.

For private export use a protected workstation and a private directory outside
the repository. Set `umask 077`, then run
`uv run git-affinity launch feedback --limit 100 > feedback.jsonl`.
Paginate using `--before` with the last ID. Delete copies promptly.
The report command returns aggregate event counts without messages.

### Incident response

- **GitHub outage.** Check provider status and quota warnings. Leave public
  search enabled. Pause the drain and discovery schedule during sustained
  failures. Sign-in may fail and cached activity can be used for seven days.
  Resume both schedules and verify cleanup on recovery.
- **Gemini outage or unexpected spend.** Set PUBLIC_SEMANTIC_EMBEDDING=false
  and PUBLIC_DAILY_EXTERNAL_EMBED_USD=0 on the service. Pause the hourly drain
  and remove the catalogue job's Gemini flag. Check reserved and unknown
  charges with `git-affinity embed status` before resuming. Keep keyword search.
- **Neon outage.** Compare health with readiness, verify pooled and direct
  endpoints and inspect pool timeouts. Pause workers, avoid reconnect storms,
  and verify a cached query and session lookup before resuming.
- **Traffic spike.** Compare 429s with 5xx, CPU and pool_peak. Keep the two
  instance ceiling. Shed uncached inference first. Check for shared-IP effects.
- **Broken deployment.** Review the failing revision and CI smoke tests.
  Use the traffic rollback procedure only to a compatible image. If returning
  to M16, disable sign-in or rotate the session signing secret before routing
  traffic, since old code cannot enforce revoked sessions. Leave the additive
  tables intact. Restore both worker images separately and verify readiness,
  deletion, scheduler state and the next successful executions.

## Production domain

The target is [gitaffinity.kdxgautam.tech](https://gitaffinity.kdxgautam.tech).
Use the existing Singapore service. [Cloud Run direct mapping](https://cloud.google.com/run/docs/mapping-custom-domains)
is Preview. Google warns about latency and limited support. It manages certificate
issuance and renewal without a separate load balancer. Leave DNS in place.

1. Verify the **Domain** property `kdxgautam.tech` in [Search Console](https://search.google.com/search-console)
   as the account creating the mapping. If required, add Google's exact TXT
   token at the apex alongside existing values. Keep portfolio records,
   nameservers and other services untouched. The HTML file for a URL prefix
   cannot establish ownership of the parent domain.
2. Check ownership and create the mapping once. Do not override another mapping.

   ```sh
   gcloud domains list-user-verified
   gcloud beta run domain-mappings create --service git-affinity --region asia-southeast1 --domain gitaffinity.kdxgautam.tech
   gcloud beta run domain-mappings describe --region asia-southeast1 --domain gitaffinity.kdxgautam.tech --format='yaml(status.resourceRecords,status.conditions)'
   ```

3. Add only the returned record for `gitaffinity` (expected CNAME to
   `ghs.googlehosted.com.`, TTL 300). Stop if an unrelated record conflicts.
   Wait for Ready and check HTTPS without bypassing certificate verification.
   The verification file should match the committed copy exactly.

   ```sh
   curl -fsS https://gitaffinity.kdxgautam.tech/google4d16f22d302dc003.html | cmp - frontend/public/google4d16f22d302dc003.html
   ```

4. Coordinate the [GitHub OAuth app](https://github.com/settings/developers)
   change with deployment. Use homepage `https://gitaffinity.kdxgautam.tech`
   and callback `https://gitaffinity.kdxgautam.tech/auth/github/callback`.
   Sign-in can be interrupted while the two settings differ. Set the Actions
   repository variable and run Deploy against the CI-tested main commit.

   ```sh
   gh variable set SITE_ORIGIN --body https://gitaffinity.kdxgautam.tech
   gh workflow run deploy.yml --ref main
   ```

   Deploy checks HTTPS, builds the SEO files with `VITE_SITE_ORIGIN`, and sets
   `GITHUB_REDIRECT_URI` on the same revision. Without the variable the pipeline
   keeps the original endpoint. Both Cloud Run aliases preserve API, worker,
   validation, static asset and health requests. Public pages redirect with 308
   and preserve query strings. Browsers carry the search fragment. Login starts
   on the callback host. Cookies remain host-only, Secure, HttpOnly and SameSite
   Lax. Users sign in again on the new host. Writes require same-origin browser
   requests. No credential sharing with the portfolio.
5. Check a shared search link from the old site, filters and signed-out For You.
   Using a disposable account, sign in, save an interest, reload recommendations
   and verify deletion revokes access in a second session. Confirm worker and
   monitoring status. In Search Console add the URL prefix
   `https://gitaffinity.kdxgautam.tech/`, verify ownership, submit
   [sitemap.xml](https://gitaffinity.kdxgautam.tech/sitemap.xml) and inspect the
   homepage. Keep the verification file and domain TXT record.
6. For rollback, reset GitHub's callback and homepage to the original
   `https://git-affinity-765180907510.asia-southeast1.run.app` host with
   the same paths. Delete the Actions `SITE_ORIGIN` variable and redeploy,
   or restore the previous revision immediately using the incident procedure.
