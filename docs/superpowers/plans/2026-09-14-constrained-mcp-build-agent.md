# Constrained MCP Build Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace deterministic capability-to-node compilation with an allowlisted Build agent that discovers, configures, and validates n8n nodes through MCP after Workflow IR confirmation.

**Architecture:** Plan remains provider-neutral. Build receives confirmed IR, a pinned allowlist profile, and read-only MCP tools; its structured model output proposes only implementation JSON plus IR-step mapping. Trusted code filters policy, fetches exact definitions, validates each node and workflow, and reports added technical nodes and unresolved slots.

**Tech Stack:** Python 3.12, Pydantic v2, pytest, local n8n 2.38.7 MCP, OpenRouter structured model adapter.

**Spec:** `docs/superpowers/specs/2026-09-14-constrained-mcp-build-agent-design.md`

## Global Constraints

- Keep `ConfirmedWorkflowIR` free of n8n node types, versions, parameter paths, credentials, and resource IDs.
- Discover only node types and operations permitted by `TargetRuntimeProfile`; never use `latest`.
- Keep every candidate inactive, credential-free, expression-free, and `executable: false`.
- Never use Code, Execute Command, or HTTP Request as an automatic fallback.
- Import only after MCP and deterministic checks pass; binding and activation remain later user-approved Backend operations.
- Use TDD: every production change starts with a focused failing test.

---

### Task 1: Add Build Discovery Contracts

**Files:**
- Modify: `ai/src/teachonce_ai/contracts/build_result.py`
- Modify: `ai/src/teachonce_ai/ports.py`
- Modify: `ai/src/teachonce_ai/contracts/runtime_profile.py`
- Test: `ai/tests/test_plan_build_pipeline.py`
- Test: `ai/tests/contracts/test_plan_build_contracts.py`

**Interfaces:**
- Produces `BuildCandidate` fields for `technicalNodes` and `implementationMappings`.
- Produces a profile allowlist query `allows_node(node_type, version, parameters) -> bool`.
- Later tasks consume the model-validated build candidate without catalog parameter bindings.

- [ ] **Step 1: Write failing contract tests**

```python
def test_build_candidate_reports_technical_node_and_ir_mapping():
    candidate = BuildCandidate.model_validate({
        **candidate_payload,
        "implementationMappings": [{"irStepId": "append", "nodeIds": ["parse", "append"]}],
        "technicalNodes": [{"nodeId": "parse", "purpose": "attachment_to_rows"}],
    })
    assert candidate.implementation_mappings[0].node_ids == ["parse", "append"]

def test_profile_rejects_node_outside_allowlist():
    assert not profile.allows_node("n8n-nodes-base.code", 2, {})
```

- [ ] **Step 2: Run tests and verify failure**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/contracts/test_plan_build_contracts.py ai/tests/test_plan_build_pipeline.py -q`

Expected: failing unknown build-result fields or missing profile API.

- [ ] **Step 3: Add minimal contracts and profile predicate**

Add Pydantic models `ImplementationMapping(ir_step_id, node_ids)` and `TechnicalNode(node_id, purpose)`, require every technical node to be referenced by exactly one mapping, and reject missing workflow node IDs. Add an allowlist predicate using existing known versions and prohibited node/operation rules.

- [ ] **Step 4: Run focused tests**

Run the command from Step 2. Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add ai/src/teachonce_ai/contracts/build_result.py ai/src/teachonce_ai/contracts/runtime_profile.py ai/src/teachonce_ai/ports.py ai/tests/contracts/test_plan_build_contracts.py ai/tests/test_plan_build_pipeline.py
git commit -m "feat(ai): add build discovery contracts"
```

### Task 2: Let Build Model Author a Constrained Candidate

**Files:**
- Modify: `ai/src/teachonce_ai/build.py`
- Modify: `ai/src/teachonce_ai/review_profile.py`
- Test: `ai/tests/test_plan_build_pipeline.py`

**Interfaces:**
- Consumes Task 1 `BuildCandidate`, profile policy, MCP node definitions.
- Produces `_build_request(ir, allowed_definitions) -> dict` and `_validate_candidate(candidate, ...) -> list[BuildDiagnostic]`.

- [ ] **Step 1: Write failing Build tests**

```python
def test_build_uses_model_selected_allowlisted_node_without_catalog_binding():
    result = service.build(confirmed_ir, profile, context, build_id="build-1")
    assert result.workflow.nodes[0]["type"] == "n8n-nodes-base.manualTrigger"

def test_build_rejects_model_node_outside_allowlist():
    result = service_with_code_node.build(confirmed_ir, profile, context, build_id="build-1")
    assert result.status == "BUILD_FAILED"
    assert result.diagnostics[0].code == "POLICY_NODE_PROHIBITED"
```

- [ ] **Step 2: Run tests and verify failure**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_plan_build_pipeline.py -q`

Expected: current compiler requires `resolved_bindings` and ignores node JSON from the model.

- [ ] **Step 3: Replace deterministic node selection**

Remove `compile_review_workflow()` and catalog-binding resolution from the normal Build path. Search MCP with IR capability/name/application terms, discard policy-disallowed matches, fetch exact definitions, and send only approved schemas plus IR to the Build model. Parse `BuildCandidate`; preserve no model output on validation failure.

- [ ] **Step 4: Validate generated graph in trusted code**

For every generated node: check profile allowlist/version, reject secrets and expressions, call `mcp.validate_node`. Then call `mcp.validate_workflow` and `check_workflow`. Check all IR steps have one implementation mapping and all mapping node IDs exist. Fail closed with stable diagnostics.

- [ ] **Step 5: Run focused tests**

Run the command from Step 2. Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add ai/src/teachonce_ai/build.py ai/src/teachonce_ai/review_profile.py ai/tests/test_plan_build_pipeline.py
git commit -m "feat(ai): discover build nodes through MCP"
```

### Task 3: Enforce Attachment-to-Rows Technical Transformation

**Files:**
- Modify: `ai/src/teachonce_ai/contracts/workflow_draft.py`
- Modify: `ai/src/teachonce_ai/contracts/workflow_ir_v2.py`
- Modify: `ai/src/teachonce_ai/plan.py`
- Modify: `ai/fixtures/backend/gmail-to-sheets-e2e-interaction-packet.json`
- Test: `ai/tests/test_gmail_to_sheets_e2e.py`

**Interfaces:**
- Adds typed semantic `input_kind` and `output_kind` to step mappings.
- Build candidate mapping records an `attachment_to_rows` technical node between Gmail and Sheets.

- [ ] **Step 1: Write failing data-contract test**

```python
def test_gmail_attachment_to_sheets_rows_requires_technical_transform():
    result = run_local_pipeline(...)
    node_types = {node["type"] for node in result.finalization.build.workflow.nodes}
    assert "n8n-nodes-base.extractFromFile" in node_types
    assert result.finalization.build.report.technical_nodes[0].purpose == "attachment_to_rows"
```

- [ ] **Step 2: Run test and verify failure**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_gmail_to_sheets_e2e.py -q`

Expected: the current two-node build has no parser or technical-node report.

- [ ] **Step 3: Add typed semantic contracts and prompt guidance**

Represent the attachment producer and rows consumer as structured semantic types in Plan/IR. Require Build model mapping to include an allowed parser node where producer/consumer types differ. Do not encode a Gmail-specific branch; test fixture demonstrates the generic transition.

- [ ] **Step 4: Extend local MCP fixture/schema coverage**

Add the pinned `Extract From File` definition/version and its CSV operation parameters to test MCP metadata and the review profile allowlist. Validate exact local n8n schema before accepting it.

- [ ] **Step 5: Run focused tests**

Run the command from Step 2. Expected: PASS with trigger -> parser -> append.

- [ ] **Step 6: Commit**

```bash
git add ai/src/teachonce_ai/contracts/workflow_draft.py ai/src/teachonce_ai/contracts/workflow_ir_v2.py ai/src/teachonce_ai/plan.py ai/fixtures/backend/gmail-to-sheets-e2e-interaction-packet.json ai/tests/test_gmail_to_sheets_e2e.py
git commit -m "feat(ai): require discovered data transforms"
```

### Task 4: Migrate Catalog, Live Smoke, and Documentation

**Files:**
- Modify: `ai/fixtures/backend/gmail-to-sheets-review-catalog.json`
- Modify: `ai/tests/test_ports.py`
- Modify: `ai/tests/test_local_pipeline.py`
- Modify: `docs/superpowers/specs/2026-09-14-constrained-mcp-build-agent-design.md`
- Test: `ai/tests/test_catalog_runtime_bindings_e2e.py`

**Interfaces:**
- Catalog runtime bindings are optional preference hints; policy allowlist is authoritative.
- Produces an inactive, credential-free, three-node local n8n import.

- [ ] **Step 1: Write failing migration tests**

```python
def test_catalog_without_parameter_bindings_still_builds_with_mcp_discovery():
    result = run_local_pipeline(..., dependencies=without_runtime_bindings)
    assert result.stage == "imported"
```

- [ ] **Step 2: Run test and verify failure**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_catalog_runtime_bindings_e2e.py ai/tests/test_local_pipeline.py -q`

Expected: Build fails because it currently requires runtime bindings.

- [ ] **Step 3: Remove mandatory fixture bindings and retain only allowed policy metadata**

Update fixtures/tests so discovery and profile allowlist, rather than parameter bindings, decide support. Keep secret/resource ID rejection and version pinning.

- [ ] **Step 4: Run local live smoke**

Run: `env OPENROUTER_API_KEY="$(launchctl getenv OPENROUTER_API_KEY)" TEACHONCE_PLAN_MODEL="openai/gpt-4.1-mini" uv run --python 3.12 --no-project --with-editable './ai[test]' python /var/folders/hg/pgxv6dy93wvd_l92lxxc96c80000gn/T/opencode/trace_plan.py`

Expected: imported inactive workflow; report maps Sheets IR step to parser and append nodes; no credentials or expressions.

- [ ] **Step 5: Run full verification**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests -q && uv run --python 3.12 --no-project --with-editable './ai[test]' ruff check ai/src ai/tests && git diff --check && uv lock --check --directory ai`

Expected: all tests pass, lint clean, no whitespace errors, lock valid.

- [ ] **Step 6: Commit**

```bash
git add ai/fixtures ai/tests docs/superpowers/specs/2026-09-14-constrained-mcp-build-agent-design.md
git commit -m "feat(ai): use constrained MCP build discovery"
```
