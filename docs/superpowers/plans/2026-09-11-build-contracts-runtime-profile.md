# Build Contracts and Runtime Profile Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the credential-free, inactive n8n 2.38.7 Build contracts and narrow read-only MCP interface required before the minimal checker and Build Service.

**Architecture:** Trusted Pydantic contracts pin the supplied n8n runtime metadata and enforce result invariants. The MCP port models exactly the verified `MCP_Server` 0.1.0 tools (`validate_node`, `validate_workflow`, and `check_expressions`); a future transport adapter serializes inputs into each tool's `input` string. Runtime compatibility and policy remain local authorities; MCP diagnostics are advisory.

**Tech Stack:** Python 3.12, Pydantic 2.9+, pytest 8.3+, Ruff 0.6+, standard-library `Protocol`, `json`, `hashlib`.

**Spec:** `docs/superpowers/specs/2026-09-10-plan-build-agent-design.md`

## Global Constraints

- Preserve all v1 behavior and the completed v2 Plan/IR contracts.
- Runtime is pinned to `n8n` `2.38.7`; reject `latest`, ranges, wildcards, and malformed versions.
- The generated n8n export shape requires `name`, `nodes`, `active`, `pinData`, `settings`, `nodeGroups`, and `connections`; `active` is always `false`.
- `meta` and `tags` are optional reference fields; `id` is not required by the current n8n export.
- Every immediate result has `executable: false`, no credential IDs/values, no import, activation, execution, or mutation behavior.
- MCP contract is `MCP_Server` `0.1.0`, protocol `2024-11-05`, and contains only `validate_node`, `validate_workflow`, and `check_expressions`.
- MCP request payloads use `{"input": "<canonical JSON string>"}`. No generic `call_tool` escape hatch is permitted.
- Policy v1 prohibits these exact node types: `n8n-nodes-base.code`, `n8n-nodes-base.executeCommand`, `n8n-nodes-base.httpRequest`, `n8n-nodes-base.googleSheets`, `n8n-nodes-base.gmail`, `n8n-nodes-base.slack`, `n8n-nodes-base.dataTable`, `n8n-nodes-base.executeWorkflow`, and `n8n-nodes-base.webhook`; unknown node metadata remains a warning in Task 6.
- Do not modify user-owned `.gitignore`, `docs/architecture.md`, `ai/fixtures/gmail-to-sheets/expected-process-draft.json`, or `test.json`.
- Do not commit or push unless the user explicitly authorizes it.

---

### Task 1: Runtime, Build Result, and MCP Contract Models

**Files:**
- Create: `ai/src/teachonce_ai/contracts/runtime_profile.py`
- Create: `ai/src/teachonce_ai/contracts/build_result.py`
- Modify: `ai/src/teachonce_ai/contracts/__init__.py`
- Modify: `ai/src/teachonce_ai/ports.py`
- Modify: `ai/tests/contracts/test_plan_build_contracts.py`

**Interfaces:**
- Consumes: `ContractModel`, `SchemaVersionV2`, `ConfirmedWorkflowIR`, supplied n8n 2.38.7 export and verified MCP inventory.
- Produces: `TargetRuntimeProfile`, `ProhibitedOperationRule`, `BuildCandidate`, `BuildResult`, `BuildContext`, `BuildDiagnostic`, `ImplementationReport`, `ReadOnlyN8nMcpPort`, `NodeValidationResult`, `WorkflowValidationResult`, and `ExpressionCheckResult`.

- [ ] **Step 1: Add failing runtime-profile and result-invariant tests**

Append fixtures for a safe, inactive n8n 2.38.7 export and valid build provenance. Add these tests, using camelCase payload keys at the public boundary:

```python
def test_runtime_profile_pins_current_export_shape_and_runtime():
    profile = TargetRuntimeProfile.model_validate({
        "schemaVersion": "2.0.0",
        "profileId": "n8n-2-38-7-policy-v1",
        "profileVersion": "1.0.0",
        "runtime": "n8n",
        "runtimeVersion": "2.38.7",
        "knownNodeVersions": {"n8n-nodes-base.set": [3.5]},
        "supportedCredentialTypes": ["gmailOAuth2"],
        "requiredWorkflowFields": [
            "name", "nodes", "active", "pinData", "settings", "nodeGroups", "connections",
        ],
        "prohibitedNodeTypes": ["n8n-nodes-base.code"],
        "prohibitedOperations": [],
        "prohibitedPolicyVersion": "1.0.0",
        "metadataVersion": "n8n-2.38.7-mcp-server-0.1.0",
    })

    assert profile.runtime_version == "2.38.7"


@pytest.mark.parametrize("version", ["latest", "^2.38.7", "2.*", "2.38"])
def test_runtime_profile_rejects_non_pinned_runtime_versions(valid_profile_payload, version):
    valid_profile_payload["runtimeVersion"] = version
    with pytest.raises(ValidationError, match="exact runtimeVersion"):
        TargetRuntimeProfile.model_validate(valid_profile_payload)


def test_importable_result_requires_inactive_credential_free_workflow(valid_build_result_payload):
    result = BuildResult.model_validate(valid_build_result_payload)
    assert result.status == "IMPORTABLE_DRAFT"
    assert result.workflow.active is False
    assert result.executable is False


def test_failed_result_cannot_include_workflow(valid_failed_result_payload):
    valid_failed_result_payload["workflow"] = valid_build_result_payload["workflow"]
    with pytest.raises(ValidationError, match="BUILD_FAILED"):
        BuildResult.model_validate(valid_failed_result_payload)
```

Add tests rejecting a credential-shaped workflow payload, duplicate report step IDs, count mismatches, `IMPORTABLE_DRAFT` without workflow, `BUILD_FAILED` without an error diagnostic, and an `active: true` candidate. Add tests accepting `main` and `ai_languageModel` connection keys without narrowing the connection type to a fixed enum.

- [ ] **Step 2: Run the focused contract tests and verify RED**

Run:

```bash
uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/contracts/test_plan_build_contracts.py -q
```

Expected: collection/import failure because the Build contract modules do not exist.

- [ ] **Step 3: Implement the pinned runtime profile**

Create `runtime_profile.py`. Reuse `ContractModel` and `JsonValue`; use `SchemaVersionV2`, not v1, for all new Build contracts. Implement exact semantic-version validation with:

```python
_EXACT_RUNTIME_VERSION = re.compile(
    r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$"
)


class ProhibitedOperationRule(ContractModel):
    rule_id: str
    node_type: str
    parameter_path: str
    prohibited_values: list[JsonValue] = Field(min_length=1)


class TargetRuntimeProfile(ContractModel):
    schema_version: SchemaVersionV2
    profile_id: str
    profile_version: str
    runtime: Literal["n8n"]
    runtime_version: str
    known_node_versions: dict[str, list[int | float]]
    supported_credential_types: list[str]
    required_workflow_fields: list[str]
    prohibited_node_types: list[str]
    prohibited_operations: list[ProhibitedOperationRule]
    prohibited_policy_version: str
    metadata_version: str
```

Its model validator must reject non-exact versions, duplicate node version lists, duplicate credential types, duplicate required fields, duplicate prohibited node types, and duplicate rule IDs. It must require exactly the supplied root fields, including `active`, and reject a rule whose node type/path is blank. Keep `prohibited_operations` allowed to be empty: node-type bans are authoritative policy in v1 and there is no verified operation schema to invent.

- [ ] **Step 4: Implement Build result models**

Create `build_result.py` with these public models:

```python
class N8nWorkflowCandidate(ContractModel):
    name: str
    nodes: list[dict[str, JsonValue]]
    active: Literal[False]
    pin_data: dict[str, JsonValue]
    settings: dict[str, JsonValue]
    node_groups: list[dict[str, JsonValue]]
    connections: dict[str, JsonValue]
    meta: dict[str, JsonValue] | None = None
    tags: list[JsonValue] | None = None


class BuildDiagnostic(ContractModel):
    severity: Literal["warning", "error"]
    code: str
    message: str
    path: str | None = None
    ir_step_id: str | None = None


class StepImplementation(ContractModel):
    ir_step_id: str
    status: Literal["implemented", "incomplete", "unsupported"]
    node_ids: list[str] = Field(default_factory=list)
    missing_configuration: list[str] = Field(default_factory=list)
    diagnostics: list[BuildDiagnostic] = Field(default_factory=list)


class ImplementationReport(ContractModel):
    total_ir_steps: int = Field(ge=0)
    implemented_steps: int = Field(ge=0)
    incomplete_steps: int = Field(ge=0)
    unsupported_steps: int = Field(ge=0)
    steps: list[StepImplementation]
```

Add `BuildContext(corpus_version)`, `BuildSource`, `BuildProvenance`, `BuildCandidate`, and `BuildResult`. Validate report entry uniqueness and exact count totals. Validate `IMPORTABLE_DRAFT` has a workflow and `importable: true`; validate `BUILD_FAILED` has `workflow is None`, `importable: false`, and at least one error diagnostic. Recursively call `reject_secret_payload` on candidate/result payloads before accepting them. Keep `BuildService` cross-object IR-step coverage outside this task.

- [ ] **Step 5: Add narrow read-only MCP port models and methods**

Extend `ports.py` without adding a transport adapter. Define result models matching the verified `tools/list` output and a protocol that does not expose generic invocation:

```python
MCP_TOOL_CONTRACT_VERSION = "1.0.0"


class NodeValidationResult(ContractModel):
    valid: bool
    errors: list[str]
    warnings: list[str]
    summary: str


class WorkflowValidationResult(ContractModel):
    valid: bool
    errors: list[str]
    warnings: list[str]
    node_count: int
    trigger_count: int
    summary: str


class ExpressionCheckResult(ContractModel):
    valid: bool
    expression_count: int
    issues: list[str]
    expressions: list[str]
    summary: str


class ReadOnlyN8nMcpPort(Protocol):
    @property
    def metadata_version(self) -> str: ...

    def validate_node(self, node_json: str) -> NodeValidationResult: ...
    def validate_workflow(self, workflow_json: str) -> WorkflowValidationResult: ...
    def check_expressions(self, candidate_json: str) -> ExpressionCheckResult: ...
```

Document at each method that the eventual transport sends the string using `{ "input": value }`. Do not create an HTTP client, OAuth client, n8n SDK, MCP client, or any method for workflows, credentials, execution, import, activation, or mutation.

- [ ] **Step 6: Export public contracts and add MCP contract tests**

Update `contracts/__init__.py` and `__all__` with only Build contract models and helpers. In `test_plan_build_contracts.py`, add a fake `ReadOnlyN8nMcpPort` implementation that records its string arguments. Assert all three result models accept the advertised output fields and invalid result shapes reject. Assert the protocol surface is limited to the three tool methods plus `metadata_version`; do not test a live endpoint.

- [ ] **Step 7: Run focused tests and Ruff, then review the Task 5 diff**

Run:

```bash
uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/contracts/test_plan_build_contracts.py -q
uv run --python 3.12 --no-project --with-editable './ai[test]' ruff check ai
git diff -- ai/src/teachonce_ai/contracts ai/src/teachonce_ai/ports.py ai/tests/contracts/test_plan_build_contracts.py
```

Expected: focused tests pass, Ruff reports `All checks passed!`, and the diff contains no live provider, token, endpoint, credential, import, activation, or execution integration.
