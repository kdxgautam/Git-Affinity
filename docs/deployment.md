# Deployment

## Architecture

All resources are in GCP project `project-2d06ae6e-1f76-495e-809` (number 765180907510), region `asia-southeast1`.

- **Cloud Run service `git-affinity`**: one container (see `Dockerfile`) that serves the FastAPI API under `/api/*` and the compiled React app. It runs as `git-affinity-run@project-2d06ae6e-1f76-495e-809.iam.gserviceaccount.com`. Public URL: `https://git-affinity-765180907510.asia-southeast1.run.app`.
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
- **GitHub OAuth app**: its callback URL must be `https://git-affinity-765180907510.asia-southeast1.run.app/auth/github/callback`, matching `GITHUB_REDIRECT_URI`. No scopes are requested, and access tokens are revoked right after reading the user's id and login.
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
- `.github/workflows/deploy.yml` runs after a successful CI run for a push to `main` (`workflow_run`). It can also be started by hand (`workflow_dispatch`). It checks out the commit that CI tested and authenticates through WIF. It then builds and pushes `app:<short-sha>` and runs `gcloud run services update git-affinity --image=... --update-env-vars=GIT_COMMIT=<short-sha>`, which changes only the image and `GIT_COMMIT`. Finally it checks that `/api/health` and `/api/search?q=voice%20agents&limit=3` return 200. Deployments are serialized and never cancelled.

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
