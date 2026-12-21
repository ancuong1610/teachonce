# Gmail To Sheets E2E Reference Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a credential-free Gmail-to-Sheets backend packet and deterministic E2E test that exercises PlanService through BuildService and inactive runtime import.

**Architecture:** Keep the reference packet as backend-shaped input and provide test-only deterministic Plan/Build model responses. A review-only catalog/policy and MCP fixture ground Gmail/Sheets nodes without allowing credentials, resource IDs, activation, or execution.

**Tech Stack:** Python 3.12, Pydantic 2, pytest, local n8n MCP contracts, Ruff.

**Spec:** `docs/superpowers/specs/2026-09-13-gmail-to-sheets-e2e-reference-design.md`

## Global Constraints

- Packet contains no OAuth tokens, API keys, cookies, authorization headers, spreadsheet IDs, or resource locator IDs.
- Deterministic test proves Plan and Build model calls plus inactive runtime receipt; it does not require Docker.
- Default safe profile remains unchanged and rejects Gmail/Google Sheets.
- OpenRouter is opt-in and runs only after deterministic verification passes.

---

### Task 1: Add Backend Reference Packet And Review Fixtures

**Files:**
- Create: `ai/fixtures/backend/gmail-to-sheets-e2e-interaction-packet.json`
- Create: `ai/fixtures/backend/gmail-to-sheets-review-catalog.json`
- Create: `ai/fixtures/backend/gmail-to-sheets-review-policy.json`
- Test: `ai/tests/test_gmail_to_sheets_e2e.py`

**Interfaces:**
- Produces schema-valid backend packet loaded by `adapt_backend_packet`.
- Produces catalog capabilities `gmail.email_received`, `gmail.get_attachment`, `google_sheets.append_rows`, `n8n.manualTrigger`, and `n8n.noOp`.

- [ ] **Step 1: Write a failing fixture-contract test**

```python
def test_reference_packet_has_no_secrets_or_runtime_resource_ids():
    packet = adapt_backend_packet(load_fixture("gmail-to-sheets-e2e-interaction-packet.json"))
    assert [action.action_id for action in packet.actions] == ["action_gmail_received", "action_sheets_append"]
    assert "spreadsheetId" not in json.dumps(packet.model_dump(), sort_keys=True)
```

- [ ] **Step 2: Run it and verify it fails because fixtures are missing**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_gmail_to_sheets_e2e.py::test_reference_packet_has_no_secrets_or_runtime_resource_ids -v`

- [ ] **Step 3: Create the minimum packet/catalog/policy fixtures**

Use a Gmail received action and a Sheets append action with stable evidence references. Place filter intent, `resourceRef: "sheets:vendor-import"`, tab `Imports`, CSV attachment policy, column mapping, `gmailMessageId` idempotency key, and `manual_review` failure policy in observed metadata fields accepted by the backend packet contract.

- [ ] **Step 4: Run the fixture test**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_gmail_to_sheets_e2e.py::test_reference_packet_has_no_secrets_or_runtime_resource_ids -v`

- [ ] **Step 5: Commit**

```bash
git add ai/fixtures/backend/gmail-to-sheets-* ai/tests/test_gmail_to_sheets_e2e.py
```

### Task 2: Add Deterministic Full-Pipeline Test

**Files:**
- Modify: `ai/tests/test_gmail_to_sheets_e2e.py`
- Modify: `ai/tests/test_local_pipeline.py` only if a reusable fixture helper is required

**Interfaces:**
- Consumes Task 1 packet/catalog/policy fixtures and `create_review_profile(mcp)`.
- Produces `test_reference_packet_reaches_inactive_review_import()`.

- [ ] **Step 1: Write the failing E2E test**

```python
def test_reference_packet_reaches_inactive_review_import(tmp_path):
    dependencies = gmail_to_sheets_dependencies()
    result = run_local_pipeline(
        PACKET_PATH, mode="auto-confirm", import_inactive=True,
        review_only=True, output_dir=tmp_path, dependencies=dependencies,
    )
    assert result.stage == "imported"
    assert len(dependencies.model.calls) == 2
    assert dependencies.runtime.calls[0].active is False
    assert {node["type"] for node in dependencies.runtime.calls[0].nodes} >= {
        "n8n-nodes-base.gmailTrigger", "n8n-nodes-base.gmail", "n8n-nodes-base.googleSheets",
    }
```

- [ ] **Step 2: Run it and verify it fails**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_gmail_to_sheets_e2e.py::test_reference_packet_reaches_inactive_review_import -v`

- [ ] **Step 3: Implement deterministic fixture ports**

Add a two-response model that returns a `confirmable` plan containing valid phases/step IDs and a credential-free inactive BuildCandidate. Add an MCP fixture exposing the exact Gmail Trigger `1.4`, Gmail `2.2`, Sheets `4.7`, Manual Trigger `1`, and NoOp `1` definitions. Its validation methods return valid only for those candidate nodes/workflow.

- [ ] **Step 4: Run E2E and default-profile regression tests**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_gmail_to_sheets_e2e.py ai/tests/test_local_n8n_runtime.py -q`

- [ ] **Step 5: Commit**

```bash
git add ai/tests/test_gmail_to_sheets_e2e.py ai/tests/test_local_pipeline.py
```

### Task 3: Run Optional OpenRouter Integration

**Files:**
- Modify: `ai/LOCAL_MCP.md`

**Interfaces:**
- Consumes the Task 1 reference packet.
- Produces safe result JSON under `gmail-to-sheets-openrouter/`.

- [ ] **Step 1: Run deterministic suite first**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests -q`

Expected: PASS before any OpenRouter invocation.

- [ ] **Step 2: Run the real-model draft check without import**

```sh
uv run --python 3.12 --no-project --with-editable './ai[test]' python -m teachonce_ai.local_pipeline \
  --packet ai/fixtures/backend/gmail-to-sheets-e2e-interaction-packet.json \
  --auto-confirm --review-only --output-dir gmail-to-sheets-openrouter
```

- [ ] **Step 3: Record safe outcome**

If output is `draft`, retain `workflow-draft.json` and report only safe readiness diagnostics. If output is `built`, inspect build diagnostics before separately requesting `--import-inactive`. Never activate the workflow.

- [ ] **Step 4: Document command and limitations**

Add the exact OpenRouter command and explain that real-model output is nondeterministic while the deterministic suite is the backend contract gate.

- [ ] **Step 5: Commit**

```bash
git add ai/LOCAL_MCP.md
```

## Plan Self-Review

- Spec coverage: Task 1 creates the safe backend reference and review catalog/policy; Task 2 proves both agents and inactive runtime import; Task 3 runs OpenRouter only after deterministic success.
- Placeholder scan: no deferred implementation markers are present.
- Type consistency: the packet enters `adapt_backend_packet`, then `run_local_pipeline`, then existing `BuildService` and runtime interfaces.

## Execution Handoff

Plan complete and saved to `docs/superpowers/plans/2026-09-13-gmail-to-sheets-e2e-reference.md`.

Two execution options:

1. **Subagent-Driven (recommended)**: dispatch a fresh subagent per task, review between tasks.
2. **Inline Execution**: execute tasks in this session with checkpoints.

Which approach?
