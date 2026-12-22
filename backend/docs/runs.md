# Workflow runs

A user can request a manual Gmail-to-Excel run for an approved draft revision.
The recording, draft generation, trial and approval steps do not start a live
run. The first live verification requires the owner's explicit approval.

| Request | Response |
| --- | --- |
| `POST /api/v1/drafts/{draftId}/runs` with `{"revision":7}` | `202` with `{runId, status: "running"}` |
| `GET /api/v1/runs/{runId}` | One run |
| `POST /api/v1/runs/{runId}/acknowledge` | Acknowledge an expired unknown run and release its lease |
| `GET /api/v1/drafts/{draftId}/runs?limit=10` | Array of runs, newest first. The limit accepts 1–100 |
| `GET /api/v1/connections` | Array with `{app, status}` for Gmail and Excel |

A run exposes `runId`, `draftId`, `trigger`, `status`, `startedAt`,
`finishedAt`, `counts`, `error`, and `needsReview` (plus `failureEmail`
when a failure notice was attempted). Timestamps use ISO 8601 UTC and
`finishedAt` is null while running. Status is `running`, `succeeded` or
`failed`. Counts contain `found`, `written` and `skipped`, or `null` while
running, for `run_outcome_unknown`, or for `run_skipped`. Errors contain
a fixed `code` and `message`. `needsReview` is `true` only when
`error.code` is `run_outcome_unknown` and the lease is still held.

The start endpoint returns `409` for an unapproved or stale revision or
when another run holds the draft's lease. An unavailable setup returns
`503` with `{"code": "run_not_configured", "message": "Live runs are not set up yet"}`.
Storage problems keep a plain text `503` detail. IDs use the API's
32-character lowercase hexadecimal format.

The connection endpoint reports `connected` only when a successful trial or
run verified use of the configured credential reference in its n8n
environment. A trial that finds no email verifies only Gmail. Connections
without evidence are `not_checked`, and missing references are
`not_connected`. Status reflects stored evidence from execution. The
endpoint performs no active sign-in check and returns no credential IDs.
When live execution is enabled, the lookup uses the live references.

## Live configuration

The `TEACHONCE_LIVE_RUN_*` settings in `backend/.env.example` apply
only to live runs. The feature starts disabled and requires its own n8n
container reference, Gmail and Excel credential references, workbook and
worksheet, and processed label. The summary and failure email recipient
always comes from the confirmed draft. Enter the live workbook and
worksheet explicitly. `TEACHONCE_LIVE_RUN_TIMEOUT_SECONDS` has a minimum
of 30 seconds. Use the local API in a trusted environment while account
authentication is pending.

`get_run_runner` binds the persisted approved AI draft (`restore_ai_draft`),
builds the workflow with `build_run_workflow`, prepares it (`live_<24 hex>`,
`TeachOnce run YYYY-MM-DD HH:MM`, inactive, no-save settings, search limit
kept at 50), validates it against the strict live allowlist, and executes it
through the shared Docker runner in `app/trial_runner.py`. It reports
`succeeded` only with full proof, `failed` only when nothing was written
(or `run_busy` if the container lock timed out), and `unknown` otherwise.
When a run fails, ends unknown, or a scheduled firing is skipped, a second
strictly validated two-node workflow sends at most one fixed failure email
to the confirmed draft address and records `failureEmail: "sent" | "not_sent"`.

## Run history and recovery

MongoDB stores one durable record per accepted run. A partial unique index on
`teachonce.runs` allows only one held lease per draft across backend workers.
The worker checks the approved revision again before dispatch. Confirmed
completion releases the lease. A stopped backend or an ambiguous executor
response may leave the run outcome unknown. The next run status, history or
start request marks expired records failed, without starting them again.

An unknown outcome keeps its lease so another run cannot overlap an
execution that may still be active. To recover, an operator confirms the
execution has stopped in n8n and reconciles workbook rows, Gmail labels and
outgoing mail. Only after `deadlineAt` plus the container kill margin may
the operator call `POST /api/v1/runs/{runId}/acknowledge` to atomically
release `leaseHeld` and record `acknowledgedAt` (otherwise `409`). Repeating
the call on an already acknowledged run returns `200` unchanged. The failed
run stays in history and a subsequent execution needs a new manual request
or a future schedule firing.

When a scheduled firing cannot start because a previous run is active or
needs review, live runs are not set up, or the executor is busy, it is
stored as a `failed` run with `trigger: "schedule"`,
`errorCode: "run_skipped"`, `leaseHeld: false`, and `counts: null`.

Backend tests use an injected runner with synthetic counts and fixtures.

## Daily schedules

Use GET or PUT at `/api/v1/drafts/{draftId}/schedule`. The draft must be
approved. PUT takes the current revision, an enabled flag, a 24-hour time
and an IANA timezone. For example, use the following payload to run at
07:00 Berlin time each day.

```json
{"revision":7,"enabled":true,"time":"07:00","timezone":"Europe/Berlin"}
```

Both methods return `{enabled, time, timezone, nextRunAt}`. The next run
is an ISO 8601 UTC timestamp when enabled and null when disabled. Drafts
without a schedule show disabled with a default of 07:00 UTC. PUT returns
`409` for a stale revision or a draft superseded by an approved replacement.
Enabling a schedule requires live run setup and returns `503` while that
setup is unavailable. You can still save a disabled schedule.

If a daylight saving transition skips the chosen local time, the schedule
skips that date. If the time occurs twice, it fires at the first occurrence.
The backend polls every five seconds when live execution is enabled, with up
to two concurrent scheduled dispatches per backend worker. Each firing
advances the schedule atomically before reserving a run with
`trigger: "schedule"`. A restart skips missed firings. An unavailable
executor or a held run lease skips the current firing. A run with an unknown
outcome keeps its lease until reviewed.

### Replacement approval

The change-draft approval path should call
`app.schedules.transfer_schedule(old_draft_id, new_draft_id)` after it
persists the approved replacement and its `replacesDraftId`. The helper
returns the public schedule and can be called again while that replacement
is current. Surface storage errors and retry the transfer if approval
already persisted. One MongoDB document holds the schedule for the draft
lineage. The helper moves its current draft pointer and revision in one
write, preserving the settings and next firing. An accepted run can finish
after the schedule moves.
