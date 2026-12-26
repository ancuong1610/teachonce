# Sprint 4 Local Preview Runbook

> **Status note:** This runbook documents the local Preview launcher only. It does **not** claim Sprint 4 is complete or that all PRs are merged into `main`.

> **Platform note:** This launcher and runbook are **Windows-only** (Windows PowerShell 5.1). macOS and Linux are not covered.

## Quick start

Run from the repository root in Windows PowerShell 5.1 (or invoke the script by its absolute path from another directory; paths with spaces are supported):

```powershell
# Preflight only (validates dependencies, does not start servers)
.\backend\scripts\start-preview.ps1 -CheckOnly

# Start backend (http://localhost:8000, bound 127.0.0.1:8000) and dashboard (http://localhost:5173, bound 127.0.0.1:5173)
.\backend\scripts\start-preview.ps1
```

### Parameters

| Parameter | Default | Description |
| --- | --- | --- |
| `-PythonPath` | `backend/.venv/Scripts/python.exe` | Existing Python interpreter in the backend virtualenv |
| `-EnvFile` | `backend/.env` | Private local env file (never printed, never modified) |
| `-N8nContainer` | `teachonce-sprint4-n8n` | Existing running Docker container with n8n `2.38.7` |
| `-CheckOnly` | `$false` | Run preflight checks only without starting processes |

## Prerequisites

1. **Backend Poetry/venv dependencies:** Configure an in-project virtualenv in `backend/.venv` before installing, or pass `-PythonPath` pointing to your Poetry environment interpreter:
   ```powershell
   cd backend
   poetry config virtualenvs.in-project true --local
   poetry install --with dev
   ```
   Using `ai` drafting may also require installing the `ai` project dependencies (see `README.md` / `ai/README.md`).
2. **Frontend workspace dependencies:** Existing npm workflow from repo root:
   ```powershell
   npm ci
   ```
3. **Docker n8n-online (optional when port `5678` is free):** The launcher never creates or starts Docker containers automatically. Use an existing running container running **exactly** n8n `2.38.7` (or pass `-N8nContainer <name>`). To start it explicitly with the privacy settings from compose:
   ```powershell
   docker compose -f docker-compose.n8n-online.yaml up -d --wait
   ```
4. **MongoDB dev service:** Reachable at `127.0.0.1:27017` (for example `docker compose up -d mongodb`). The launcher does **not** override the MongoDB URI so it will not clobber a database configured in `.env` or your parent shell. Example dev URI for `backend/.env`:
   ```env
   MONGODB_URI=mongodb://admin:password@127.0.0.1:27017/?authSource=admin
   ```
5. **Codex CLI:** Current native `codex.exe` (`.exe` only; `.cmd`/`.bat` shims are ignored) available on `PATH` (resolved dynamically via `Get-Command`, avoiding stale `WindowsApps` paths after app updates; no auth files are read). An existing ChatGPT login is required for the native CLI.
6. **Private env file:** `backend/.env` containing only local configuration. It is never printed, parsed into the parent/dashboard environment, or modified by the script; `uvicorn --env-file` loads it for the backend only (with `--no-access-log`).

## Required Preview config names

Before other preflight checks and during `-CheckOnly`, the launcher runs a **names-only** presence check (via `python-dotenv` through `-PythonPath`, with process environment overriding the env file) for:

- `TEACHONCE_TRIAL_GMAIL_CREDENTIAL_ID`
- `TEACHONCE_TRIAL_SHEETS_CREDENTIAL_ID`
- `TEACHONCE_TRIAL_SPREADSHEET_ID`
- `TEACHONCE_TRIAL_SHEET_NAME`

Lowercase aliases are recognized case-insensitively. Only canonical missing names are printed on failure; env file contents and values are never printed. This is a **names-only presence check**, not credential, OAuth, or auth verification.

## Forced Preview environment overrides

The launcher passes `backend/.env` directly to `uvicorn --env-file` (without injecting private `.env` values into the parent shell or dashboard) and **forces** these backend overrides:

- `TEACHONCE_LIVE_RUN_ENABLED=false`
- `TEACHONCE_GOOGLE_CONNECTIONS_ENABLED=false`
- `TEACHONCE_SPREADSHEET=sheets`
- `TEACHONCE_DRAFT_PROVIDER=ai`
- `TEACHONCE_MODEL_PROVIDER=codex_cli`
- `TEACHONCE_CODEX_EXECUTABLE=<resolved native codex.exe>`
- `TEACHONCE_TRIAL_CONTAINER_NAME=<N8nContainer>`
- `TEACHONCE_TRIAL_LABEL_ID=preview-unused` (unused placeholder in Preview mode)
- `TEACHONCE_GOOGLE_DASHBOARD_ORIGIN=http://localhost:5173`
- `PYTHONPATH=<repo>\backend;<repo>\ai\src`

For the dashboard process only, the launcher forces:

- `VITE_TEACHONCE_API_URL=http://localhost:8000`

Both servers still bind to `127.0.0.1`, while URLs and CORS origins use `localhost` so they match.

## Safety distinctions

- **n8n OAuth vs dashboard sign-in:** n8n may hold its own OAuth credentials in the n8n container, while dashboard Google sign-in/connections remain **disabled** (`TEACHONCE_GOOGLE_CONNECTIONS_ENABLED=false`).
- **Preview vs Try it:** Preview reads Gmail with **no** Sheet writes. "Try it" writes test rows and is **prohibited** in this Preview setup. Note that explicit default env flags are **not** trial enforcement—the backend endpoint remains accessible.
- **`-CheckOnly` limitation:** `-CheckOnly` validates local dependencies only; it **cannot** prove what environment flags an already-running API process was started with. If port `8000` or `5173` is already occupied, normal startup refuses to launch either server.

## Extension reload

After pulling updates, reload the unpacked extension from version `af346e8` and reload any open target tabs so the updated content script is active.

## Logs

Process stdout/stderr logs are written outside the repository under `%TEMP%\teachonce-preview-<timestamp>\`. The launcher prints the backend URL, dashboard URL, PIDs, and log directory.
