# DockProof release platform

DockProof provides a shared preview and staging environment. The dashboard records the reviewed base and head, the image built from that head, the required GitHub CI runs, and the approval to deploy that exact digest.

## Local workflow

Use Python 3.12+ and Node.js 22+. From the repository root, install the Python package with `python -m pip install -e ".[dev]"`, and run `npm ci` in `web/`.

Copy `.env.example` to `.env`. Set `DOCKPROOF_RELEASE_PROVIDER=fake` and keep the dashboard origin at `http://localhost:3000`. Point the API and worker at the same SQLite file. Use a fresh database if switching between offline fixtures and Render. The registered project and target identifiers are persistent.

Run `alembic upgrade head` before starting a fresh database or a database already managed by Alembic. For an older local database created by the application, back it up and confirm that it already contains the schema through `a1b2c3d4e5f6`, including `review_sessions.source_delivery_id` and its unique index. If it matches that baseline and has no Alembic revision, run `alembic stamp a1b2c3d4e5f6` once, followed by `alembic upgrade head`.

Start the processes in three terminals.

```sh
# Repository root
python -m dockproof.cli serve --reload

# Repository root, same settings and database
python -m dockproof.worker

# web/
npm run dev
```

Open `http://localhost:3000` and start a local demo session. Select **Baseline**, request a preview, approve its digest for staging, and promote. Open **Environments** to inspect the staged version and deployment events. The fake provider uses durable release operations and serves synthetic version responses. The **Updated release** fixture creates a second verified release for restore. **Staging health failure** succeeds in preview and fails staging. The shared preview is retained until its TTL expires and placeholder cleanup succeeds. Set `DOCKPROOF_PREVIEW_TTL_MINUTES=1` before startup for a short local demo.

Local installations can also use the Guarded Coding Agent and standalone CI review fixtures. Keep the local API on loopback and forward only its signed webhook path if using a tunnel.

## Register the hosted demo

The DockProof Blueprint is preconfigured for [Pyara-Singh/PR2-demo](https://github.com/Pyara-Singh/PR2-demo) and its pinned bootstrap image. Use that repository and digest for the original hosted demo, or follow the bootstrap steps below for another installation.

Existing deployments can keep their current database URL, Render service IDs, and image references. DockProof also accepts existing `PR_AGENT_` environment settings for their active project configuration.

1. Create a dedicated public demo repository with the contents of [demo-repo](../demo-repo), including its hidden `.github/workflows` directory. Protect its default branch and restrict writes to the release branch prefix (by default, `demo/`) to maintainers. Configure the demo package as public in GHCR, which allows the API to confirm current PR metadata and Render to pull the synthetic image with no registry credential. Keep all non-demo data in private repositories.
2. For a new installation, dispatch `build-release.yml` on the protected default branch with a fresh deployment UUID, that branch's full commit SHA, and `placeholder=true`. Use the digest from the workflow's `release.json` in both entries of [render.yaml](../render.yaml) and in `DOCKPROOF_PLACEHOLDER_DIGEST`. Set `DOCKPROOF_PLACEHOLDER_SHA` to the revision reported by that image. Keep the placeholder, current staging image, and previous verified staging image in GHCR.
3. Create the Neon database and run `alembic upgrade head` against it from the checkout before booting hosted services. Use a TLS URL such as `postgresql+asyncpg://USER:PASSWORD@HOST/DB?ssl=require`. Escape reserved URL characters in the credentials.
4. Use the Render Blueprint for the two image services and the API. Set the service IDs and HTTPS origins in the API and worker configuration, along with the repository ID, repository name, protected branch, fixed image path, and bootstrap digest. Supply the same project configuration to both. Render must send traffic only to deployments passing `/healthz`. Use the same image path for both services and disable external deployment triggers while running the demo. The first DockProof staging promotion establishes the first recorded staging release.
5. Create a GitHub OAuth app with callback `https://<dashboard>/api/v1/auth/callback`. Set `DOCKPROOF_WEB_URL` to the dashboard origin and use stable numeric GitHub IDs in the comma-separated member and reviewer allowlists. Put the OAuth credentials in the API's environment. Deploy the Next.js project from `web/` on Vercel, with server-only `API_UPSTREAM_URL` set to the Render API origin. Dashboard requests use the same-origin proxy. Unauthenticated visitors see a synthetic example. Local code execution routes are disabled in hosted API mode.
6. Register a GitHub pull-request webhook on the demo repo, pointing directly at the Render API's `/api/v1/webhooks/github` path. Use the same webhook secret as the API and select JSON delivery. The handler acknowledges after committing the delivery and review job. To replay a missed delivery after a cold start, wake the API through `/api/v1/health`, then use GitHub's redelivery control.
7. Set `DOCKPROOF_RELEASE_REQUIRED_CHECKS=dockproof-ci` on the API and worker. To require multiple Actions jobs, list unique job names separated by commas. Configure those jobs to report on the PR head SHA. The included workflow runs on push to `demo/**`. Keep workflow changes and writes to the eligible release branches restricted to trusted maintainers.
8. Start the worker on the operator machine with the same database and project settings. Provide the Render API token and a GitHub operations token scoped to the demo repository with pull request, contents, and checks read permissions and Actions write permission. Keep both tokens on the worker. The hosted API queues exact-commit checks through the worker, which reads GitHub with its scoped token.

The hosted setup uses the providers' entry-level plans. Check the active limits before a demo and allow time for Render cold starts. See [Render Free](https://render.com/docs/free), [Render image deployment](https://render.com/docs/deploying-an-image), [Render Blueprints](https://render.com/docs/blueprint-spec), [Neon plans](https://neon.com/docs/introduction/plans), and [Vercel Hobby](https://vercel.com/docs/plans/hobby).

## Release policy and recovery

- Staging requires an open eligible PR, successful required GitHub Actions checks for its exact head SHA, a verified preview, and an explicit approval of its digest. Pending, missing, skipped, or failed checks block approval and promotion. The worker verifies the live preview again before approval and before staging submission with Render. Both probes require an explicit healthy response and matching commit. The approval and submission events record the check run IDs.
- Approval data is immutable. Snapshot invalidation and preview expiration remove its eligibility. The worker checks the current GitHub revision immediately before mutation and records a timeline event if it moves after submission. Use **Refresh PR from GitHub** to pick up a base branch change that arrived without a PR webhook.
- GitHub workflow dispatch and Render submission intent are persisted before their network calls. The worker correlates GitHub runs by deployment UUID and Render deploys by API trigger, submission window, and resolved digest. A build that reaches its deadline before Render submission releases its preview reservation. If Render submission has already occurred and its outcome is uncertain, DockProof retains the reservation while it reconciles. Inspect the provider logs and the operation timeline while the reservation remains held. Avoid submitting replacement deploys while the worker is reconciling.
- A successful operation requires Render's deploy ID and live status, an exact resolved digest, and matching app health and revision probes. The dashboard preserves the last verified deployment and displays it separately from the latest attempt. A failed staging operation reports whether the previous deployment was independently verified. Restore creates a new staging deployment from the retained digest.
- Before a restore, the confirmation displays the destination revision and image digest. If staging or the available restore target changes while the confirmation is open, reopen it to review the updated values.
- Preview readiness starts the TTL. An expired or invalid assignment retains the slot until the pinned placeholder passes verification. A definitive placeholder failure schedules a later cleanup attempt and keeps the slot unavailable meanwhile.

## Verify a hosted release

1. Open a PR from a maintainer-owned demo branch. Confirm the dashboard shows the PR head commit and a successful `dockproof-ci` run for that commit. Push a failing test to a separate demo branch to see the release gate block approval.
2. Deploy a preview and inspect the build artifact, the digest, and `/version`. Approve and promote that exact digest. Check that staging serves the same revision.
3. Push another commit and confirm the old preview approval cannot authorize it. Wait for placeholder verification before assigning the next preview.
4. Open a demo PR with `FAIL_IN_STAGING = True` in `app.py`. The preview remains healthy. Attempt staging promotion after a good baseline, wait for Render to reach a terminal state, and verify the previous release at `/version`.
5. Promote a second healthy version, then restore the previous release. Check the timeline and GitHub/Render logs. Record actual timing and results from your deployment.


## Health and demo availability

The API exposes `/api/v1/health` for process liveness, `/api/v1/ready` for database readiness,
and `/api/v1/system/status` for API, database, and worker status. The public dashboard
includes an interactive browser-only simulation. Live operations use the operator worker,
including the fresh preview verification required for approval.
