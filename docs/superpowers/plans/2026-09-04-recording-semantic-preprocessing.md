# Recording Semantic Preprocessing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the FastAPI backend that stores privacy-approved recordings, preprocesses rrweb evidence deterministically, and exposes AI-ready semantic interaction packets.

**Architecture:** FastAPI owns upload, validation, ownership checks, status, and deletion APIs. A separate Python worker atomically leases MongoDB jobs, reconstructs rrweb context, groups interactions, and persists semantic packets. MongoDB stores structured records; MinIO stores screenshot bytes.

**Tech Stack:** Python 3.12, FastAPI, Pydantic, PyMongo, MinIO, pytest, HTTPX, Testcontainers.

**Spec:** `docs/superpowers/specs/2026-09-04-recording-semantic-preprocessing-design.md`

## Global Constraints

- Require `X-Workspace-Id` and `X-User-Id` on every API endpoint.
- Accept only `schemaVersion: "1.0.0"` and `packageType: "teachonce.raw-phased-recording"`.
- Never return raw rrweb events, screenshots, MinIO URLs, notes, or full URLs from the semantic-packet API.
- Do not call an LLM or infer business intent.
- Persist screenshots in MinIO, not MongoDB.
- Preserve raw evidence until explicit owner deletion.
- Use only accepted phases and privacy-approved submissions.
- Use async job processing with MongoDB leases, not FastAPI `BackgroundTasks`.

---

## File Structure

```text
backend/
  app/
    api/{dependencies.py,recording_sessions.py}
    core/{config.py,errors.py,logging.py}
    db/{mongo.py,indexes.py}
    models/{recording.py,semantic.py,jobs.py}
    repositories/{sessions.py,events.py,captures.py,jobs.py,semantic_packets.py}
    services/{capture_upload.py,submission.py,deletion.py,rrweb_dom.py,interaction_grouping.py,semantic_preprocessor.py}
    storage/minio_client.py
    workers/runner.py
    main.py
  tests/{conftest.py,unit/,integration/}
  .env.example
  Dockerfile
  docker-compose.yml
```

### Task 1: Runtime, Configuration, and Test Foundation

**Files:**
- Modify: `backend/pyproject.toml`, `backend/Dockerfile`
- Create: `backend/.env.example`, `backend/docker-compose.yml`, `backend/app/__init__.py`, `backend/app/core/config.py`, `backend/app/main.py`, `backend/tests/conftest.py`, `backend/tests/unit/test_config.py`

**Produces:** `Settings`, `create_app() -> FastAPI`, Docker services for API, worker, MongoDB, and MinIO.

- [ ] Write the failing settings test:

```python
def test_settings_reads_storage_configuration(monkeypatch):
    monkeypatch.setenv("MONGODB_URI", "mongodb://localhost:27017")
    monkeypatch.setenv("MINIO_ENDPOINT", "localhost:9000")
    assert Settings().minio_endpoint == "localhost:9000"
```

- [ ] Run `poetry run pytest tests/unit/test_config.py -v`; expect failure because `Settings` is absent.
- [ ] Add `pytest`, `httpx`, and `testcontainers` as Poetry development dependencies.
- [ ] Implement settings for Mongo URI/database, MinIO endpoint/credentials/bucket/TLS, capture byte and dimension limits, event limit, job lease duration, and maximum attempts.
- [ ] Implement `create_app()` and `GET /health/live -> {"status": "ok"}`.
- [ ] Add Compose services with persistent MongoDB/MinIO volumes; run API with Uvicorn and worker with `python -m app.workers.runner`.
- [ ] Re-run the test; expect pass.
- [ ] Commit: `git commit -m "chore: scaffold backend runtime and tests"`.

### Task 2: Versioned Request, Job, and Semantic Models

**Files:**
- Create: `backend/app/models/recording.py`, `backend/app/models/semantic.py`, `backend/app/models/jobs.py`, `backend/tests/unit/test_recording_models.py`

**Produces:** `RecordingSubmission`, `PhaseInput`, `CaptureReference`, `ProcessingJob`, and `SemanticPacket`.

- [ ] Write failing tests:

```python
def test_submission_rejects_unapproved_privacy_review(valid_submission):
    valid_submission["privacy"]["approvedForBackend"] = False
    with pytest.raises(ValidationError):
        RecordingSubmission.model_validate(valid_submission)

def test_packet_has_no_raw_evidence_fields():
    assert "rawEvents" not in SemanticPacket.model_fields
    assert "objectUrl" not in SemanticPacket.model_fields
```

- [ ] Run `poetry run pytest tests/unit/test_recording_models.py -v`; expect failure.
- [ ] Validate schema/package version, ready flag, privacy approval, accepted phases, unique phase order, bounded phase ranges, capture IDs without base64, and event timestamps inside phase ranges.
- [ ] Model interaction target/page/evidence using stable event-index and capture-ID references only.
- [ ] Re-run tests; expect pass.
- [ ] Commit: `git commit -m "feat: define recording and semantic contracts"`.

### Task 3: MongoDB Repositories and Indexes

**Files:**
- Create: `backend/app/db/mongo.py`, `backend/app/db/indexes.py`
- Create: `backend/app/repositories/{sessions,events,captures,jobs,semantic_packets}.py`
- Create: `backend/tests/integration/test_mongo_repositories.py`

**Produces:** ownership-scoped repositories plus atomic `lease_next_job(worker_id)`.

- [ ] Write the failing index test:

```python
def test_session_id_is_unique_inside_workspace(session_repository):
    session_repository.create_session("workspace-a", "user-a", "session-1")
    with pytest.raises(DuplicateKeyError):
        session_repository.create_session("workspace-a", "user-b", "session-1")
```

- [ ] Run `poetry run pytest tests/integration/test_mongo_repositories.py -v`; expect failure.
- [ ] Create indexes from the spec: unique workspace/session, event index per session, phase timeline, capture ownership/timeline, queue lease, semantic packet version.
- [ ] Implement repositories with every read scoped to `workspaceId` and `userId` where externally accessible.
- [ ] Lease queued or expired jobs in one `find_one_and_update`, setting `status`, worker ID, and `leasedUntil` atomically.
- [ ] Re-run tests; expect pass.
- [ ] Commit: `git commit -m "feat: add recording persistence repositories"`.

### Task 4: Owned Session APIs

**Files:**
- Create: `backend/app/api/dependencies.py`, `backend/app/api/recording_sessions.py`
- Modify: `backend/app/main.py`
- Create: `backend/tests/integration/test_recording_sessions_api.py`

**Produces:** `POST /api/recording-sessions` and `GET /api/recording-sessions/{sessionId}`.

- [ ] Write failing ownership tests:

```python
def test_create_session_requires_owner_headers(client):
    assert client.post("/api/recording-sessions").status_code == 401

def test_other_user_cannot_read_session(client, owner_headers, other_headers):
    session_id = client.post("/api/recording-sessions", headers=owner_headers).json()["sessionId"]
    assert client.get(f"/api/recording-sessions/{session_id}", headers=other_headers).status_code == 404
```

- [ ] Run the test file; expect failure.
- [ ] Implement header parsing into `OwnerContext`, server UUID generation, draft persistence, and safe status responses.
- [ ] Return `404` for non-owned resources and structured `{code, message, requestId}` errors.
- [ ] Re-run tests; expect pass.
- [ ] Commit: `git commit -m "feat: add owned recording session API"`.

### Task 5: Capture Upload to MinIO

**Files:**
- Create: `backend/app/storage/minio_client.py`, `backend/app/services/capture_upload.py`
- Modify: `backend/app/api/recording_sessions.py`
- Create: `backend/tests/integration/test_capture_upload.py`

**Produces:** `POST /api/recording-sessions/{sessionId}/captures` returning `captureId`.

- [ ] Write failing tests:

```python
def test_upload_rejects_invalid_png(client, session_id, owner_headers):
    response = client.post(f"/api/recording-sessions/{session_id}/captures", headers=owner_headers,
                           files={"file": ("x.png", b"not image", "image/png")})
    assert response.status_code == 422

def test_upload_returns_capture_id(client, session_id, owner_headers, png_bytes):
    response = client.post(f"/api/recording-sessions/{session_id}/captures", headers=owner_headers,
                           files={"file": ("x.png", png_bytes, "image/png")})
    assert response.status_code == 201
    assert response.json()["captureId"]
```

- [ ] Run the test file; expect failure.
- [ ] Validate JPEG/PNG signatures, byte size, dimensions, and allowed MIME type.
- [ ] Store at `workspaces/{workspaceId}/sessions/{sessionId}/captures/{captureId}.{extension}`; persist metadata after object upload.
- [ ] On metadata failure, delete the object and enqueue an orphan reconciliation job if deletion fails.
- [ ] Re-run tests; expect pass.
- [ ] Commit: `git commit -m "feat: upload redacted recording captures"`.

### Task 6: Submission, Event Persistence, and Queueing

**Files:**
- Create: `backend/app/services/submission.py`
- Modify: `backend/app/api/recording_sessions.py`
- Create: `backend/tests/integration/test_recording_submission.py`

**Produces:** `POST /api/recording-sessions/{sessionId}/submit` and a `semantic_preprocess` job.

- [ ] Write failing tests for foreign capture rejection and valid queueing:

```python
def test_submission_rejects_foreign_capture(client, session_id, owner_headers, valid_submission):
    valid_submission["phases"][0]["captures"][0]["captureId"] = "foreign-capture"
    assert client.post(f"/api/recording-sessions/{session_id}/submit", headers=owner_headers,
                       json=valid_submission).status_code == 400
```

- [ ] Run the test file; expect failure.
- [ ] Reject duplicate submission with `409`; verify all capture IDs are owned by the session.
- [ ] Flatten phase events into `recording_events` with global stable `eventIndex`; save phase metadata and queue one semantic job.
- [ ] Make the operation transactional when MongoDB supports it and idempotent otherwise.
- [ ] Re-run tests; expect pass.
- [ ] Commit: `git commit -m "feat: submit recordings for semantic processing"`.

### Task 7: Worker, Retry, and rrweb DOM Reconstruction

**Files:**
- Create: `backend/app/workers/runner.py`, `backend/app/services/rrweb_dom.py`
- Create: `backend/tests/integration/test_worker_leases.py`, `backend/tests/unit/test_rrweb_dom.py`

**Produces:** `run_once()`, retry/backoff behavior, and `RrwebDomState.apply()/resolve_node()`.

- [ ] Write failing lease and node-resolution tests:

```python
def test_only_one_worker_leases_job(job_repository):
    job_repository.create_job("semantic_preprocess", "session-1")
    assert job_repository.lease_next_job("worker-a") is not None
    assert job_repository.lease_next_job("worker-b") is None

def test_snapshot_resolves_button(dom_snapshot):
    state = RrwebDomState()
    state.apply(dom_snapshot)
    assert state.resolve_node(84).role == "button"
```

- [ ] Run both test files; expect failure.
- [ ] Implement loop/one-shot worker modes, lease expiry recovery, bounded exponential retry, and failed-session state.
- [ ] Support rrweb full snapshots and incremental node/text/attribute mutations. Resolve tag, visible text, role, aria label, title, name, and bounded ancestor context. Return partial resolution instead of raising for missing nodes.
- [ ] Re-run tests; expect pass.
- [ ] Commit: `git commit -m "feat: add recording processing worker"`.

### Task 8: Group Interactions and Build Semantic Packets

**Files:**
- Create: `backend/app/services/interaction_grouping.py`, `backend/app/services/semantic_preprocessor.py`
- Modify: `backend/app/workers/runner.py`, `backend/app/api/recording_sessions.py`
- Create: `backend/tests/unit/test_interaction_grouping.py`, `backend/tests/integration/test_semantic_packet.py`

**Produces:** deterministic packet generation and `GET /api/recording-sessions/{sessionId}/semantic-packet`.

- [ ] Write failing grouping tests:

```python
def test_pointer_and_click_become_one_interaction():
    interactions = group_interactions([pointer_down, mouse_down, click], [], dom_state)
    assert len(interactions) == 1
    assert interactions[0].kind == "click"

def test_before_and_after_captures_attach_to_click():
    interaction = group_interactions([click], [before_capture, after_capture], dom_state)[0]
    assert interaction.evidence.before_capture_id == "capture-001"
```

- [ ] Run unit and integration tests; expect failure.
- [ ] Group click, input completion, navigation, tab-switch custom events, and form submit events. Keep scroll, mousemove, and mutations as context only.
- [ ] Attach same-phase before/after captures by trigger relation and timestamp window.
- [ ] Process each phase in order, save a versioned packet, then mark the session completed.
- [ ] Return `404` until a packet is completed; ensure response omits raw events, object keys, image data, notes, and full URLs.
- [ ] Re-run tests; expect pass.
- [ ] Commit: `git commit -m "feat: expose deterministic semantic packets"`.

### Task 9: Cascading Deletion, Readiness, and Documentation

**Files:**
- Create: `backend/app/services/deletion.py`
- Modify: `backend/app/workers/runner.py`, `backend/app/api/recording_sessions.py`, `backend/app/main.py`, `backend/README.md`
- Create: `backend/tests/integration/test_recording_deletion.py`, `backend/tests/integration/test_health_readiness.py`

**Produces:** deletion cascade, orphan reconciliation, `/health/ready`, and operator documentation.

- [ ] Write failing deletion test:

```python
def test_delete_worker_removes_recording_artifacts(worker, seeded_session):
    worker.run_once()
    assert session_repository.find_by_id(seeded_session.id) is None
    assert event_repository.count_for_session(seeded_session.id) == 0
    assert minio_client.object_exists(seeded_session.capture_object_key) is False
```

- [ ] Run deletion/readiness tests; expect failure.
- [ ] `DELETE` marks the session `deleting`, queues cleanup, returns `202`, and treats missing artifacts as successfully deleted.
- [ ] Delete MinIO objects before Mongo events, capture metadata, jobs, semantic packets, and finally session metadata.
- [ ] Add readiness checks for MongoDB and MinIO; logs include only safe IDs, status, attempt, and duration.
- [ ] Document startup, worker command, required headers, capture-then-submit flow, privacy boundary, tests, and deletion behavior.
- [ ] Run:

```bash
poetry run pytest -v
poetry run python -m compileall app
```

- [ ] Commit: `git commit -m "feat: complete recording semantic backend"`.

## Execution Notes

- Use the existing raw fixture at `docs/examples/raw-phased-recording-package.json` as the source fixture, replacing embedded capture base64 with upload-returned `captureId` values in API tests.
- Keep the existing uncommitted backend foundation changes intact unless a task explicitly replaces their content.
- Do not commit `.env`, credentials, screenshots, raw recording exports, or MinIO data.
