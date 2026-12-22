# Workflow runs

A user can request a manual Gmail-to-Excel run for an approved draft revision.
The recording, draft generation, trial and approval steps do not start a live
run. The first live verification requires the owner's explicit approval.

| Request | Response |
| --- | --- |
| `POST /api/v1/drafts/{draftId}/runs` with `{"revision":7}` | `202` with `{runId, status: "running"}` |
| `GET /api/v1/runs/{runId}` | One run |
| `GET /api/v1/drafts/{draftId}/runs?limit=10` | Array of runs, newest first. The limit accepts 1–100 |
| `GET /api/v1/connections` | Array with `{app, status}` for Gmail and Excel |

A run exposes `runId`, `draftId`, `trigger`, `status`, `startedAt`,
`finishedAt`, `counts` and `error`. Timestamps use ISO 8601 UTC and
`finishedAt` is null while running. Status is `running`, `succeeded` or
`failed`. Counts contain `found`, `written` and `skipped`. Errors contain
a fixed `code` and `message`. An unknown outcome can have incomplete counts.

The start endpoint returns `409` for an unapproved or stale revision or
when another run holds the draft's lease. An unavailable setup returns
`503`. IDs use the API's 32-character lowercase hexadecimal format.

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
worksheet, processed label and confirmed notification address. Enter the live
workbook and worksheet explicitly. Use the local API in a trusted environment
while account authentication is pending.

The live workflow builder and validated runtime executor still need to be
connected to `get_run_runner`. Until then the start endpoint reports that
live runs are not set up, even if the setting is enabled. The adapter must
build from the approved persisted AI draft, pass live workflow validation,
and return only counts and verified app names after confirmed execution.
It must report an uncertain result as `unknown`, including when the client
times out without confirmation that the executor stopped. The adapter owns
completion and failure email to the confirmed notification address.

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
outgoing mail. Only after these checks may the operator clear
`leaseHeld` on that exact failed run in MongoDB. The failed run stays in
history and a subsequent execution needs a new manual request or a future schedule firing.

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
