# Owner consent before a Sheets live run

Activation is separate from approving a workflow draft. It records consent for
the exact approved revision, Gmail/Sheets connections and destination shown to
the local owner. It does not execute a workflow or change the global live flag.

The operator must keep `TEACHONCE_LIVE_RUN_ENABLED=false` until the owner
approves the exact test-account actions. This master switch remains stronger
than any saved activation. This initial activation API covers Google Sheets;
Excel's existing execution path is unchanged for its later integration work.
The shared active-run refusal now uses `detail: {code: "run_active", message}`
for both spreadsheet modes; clients must read this structured error.

## Dashboard contract

1. Read `GET /api/v1/drafts/{draftId}/activation?revision=<revision>` when showing
   the existing Run now / daily-switch confirmation. Show the returned accounts,
   target sheet/tab and effects. The opaque snapshot token expires after ten
   minutes; do not reuse an old confirmation for a changed target.
2. On explicit confirmation, send
   `POST /api/v1/drafts/{draftId}/activate` with
   `{revision, snapshotToken, confirmed: true}`. This stores consent only.
3. Keep the existing run request `{revision}`. Reservation and dispatch must
   check the current activation before any executor action, including a final
   check inside the container lock after import verification. Fixed notification
   emails require the same final check. A replacement draft
   needs its own confirmation; activation is never inherited from its predecessor.

The activation GET and POST routes are local-owner-only. The POST requires the
exact configured dashboard Origin; connection identities are not general
TeachOnce user login.
Responses must not expose n8n credential IDs, tokens, client secrets or opaque
AI draft state. An approval response is not evidence that a Google call or
sheet write succeeded.

The summary contains `accounts: [{app, account}]`, a `target` with `app`,
`spreadsheetId`, `sheetName`, `url` and nullable `title`, plus `effects`,
`recipient` and nullable `labelName`. Effects are derived from the approved
draft (`read`, `append`, `label`, `send`). A manually configured credential has
`account: null`. This API does not fetch a sheet title or resolve a label ID to
its name; the dashboard must not invent either. `activated` is true only when
stored consent still matches the current context. `liveEnabled` reports the
operator switch independently.

Refusals use an HTTP error's `detail: {code, message}` (and `app` for
`connection_needed`):

| Code | Dashboard action |
|---|---|
| `activation_required` | Show the confirmation before a run or schedule. |
| `activation_expired` | Fetch a fresh summary and ask again, including when another tab replaced the token. |
| `activation_drift` | Show the changed summary and ask again. |
| `connection_needed` | Open Apps for the named app. |
| `activation_not_applicable` | Preserve the existing Excel flow. |
| `draft_outdated` | Ask the owner to record the task again. |
| `run_active` | Wait for the active run or review its uncertain outcome. |

Missing operator setup and the disabled live switch remain `503
run_not_configured`. On drift, retain draft approval and show:

> Your account or sheet changed since you turned this on. Check them and turn it on again.

Nothing should be run or emailed for an activation refusal. A scheduled firing
records a skipped history entry, without a failure email on an unapproved or
changed binding. Other skipped firings may send their existing fixed failure
notice only while current consent remains valid. A Sheets execution's notice
must never switch to Excel settings or a new account. Disabled schedules stay
disabled. Already uncertain executions
retain the existing review/lease rules; activation cannot make them retryable.

## Remaining real-run work

Activation is a safety gate, not the live duplicate ledger. The existing trial
row comparison does not protect live runs. The proposed ledger identity is
Gmail account + message ID + spreadsheet/tab, shared across workflow versions.
Two distinct email IDs may legitimately produce identical rows.

Unknown write results must never be treated as unwritten merely because a run
was acknowledged. Matching spreadsheet row values or counts cannot identify
which email wrote them. Until an attributable or explicitly audited per-entry
resolution is implemented, such entries must stay blocked for review. No extra
spreadsheet column, automatic test-copy creation or one-item-only mode is
provided by this activation change.

Keep actual execution off while the ledger/runtime integration and the approved
test-account check remain pending. Test this API with synthetic bindings first.
