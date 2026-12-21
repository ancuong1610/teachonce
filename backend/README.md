# TeachOnce backend

Start from the repository root with Docker Compose 2.24 or newer:

    docker compose -p teachonce-github up -d --build

The local development API listens on http://127.0.0.1:8000. Use synthetic
sessions only. There is no account authentication. Chrome extension origins
are allowed for uploads. CORS does not authenticate a caller.

## Upload a RecordedSession

Send the JSON from SessionRecorder.stop() with its default privacy settings.
Both forms below return HTTP 201 and a server-generated recordingId.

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
