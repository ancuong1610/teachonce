# Recording upload API

Contract between the TeachOnce Chrome extension and the back end when the user clicks **Done — Send**.

## Request

- **Method:** `POST`
- **Path:** `/api/v1/recordings`
- **Default base URL:** `http://localhost:8000` (configured via `BACKEND_URL` in `packages/extension/src/config.ts`)
- **Headers:** `Content-Type: application/json`
- **Client timeout:** 15 seconds (`UPLOAD_TIMEOUT_MS` in `packages/extension/src/upload.ts`)
- **Body:** JSON matching the `RecordedSession` interface in [`packages/shared/src/types.ts`](../packages/shared/src/types.ts).

Top-level fields of `RecordedSession`:

- `id` (`string`) — extension-generated session id
- `version` (`"1.0"`) — recording format version
- `workflowName` (`string`) — user-supplied task name
- `href` (`string`) — starting page URL
- `startedAt` / `endedAt` (`number`) — Unix epoch timestamps in milliseconds
- `events` (`unknown[]`) — raw rrweb `eventWithTime` stream
- `phases` (`PhaseMarker[]`) — phase cuts with `{ id, at, title }`
- `captures` (`CaptureMarker[]`) — evidence screenshots with `{ id, at, phaseId, thumb }`
- `privacy` (`RecorderPrivacyOptions`) — privacy flags active during capture

No authentication header is sent in this version.

## Responses

### Success — `201 Created`

```json
{ "recordingId": "rec_123" }
```

- `recordingId` must be a non-empty string.
- On `201` with a valid `recordingId`, the extension shows a sent confirmation, does **not** download a local JSON file, and opens the dashboard.

### Error or timeout

- Any non-`201` status (`http`), network error (`network`), timeout after 15 seconds including while reading the response body (`timeout`), or invalid JSON / missing non-empty string `recordingId` (`invalid_response`) is treated as a failed upload.
- The entire send flow (reading the session from `chrome.storage.local`, uploading, fallback download, opening the dashboard tab, and persisting the outcome in `chrome.storage.local`) runs in the background service worker so closing the side panel mid-send loses nothing. The persisted send state is cleared when a new recording starts.
- On upload failure, the extension falls back to downloading `teachonce-session-<id>.json` using a Blob URL created in an offscreen document (`"offscreen"` permission) so recordings well over Chrome's 2 MB `data:` URL limit still download, and revokes the Blob URL once the download finishes.
- If the fallback download completes, the extension records the upload failure reason, tells the user in plain words why the upload failed and that the recording was saved as a file, and opens the dashboard.
- If the fallback download also fails or is interrupted, the extension does **not** claim the file was saved; it tells the user plainly why the upload failed, that the download also failed, and that the recording is still in the browser with a retry button. The recording is kept in `chrome.storage.local`.

## Payload size notes

- Each entry in `captures[].thumb` is a base64-encoded JPEG data URI (`captureVisibleTab` with `quality: 55`).
- `events` holds the raw rrweb stream for the session.
- Depending on session length and number of captures, a single POST body can easily reach several megabytes. Ensure reverse proxies and the FastAPI server allow sufficiently large request bodies, and prefer storing raw payloads in object storage (e.g. MinIO) rather than embedding them directly in database documents.

## Sensitivity

Treat every `RecordedSession` payload as **sensitive**:

- Although the extension applies `PRIVACY_DEFAULTS` (`maskAllInputs: true`, `maskTextClass: "rr-mask"`, `blockClass: "rr-block"`, `ignoreClass: "rr-ignore"`, `collectFonts: false`), recordings and screenshots can still reveal page structure, URLs, and unmasked content.
- Do not log raw request bodies or persist them in unencrypted/public locations.
- Restrict access to stored recordings and enforce retention policies.
