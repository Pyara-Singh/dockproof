# DockProof

DockProof reviews pull requests, builds previews, and promotes verified image digests to
staging with explicit approval. It records the live release and can restore a previous version.
See the [release platform runbook](docs/releases.md) for the offline demo and hosted setup.
The [hosted demo evidence](docs/hosted-demo-evidence.md) records two live promotions and a rollback that restored the first release in 41 seconds.

## Release gate

- GitHub pull request events register an exact base and head commit.
- Required GitHub Actions checks must pass for the exact head commit.
- DockProof builds and verifies a live Render preview against the commit and image digest.
- A reviewer approves the verified digest once. Staging receives that same image.
- Release events preserve check runs, image identity, and deployment outcomes. Rollback redeploys a previously verified digest.

The local Guarded Coding Agent can prepare changes for a pull request.

### Guarded Coding Agent

- Accepts a plain-English request for an existing local Git repository.
- Supports Gemini, OpenAI, Grok, Ollama, or deterministic analysis.
- Produces file-by-file unified diffs before changing any source file.
- Restricts edits to tracked, allow-listed source files inside configured folders.
- Requires a clean working tree and explicit file selection before committing.
- Creates a separate `dockproof/coding-...` branch for every approved change.
- Pushes only when explicitly enabled in configuration and selected in the UI.

## Architecture

```text
Next.js dashboard
       |
       v
FastAPI API + Server-Sent Events
       |
       +--> GitHub Actions check runs and image builds
       +--> PostgreSQL release queue and audit trail
       +--> Release worker
       |      +--> Render preview, staging, and rollback
       |
       +--> Guarded Coding Agent
              +--> Gemini / OpenAI / Grok / Ollama
              +--> local Git branch and commit after approval
```

## Tech stack

- Backend: Python 3.12, FastAPI, SQLAlchemy, Alembic
- Frontend: Next.js, React, JavaScript
- Storage: SQLite for local development; PostgreSQL and S3-compatible storage supported
- Queue: in-memory locally; Kafka/Redpanda supported for workers
- AI providers: Gemini, OpenAI, Grok, Ollama, or deterministic mode

## Quick start

### Prerequisites

- Python 3.12+
- Node.js 22+
- Git

### 1. Start the backend

```powershell
cd C:\path\to\dockproof
Copy-Item .env.example .env
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m dockproof.cli serve --reload
```

The API is available at `http://127.0.0.1:8000`.

### 2. Start the dashboard

```powershell
cd C:\path\to\dockproof\web
Copy-Item .env.example .env.local
npm install
npm run dev
```

Open `http://localhost:3000`.

### 3. Run a demo

Use **Run demo** in the dashboard. Demo reviews do not require GitHub, Docker, or an API key.

## Configure an AI provider

Configure an LLM in your private `.env` file to generate Coding Agent drafts.

### Gemini

```env
DOCKPROOF_LLM_PROVIDER=gemini
DOCKPROOF_GEMINI_API_KEY=your_private_key
DOCKPROOF_GEMINI_MODEL=gemini-3.5-flash
DOCKPROOF_GEMINI_URL=https://generativelanguage.googleapis.com/v1beta/models
```

Restart the backend after changing `.env`. Never commit `.env` or share API keys.

### Other providers

`.env.example` includes settings for Ollama, OpenAI, and Grok. Select the provider with
`DOCKPROOF_LLM_PROVIDER` and set the matching local API key or Ollama server configuration.

## Use the Coding Agent

1. Clone or choose a clean local Git repository.
2. Enable the feature in `.env`:

   ```env
   DOCKPROOF_CODING_AGENT_ENABLED=true
   DOCKPROOF_CODING_ALLOWED_ROOTS=C:\Users\your-name\Documents\projects
   DOCKPROOF_CODING_AUTO_PUSH=false
   ```

3. Restart the backend and open **Coding agent** in the dashboard.
4. Enter the repository's absolute local path and a request.
5. Select **Draft changes** and inspect every proposed diff.
6. Select only the files you approve and choose **Commit selected files locally**.

The agent creates a local branch and commit only after your approval. To allow the optional
**Commit and push** action, set `DOCKPROOF_CODING_AUTO_PUSH=true`, restart the backend, and
ensure the repository has an authenticated `origin` remote.

## Review a real GitHub pull request

1. Run the backend locally.
2. Create a public HTTPS tunnel to port `8000` during local development, for example with ngrok.
3. In GitHub repository settings, add a webhook:

   ```text
   https://YOUR-PUBLIC-URL/api/v1/webhooks/github
   ```

4. Select `application/json` and the **Pull requests** event.
5. Set `DOCKPROOF_GITHUB_WEBHOOK_SECRET` to the exact same secret used in GitHub.
6. Open or update a pull request, then inspect it in **Review queue**.

For a permanent multi-user installation, deploy the API to a public host rather than using a
local tunnel, and use a GitHub App instead of a personal token.

## Configure required CI

Set `DOCKPROOF_RELEASE_REQUIRED_CHECKS` to the names of the required GitHub Actions jobs
and run them on the candidate commit. The included public demo uses `dockproof-ci` on
pushes to `demo/**`. See the [release runbook](docs/releases.md) for branch and worker configuration.

## Safety model

- GitHub webhook signatures are verified when a webhook secret is configured.
- CI runs in GitHub Actions. The release worker checks provider evidence before deploying.
- The Coding Agent validates repository roots, paths, file extensions, and working-tree state.
- Drafts remain in memory until a human approves selected files.
- Remote push is off by default.
- LLM output is parsed as data and never directly controls shell commands or orchestration.
- Secrets belong in local environment variables or a secret manager, never Git.

## Verification

Run backend checks:

```powershell
python -m ruff check dockproof tests
python -m pytest -q
```

Run the frontend production build:

```powershell
cd web
npm run build
```

## Project structure

```text
dockproof/              FastAPI application, release worker, Coding Agent
web/                   Next.js dashboard
tests/                 Backend test suite
migrations/            Alembic database migrations
examples/              Repository test configuration examples
infra/                 Docker Compose, Helm, and Terraform deployment assets
```

## Status

DockProof is a working local-first project and learning prototype. Before using it for
organization-wide production releases, deploy the worker to a persistent host and
configure a GitHub App and managed secrets.
