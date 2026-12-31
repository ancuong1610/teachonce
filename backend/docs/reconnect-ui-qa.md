# Reconnect UI QA Harness (Issues #96, #100, #102)

Isolated Playwright check for verifying the dashboard draft view (`Last runs`,
held/uncertainty review banner, reconnect ask card, Apps detail pane, focus
refresh transitions, and zero-invoice notices) against synthetic **GET-only**
`/api/v1` fixtures.

> **Important:** A `PASS` verifies the **mock-contract UI behavior only**. It
> does **not** verify a real backend or Google OAuth/API calls.

## Prerequisites

- Node.js 20+
- Existing root `playwright` dev dependency (no extra install required)
- Dashboard dev server running on an HTTP loopback origin (default
  `http://127.0.0.1:5173`; isolated QA typically uses `http://127.0.0.1:5181`)

## Commands

Syntax check:

```bash
node --check backend/scripts/qa-reconnect-ui.mjs
```

Run with strict reconnect UI assertions:

```bash
node backend/scripts/qa-reconnect-ui.mjs --url http://127.0.0.1:5181 --log-dir ../recorder-qa --require-reconnect-ui
```

The five cases supersede the baseline in #97. Both modes check the UI.
Strict mode exits 2 for a reconnect failure. Other failures exit 1, including
blocked external traffic. Cases 3–5 require neither app to show a sign-in prompt.

## Safety Guarantees

- Validates that `--url` uses `http:` on a loopback host only.
- Uses a fresh Chromium context per case with `serviceWorkers: "block"` and no
  user profile.
- Intercepts all requests in a single `context.route("**/*", ...)` handler:
  - All non-GET HTTP methods are rejected (`405`) and recorded before forwarding.
  - `/api/v1/**`: synthetic fixtures for `GET` only.
  - Unknown API paths are blocked and fail the run. Only the documented
    activation 404 is expected.
  - Exact dashboard origin: allowed for static assets.
  - All other origins and loopback ports: aborted.
- WebSockets are blocked except the exact local dashboard origin's Vite HMR;
  API WebSockets are blocked too.
- Never clicks Run, Try, Turn on, schedule, send, or connect/sign-in/disconnect
  controls inside the Apps panel. Only clicks the card's app-specific
  `Sign in to ... again` button (which opens the Apps panel without OAuth) and
  the dialog's `Close` button.
- Writes aggregate synthetic QA JSON logs outside the repo (default
  `../recorder-qa`).

## Synthetic Cases (5)

1. **Gmail reconnect** — approved fake draft, succeeded run receipt
   (`written: 1`, `summaryEmail: "not_sent"`, `reconnectApp: "gmail"`),
   current Gmail `grantStatus: "reconnect"`. Asserts `Sign in to Gmail again`
   visible (`Google Sheets` absent), opens Apps panel to Gmail detail pane and
   closes it.
2. **Sheets reconnect (held / needs review)** — failed run with
   `run_outcome_unknown`, `needsReview: true`, one held synthetic email,
   `reconnectApp: "sheets"`, current Sheets `grantStatus: "reconnect"`. Asserts
   `Sign in to Google Sheets again` visible (`Gmail` absent), opens Apps panel
   to Google Sheets detail pane and closes it.
3. **Historical hint / current granted** — succeeded run carrying historical
   `reconnectApp: "gmail"` while Gmail and Sheets are currently `granted`.
   Asserts no ask button initially, then dispatches `focus` with Gmail flipped
   to `reconnect` and asserts a new `GET /api/v1/connections` shows
   `Sign in to Gmail again`. A second focus event restores `granted` and must
   fetch connections again and remove the prompt. Apps stays closed throughout.
4. **Zero-invoice (attempted)** — `counts: { found: 0, written: 0, skipped: 0 }`,
   `noNewInvoicesEmail: "attempted"`. Asserts `no new invoices` and exact
   unconfirmed wording:
   `The email saying there was nothing new is not confirmed as sent.`
5. **Zero-invoice (sent)** — `counts: { found: 0, written: 0, skipped: 0 }`,
   `noNewInvoicesEmail: "sent"`. Asserts `no new invoices` and exact sent
   wording: `TeachOnce emailed you that there was nothing new.`
