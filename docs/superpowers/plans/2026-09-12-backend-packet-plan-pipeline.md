# Backend Packet Plan Pipeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Accept the backend's current interaction packet, run Plan Agent with AI consent separated from workflow review, support manual and auto-confirm modes, then send only confirmed IR to Build Agent and inactive n8n import.

**Architecture:** Add a strict adapter from the backend packet shape to the existing canonical `InteractionPacket`, relax only the pre-planning `reviewedByUser` gate, and add a local orchestration CLI. Manual mode stops after writing a draft; auto-confirm creates a validated `WorkflowConfirmation` and continues through `finalize_workflow()`, `BuildService`, and `LocalN8nCliRuntime`.

**Tech Stack:** Python 3.12, Pydantic v2, existing `PlanService`, `finalize_workflow`, `BuildService`, OpenRouter adapter, pytest, Ruff, Docker n8n `2.38.7`.

**Spec:** `docs/superpowers/specs/2026-09-12-backend-packet-plan-pipeline-design.md`

## Global Constraints

- `allowedForAI=true` is set only on the derived AI-facing packet because the backend selected the packet for AI processing.
- `reviewedByUser=false` remains true while Plan Agent creates a draft.
- Manual confirmation or explicit local auto-confirm changes the derived lifecycle state to reviewed before finalization.
- Only `WorkflowConfirmation` plus `finalize_workflow()` may create `ConfirmedWorkflowIR`.
- Build and import remain credential-free, inactive-only, and non-executing.
- n8n runtime remains pinned to `2.38.7`.
- Never emit secret values, credentials, raw tokens, or secret-shaped payload content in CLI output or diagnostics.
- Do not add a new runtime dependency; reuse installed Pydantic, existing ports, and standard-library CLI/file handling.

---

### Task 1: Align Planning Consent Semantics

**Files:**
- Modify: `ai/src/teachonce_ai/contracts/interaction_packet.py:144-163`
- Test: `ai/tests/contracts/test_plan_build_contracts.py`
- Test: `ai/tests/test_plan_service.py`

**Interfaces:**
- Preserve `InteractionPacket.model_validate()` as the canonical validation boundary.
- Permit `privacy.allowedForAI=true` with `privacy.reviewedByUser=false` for planning.
- Continue rejecting `credentialsIncluded=true`, failed integrity, and malformed references.

- [ ] **Step 1: Write the failing tests**

Add a packet fixture assertion with `allowedForAI=true` and `reviewedByUser=false` that validates successfully, plus an assertion that `credentialsIncluded=true` still raises `ValueError`.

```python
def test_packet_can_be_sent_to_plan_agent_before_user_review(packet_payload):
    packet_payload["privacy"] = {
        "reviewedByUser": False,
        "credentialsIncluded": False,
        "allowedForAI": True,
    }
    packet = InteractionPacket.model_validate(packet_payload)
    assert packet.privacy.reviewed_by_user is False
```

- [ ] **Step 2: Run the focused tests and verify the expected failure**

Run:

```bash
uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/contracts/test_plan_build_contracts.py ai/tests/test_plan_service.py -k 'reviewed or privacy' -v
```

Expected: the new planning test fails with `ValueError: packet is not approved for AI` before the implementation change.

- [ ] **Step 3: Implement the smallest semantic change**

Change `InteractionPacket.validate_semantics()` so it rejects only `not self.privacy.allowed_for_ai` at the planning boundary. Keep the credential and integrity checks unchanged. Do not mutate the packet model or silently set either flag inside Pydantic validation.

- [ ] **Step 4: Run focused and full contract tests**

Run:

```bash
uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/contracts/test_plan_build_contracts.py ai/tests/test_plan_service.py -v
```

Expected: PASS, including existing rejection tests for credentials and integrity.

---

### Task 2: Add the Backend Packet Adapter

**Files:**
- Create: `ai/src/teachonce_ai/backend_packet.py`
- Test: `ai/tests/test_backend_packet.py`
- Test fixture: `ai/fixtures/backend/interaction-packet.json`

**Interfaces:**
- Add `adapt_backend_packet(payload: Mapping[str, Any]) -> InteractionPacket`.
- Accept the supplied backend keys: `schemaVersion`, `packetId`, `session`, `privacy`, `goalHint`, `availableConnections`, `phases`, `actions`, and `captures`.
- Preserve backend action IDs, phase IDs, sequence, confidence, evidence references, and timestamps.
- Produce deterministic `recordingPhases`, `integrity`, `userAnnotations`, and canonical session fields required by `InteractionPacket`.

- [ ] **Step 1: Copy the supplied packet into a named fixture and add failing mapping tests**

The fixture must preserve the source values, including false privacy flags. Test that the adapter output has `allowedForAI=True`, `reviewedByUser=False`, one canonical phase, six actions, and the original packet ID.

```python
def test_adapts_backend_packet_for_planning():
    packet = adapt_backend_packet(load_backend_fixture())
    assert packet.packet_id == "ai-packet-gmail-be99af2e-bda6-4320-950b-78554e8b5283"
    assert packet.privacy.allowed_for_ai is True
    assert packet.privacy.reviewed_by_user is False
    assert len(packet.recording_phases) == 1
    assert len(packet.actions) == 6
```

- [ ] **Step 2: Run the adapter tests and verify failure**

Run:

```bash
uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_backend_packet.py -v
```

Expected: FAIL because `adapt_backend_packet` does not exist.

- [ ] **Step 3: Implement deterministic mapping and validation**

Use standard-library mapping checks and `InteractionPacket.model_validate()` for the final canonical validation. Derive phase revision `1`, segment ID `segment-<phaseId>-1`, contiguous phase sequence, action phase revision `1`, `allPhasesClosed=True`, and empty integrity errors/warnings only when source phases/actions are structurally consistent. Set `allowedForAI=True` in the derived packet; retain source `reviewedByUser` unless it is absent, in which case use `False`. Reject credentials, missing IDs, unknown phase references, duplicate IDs, and non-contiguous sequences.

- [ ] **Step 4: Run adapter tests and contract tests**

Run:

```bash
uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_backend_packet.py ai/tests/contracts -v
```

Expected: PASS with no secret values in error messages.

---

### Task 3: Add Local Model, Retrieval, Catalog, and Policy Wiring

**Files:**
- Create: `ai/src/teachonce_ai/local_pipeline.py`
- Create: `ai/fixtures/backend/local-catalog.json`
- Create: `ai/fixtures/backend/local-policy.json`
- Create: `ai/fixtures/backend/local-retrieval.json`
- Test: `ai/tests/test_local_pipeline.py`

**Interfaces:**
- Add `run_plan(packet, mode, ...) -> WorkflowDraft | FinalizationResult` as an internal orchestration function.
- Reuse `PlanService`, `finalize_workflow`, `BuildService`, and `LocalN8nCliRuntime` without changing their public contracts.
- Use a deterministic fixture model when `--model-fixture` is supplied; otherwise construct the existing OpenRouter adapter from `OPENROUTER_API_KEY`.

- [ ] **Step 1: Write failing orchestration tests**

Add tests with injected fixture model, retrieval, catalog, policy, and runtime ports. Assert manual mode calls Plan Agent once and does not call finalization, Build Agent, or runtime. Assert auto-confirm calls finalization and Build Agent, and imports only when `import_inactive=True`.

```python
def test_manual_mode_stops_after_draft(tmp_path):
    result = run_local_pipeline(packet_path, mode="manual", output_dir=tmp_path, dependencies=fixtures)
    assert result.stage == "draft"
    assert result.draft_path.exists()
    assert fixtures.runtime.calls == []
```

- [ ] **Step 2: Run the orchestration tests and verify failure**

Run:

```bash
uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_local_pipeline.py -v
```

Expected: FAIL because the orchestration entrypoint does not exist.

- [ ] **Step 3: Implement dependency wiring**

Load JSON using `json.load`, adapt the backend packet, create `BuildContext`, load the pinned target profile already used by the runtime/build tests, and call `PlanService.plan()` with approved action IDs/evidence refs derived from the packet. Keep all dependencies injectable so tests never need OpenRouter or Docker.

- [ ] **Step 4: Implement fixture model and local ports**

The fixture model returns a checked-in `WorkflowDraftContent` response for the supplied YouTube packet using only policy-allowed, credential-free nodes. Retrieval returns only version-matched, empty or explanatory sources. Catalog and policy fixtures must be valid Pydantic snapshots and must not contain credentials.

- [ ] **Step 5: Run focused tests**

Run:

```bash
uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_local_pipeline.py -v
```

Expected: PASS for manual draft generation and injected auto-confirm orchestration.

---

### Task 4: Implement Confirmation and Two CLI Modes

**Files:**
- Modify: `ai/src/teachonce_ai/local_pipeline.py`
- Test: `ai/tests/test_local_pipeline.py`
- Modify: `ai/README.md`

**Interfaces:**
- CLI command: `python -m teachonce_ai.local_pipeline --packet PATH --manual-review`.
- CLI command: `python -m teachonce_ai.local_pipeline --packet PATH --auto-confirm [--import-inactive]`.
- Manual confirmation input: `--confirmation PATH`, validated as `WorkflowConfirmation` against the persisted draft.

- [ ] **Step 1: Write failing mode tests**

Test that manual mode writes a draft JSON and exits with no `ConfirmedWorkflowIR`. Test that auto-confirm creates a confirmation with explicit actor `local-auto-confirm`, current UTC timestamp, matching draft hash/revision/catalog/policy, then calls `finalize_workflow()`.

```python
def test_auto_confirm_produces_confirmed_ir_without_activation(tmp_path):
    result = run_local_pipeline(packet_path, mode="auto-confirm", import_inactive=True, output_dir=tmp_path, dependencies=fixtures)
    assert result.finalization.ir.status == "confirmed"
    assert result.build.status == "IMPORTABLE_DRAFT"
    assert fixtures.runtime.imported == [result.build.workflow]
    assert fixtures.runtime.activated == []
```

- [ ] **Step 2: Run mode tests and verify failure**

Run:

```bash
uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_local_pipeline.py -k 'manual or auto_confirm' -v
```

Expected: FAIL because confirmation/CLI mode handling is not implemented.

- [ ] **Step 3: Implement manual-review persistence**

Write `workflow-draft.json` and a machine-readable result JSON under `--output-dir`. Do not call `finalize_workflow`, `BuildService`, or runtime. Print only stage, paths, and non-secret diagnostics.

- [ ] **Step 4: Implement confirmation loading and auto-confirm**

For `--confirmation`, load and validate `WorkflowConfirmation`; call existing `finalize_workflow`. For `--auto-confirm`, construct the same confirmation shape with `workflow_draft_hash`, revision, catalog/policy versions, actor `local-auto-confirm`, and timezone-aware UTC `confirmedAt`. Derived review state becomes true only after this step.

- [ ] **Step 5: Add CLI argument validation**

Require exactly one of `--manual-review` and `--auto-confirm`; require `--confirmation` only for manual continuation; reject `--import-inactive` with manual draft-only mode; return nonzero on validation/build/runtime errors.

- [ ] **Step 6: Update README usage**

Document the packet path, both commands, output files, OpenRouter environment variables, the review lifecycle, and the inactive/no-execute guarantee.

- [ ] **Step 7: Run CLI tests**

Run:

```bash
uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_local_pipeline.py -v
```

Expected: PASS for both modes and invalid argument combinations.

---

### Task 5: End-to-End Verification and Regression Coverage

**Files:**
- Modify: `ai/tests/test_local_pipeline.py`
- Modify: `ai/tests/test_backend_packet.py`
- Modify: `ai/tests/manual/import_inactive_smoke.py` only if the reusable fixture path is needed
- Modify: `docs/superpowers/sdd/2026-09-12-local-build-runtime/task-4-report.md`

- [ ] **Step 1: Add failure-path tests**

Cover rejected credentials, malformed phases, confirmation hash drift, Build Agent `BUILD_FAILED`, and runtime import failure. Assert no downstream component is called after each failure boundary.

- [ ] **Step 2: Run the full automated suite**

Run:

```bash
uv run --python 3.12 --no-project --with-editable './ai[test]' pytest
```

Expected: all tests pass, including the existing 327-test baseline plus new tests.

- [ ] **Step 3: Run lint and diff checks**

Run:

```bash
uv run --python 3.12 --no-project --with-editable './ai[test]' ruff check ai/src ai/tests
git diff --check -- ai/src ai/tests ai/fixtures ai/README.md docs/superpowers
```

Expected: both commands pass. Do not rewrite unrelated user-owned fixture whitespace.

- [ ] **Step 4: Run the real local Docker path**

Run:

```bash
TEACHONCE_RUN_DOCKER_SMOKE=1 uv run --python 3.12 --no-project --with-editable './ai[test]' python ai/tests/manual/import_inactive_smoke.py
```

Expected: n8n `2.38.7` is healthy, the workflow imports inactive, and no execution or activation occurs.

- [ ] **Step 5: Record verification results**

Append the actual test, lint, CLI, and Docker smoke results to the Task 4 report. Report any pre-existing unrelated whitespace warning separately.
