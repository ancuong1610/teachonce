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
draft (`read`, `append`, `label`, `send`). A Gmail connection made in Apps is
required before turn-on and before enabling a schedule; if the managed Gmail
binding is missing, activation and schedule
enable fail closed with `409 connection_needed` for `gmail` even if an env
credential ID is set. A manually configured Sheets credential has
`account: null` and remains permitted. This API does not fetch a sheet title or
resolve a label ID to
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

## One email at a time, never twice

A Sheets real run searches first, then runs one n8n job per message: get, map,
append, label. Each job is derived from the approved workflow; only the message
id differs. A record keyed by sheet + tab + verified Google account + message id
is taken just before the job, so a repeat run or a new workflow version does not
append the same email again. Two emails with identical rows are both written.

- Append confirmed, label failed: only the label is retried next time.
- Failure before the append: nothing recorded, tried again next run.
- Append unconfirmed (error, timeout, crash): the email is held. Nothing retries
  it, and acknowledging the run does not release it.
- One bad email does not stop the others. An expired sign-in, a refused or
  missing sheet, a quota, changed consent, the run deadline or two unconfirmed
  appends in a row stop the run; the rest counts as not done.
- A missing tab or a changed column header is raised before the write, so it
  records nothing.

The summary mail is sent only while consent holds and enough run time is left.
`summaryEmail` is `sent` or `not_sent` (not confirmed sent) when emails were
found; a failed or unconfirmed run without a summary sends the failure notice.

A run of this kind adds `held: [{sender, subject}]` and `notDone` to the run
response, and keeps its `counts` even when `needsReview` is true. Sender and
subject of held emails are the only email content stored, on that run record.

A real run needs a Gmail connection made in Apps. A manually configured
credential has no verified account, so the run is refused with
`connection_needed`.

Limits: a trial records nothing, so a row a trial wrote into the same sheet is
written once more by the first real run. Held emails still count toward the
search cap. There is no screen yet to release a held email.

Keep actual execution off until a proof on n8n 2.38.7 and the approved
test-account check are done.
