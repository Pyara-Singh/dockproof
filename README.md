# DockProof

[![CI](https://github.com/Pyara-Singh/dockproof/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Pyara-Singh/dockproof/actions/workflows/ci.yml)

DockProof is a release gate for GitHub pull requests. It verifies CI for the exact commit, checks that a live preview serves that commit, and requires a reviewer to approve its image digest before deploying it to staging. If a release needs to be undone, DockProof redeploys a previously verified digest.

[**Live demo**](https://dockproof-eta.vercel.app) · [**Verified release evidence**](docs/hosted-demo-evidence.md) · [**Setup and operations**](docs/releases.md)

The hosted demo shows a sample release to visitors. Live deployment actions require an authorized GitHub account. The local demo runs the full workflow with simulated providers.

![DockProof brand card](docs/images/dockproof.png)

## Verified results

| Hosted test | Result |
| --- | --- |
| Staging and rollback rehearsal | Two synthetic changes reached live staging. Rollback restored the baseline digest in **41 seconds**, and the staging endpoint returned the original commit. [Deployment evidence](docs/hosted-demo-evidence.md#second-release-and-live-rollback) |
| Exact-commit release gate | GitHub Actions passed on demo PR #4's exact head SHA. The Render preview passed its health check and served the same SHA from the verified image. [CI and preview evidence](docs/hosted-demo-evidence.md#exact-commit-release-gate) |

The staging and rollback rehearsal predates the current gate. The current gate ran through live preview on PR #4, and the automated release test covers staging, rollback, and CI failures.

## How it works

1. **Register the revision.** A signed pull request webhook records the base and head commits in PostgreSQL.
2. **Verify CI and preview.** DockProof checks the configured GitHub Actions jobs against the head SHA. The worker builds an image, deploys it to Render, and verifies the digest, health check, and live revision.
3. **Approve and promote.** The reviewer approves the exact preview digest. DockProof rechecks CI and revision eligibility before the worker submits the same image to staging. A new commit or an expired preview invalidates the approval for promotion.
4. **Restore from release history.** The dashboard shows the destination revision and digest before rollback. The worker verifies the restored staging version.

```mermaid
flowchart LR
    GH["GitHub PR and Actions"] --> API["FastAPI release gate"]
    UI["Next.js dashboard"] --> API
    API --> DB[("PostgreSQL queue and audit trail")]
    DB <--> W["Release worker"]
    W --> IMG["GitHub Container Registry"]
    W --> P["Render preview"]
    W --> S["Render staging and rollback"]
```

The release queue stores provider submission attempts so the worker can reconcile an ambiguous response without issuing a duplicate deployment. Each promotion records the build, approval, CI runs, and resolved image. [Architecture decisions](docs/architecture.md)

## Run the local demo

Requires **Python 3.12+**, **Node.js 22+**, and Git. The simulated workflow uses SQLite and does not require provider credentials.

From the repository root, create a virtual environment and install the backend.

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
cp .env.example .env
```

On Windows PowerShell, activate with `.\.venv\Scripts\Activate.ps1` and copy the file with `Copy-Item .env.example .env`.

Set these values in `.env`.

```dotenv
DOCKPROOF_RELEASE_PROVIDER=fake
DOCKPROOF_PREVIEW_TTL_MINUTES=1
```

Start the API, worker, and web app in separate terminals. Activate the same virtual environment for the worker.

```sh
# Repository root
alembic upgrade head
python -m dockproof.cli serve

# Repository root, in a second terminal
python -m dockproof.worker

# In a third terminal
cd web
npm ci
npm run dev
```

Open [localhost:3000](http://localhost:3000), select **Start local demo session**, then choose **Baseline**. Deploy the preview, approve its digest, and promote it. After the preview expires and cleanup finishes, repeat with **Updated release**. Open **Environments** and select **Restore previous release** to verify rollback.

## Tests and project layout

```sh
python -m ruff check dockproof tests
python -m pytest -q
python -m unittest discover -s demo-repo
cd web
npm ci
npm run build
```

| Path | Contents |
| --- | --- |
| [`dockproof/`](dockproof/) | FastAPI control plane, CI policy, release worker, and provider adapters |
| [`web/`](web/) | Next.js release dashboard |
| [`migrations/`](migrations/) | Alembic database migrations |
| [`demo-repo/`](demo-repo/) | Synthetic app and GitHub Actions workflows for a hosted rehearsal |
| [`tests/`](tests/) | CI policy and release lifecycle tests |

Hosted setup uses Vercel, Render, Neon PostgreSQL, and a worker on the operator machine. The runbook covers bootstrap, credentials, deployment verification, and recovery. [Hosted setup](docs/releases.md#register-the-hosted-demo)

<details>
<summary>Local coding agent</summary>

For local development, the optional coding agent proposes diffs in a configured Git repository and commits only selected changes after approval. Configure an LLM and `DOCKPROOF_CODING_ALLOWED_ROOTS` in `.env`, set `DOCKPROOF_CODING_AGENT_ENABLED=true`, and open **Coding agent**. Optional remote push is disabled by default. [Example configuration](.env.example)

</details>
