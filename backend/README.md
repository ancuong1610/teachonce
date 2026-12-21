# TeachOnce backend

Start from the repository root with Docker Compose 2.24 or newer:

    docker compose -p teachonce-github up -d --build

The local development API listens on http://127.0.0.1:8000. Use synthetic
sessions only. There is no account authentication. Chrome extension origins
and the development dashboard at http://localhost:5173 are allowed for GET
and POST requests. CORS does not authenticate a caller.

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

See [local storage](docs/development/storage.md) for the development services.
Use the same Compose project name for subsequent commands.

## Preview an interaction packet

    curl http://127.0.0.1:8000/api/v1/recordings/RECORDING_ID/packet

Use the recordingId returned by the upload. Treat the ID as sensitive.
The local API reads the stored session on demand. It sorts events by time,
retains original zero-based evidence indexes and groups actions by phase
start time. Meta, clicks, input and explicit submit markers become actions.
A click on a known submit control indicates intent, not successful delivery.
Consecutive inputs on the same field in one phase collapse to one action.

Only known application hosts and control tags are used. Unknown sites map
to unknown.invalid. The extension supplies no locale or timezone, so the
packet uses und and UTC. No connection grants are inferred. Screenshots,
DOM content, URL paths and typed values stay out of the preview.
Task and phase names, descriptions and control labels are filtered
heuristically and only included when the review permits AI use; otherwise
generic labels are used. Review free-text labels before downstream use.

The packet reflects the stored review's approval and AI permission; missing
review means both are false. This endpoint neither approves nor sends a packet.
The backend tests import that adapter from the sibling ai/src checkout
only to verify compatibility with synthetic data.
