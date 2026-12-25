# Workflow runs

A user can request a manual Gmail-to-spreadsheet run for an approved draft revision.
The recording, draft generation, trial and approval steps do not start a live
run. The first live verification requires the owner's explicit approval.

| Request | Response |
| --- | --- |
| `POST /api/v1/drafts/{draftId}/runs` with `{"revision":7}` | `202` with `{runId, status: "running"}` |
| `GET /api/v1/runs/{runId}` | One run |
| `POST /api/v1/runs/{runId}/acknowledge` | Acknowledge an expired unknown run and release its lease |
| `GET /api/v1/drafts/{draftId}/runs?limit=10` | Array of runs, newest first. The limit accepts 1–100 |
| `GET /api/v1/connections` | Array with `{app, status}` for Gmail and the configured destination (Excel or Sheets) |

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
When live execution is enabled, a draft proven outdated by the current provider
is refused with `409` and `detail: {code: "draft_outdated", message: "..."}`
before executor setup or reserving a run. Its approval, revision and existing
history are unchanged. Re-record the task for the current setup. With live
execution disabled, the existing `run_not_configured` response still applies.
For a scheduled firing, the scheduler records a `run_skipped` history entry
with a fixed outdated-draft reason, advances the schedule and holds no run lease.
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
worksheet, and processed label. The run notification recipient
always comes from the confirmed draft. Enter the live workbook and
worksheet explicitly. `TEACHONCE_LIVE_RUN_TIMEOUT_SECONDS` has a minimum
of 30 seconds. Use the local API in a trusted environment while account
authentication is pending.

For `TEACHONCE_SPREADSHEET=sheets`, use these destination settings instead of
the Excel credential/workbook/worksheet settings:

```text
TEACHONCE_LIVE_RUN_SHEETS_CREDENTIAL_ID=<n8n-sheets-credential-id>
TEACHONCE_LIVE_RUN_SPREADSHEET_ID=<test-spreadsheet-id>
TEACHONCE_LIVE_RUN_SHEET_NAME=Invoices
```

Also set the live container, Gmail credential and label IDs explicitly; trial
IDs are not used as fallbacks. See [Google Sheets setup](trial.md#google-sheets-mode).
Keep `TEACHONCE_LIVE_RUN_ENABLED=false` until the owner approves the exact run.

`get_run_runner` binds the persisted approved AI draft (`restore_ai_draft`),
builds the workflow with `build_run_workflow`, prepares it (`live_<24 hex>`,
`TeachOnce run YYYY-MM-DD HH:MM`, inactive, no-save settings, search limit
kept at 50), validates it against the strict live allowlist, and executes it
through the shared Docker runner in `app/trial_runner.py`. It reports
`succeeded` only with full proof, `failed` only when nothing was written
(or `run_busy` if the container lock timed out), and `unknown` otherwise.
An empty Gmail search is a success only when no downstream step ran.
When the search finds invoices, the mapping, append and labeling counts
must agree with the search count, and the summary send must return one item.
A confirmed empty run attempts one fixed "no new invoices" notice to the
confirmed address from that run's draft revision. The backend records the
attempt before sending. An unconfirmed send leaves the run successful and
is never retried automatically.
When a run fails, ends unknown, or a scheduled firing is skipped, a second
strictly validated two-node workflow sends at most one fixed failure email
to the confirmed draft address and records `failureEmail: "sent" | "not_sent"`.

## Run history and recovery

One back end on one computer (host) is supported. Run deadlines (`deadlineAt`)
use this computer's clock. `deadlineAt` includes a fixed 120-second compile
budget on top of the maximum Docker execution duration (including the lock
wait). Immediately before starting anything in Docker, the executor checks
that the remaining time covers the full maximum Docker duration including the
lock wait; otherwise the run finishes as `failed` with `run_failed` and
nothing is started.

MongoDB stores one durable record per accepted run, including `lineageId`
(the root `draftId` of the draft replacement chain). A partial unique index
(`one_held_run_per_lineage`) on `teachonce.runs` allows only one held lease
per lineage across backend workers, so a replacement draft cannot start while
its predecessor still runs or needs review. `GET /api/v1/drafts/{draftId}/runs`
returns runs across the whole lineage, newest first (each item keeps its own
`draftId`), including skipped runs. The worker checks the approved revision
again before dispatch. Confirmed completion releases the lease. A stopped
backend or an ambiguous executor response may leave the run outcome unknown.
The next run status, history or start request marks expired records failed,
without starting them again.

Container access is serialized for both trials and live runs with a
per-container thread lock inside the process and, on POSIX hosts, a
cross-process `fcntl.flock` on a hash-named lock file in a per-user directory
created with mode `0700` (not world-writable, without following symlinks).
Live runs poll non-blocking until the lock timeout expires and return
`run_busy` if the lock cannot be acquired; trials wait until the lock is
free. Locks are always released on exit (including exceptions), and the
kernel frees the `flock` if a process dies. On platforms without `fcntl`
(Windows), locking falls back to the in-process thread lock.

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

When `POST /api/v1/drafts/{draftId}/decision` approves a draft that has
`replacesDraftId`, it first claims an approved old draft atomically by setting
`replacedByDraftId` on the old draft while leaving its status `approved` and
its revision unchanged. Only one concurrent replacement can win that claim; a
second replacement receives `409` with
`"Another change was approved in the meantime."` and is not approved. If
approving the new draft fails, the claim is released.

After the replacement draft is persisted as `approved`:

- If the old draft is `approved`, the endpoint calls
  `app.schedules.transfer_schedule(old_draft_id, new_draft_id)` and then sets
  the old draft to the final status `replaced` with `replacedByDraftId` using
  compare-and-set on status `approved`, incrementing its revision.
- If the old draft is not `approved` (for example `ready`, `tested`,
  `rejected`, or missing), transfer is skipped and the old draft is left
  unchanged.
- If the old draft is already `replaced` and points to this same new draft,
  no further change is made.

If schedule transfer or updating the old draft fails with a storage error, the
endpoint returns `503`. Repeating `POST /api/v1/drafts/{draftId}/decision`
with `{"revision": <current>, "decision": "approve"}` for that already
approved replacement finishes the transfer and replacement step and returns
`200`. For drafts without `replacesDraftId`, a repeated approve remains `409`.

A `replaced` draft still supports `GET /api/v1/drafts/{draftId}` (returning
`replacedByDraftId`, which is `null` for all other statuses). Starting runs,
updating or reading its schedule, proposing changes, starting a trial, or
recording a decision on a `replaced` draft returns `409`.

One MongoDB document holds the schedule for the draft lineage. The helper moves
its current draft pointer and revision in one write, preserving the settings
and next firing. An accepted run can finish after the schedule moves.
