# TeachOnce backend

For a safe local walkthrough before merging Sprint 2, see
[the manual check guide](docs/manual-sprint2.md).

Start from the repository root with Docker Compose 2.24 or newer:

    docker compose -p teachonce-github up -d --build

The local development API listens on http://127.0.0.1:8000. Use synthetic
sessions only. There is no account authentication. Chrome extension origins
and the development dashboard at http://localhost:5173 are allowed for GET
and POST requests. CORS does not authenticate a caller.

Google connections require the backend running directly on the host as described
in [Google connections](docs/google-connections.md). The Compose API is not
supported for `/connections`: Docker forwards a gateway peer, which the local
connection guard refuses even while OAuth is off. Other development endpoints
can still use Compose. Do not allow arbitrary private networks to bypass this.

## Upload a RecordedSession

Send the JSON from SessionRecorder.stop() with its default privacy settings.
Both forms below return HTTP 201 and a server-generated recordingId.

The optional `review` object from #7 must include `approved: true`, a boolean
`allowedForAI`, and `reviewedAt` in milliseconds. Its optional `taskDescription`
is limited to 1000 characters. An explicit null, incomplete review, or denied
approval is rejected. Legacy sessions may omit `review` only until #19; upload
approval and permission to send data to AI are separate.

    curl -H "Content-Type: application/json" --data-binary @session.json http://127.0.0.1:8000/api/v1/recordings
    curl -F "file=@session.json" http://127.0.0.1:8000/api/v1/recordings

The 32 MiB limit applies to the JSON, including screenshot thumbnails.
Multipart uploads require Content-Length. Invalid sessions return 422,
oversized uploads 413 and storage failures 503. Keep the local file on error.

MongoDB GridFS stores the original bytes under teachonce.recordings.files
and teachonce.recordings.chunks. This avoids MongoDB's single-document size
limit. Protect the volume as sensitive data. Upload does not imply consent to
send data to AI. Never log request bodies or commit recordings.

## Development

From backend/ with Python 3.12:

    poetry install --no-root --with dev
    poetry run pytest -q

To run the back end with `TEACHONCE_DRAFT_PROVIDER=ai` (and its tests), the
sibling `ai/` package and its dependencies (`mcp`, `jsonschema`, pydantic
`<2.14`) must be installed in the same environment. From backend/, after the
commands above:

    poetry run pip install -e ../ai
    PYTHONPATH=.:../ai/src poetry run pytest -q

The back end's pydantic (locked at 2.13.x) satisfies the AI package's
`>=2.9,<2.14` range; keep it below 2.14 until `ai/pyproject.toml` is raised.

### Optional local Codex CLI model provider

By default, `TEACHONCE_DRAFT_PROVIDER=ai` uses OpenRouter (`TEACHONCE_MODEL_PROVIDER=openrouter`).
To plan locally with an existing Codex CLI login instead of OpenRouter:

    TEACHONCE_DRAFT_PROVIDER=ai
    TEACHONCE_MODEL_PROVIDER=codex_cli
    TEACHONCE_CODEX_MODEL=gpt-6.2-sol
    TEACHONCE_CODEX_EXECUTABLE=codex
    TEACHONCE_CODEX_TIMEOUT_SECONDS=120

These settings are operator-only and are never accepted per request. The CLI is
only required when `TEACHONCE_MODEL_PROVIDER=codex_cli`. Each call runs
`codex exec` in a private temporary directory outside the repo with `shell=False`,
UTF-8 JSON on stdin, ephemeral mode, `--ignore-user-config`, read-only sandbox,
web search disabled, subagents/memories/tools disabled, and stdout/stderr
suppressed. The backend never reads, copies, exports or logs auth files or tokens;
the CLI uses its own normal saved sign-in. Its environment contains only allowed
OS/profile/temp/proxy/certificate variables and `CODEX_HOME`, excluding backend
secrets. On Windows, configure the native `Codex.exe`; npm `.cmd`/`.bat` shims
are refused. Other platforms should use a native binary when relying on the
process timeout, because a wrapper may spawn a child that survives its parent.

`--ignore-user-config` skips `config.toml`; trusted personal instructions in
`~/.codex/AGENTS.md` may still apply. The adapter does not change that file or
claim to disable all personal instructions. Its temporary cwd has no repo docs.

Codex CLI does not provide a hard `max_output_tokens` flag. The backend validates
`max_output_tokens > 0` for interface compatibility and bounds final JSON output
by byte size (`MAX_OUTPUT_BYTES`) and process wall time. There is no quota hard
cap beyond timeout and byte limits (`MAX_INPUT_BYTES`, `MAX_OUTPUT_BYTES`).

Real recording prompts sent through `codex_cli` go through the owner's ChatGPT
account data settings, not OpenRouter's `data_collection: "deny"` setting.
Outgoing requests are checked with `teachonce_ai.contracts.common.reject_secret_payload`
before invoking the CLI.

See [MongoDB development setup](docs/development/storage.md) for the development services.
Use the same Compose project name for subsequent commands.

## Preview an interaction packet

    curl http://127.0.0.1:8000/api/v1/recordings/RECORDING_ID/packet

Use the recordingId returned by the upload. Treat the ID as sensitive.
The local API reads the stored session on demand. It sorts events by time,
retains original zero-based evidence indexes and groups actions by phase
start time. Meta, clicks, input and explicit submit markers become actions.
A click on a known submit control indicates intent, not successful delivery.
Consecutive inputs on the same field in one phase collapse to one action.

Unknown sites map to `unknown.invalid`. SharePoint tenant names are replaced
with `sharepoint.com`. For reviewed recordings allowed for AI, the packet
can identify an Excel workbook on SharePoint, office.live.com, www.office.com
or www.microsoft365.com with a fixed marker such as `https://sharepoint.com/:x:/`.
This is a synthetic application identifier. It cannot open the original workbook.
It requires HTTPS and either a `/:x:/` path prefix or a `/_layouts/15/Doc.aspx`
suffix with one `file` parameter ending in `.xlsx` or `.xlsm`. Generic library
pages and ambiguous links keep only the host. The marker indicates workbook
context and gives no permission to write.

The extension supplies no locale or timezone, so the
packet uses und and UTC. No connection grants are inferred. Screenshots,
DOM content, URL paths and typed values stay out of the preview.
Task and phase names, descriptions and control labels are filtered
heuristically and only included when the review permits AI use; otherwise
generic labels are used. Review free-text labels before downstream use.

The packet reflects the stored review's approval and AI permission; missing
review means both are false. This endpoint neither approves nor sends a packet.
The backend tests import that adapter from the sibling ai/src checkout
only to verify compatibility with synthetic data.

## Draft and confirmation endpoints

Drafts are stored in MongoDB under `teachonce.drafts` with atomic
compare-and-set updates on `(draftId, revision, status)`. Every state change
increments `revision`.

- `POST /api/v1/drafts` with `{"recordingId": "..."}` returns `202` with
  `{draftId, status}`. Returns `404` for an unknown recording and `403` when the
  recording's review does not have both `approved: true` and `allowedForAI: true`.
- `GET /api/v1/drafts/{draftId}` returns the draft status, `replacesDraftId`,
  `replacedByDraftId` (`null` unless status is `"replaced"`), goal, steps,
  questions (at most 5), `trialResult`, and `error`. Opaque provider state is
  never returned. Drafts left in `drafting` or `testing` past
  `TEACHONCE_DRAFT_TIMEOUT_SECONDS` (default `600`) become `failed` with code
  `"interrupted"` on the next GET.
- `POST /api/v1/drafts/{draftId}/answers` with `{revision, answers: [{questionId, value}]}`
  returns `202` when the draft is in `needs_answers`. Validates unknown,
  duplicate, missing required answers, and value types/options (`422`).
- `POST /api/v1/drafts/{draftId}/trial` with `{revision, confirmed: true}`
  returns `202` when the draft is in `ready`, `tested`, or failed after a trial.
- `POST /api/v1/drafts/{draftId}/decision` with `{revision, decision: "approve" | "reject"}`
  returns `200` with the draft. Approval requires `status: "tested"` with a
  succeeded `trialResult` and never activates a workflow. Reject is allowed from
  `needs_answers`, `ready`, `tested`, or `failed`. When approving a draft with
  `replacesDraftId`, if the old draft is `approved`, it atomically claims the
  old draft, approves the replacement, transfers any daily schedule, and marks
  the old draft as final status `"replaced"` with `replacedByDraftId` (bumped
  revision). A second replacement of the same old draft returns `409` with
  `"Another change was approved in the meantime."`. If the transfer or old-draft
  update hits a storage error (`503`), repeating approve on the already
  approved replacement with its current revision finishes the step and returns
  `200`. Drafts in `"replaced"` only allow `GET`; runs, schedule, changes,
  trial, and decision return `409`.
- `POST /api/v1/drafts/{draftId}/changes` with `{revision, message}` (`message`
  1–500 characters after trimming) proposes a change to a draft in `ready`,
  `tested`, or `approved`. It re-checks recording approval and AI permission,
  creates a new draft document with `replacesDraftId` pointing to the original
  draft (leaving the original unchanged), does not store or log `message`, and
  returns `202` with `{draftId, status}`. Questions for changed fields include
  `currentAnswer` alongside `suggestedAnswer`. Returns `409` for other states
  or stale revisions, and `422` for empty or oversized messages. On failure the
  new draft is marked `failed` with a plain error code/message (such as
  `"invalid_change"` or `"change_not_supported"`).

By default, no AI draft provider is configured and new drafts fail with error
code `"ai_not_configured"`. For local frontend integration, set
`TEACHONCE_DRAFT_PROVIDER=simulated` to use the built-in Gmail invoices to Excel
online simulation (one question, six plain steps, then a clearly labeled
simulated trial result). Set `TEACHONCE_DRAFT_PROVIDER=ai` (with
`OPENROUTER_API_KEY`, `TEACHONCE_PLAN_MODEL`, and `teachonce_ai` installed) to
use `AiDraftProvider` backed by `teachonce_ai.drafting`. To enable real trial
runs against n8n, use the [networked n8n setup](docs/networked-n8n.md) or an
existing supported container. Follow [trial setup](docs/trial.md) to configure
`TEACHONCE_TRIAL_CONTAINER_NAME` and the Gmail and destination IDs for Google
Sheets or Excel Online. A trial writes real rows to the test spreadsheet, but
does not change Gmail labels or send email. OAuth tokens stay in n8n; the back
end receives connection and destination IDs. If a required setting is missing,
starting a trial stores error code `"trial_not_configured"` and returns the draft
to its earlier status so it can be tried again later.

## Manual workflow runs

Google Sheets runs also require [owner activation](docs/activation.md) for the
exact approved revision, accounts and target. Saving this consent does not run
anything or enable the live switch. Live duplicate protection remains pending;
keep actual execution off.

Google service authorization (#17) for a trusted local owner is documented in
[Google connections](docs/google-connections.md). It defaults off and does not
enable live workflow runs. The dashboard connection UI is a separate change.

See [manual runs](docs/runs.md) for the approved-revision API, live workflow
validation and executor, failure email, `needsReview` / acknowledge recovery,
skipped scheduled firings, connection evidence, and live settings.
