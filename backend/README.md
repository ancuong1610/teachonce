# TeachOnce Backend

The backend will receive privacy-reviewed rrweb sessions, validate them, persist approved events, and expose them to the workflow-understanding service.

No backend framework has been selected yet. This directory is intentionally kept separate so the team can choose the backend stack without coupling it to the Vite frontend prototype.

## Initial responsibility

The first backend endpoint should accept only sanitized rrweb events after the user has completed the Privacy Review step.

Proposed request:

```http
POST /api/recording-sessions
Content-Type: application/json
```

```json
{
  "sessionId": "session_123",
  "privacyReview": {
    "approved": true,
    "approvedAt": "2026-08-28T20:00:00Z"
  },
  "events": []
}
```

The backend must reject a session when `privacyReview.approved` is not `true`.

## Development Documentation

- [Docker Development](docs/development/docker.md)
- [GitLab CI](docs/development/ci.md)
- [MongoDB and MinIO](docs/development/storage.md)
- [Backend Setup](docs/development/setup.md)

## Security boundary

- The frontend records and masks browser events.
- The user reviews what was captured.
- The backend receives only the approved, sanitized event stream.
- Credentials and raw secrets must never be included in rrweb events.
- Raw recordings must not be sent directly to an LLM.

