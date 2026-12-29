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

## Summary email follow-up (#92)

- `_run_sheets_per_email` executes the summary workflow once and reuses the same `DockerExecutionResult` for both `summary_sent` (unchanged `bool`) and `summary_reconnect`.
- `summary_reconnect` reuses `_run_data`, `_node_error_objects`, and `_classify_structured_errors` on the summary Send node only; timeouts, unreadable output, raw stderr `401`, and non-auth errors return `None`.
- When the summary Send node reports expired Gmail authorization, the matching Gmail binding (`container` and `credential_id`) is marked via `mark_reconnect` even if the per-email result already marked Sheets; replaced grants are never marked.
- The run receipt preserves the first `reconnectApp` hint when both Sheets and summary Gmail hit expired authorization, while keeping original `status`, `error`, `counts`, `held`, `leaseHeld`, and `summaryEmail: "not_sent"` unchanged.

## Fixed notice follow-up (#94)

- `send_notification_email` (and its `send_failure_email` / `send_no_new_invoices_email` partials) accepts an optional `on_auth_expired: Callable[[], None] | None` callback while keeping its `bool` return type and single execution attempt.
- The callback fires only when the same `DockerExecutionResult` contains a structured `auth_expired` error on the fixed Gmail Send node (`_node_error_objects` + `_classify_structured_errors`), including non-zero exits; timeouts, unreadable output, raw stderr `401`, wrong nodes, and non-auth errors never trigger it.
- `_maybe_send_failure_email` and `_maybe_send_no_new_invoices_email` pass the callback only after existing consent and setup guards pass.
- The callback marks the matching Gmail binding (`container` and `gmail_credential_id`) via `mark_reconnect` (replaced grants are untouched) and writes `reconnectApp: "gmail"` only when absent or `null`, preserving any prior `reconnectApp` (such as `"sheets"`), `status`, `error`, `counts`, `leaseHeld`, and durable claim fields.
- Callback and DB failures are logged generically and never change the `bool`/sent semantics or trigger retries.
- Fixed notices finish after the run becomes terminal, so `reconnectApp` can change from `null` to `"gmail"` on a later read. The first terminal receipt is not final for this field; refresh it and current connection status when the user returns to the screen.
- Run detail and history GET responses use `Cache-Control: no-store`; this prevents caching stale/private receipts but does not itself schedule UI refreshes.

## Fixed completion-notice receipt (#98)

Run detail/history also expose optional `noNewInvoicesEmail` when its stored
value is `"attempted"` or `"sent"`. Legacy records and unknown values omit it.
`"sent"` means the existing executor confirmed the fixed notice succeeded.
`"attempted"` records the durable claim only: a later guard may have prevented
execution, or delivery may be unconfirmed. It must not be shown as confirmed
delivery, definite non-delivery, or permission to retry. The claim still prevents
automatic duplicate attempts. Run status, counts, errors and leases are unchanged.
Like `reconnectApp`, this field may update after the first terminal read.
