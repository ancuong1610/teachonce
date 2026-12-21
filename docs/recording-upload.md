# Recording upload API

Contract between the TeachOnce Chrome extension, its built-in review page, and the back end when the user approves and sends a recording.

## Review page inside the extension

Clicking **Done — Review** in the side panel does not upload anything. It opens a page inside the extension:

```text
chrome-extension://<id>/src/review/index.html?session=<sessionId>
```

The raw recording (per-document rrweb streams and screenshots) is stored in IndexedDB inside the extension — never in `chrome.storage.local` and never sent to any web page. Only documents where the user performed a trusted click or input are kept when stopping; all other streams are deleted without being read. On this page, the user can inspect and censor screenshots, remove button names by hand, add an optional task description, discard the recording, or click **Send**.

## What is really sent

Only when the user clicks **Send** does the extension build a cleaned recording (`extractCleanedMultiStreamRecording` / `cleanMultiStreamSessionInBrowser` in `packages/shared`):

- `href` and each `Meta` event keep the **top-page origin** only (no path, query, or hash). For embedded frames, `href` is the origin of the top page.
- Each stream is cleaned separately using the same allowlist rules, then merged by time into one flat event list. Whenever the active document changes, a new `Meta` and flat `FullSnapshot` are written, and node IDs are unique across the entire output.
- Each `FullSnapshot` is replaced with a flat list of only the controls the user clicked or typed in. There is **no page tree** and **no page text** (no email bodies, headings, links, options, gridcells, or mutations).
- Label rules: links (`a`, `role="link"`), options, and gridcells never get a label. Inputs keep `aria-label` only. Buttons keep `aria-label` or their own short text (max 80 chars, excluding nested controls and editable areas). Controls inside editable areas get no label.
- `Click` events keep only the control id (or `-1` outside a control, such as a canvas grid), with no coordinates.
- `Input` events always send `text: ""`, keep `isChecked` when present, merge consecutive runs on the same control, and skip password fields completely.
- Custom events keep `teachonce-*` only (`id`, `phaseId`, and `title` on phase cuts).
- Covered regions in screenshots are burned as solid black pixels at full resolution, then resized to at most 1600 px wide and encoded as JPEG (`0.8`). Screenshots belong to the tab they were taken in. If a screenshot of a tab has at least one mask, every control inside an embedded frame of that tab loses its label for the whole recording. Top-page controls keep the existing mask rule (and drop all labels on a page if it cannot be rebuilt or aspect ratios do not match).
- The user-typed `workflowName`, phase titles, and optional `taskDescription` are sent as typed.

## Request

- **Method:** `POST`
- **Path:** `/api/v1/recordings`
- **Default base URL:** `http://localhost:8000` (`BACKEND_URL` in `packages/extension/src/config.ts`)
- **Headers:** `Content-Type: application/json`
- **Timeout:** 15 seconds (`UPLOAD_TIMEOUT_MS` in `packages/extension/src/upload.ts`)
- **Body:** JSON matching `RecordedSession` in [`packages/shared/src/types.ts`](../packages/shared/src/types.ts), including:
  - `review`: `{ approved: true, allowedForAI: true, taskDescription?: string (max 1000), reviewedAt: number }`

The cleaned recording is saved under `teachonce:cleaned-session` before asking the background worker to upload. The worker refuses any `sessionId` mismatch or missing `review.approved === true`.

## Responses, failure, and discard

- **Success (`201 Created` with `{ "recordingId": "<non-empty>" }`):** the raw recording is deleted from IndexedDB, and `teachonce:cleaned-session` and `teachonce:saved-session-id` are deleted from `chrome.storage.local`. The dashboard opens with `?recording=<recordingId>` only, and the review page shows: *"Your recording was sent to TeachOnce. The copy in this browser was deleted."* with an **Open TeachOnce** button (no recording ID shown).
- **Server refused (`http`, non-`201`):** keeps the raw and cleaned copies and shows *"We could not send your recording. Nothing was sent. Please try again."*
- **Timeout, lost connection, or invalid response (`timeout`, `network`, `invalid_response`):** we cannot tell whether the server received the recording, so it shows *"We could not confirm that your recording arrived. Please try again."*
- **On any failure:** nothing is downloaded automatically. The user gets **Try again** (re-cleans from raw with current masks and description) and **Download file** (saves the cleaned file locally; never shown as sent).
- **Discard recording:** asks for confirmation, then deletes the raw recording from IndexedDB and the cleaned copy from this browser without sending anything. Raw data is also deleted when a new recording is saved.
