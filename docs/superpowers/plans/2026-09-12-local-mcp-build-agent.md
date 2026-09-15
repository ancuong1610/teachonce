# Local MCP Build Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ground Build Agent candidates in exact node metadata from the local n8n 2.38.7 runtime and reject candidates that fail local read-only validation.

**Architecture:** A local stdio MCP server exports node definitions from the `n8n` Docker container and exposes discovery/validation tools only. `BuildService` consumes a narrow MCP port before and after model generation, records catalog provenance, and preserves the existing inactive-only import gate.

**Tech Stack:** Python 3.12, Pydantic 2, MCP Python SDK, pytest, Docker n8n 2.38.7.

**Spec:** `docs/superpowers/specs/2026-09-12-local-mcp-build-agent-design.md`

## Global Constraints

- The bridge must not expose credentials, resource lookup, execution, activation, import, update, or delete operations.
- Runtime version is exactly `2.38.7`.
- Candidates remain inactive and credential-free.
- Build failures must return `BUILD_FAILED`; MCP errors never permit import.
- Do not alter baseline prohibited node types or the existing production import profile.

---

### Task 1: Add Read-Only MCP Contracts

**Files:**
- Create: `ai/src/teachonce_ai/contracts/n8n_mcp.py`
- Modify: `ai/src/teachonce_ai/ports.py`
- Modify: `ai/src/teachonce_ai/contracts/__init__.py`
- Test: `ai/tests/contracts/test_n8n_mcp_contracts.py`

**Interfaces:**
- Produces `NodeDefinition`, `NodeCatalog`, and `McpValidationResult` Pydantic contracts.
- Extends `ReadOnlyN8nMcpPort` with `search_nodes(query: str)`, `get_node_definition(node_type: str)`, and `catalog` metadata.

- [ ] **Step 1: Write the failing contract tests**

```python
def test_node_catalog_requires_local_runtime_metadata():
    with pytest.raises(ValidationError, match="runtimeVersion"):
        NodeCatalog.model_validate({"runtimeVersion": "2.38"})

def test_node_definition_rejects_secret_shaped_metadata():
    with pytest.raises(ValidationError, match="secret-shaped"):
        NodeDefinition.model_validate({"nodeType": "x", "parameters": {"token": "x"}})
```

- [ ] **Step 2: Run the contract tests**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/contracts/test_n8n_mcp_contracts.py -v`

Expected: FAIL because the contracts do not exist.

- [ ] **Step 3: Implement the contracts and port surface**

```python
class NodeDefinition(ContractModel):
    node_type: str
    versions: list[int | float]
    display_name: str
    group: list[str]
    properties: list[dict[str, JsonValue]]

class NodeCatalog(ContractModel):
    runtime_version: str
    catalog_hash: str
    node_count: int
```

Keep existing validation methods on `ReadOnlyN8nMcpPort`; add discovery methods without mutation methods.

- [ ] **Step 4: Run the contract tests**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/contracts/test_n8n_mcp_contracts.py -v`

Expected: PASS.

### Task 2: Implement The Local Read-Only MCP Server

**Files:**
- Modify: `ai/pyproject.toml`
- Create: `ai/src/teachonce_ai/local_n8n_mcp_server.py`
- Create: `ai/src/teachonce_ai/adapters/local_n8n_catalog.py`
- Test: `ai/tests/test_local_n8n_catalog.py`

**Interfaces:**
- Consumes Docker command runner and `n8n export:nodes --output=/tmp/teachonce-nodes.json`.
- Produces `NodeCatalog` and `NodeDefinition` from the exported JSON records (`name`, `version`, `displayName`, `group`, `properties`).
- Exposes MCP tools `search_nodes`, `get_node_definition`, `validate_node`, and `validate_workflow`.

- [ ] **Step 1: Write failing catalog tests with an exported-node sample**

```python
def test_search_returns_the_exact_exported_node_type():
    catalog = LocalN8nCatalog(runner_with_exported_gmail_trigger())
    assert [node.node_type for node in catalog.search_nodes("gmail")] == [
        "n8n-nodes-base.gmailTrigger"
    ]

def test_validation_rejects_unknown_node_type():
    result = catalog.validate_node('{"type":"n8n-nodes-base.unknown","typeVersion":1}')
    assert result.valid is False
    assert result.errors == ["Unknown node type"]
```

- [ ] **Step 2: Run the catalog tests**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_local_n8n_catalog.py -v`

Expected: FAIL because `LocalN8nCatalog` does not exist.

- [ ] **Step 3: Add the MCP SDK and implement catalog parsing**

Add `mcp>=1,<2` to `ai/pyproject.toml`. Implement one catalog refresh that runs `docker exec n8n n8n export:nodes --output=/tmp/teachonce-nodes.json`, copies that file, parses its JSON list, and removes the temporary container file in `finally`. Hash canonical node metadata with SHA-256. Search case-insensitively across node type, display name, description, and groups.

`validate_node` must reject unknown types, unavailable versions, and parameter names absent from exported properties. `validate_workflow` must reject a non-list `nodes`, unknown source/target names, and any node validation error. It must not execute n8n.

- [ ] **Step 4: Expose the four read-only tools over stdio MCP**

```python
mcp = FastMCP("teachonce-local-n8n")

@mcp.tool()
def search_nodes(query: str) -> list[dict]:
    return catalog.search_nodes(query)

@mcp.tool()
def get_node_definition(node_type: str) -> dict:
    return catalog.get_node_definition(node_type).model_dump(by_alias=True)
```

Run the server with `python -m teachonce_ai.local_n8n_mcp_server`; do not register tools for credentials, resources, workflow mutation, execution, or activation.

- [ ] **Step 5: Run the catalog tests**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_local_n8n_catalog.py -v`

Expected: PASS.

### Task 3: Connect Build Service To The MCP Port

**Files:**
- Create: `ai/src/teachonce_ai/adapters/local_n8n_mcp.py`
- Modify: `ai/src/teachonce_ai/build.py`
- Modify: `ai/src/teachonce_ai/contracts/build_result.py`
- Modify: `ai/src/teachonce_ai/local_pipeline.py`
- Test: `ai/tests/test_plan_build_pipeline.py`

**Interfaces:**
- `LocalN8nMcpClient` starts the local stdio server command and implements `ReadOnlyN8nMcpPort`.
- `BuildService(model, skill_text, mcp)` uses `mcp.search_nodes()` and `mcp.get_node_definition()` before model generation.
- `BuildProvenance` records `mcp_metadata_version`, `mcp_catalog_hash`, and retrieved node type IDs.

- [ ] **Step 1: Write failing Build Service tests**

```python
def test_build_request_contains_mcp_grounded_node_definitions():
    result, model = build(candidate(), mcp=FakeMcpPort.for_node("n8n-nodes-base.set"))
    assert result.importable is True
    assert model.requests[0]["request"]["nodeDefinitions"][0]["nodeType"] == "n8n-nodes-base.set"

def test_mcp_workflow_validation_error_returns_failed_build():
    result, _ = build(candidate(), mcp=FakeMcpPort.rejecting_workflow())
    assert result.status == "BUILD_FAILED"
    assert result.workflow is None
```

- [ ] **Step 2: Run the Build Service tests**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_plan_build_pipeline.py -v`

Expected: FAIL because Build Service has no MCP dependency or grounded request field.

- [ ] **Step 3: Implement MCP grounding and validation**

For each confirmed IR step, search with `step.capability`, deduplicate definitions by `node_type`, and include them under `nodeDefinitions` in the model request. If discovery raises or returns no definition for a capability, return a safe failed build with `MCP_DISCOVERY_FAILED` or `MCP_NODE_UNRESOLVED`.

After `BuildCandidate` contract validation and before `check_workflow`, call `mcp.validate_node()` for each candidate node and `mcp.validate_workflow()` once. Convert errors to `BuildDiagnostic` codes `MCP_NODE_VALIDATION_FAILED` and `MCP_WORKFLOW_VALIDATION_FAILED`. Any such error returns `_failed_result`.

Set provenance metadata from `mcp.catalog`; preserve the existing local checker and inactive import flow.

- [ ] **Step 4: Run Build Service tests**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_plan_build_pipeline.py -v`

Expected: PASS.

### Task 4: Wire Local Configuration And Verify End To End

**Files:**
- Modify: `ai/src/teachonce_ai/local_pipeline.py`
- Modify: `ai/README.md`
- Test: `ai/tests/test_local_pipeline.py`
- Test: `ai/tests/manual/import_inactive_smoke.py`

**Interfaces:**
- `load_local_dependencies()` constructs `LocalN8nMcpClient` only when local MCP is enabled.
- Default command uses the local read-only MCP bridge before the Build Agent.

- [ ] **Step 1: Write failing configuration tests**

```python
def test_local_dependencies_use_the_read_only_mcp_client(monkeypatch):
    dependencies = load_local_dependencies(model_fixture=True)
    assert dependencies.mcp.metadata_version == "n8n-2.38.7-local"
```

- [ ] **Step 2: Run the local pipeline tests**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_local_pipeline.py -v`

Expected: FAIL because dependencies do not include MCP.

- [ ] **Step 3: Wire the client and document the local command**

Document the required Docker container name `n8n`, runtime version `2.38.7`, and the fact that the bridge exposes only read-only discovery/validation. Document that the workflow stays inactive and credential-free.

- [ ] **Step 4: Run automated verification**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_local_n8n_catalog.py ai/tests/test_plan_build_pipeline.py ai/tests/test_local_pipeline.py -q`

Expected: PASS.

- [ ] **Step 5: Run the opt-in Docker smoke test**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' python ai/tests/manual/import_inactive_smoke.py`

Expected: local n8n receives only an inactive, credential-free workflow after MCP and local validation pass.
