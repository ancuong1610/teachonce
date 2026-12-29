# Reconnect UI QA Harness (Issue #96)

Isolated Playwright baseline check for verifying that the existing dashboard
draft view (`Last runs`, held/uncertainty review banner, and additive reconnect
fields) renders cleanly against synthetic **GET-only** `/api/v1` fixtures.

> **Important:** A default `PASS` means **baseline mock-contract rendering
> only**. It does **not** verify a real backend, Google OAuth/API calls, or the
> future reconnect UI itself (which is explicitly marked `PENDING`).

## Prerequisites

- Node.js 20+
- Existing root `playwright` dev dependency (no extra install required)
- Dashboard dev server running on an HTTP loopback origin (default
  `http://127.0.0.1:5173`)
- The tested dashboard candidate is `feature/local-preview-test` at `3683e6f`,
  which includes pending PR #83's summary/held-email notes. Main alone does not
  yet contain that UI. A failure against another revision is not evidence that
  this candidate passed. No backend server or Google account is required.

## Commands

Syntax check:

```bash
node --check backend/scripts/qa-reconnect-ui.mjs
```

Baseline run (exits `0` when all 3 synthetic cases pass baseline checks; marks
reconnect UI coverage `PENDING`):

```bash
node backend/scripts/qa-reconnect-ui.mjs --url http://127.0.0.1:5173 --log-dir ../recorder-qa
```

Strict reconnect UI gate (exits non-zero while reconnect UI is unimplemented):

```bash
node backend/scripts/qa-reconnect-ui.mjs --url http://127.0.0.1:5173 --log-dir ../recorder-qa --require-reconnect-ui
```

## Safety Guarantees

- Validates that `--url` uses `http:` on a loopback host only.
- Uses a fresh Chromium context per case with `serviceWorkers: "block"` and no
  user profile.
- Intercepts all requests in a single `context.route("**/*", ...)` handler:
  - All non-GET HTTP methods are rejected before any forwarding.
  - `/api/v1/**`: synthetic fixtures for `GET` only; mutating methods are
    rejected (`405`) and recorded.
  - Unknown API paths are blocked and fail the baseline, rather than silently
    passing on a synthetic 404. Only the documented activation 404 is expected.
  - Exact dashboard origin: allowed for static assets.
  - All other origins and loopback ports: aborted.
- WebSockets are blocked except the exact local dashboard origin's Vite HMR;
  API WebSockets are blocked too.
- Never clicks Run, Try, Turn on, schedule, or send controls.
- Writes aggregate synthetic QA JSON logs outside the repo (default
  `../recorder-qa`).

## Synthetic Cases

1. **Gmail reconnect** — approved fake draft, succeeded run receipt
   (`written: 1`, `summaryEmail: "not_sent"`, `reconnectApp: "gmail"`),
   current Gmail `grantStatus: "reconnect"`.
2. **Sheets reconnect (held / needs review)** — failed run with
   `run_outcome_unknown`, `needsReview: true`, one held synthetic email,
   `reconnectApp: "sheets"`, current Sheets `grantStatus: "reconnect"`.
3. **Historical hint / current granted** — succeeded run carrying historical
   `reconnectApp: "gmail"` while Gmail and Sheets are currently `granted`.
