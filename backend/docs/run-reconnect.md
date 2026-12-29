# Run Reconnect Hint (`reconnectApp`)

For per-email Google Sheets runs, `app.live_jobs.run_per_email` classifies expired/rejected sign-ins (`401`) on Gmail or Google Sheets into `result.reconnect` (`"gmail"` or `"sheets"`).

## Behavior

- `RunOutcome.reconnect_app` (`Literal["gmail", "sheets"] | None`) carries the classified value from `_run_sheets_per_email`.
- `_finish_run` persists optional `reconnectApp` on the run document when `reconnect_app` is set.
- Both `GET /api/v1/runs/{run_id}` and `GET /api/v1/drafts/{draft_id}/runs` expose `reconnectApp` (`"gmail"`, `"sheets"`, or `None` for unrelated failures and legacy runs).
- The hint is never derived from raw stderr and never exposes credentials or upstream error messages.
- The hint can accompany any finished outcome, including a successful run whose final label step hit expired authorization after its row was written. Show it alongside the outcome; never replace an uncertain-write warning.
- This is historical evidence about that run, not the current connection status. It remains after reconnecting and can be present even if the grant was replaced during the run. Prompt for a reconnect only when `/connections` also reports that app as `reconnect`.
- Generic `error.code`, `status`, `counts`, `held`, `leaseHeld`, `needsReview`, and activation/duplicate guards are unchanged. An unknown append outcome remains `run_outcome_unknown` with its email held and lease retained even when `reconnectApp` is present.

## Out of scope

- Summary-only reconnect classification is out of scope.
