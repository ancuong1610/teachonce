# Dynamic Plan-Build Runtime Bindings Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Compile inactive, credential-free n8n review artifacts from versioned capability-catalog bindings rather than letting Build infer n8n parameter mappings.

**Architecture:** Plan remains provider-neutral and emits semantic runtime input/output dependencies. The catalog declares node-version-specific parameter bindings, including constants, approved IR configuration fields, and unresolved connection slots. Build resolves those bindings against live MCP metadata and deterministically assembles node parameters and graph edges; the model may only provide presentation metadata and a coverage report.

**Tech Stack:** Python 3.12, Pydantic v2, pytest, Ruff, local n8n MCP, Docker n8n 2.38.7.

**Spec:** `docs/superpowers/specs/2026-09-14-dynamic-plan-build-runtime-bindings-design.md`

## Global Constraints

- Backend packets contain observations, business literals, and opaque `conn_*` refs only; never credentials, resource IDs, n8n fields, or expressions.
- Plan never emits n8n node types, versions, parameter paths, or expressions.
- Catalog `parameterBindings` are versioned data and the only source of semantic-to-n8n field mappings.
- Build validates every binding's node type/version/path against live MCP metadata before assembling a workflow.
- Inactive review artifacts remain credential-free and never claim executability or production readiness.
- Missing runtime binding support produces explicit `incomplete` diagnostics; Build never invents a static ID or expression.
- Preserve the existing two-call maximum for the Build model and fail-closed secret/resource checks.
- Do not commit or push unless explicitly requested.

---

### Task 1: Add Versioned Catalog Binding Contracts

**Files:**
- Modify: `ai/src/teachonce_ai/ports.py:28-76`
- Modify: `ai/tests/test_ports.py`
- Modify: `ai/fixtures/backend/gmail-to-sheets-review-catalog.json`

**Interfaces:**
- Produces `RuntimeParameterBinding`, `RuntimeInputDefinition`, and `RuntimeOutputDefinition` Pydantic contracts.
- Extends `CapabilityRuntimeBinding` with `parameter_bindings`, `runtime_inputs`, and `runtime_outputs`.
- `RuntimeParameterBinding` has `parameter_path`, `source_kind`, `source_field`, `constant`, and `unresolved_allowed`.

- [ ] **Step 1: Write failing catalog contract tests**

```python
def test_runtime_binding_rejects_parameter_binding_without_exactly_one_source():
    with pytest.raises(ValidationError, match="exactly one source"):
        CapabilityRuntimeBinding.model_validate({
            "runtime": "n8n", "nodeType": "n8n-nodes-base.googleSheets",
            "allowedVersions": [4.7],
            "parameterBindings": [{"parameterPath": "resource", "sourceKind": "constant"}],
        })


def test_runtime_binding_rejects_duplicate_parameter_paths():
    with pytest.raises(ValidationError, match="duplicate parameterPath"):
        CapabilityRuntimeBinding.model_validate({
            "runtime": "n8n", "nodeType": "n8n-nodes-base.googleSheets",
            "allowedVersions": [4.7],
            "parameterBindings": [
                {"parameterPath": "resource", "sourceKind": "constant", "constant": "sheet"},
                {"parameterPath": "resource", "sourceKind": "constant", "constant": "sheet"},
            ],
        })
```

- [ ] **Step 2: Run the focused contract tests and confirm they fail**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_ports.py -q`

Expected: FAIL because runtime binding mapping contracts do not exist.

- [ ] **Step 3: Add minimal contracts and validators**

```python
class RuntimeParameterBinding(ContractModel):
    parameter_path: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)*$")
    source_kind: Literal["constant", "config", "connection_slot", "runtime_input"]
    source_field: str | None = None
    constant: JsonValue | None = None
    unresolved_allowed: bool = False

    @model_validator(mode="after")
    def validate_source(self):
        has_constant = self.constant is not None
        has_field = self.source_field is not None
        if self.source_kind == "constant" and has_constant and not has_field:
            return self
        if self.source_kind != "constant" and has_field and not has_constant:
            return self
        raise ValueError("parameter binding requires exactly one source")
```

Require constants only for `constant`; `source_field` only for the other kinds. Reject secret-shaped constants and duplicate parameter paths. Add explicit runtime input/output names to the binding and validate uniqueness.

- [ ] **Step 4: Convert the Gmail/Sheets catalog fixture to binding data**

Use `parameterBindings` for constants such as Google Sheets `resource=sheet` and `operation=append`, `config` bindings such as `tabName -> sheetName.value`, and unresolved `connection_slot` bindings such as `resourceRef -> documentId.value`. Do not put resource values, credentials, expressions, or Python-specific behavior in the fixture.

- [ ] **Step 5: Run focused tests**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_ports.py -q`

Expected: PASS.

### Task 2: Make Plan Runtime Dependencies Semantic and Catalog-Checked

**Files:**
- Modify: `ai/src/teachonce_ai/contracts/workflow_draft.py:82-101`
- Modify: `ai/src/teachonce_ai/contracts/workflow_ir_v2.py:28-80`
- Modify: `ai/src/teachonce_ai/plan.py`
- Modify: `ai/tests/test_plan.py`
- Modify: `ai/tests/test_plan_build_pipeline.py`

**Interfaces:**
- Replaces free-form `InputMapping.source_expression` with a structured source: `source_step_id`, `source_output`, or `unresolved`.
- `PlanService.plan()` receives the catalog and rejects a step runtime input not declared by its capability binding.
- `finalize_workflow()` preserves approved runtime bindings unchanged in `ConfirmedWorkflowIR`.

- [ ] **Step 1: Write failing Plan validation tests**

```python
def test_plan_rejects_an_undeclared_runtime_input():
    response = valid_plan_response()
    response["steps"][1]["inputMapping"] = [{
        "targetInput": "messageId", "sourceStepId": "step_trigger",
        "sourceOutput": "messageId", "provenance": observed_provenance(),
    }]

    draft = PlanService(model=RecordingModel(response), retrieval=FixtureRetrieval([])).plan(
        valid_packet(), draft_id="draft_runtime_input", approved_action_ids=["act_001"],
        approved_evidence_refs=["evt_001"], catalog=catalog_without_runtime_input("messageId"),
        policy=valid_policy(), corpus_version="local-1",
    )

    assert draft.readiness.status == "draft_valid"
    assert any(issue.issue_id == "UNSUPPORTED_RUNTIME_INPUT" for issue in draft.readiness.issues)
```

```python
def test_finalized_ir_preserves_declared_runtime_binding():
    result = finalize_workflow(confirmable_draft_with_runtime_input(), confirmation())

    assert result.ir.steps[1].input_mapping[0].source_step_id == "step_trigger"
    assert result.ir.steps[1].input_mapping[0].source_output == "messageId"
```

- [ ] **Step 2: Run the focused Plan tests and confirm they fail**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_plan.py ai/tests/test_plan_build_pipeline.py -q`

Expected: FAIL because input mappings are unstructured and catalog runtime input declarations are unused.

- [ ] **Step 3: Implement structured runtime mappings**

Add fields that require exactly one of an upstream step/output pair or `unresolved=True`. Validate the source step precedes the consumer and the source output is declared by its capability binding. Add stable readiness issues rather than silently creating inferred Gmail attachment steps.

- [ ] **Step 4: Update Plan prompt and fixtures**

Tell Plan to select only catalog capabilities and to emit only declared runtime inputs/outputs. Explicitly forbid implementation-detail capabilities added solely to obtain a runtime value. Update golden packet expectations and deterministic Plan fixtures to use the structured mapping shape.

- [ ] **Step 5: Run focused tests**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_plan.py ai/tests/test_plan_build_pipeline.py -q`

Expected: PASS.

### Task 3: Compile Catalog Bindings into n8n Nodes

**Files:**
- Modify: `ai/src/teachonce_ai/build.py:53-310`
- Modify: `ai/src/teachonce_ai/contracts/build_result.py:9-80`
- Modify: `ai/src/teachonce_ai/review_profile.py:14-53`
- Modify: `ai/src/teachonce_ai/adapters/n8n_parameter_validation.py`
- Modify: `ai/tests/test_plan_build_pipeline.py`
- Modify: `ai/tests/test_local_n8n_catalog.py`

**Interfaces:**
- Add `compile_review_workflow(ir, resolved_bindings) -> CompiledReviewWorkflow` in `build.py`.
- A resolved binding includes its catalog `CapabilityRuntimeBinding`, live `NodeDefinition`, and allowed installed versions.
- `set_parameter_path(parameters, path, value)` is private to `build.py`; it creates dictionaries only for catalog-approved paths.
- Add a `BuildPresentation` model in `contracts/build_result.py`; it permits only workflow name and per-node positions/names, never parameters, types, versions, edges, slots, or report state.

- [ ] **Step 1: Write failing deterministic compiler tests**

```python
def test_build_compiles_catalog_static_and_connection_slot_bindings():
    result, _ = build(ignored_model_response(), review_mcp(), review_catalog())

    assert result.importable
    sheets = node_by_type(result.workflow, "n8n-nodes-base.googleSheets")
    assert sheets["parameters"]["resource"] == "sheet"
    assert sheets["parameters"]["operation"] == "append"
    assert sheets["parameters"]["sheetName"]["value"] == "Imports"
    assert sheets["parameters"]["documentId"]["value"] == ""
    assert [(slot.slot, slot.connection_ref) for slot in result.connection_slots] == [
        ("conn_google_sheets_review", "conn_google_sheets_review")
    ]
```

```python
def test_build_marks_step_incomplete_when_required_runtime_input_has_no_review_representation():
    result, _ = build(ignored_model_response(), review_mcp(), catalog_with_required_message_id())

    assert not result.importable
    assert any(item.code == "RUNTIME_INPUT_UNRESOLVED" for item in result.diagnostics)
```

```python
def test_build_rejects_catalog_parameter_path_absent_from_mcp_definition():
    result, _ = build(ignored_model_response(), review_mcp(), catalog_path("sheetId"))

    assert result.status == "BUILD_FAILED"
    assert result.diagnostics[0].code == "MCP_PARAMETER_UNRESOLVED"
```

- [ ] **Step 2: Run the compiler tests and confirm they fail**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_plan_build_pipeline.py ai/tests/test_local_n8n_catalog.py -q`

Expected: FAIL because Build currently asks the model to author all node parameters.

- [ ] **Step 3: Resolve and validate binding paths against MCP**

Extend `resolve_n8n_bindings()` to retain the catalog binding and verify each root segment against `NodeDefinition.properties`. For nested resource locator paths, allow only catalog-defined child dictionaries under an existing root property. Reject absent roots, duplicate writes, incompatible values, and secret-shaped constants with `MCP_PARAMETER_UNRESOLVED`.

- [ ] **Step 4: Implement the deterministic compiler**

Build one node per confirmed IR step using the resolved node type/version. Apply only declared binding values. Make connection slots explicit rather than serializing opaque `conn_*` values into node parameters. Connect nodes only for confirmed dependencies. Mark a step incomplete when it requires an unresolved runtime input that its binding does not allow for inactive review mode.

Keep the model request limited to `BuildPresentation`: workflow name, node names, and positions. Fall back to deterministic IR-derived names and positions when it fails validation. Generate the implementation report from the compiler. Do not allow model-provided `parameters`, node types, versions, graph edges, connection slots, runtime mappings, or report state.

- [ ] **Step 5: Extend static parameter validation only as required by compiled catalog paths**

Add failing tests before each new n8n schema form. Preserve fail-closed behavior for unknown display conditions, parameter types, expressions, resource IDs, and arbitrary nested paths.

- [ ] **Step 6: Run focused tests**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_plan_build_pipeline.py ai/tests/test_local_n8n_catalog.py ai/tests/test_minimal_checker.py -q`

Expected: PASS.

### Task 4: Prove Catalog-Only Extensibility

**Files:**
- Create: `ai/fixtures/backend/catalog-only-review-catalog.json`
- Create: `ai/fixtures/backend/catalog-only-interaction-packet.json`
- Modify: `ai/tests/test_gmail_to_sheets_e2e.py`
- Create: `ai/tests/test_catalog_runtime_bindings_e2e.py`

**Interfaces:**
- Uses the same `PlanService`, `BuildService`, catalog loader, and MCP fake as Gmail-to-Sheets.
- Adds no service name conditional in production code.

- [ ] **Step 1: Write failing catalog-only E2E test**

```python
def test_catalog_only_fixture_builds_without_service_specific_code():
    result = run_fixture_pipeline(
        "catalog-only-interaction-packet.json", "catalog-only-review-catalog.json"
    )

    assert result.build.importable
    assert {node["type"] for node in result.build.workflow.nodes} == {
        "n8n-nodes-base.manualTrigger", "n8n-nodes-base.noOp"
    }
```

- [ ] **Step 2: Run the E2E test and confirm it fails**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_catalog_runtime_bindings_e2e.py -q`

Expected: FAIL because the generic compiler and catalog fixtures do not yet exist.

- [ ] **Step 3: Add catalog and packet fixtures**

Use only manual trigger and no-op capabilities already installed in local n8n. The catalog defines all constants and node mappings. The packet contains no n8n node types, resource IDs, credentials, or expressions.

- [ ] **Step 4: Run deterministic E2E tests**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_gmail_to_sheets_e2e.py ai/tests/test_catalog_runtime_bindings_e2e.py -q`

Expected: PASS.

### Task 5: Full Verification and Live Inactive Import

**Files:**
- Modify only when a failing verification adds a regression test under the tasks above.

**Interfaces:**
- The local pipeline continues to return `imported` only after `LocalN8nCliRuntime.import_inactive()` succeeds.

- [ ] **Step 1: Run the offline suite**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests -q`

Expected: all tests pass.

- [ ] **Step 2: Run formatting and diff checks**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' ruff check ai/src ai/tests`

Run: `git diff --check`

Expected: both commands exit 0.

- [ ] **Step 3: Run the opt-in live inactive import**

Run:

```bash
env OPENROUTER_API_KEY="$(launchctl getenv OPENROUTER_API_KEY)" \
  TEACHONCE_PLAN_MODEL="openai/gpt-4.1-mini" \
  uv run --python 3.12 --no-project --with-editable './ai[test]' \
  python -m teachonce_ai.local_pipeline \
  --packet ai/fixtures/backend/gmail-to-sheets-e2e-interaction-packet.json \
  --auto-confirm --review-only --import-inactive \
  --output-dir /var/folders/hg/pgxv6dy93wvd_l92lxxc96c80000gn/T/opencode/gmail-live-runtime-bindings
```

Expected: JSON output has `"stage": "imported"` and only an optional `REVIEW_ONLY_ARTIFACT` warning.

- [ ] **Step 4: Inspect the imported workflow without executing it**

Run: `docker exec n8n n8n export:workflow --all --output=/tmp/teachonce-workflows.json`

Run: `docker cp n8n:/tmp/teachonce-workflows.json /var/folders/hg/pgxv6dy93wvd_l92lxxc96c80000gn/T/opencode/teachonce-workflows.json`

Verify the new workflow is inactive, credential-free, contains only catalog-approved node types/versions, has no resource IDs, and has only declared graph edges/slots.

- [ ] **Step 5: If live verification fails, debug one boundary at a time**

Capture the exact Plan output, compiled workflow, MCP validation error list, and n8n import error. Add the smallest regression test at the failing boundary before changing implementation. Do not broaden catalog permissions, add expressions, add credentials, or retry transport blindly.
