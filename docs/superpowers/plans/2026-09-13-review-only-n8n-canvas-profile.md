# Review-Only n8n Canvas Profile Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Import an inactive, credential-free Gmail-to-Sheets review artifact into local n8n so users can inspect node choices and wiring without any execution path.

**Architecture:** Introduce an explicit runtime artifact mode instead of weakening the default safe profile. A review profile exposes a fixed Gmail/Gmail Trigger/Google Sheets allowlist and explicit capability-to-node bindings grounded in the local MCP catalog; the CLI must receive both `--review-only` and `--import-inactive` before this profile can reach n8n.

**Tech Stack:** Python 3.12, Pydantic 2, local n8n 2.38.7 Docker CLI, MCP 1.10 stdio, pytest, Ruff.

**Spec:** `docs/superpowers/specs/2026-09-13-review-only-n8n-canvas-profile-design.md`

## Global Constraints

- Default `n8n-2-38-7-policy-v1` behavior remains unchanged and continues to prohibit Gmail and Google Sheets.
- Review imports require both `--review-only` and `--import-inactive`; neither execution nor activation is permitted.
- Credentials, resource IDs, secret-shaped values, workflow mutation, and external execution remain prohibited in every artifact mode.
- Review mode uses only `n8n-nodes-base.gmailTrigger`, `n8n-nodes-base.gmail`, `n8n-nodes-base.googleSheets`, `n8n-nodes-base.manualTrigger`, and `n8n-nodes-base.noOp` from the local n8n 2.38.7 MCP catalog.
- Exact node versions come from the current MCP catalog; static source may name node types but may not invent versions or resource IDs.
- Tests must not call Docker except explicit opt-in smoke tests.

---

## File Structure

- `ai/src/teachonce_ai/contracts/runtime_profile.py`: artifact-mode and review-binding contract validation.
- `ai/src/teachonce_ai/review_profile.py`: constructs the review profile only from a local `NodeCatalog` and fixed capability bindings.
- `ai/src/teachonce_ai/local_pipeline.py`: parses `--review-only`, selects the matching profile, and emits review diagnostics.
- `ai/src/teachonce_ai/runtime.py`: imports using the selected profile rather than a module-level default only.
- `ai/src/teachonce_ai/build.py`: resolves review capabilities through profile bindings before generic text discovery.
- `ai/src/teachonce_ai/contracts/build_result.py`: records review-only provenance/artifact mode.
- `ai/tests/...`: isolated contract, profile, build, CLI, and opt-in Docker tests.
- `ai/LOCAL_MCP.md`: documents review-only command, boundaries, and expected inactive canvas behavior.

### Task 1: Add Artifact Mode And Review Binding Contracts

**Files:**
- Modify: `ai/src/teachonce_ai/contracts/runtime_profile.py`
- Modify: `ai/src/teachonce_ai/contracts/build_result.py`
- Modify: `ai/tests/contracts/test_plan_build_contracts.py`
- Test: `ai/tests/contracts/test_review_profile_contracts.py`

**Interfaces:**
- Produces `ArtifactMode = Literal["safe", "review"]`.
- Produces `ReviewNodeBinding(capability_id: str, node_type: str)`.
- Extends `TargetRuntimeProfile` with `artifact_mode` and `review_node_bindings`.
- Extends `BuildProvenance` with `artifact_mode` defaulting to `"safe"` for existing saved payload compatibility.

- [ ] **Step 1: Write failing contract tests**

```python
def test_safe_profile_requires_the_immutable_baseline_prohibitions():
    payload = safe_profile_payload()
    payload["prohibitedNodeTypes"].remove("n8n-nodes-base.gmail")
    with pytest.raises(ValidationError, match="baseline"):
        TargetRuntimeProfile.model_validate(payload)


def test_review_profile_allows_only_explicit_review_bindings():
    profile = TargetRuntimeProfile.model_validate(review_profile_payload())
    assert profile.artifact_mode == "review"
    assert {binding.node_type for binding in profile.review_node_bindings} == {
        "n8n-nodes-base.gmailTrigger",
        "n8n-nodes-base.gmail",
        "n8n-nodes-base.googleSheets",
    }


def test_review_profile_rejects_credentials_and_unbound_node_types():
    payload = review_profile_payload()
    payload["supportedCredentialTypes"] = ["gmailOAuth2"]
    with pytest.raises(ValidationError, match="credentials"):
        TargetRuntimeProfile.model_validate(payload)
```

- [ ] **Step 2: Run contract tests to verify failure**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/contracts/test_review_profile_contracts.py -v`

Expected: FAIL because artifact mode and review bindings do not exist.

- [ ] **Step 3: Implement the smallest contract surface**

```python
class ReviewNodeBinding(ContractModel):
    capability_id: str
    node_type: str


class TargetRuntimeProfile(ContractModel):
    artifact_mode: Literal["safe", "review"] = "safe"
    review_node_bindings: list[ReviewNodeBinding] = Field(default_factory=list)
```

Validate `safe` profiles with the current immutable baseline. Validate `review` profiles with zero supported credentials; require bindings only for the three review node types; keep every current dangerous node prohibition except these review bindings. Reject duplicate capability IDs/node types and review bindings in safe mode.

- [ ] **Step 4: Add provenance field and regenerate schemas**

```python
class BuildProvenance(ContractModel):
    artifact_mode: Literal["safe", "review"] = "safe"
```

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' python -m teachonce_ai.contracts.schema_export`

- [ ] **Step 5: Run task tests**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/contracts/test_review_profile_contracts.py ai/tests/contracts/test_plan_build_contracts.py ai/tests/test_schema_exports.py -q`

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add ai/src/teachonce_ai/contracts/runtime_profile.py ai/src/teachonce_ai/contracts/build_result.py ai/schemas/build-result.schema.json ai/tests/contracts
```

### Task 2: Build The MCP-Grounded Review Profile

**Files:**
- Create: `ai/src/teachonce_ai/review_profile.py`
- Modify: `ai/src/teachonce_ai/build.py`
- Test: `ai/tests/test_review_profile.py`
- Test: `ai/tests/test_plan_build_pipeline.py`

**Interfaces:**
- Consumes `NodeCatalog`, `NodeDefinition`, and `TargetRuntimeProfile` from Task 1.
- Produces `create_review_profile(catalog: NodeCatalog, definitions: dict[str, NodeDefinition]) -> TargetRuntimeProfile`.
- Produces `review_node_definitions(ir: ConfirmedWorkflowIR, profile: TargetRuntimeProfile, mcp: ReadOnlyN8nMcpPort) -> list[dict[str, Any]]` behavior inside `BuildService`.

- [ ] **Step 1: Write failing profile and build tests**

```python
def test_review_profile_uses_catalog_versions_not_guessed_versions():
    profile = create_review_profile(catalog(), definitions())
    assert profile.known_node_versions["n8n-nodes-base.gmailTrigger"] == [1, 1.4]
    assert profile.known_node_versions["n8n-nodes-base.googleSheets"] == [4.7]


def test_review_build_request_contains_bound_gmail_and_sheets_definitions():
    result, model = build(review_candidate(), profile=review_profile(), mcp=review_mcp())
    assert result.provenance.artifact_mode == "review"
    assert {node["nodeType"] for node in model.requests[0]["request"]["nodeDefinitions"]} >= {
        "n8n-nodes-base.gmailTrigger",
        "n8n-nodes-base.gmail",
        "n8n-nodes-base.googleSheets",
    }


def test_review_build_rejects_unbound_capability():
    result, _ = build(unbound_review_candidate(), profile=review_profile(), mcp=review_mcp())
    assert result.status == "BUILD_FAILED"
    assert result.diagnostics[0].code == "MCP_NODE_UNRESOLVED"
```

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_review_profile.py ai/tests/test_plan_build_pipeline.py -v`

Expected: FAIL because no review profile factory or bound capability resolution exists.

- [ ] **Step 3: Implement the fixed review mapping**

```python
_REVIEW_BINDINGS = {
    "gmail.email_received": "n8n-nodes-base.gmailTrigger",
    "gmail.get_attachment": "n8n-nodes-base.gmail",
    "google_sheets.read_rows": "n8n-nodes-base.googleSheets",
    "google_sheets.append_rows": "n8n-nodes-base.googleSheets",
}
```

`create_review_profile` must obtain each allowed `NodeDefinition` from the MCP snapshot, copy only its exported versions, set `supportedCredentialTypes=[]`, and preserve all other baseline prohibitions. In `BuildService`, resolve bindings first when `artifact_mode == "review"`; reject every IR capability missing from the binding map. Generic text discovery remains unchanged for safe artifacts.

- [ ] **Step 4: Require no credential/resource values in review candidates**

Keep `reject_secret_payload`, `NODE_CREDENTIALS_PROHIBITED`, and empty resource locator values unchanged. Add no bypass or exemption for review artifacts.

- [ ] **Step 5: Run task tests**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_review_profile.py ai/tests/test_plan_build_pipeline.py ai/tests/test_minimal_checker.py -q`

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add ai/src/teachonce_ai/review_profile.py ai/src/teachonce_ai/build.py ai/tests/test_review_profile.py ai/tests/test_plan_build_pipeline.py
```

### Task 3: Gate Review Imports Explicitly In The Pipeline

**Files:**
- Modify: `ai/src/teachonce_ai/local_pipeline.py`
- Modify: `ai/src/teachonce_ai/runtime.py`
- Modify: `ai/tests/test_local_pipeline.py`
- Modify: `ai/tests/test_runtime.py`

**Interfaces:**
- Changes `N8nImportRuntimePort.import_inactive(workflow, profile: TargetRuntimeProfile) -> RuntimeImportResult`.
- Adds CLI flag `--review-only`.
- `LocalPipelineDependencies` carries an optional review profile factory or MCP snapshot required to construct one.

- [ ] **Step 1: Write failing CLI/runtime tests**

```python
def test_review_only_requires_inactive_import(packet_path, dependencies):
    assert main(["--packet", str(packet_path), "--auto-confirm", "--review-only"]) == 2


def test_default_import_still_rejects_review_nodes(runtime, review_workflow):
    result = runtime.import_inactive(review_workflow, safe_profile())
    assert not result.imported
    assert {item.code for item in result.diagnostics} >= {"NODE_TYPE_PROHIBITED"}


def test_review_import_uses_review_profile_and_keeps_workflow_inactive(runtime, review_workflow):
    result = runtime.import_inactive(review_workflow, review_profile())
    assert result.imported
    assert review_workflow.active is False
```

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_local_pipeline.py ai/tests/test_runtime.py -v`

Expected: FAIL because CLI lacks `--review-only` and runtime always uses `_IMPORT_PROFILE`.

- [ ] **Step 3: Implement explicit gate and profile injection**

```python
parser.add_argument("--review-only", action="store_true")
if args.review_only and not args.import_inactive:
    parser.error("--review-only requires --import-inactive")
```

Construct `create_review_profile(mcp.catalog, review definitions)` only after `--review-only` is selected. Pass the selected profile to both `BuildService.build()` and `runtime.import_inactive()`. Leave default profile selection untouched. Add `REVIEW_ONLY_ARTIFACT` as a warning on successful review imports.

- [ ] **Step 4: Keep failure behavior safe**

`--review-only` cannot bypass a `draft_valid` manual-review stop, model validation failure, MCP validation failure, inactive requirement, secret checks, or import CLI failure. Preserve all current result stages.

- [ ] **Step 5: Run task tests**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_local_pipeline.py ai/tests/test_runtime.py ai/tests/test_minimal_checker.py -q`

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add ai/src/teachonce_ai/local_pipeline.py ai/src/teachonce_ai/runtime.py ai/tests/test_local_pipeline.py ai/tests/test_runtime.py
```

### Task 4: Add Docker Review-Canvas Smoke And Operating Documentation

**Files:**
- Modify: `ai/tests/test_docker_mcp_smoke.py`
- Modify: `ai/LOCAL_MCP.md`
- Test: `ai/tests/test_docker_mcp_smoke.py`

**Interfaces:**
- Uses `TEACHONCE_DOCKER_SMOKE=1` to reach Docker.
- Produces one inactive imported review artifact with no credentials/resource bindings.

- [ ] **Step 1: Write failing opt-in Docker smoke**

```python
def test_review_profile_imports_inactive_gmail_sheets_canvas_only():
    workflow = review_workflow_from_catalog()
    result = LocalN8nCliRuntime().import_inactive(workflow, review_profile())
    assert result.imported
    assert workflow.active is False
    assert {node["type"] for node in workflow.nodes} >= {
        "n8n-nodes-base.gmailTrigger",
        "n8n-nodes-base.gmail",
        "n8n-nodes-base.googleSheets",
    }
    assert all("credentials" not in node for node in workflow.nodes)
```

- [ ] **Step 2: Run smoke to verify failure**

Run: `TEACHONCE_DOCKER_SMOKE=1 uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_docker_mcp_smoke.py::test_review_profile_imports_inactive_gmail_sheets_canvas_only -v`

Expected: FAIL until Tasks 1-3 are complete.

- [ ] **Step 3: Document exact command and boundary**

Add to `ai/LOCAL_MCP.md`:

```sh
uv run --python 3.12 --no-project --with-editable './ai[test]' python -m teachonce_ai.local_pipeline \
  --packet /absolute/path/to/gmail-to-sheets-interaction-packet.json \
  --auto-confirm --review-only --import-inactive --output-dir gmail-to-sheets-review
```

State that a `draft_valid` output still requires resolving blockers and that review imports are inactive/credential-free/non-executable.

- [ ] **Step 4: Run complete verification**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests -q`

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' ruff check ai/src ai/tests`

Run: `git diff --check`

Run: `TEACHONCE_DOCKER_SMOKE=1 uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_docker_mcp_smoke.py -v`

Expected: all offline tests pass; Docker smoke imports an inactive review artifact only.

- [ ] **Step 5: Commit**

```bash
git add ai/tests/test_docker_mcp_smoke.py ai/LOCAL_MCP.md
```

## Plan Self-Review

- Spec coverage: Tasks 1-3 separate the default and review profiles, preserve credential/execution boundaries, ground versions via MCP, add explicit CLI gating, and retain inactive import. Task 4 verifies canvas-only import and documents use.
- Placeholder scan: no placeholders or deferred implementation steps remain.
- Type consistency: Task 1 defines `ArtifactMode` and `ReviewNodeBinding`; Task 2 creates review profiles from MCP contracts; Task 3 passes `TargetRuntimeProfile` to the runtime; Task 4 consumes the same profile.

## Execution Handoff

Plan complete and saved to `docs/superpowers/plans/2026-09-13-review-only-n8n-canvas-profile.md`.

Two execution options:

1. **Subagent-Driven (recommended)**: dispatch a fresh subagent per task, review between tasks.
2. **Inline Execution**: execute tasks in this session with checkpoints.

Which approach?
