# Recording Semantic Preprocessing Design

## Purpose

Define the backend boundary that converts a privacy-reviewed TeachOnce
recording into a deterministic structured interaction packet for the AI team.

The backend preserves evidence and reconstructs browser context. It does not
call an LLM, infer business intent, or generate an n8n workflow.

## Scope

The MVP supports:

- Uploading redacted screenshots through the backend.
- Submitting accepted phases and raw rrweb events.
- Persisting raw evidence in MongoDB and MinIO.
- Durable asynchronous preprocessing with a MongoDB-backed job queue.
- Deterministic DOM reconstruction and interaction grouping.
- Pulling an AI-facing semantic packet after preprocessing completes.
- Explicit, cascading deletion when the recording owner deletes a session.

The MVP does not implement JWT authentication, LLM interpretation, direct AI
database access, presigned MinIO uploads, automatic retention deletion, or
workflow generation.

## Responsibility Boundary

| Component | Responsibility |
|---|---|
| Frontend | Capture rrweb events, create phases, redact and review captures, submit only accepted evidence. |
| Backend | Validate ownership and privacy approval, persist evidence, reconstruct deterministic interactions, expose semantic packets. |
| AI Team | Interpret the semantic packet, determine business intent, and generate automation. |

## Architecture

The backend is a modular monolith with two independently deployed processes
sharing FastAPI application modules and MongoDB/MinIO configuration:

```text
Frontend
  | capture upload and session submission
  v
FastAPI API ------------------------> MongoDB
  |                                      |
  |                                      v
  +-------------------------------- Semantic worker
  |
  v
MinIO

AI service -- GET semantic packet --> FastAPI API
```

### API process

The API process validates requests, enforces temporary ownership context,
orchestrates capture uploads, creates processing jobs, returns status, and
executes deletion requests.

### Semantic worker

The worker atomically leases jobs from MongoDB, reconstructs rrweb context,
groups supported interaction candidates, attaches evidence, and writes a
versioned semantic packet.

### Storage

MongoDB stores metadata, raw events, capture metadata, jobs, and semantic
packets. MinIO stores the screenshot bytes. Screenshot base64 data is never
persisted in MongoDB.

## Ownership and Privacy Contract

Every endpoint requires these temporary MVP headers:

```text
X-Workspace-Id: <workspace identifier>
X-User-Id: <user identifier>
```

All ownership-sensitive queries filter by both IDs. A `sessionId` alone never
authorizes an operation. This boundary is designed to be replaced by JWT claim
extraction without changing persisted ownership fields.

The backend accepts a submission only when:

- `privacyReview.approved` is `true`.
- `readyForBackend` is `true`.
- Every submitted phase has `status: accepted`.
- Capture references belong to the requesting owner and session.
- Events and captures are inside the accepted phase time ranges.
- The raw packet uses a supported schema version.

Raw rrweb events, screenshots, notes, and URLs with query strings are treated
as sensitive data. They must not be logged or returned by the AI packet API.

## Session Lifecycle

```text
draft
  -> submitted
  -> processing
  -> completed
  -> failed
  -> deleting
  -> deleted
```

- `draft`: created by the API and eligible for capture uploads.
- `submitted`: packet validation passed and a processing job exists.
- `processing`: a worker holds an active lease.
- `completed`: the semantic packet is available.
- `failed`: processing exhausted retries; raw evidence remains available for
  review, deletion, or resubmission.
- `deleting`: cleanup is pending or in progress.
- `deleted`: terminal state; all session artifacts have been removed.

## API Contract

```text
POST   /api/recording-sessions
POST   /api/recording-sessions/{sessionId}/captures
POST   /api/recording-sessions/{sessionId}/submit
GET    /api/recording-sessions/{sessionId}
GET    /api/recording-sessions/{sessionId}/semantic-packet
DELETE /api/recording-sessions/{sessionId}
```

### Create session

`POST /api/recording-sessions` creates a `draft` recording session and returns
its server-issued `sessionId`.

### Upload capture

`POST /api/recording-sessions/{sessionId}/captures` accepts one redacted JPEG
or PNG via `multipart/form-data`. The API validates MIME type, magic bytes,
dimensions, and byte-size limits; writes the object to MinIO; then stores
capture metadata in MongoDB and returns a `captureId`.

The frontend submits the `captureId` in the recording packet, never image
base64. If metadata persistence fails after an object upload, the API attempts
immediate object deletion. A reconciliation job removes any remaining orphan
objects.

### Submit session

`POST /api/recording-sessions/{sessionId}/submit` accepts the versioned raw
recording packet. Its screen capture entries contain `captureId` references.
The API validates the packet and creates a MongoDB processing job. It does not
perform semantic processing in the HTTP request.

### Read status and semantic packet

`GET /api/recording-sessions/{sessionId}` returns safe session metadata and
processing status. `GET /api/recording-sessions/{sessionId}/semantic-packet`
returns the versioned semantic packet only after completion. It returns `404`
before that state and never returns raw events, capture bytes, or MinIO URLs.

### Delete session

`DELETE /api/recording-sessions/{sessionId}` changes the session to `deleting`
and schedules idempotent cleanup. It returns `202` while cleanup is pending.
Cleanup deletes MinIO objects, raw events, capture metadata, processing jobs,
semantic packets, and finally session metadata. Generated workflow snapshots
are separate resources and are not deleted.

## MongoDB Data Model

All documents include a `schemaVersion` for safe future evolution.

| Collection | Purpose | Important indexes |
|---|---|---|
| `recording_sessions` | Ownership, lifecycle, phases, privacy approval, safe status metadata. | Unique `{ workspaceId, sessionId }`; `{ workspaceId, userId, createdAt: -1 }` |
| `recording_events` | Accepted rrweb events partitioned by phase. | Unique `{ sessionId, eventIndex }`; `{ sessionId, phaseId, timestamp }` |
| `screen_captures` | Capture metadata and MinIO object reference. | Unique `{ workspaceId, captureId }`; `{ sessionId, phaseId, timestamp }` |
| `processing_jobs` | Durable semantic and cleanup jobs. | `{ status, availableAt, leasedUntil }` |
| `semantic_packets` | AI-facing deterministic output. | Unique `{ sessionId, packetVersion }` |

Phases are embedded in `recording_sessions` because they are bounded session
metadata. Raw rrweb events are separate documents to avoid the MongoDB 16 MB
document limit.

Each `recording_events` document has a submission-order `eventIndex`. This
provides stable evidence references when timestamps are equal.

```json
{
  "sessionId": "session-123",
  "phaseId": "phase-001",
  "eventIndex": 42,
  "timestamp": 1787942511123,
  "event": { "type": 3, "data": { "source": 2, "id": 84 } }
}
```

## MinIO Layout

The bucket is `teachonce-recordings`. Screenshot object keys follow:

```text
workspaces/{workspaceId}/sessions/{sessionId}/captures/{captureId}.jpg
```

MinIO object URLs are not persisted as API-visible values. A future
authenticated evidence endpoint may create short-lived signed URLs when the
UI or an authorized service needs an image.

Raw evidence is retained until its owner deletes the session. No TTL rule is
applied in this MVP.

## MongoDB Job Queue

Jobs include `jobType`, `sessionId`, `status`, `attempt`, `maxAttempts`,
`availableAt`, `leasedUntil`, `lastError`, and safe diagnostic metadata.

The worker leases a queued or expired job using an atomic
`findOneAndUpdate`. A lease prevents concurrent processing. Retriable failures
use exponential backoff. Jobs exceeding `maxAttempts` become `failed` and set
the corresponding session status to `failed`.

The initial job types are:

- `semantic_preprocess`
- `delete_recording_session`
- `reconcile_orphaned_capture`

## Deterministic Semantic Preprocessing

The worker processes accepted phases independently and emits one packet for
the session.

1. Load phase events and captures ordered by timestamp and `eventIndex`.
2. Apply rrweb full snapshots and incremental mutations to maintain a DOM node
   map keyed by rrweb `nodeId`.
3. Resolve candidate target context from the current DOM: tag, visible text,
   role, accessible name, stable attributes, and relevant ancestor context.
4. Group supported raw events into interactions:
   - Click: related pointer/mouse/click events on a target in a short window.
   - Input completion: successive input changes on one node, completed after
     a quiet debounce or focus change.
   - Navigation, tab switch, and form submit: explicit candidates from rrweb
     and TeachOnce custom events.
5. Treat mouse movement, scroll, and DOM mutations as context/noise. They may
   indicate UI settling but never create steps on their own.
6. Attach before/after screenshots by phase, trigger relation, and timestamp
   window. Attach the raw event indexes that support the interaction.
7. Persist a versioned packet and set the session to `completed`.

A malformed or missing DOM snapshot does not discard the full recording. The
affected interaction uses `resolutionStatus: "partial"` and includes safe
diagnostic information.

Example interaction:

```json
{
  "interactionId": "interaction-001",
  "phaseId": "phase-001",
  "kind": "click",
  "startTimestamp": 1787942511000,
  "endTimestamp": 1787942511900,
  "target": {
    "resolutionStatus": "resolved",
    "tag": "button",
    "role": "button",
    "text": "Upload report",
    "accessibleName": "Upload supplier report"
  },
  "page": {
    "tabId": 18,
    "url": "https://example.com/report",
    "title": "Supplier Report"
  },
  "evidence": {
    "rrwebEventIndexes": [42, 43, 44, 45],
    "beforeCaptureId": "capture-001",
    "afterCaptureId": "capture-002"
  }
}
```

The preprocessor does not create descriptions, business action names, goals,
or n8n configuration. Those are AI-team responsibilities.

## Error Contract

All errors use a safe stable code and request ID:

```json
{
  "code": "CAPTURE_NOT_OWNED_BY_SESSION",
  "message": "The submitted packet references a capture unavailable to this session.",
  "requestId": "req_..."
}
```

| Status | Meaning |
|---|---|
| `400` | Invalid packet content or unsupported state. |
| `401` / `403` | Missing or mismatched ownership context. |
| `409` | Duplicate submission, invalid lifecycle transition, or active deletion. |
| `413` | Capture or request exceeds configured limits. |
| `422` | Schema validation failure with safe field-level details. |
| `202` | An asynchronous submission or deletion was accepted. |
| `503` | MongoDB or MinIO is unavailable. |

## Validation and Observability

The backend enforces bounded request size, event count, capture dimensions,
capture byte size, and supported image formats. It validates image signatures
rather than trusting client MIME headers.

Logs contain only safe identifiers and operational data: request ID, session
ID, job ID, status, attempt count, and duration. They must not contain rrweb
payloads, capture data, notes, or full URLs.

Initial metrics are upload bytes, validation failures, queue depth, lease age,
processing duration, retries, failures, deletion backlog, and orphan-object
count. Liveness and readiness endpoints distinguish process health from
MongoDB/MinIO availability.

## Testing Strategy

- Unit tests: packet validation, phase filtering, ownership checks, DOM
  resolution, interaction grouping, capture attachment, retry/backoff.
- Integration tests: MongoDB and MinIO containers for the complete
  upload/submit/process/pull/delete lifecycle and concurrent worker leases.
- Contract fixtures: valid packet, unapproved packet, cross-session capture,
  malformed snapshot, partial reconstruction, retryable MinIO failure, and
  expired lease.
- Security regression tests: verify no raw event data, object URLs, or capture
  bytes appear in semantic packet responses or application logs.

## Acceptance Criteria

1. A permitted user can upload a redacted capture, submit an approved session,
   and receive a `202` response without synchronous semantic processing.
2. A worker produces a deterministic packet with supported interaction types,
   target context when resolvable, and stable raw evidence references.
3. The AI service can retrieve only a completed semantic packet through the
   API using correct ownership context.
4. Submissions with unapproved privacy review, rejected phases, invalid ranges,
   or foreign capture IDs are rejected.
5. Worker restart, expired lease, and retriable MinIO/Mongo failure do not lose
   a submitted session.
6. Deleting a session removes its raw events, capture metadata, MinIO objects,
   semantic packet, and processing jobs, while leaving generated workflow
   snapshots intact.
