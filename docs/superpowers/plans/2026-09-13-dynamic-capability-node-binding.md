# Dynamic Capability-to-Node Binding Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace Gmail-specific source mappings with catalog-defined application capabilities and n8n runtime bindings that work for future packet domains.

**Architecture:** Extend capability catalog entries with application domains and n8n bindings, validate Plan steps against observed action applications, then resolve Build node definitions and enforce report mappings from catalog data. Generate review profiles from the approved catalog subset and live MCP versions while retaining immutable dangerous-node prohibitions.

**Tech Stack:** Python 3.12, Pydantic 2, pytest, n8n 2.38.7 local MCP, Ruff.

**Spec:** `docs/superpowers/specs/2026-09-13-dynamic-capability-node-binding-design.md`

## Global Constraints

- Catalog bindings contain node types and versions only; never credentials, account identifiers, secrets, or resource IDs.
- Missing, ambiguous, prohibited, or uninstalled bindings fail before inactive import.
- Default `n8n-2-38-7-policy-v1` behavior remains unchanged.
- Review artifacts remain inactive, credential-free, non-executable, and explicitly requested.
- Full offline tests remain Docker/network independent.

---

### Task 1: Add Runtime Binding And Application Contracts

**Files:**
- Modify: `ai/src/teachonce_ai/ports.py`
- Modify: `ai/src/teachonce_ai/contracts/runtime_profile.py`
- Modify: `ai/tests/contracts/test_plan_build_contracts.py`

**Interfaces:**
- Produces `CapabilityRuntimeBinding(runtime: Literal["n8n"], node_type: str, allowed_versions: list[int | float])`.
- Extends `CapabilityDefinition` with `applications: list[str]` and `runtime_bindings: list[CapabilityRuntimeBinding]`, both defaulting to empty lists for existing catalog compatibility.
- Generalizes `ReviewNodeBinding` to accept catalog-approved node types instead of a Gmail allowlist.

- [ ] **Step 1: Write failing contract tests**

```python
def test_capability_accepts_n8n_runtime_binding():
    capability = CapabilityDefinition.model_validate({
        "capabilityId": "chat.message_received",
        "version": "1",
        "risk": "read",
        "applications": ["chat.example.com"],
        "runtimeBindings": [{
            "runtime": "n8n",
            "nodeType": "n8n-nodes-base.exampleTrigger",
            "allowedVersions": [1, 1.1],
        }],
    })
    assert capability.runtime_bindings[0].allowed_versions == [1, 1.1]


def test_runtime_binding_rejects_duplicate_versions():
    payload = capability_payload(allowed_versions=[1, 1])
    with pytest.raises(ValidationError, match="duplicate allowed version"):
        CapabilityDefinition.model_validate(payload)
```

- [ ] **Step 2: Run contract tests and verify they fail because fields do not exist**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/contracts/test_plan_build_contracts.py -k runtime_binding -v`

- [ ] **Step 3: Implement minimal contracts and validation**

Validate nonblank normalized application hosts, nonblank node types, nonempty unique allowed versions, and duplicate runtime/node bindings. In review profiles, require each `reviewNodeBinding.nodeType` to exist in `knownNodeVersions`; require the old baseline prohibitions minus explicitly bound node types, while always prohibiting Code, Execute Command, HTTP Request, Execute Workflow, and Webhook.

- [ ] **Step 4: Run contracts and schema regression suite**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/contracts -q`

- [ ] **Step 5: Commit**

```bash
git add ai/src/teachonce_ai/ports.py ai/src/teachonce_ai/contracts/runtime_profile.py ai/tests/contracts
```

### Task 2: Resolve Review Profiles And Build Nodes From Catalog Data

**Files:**
- Modify: `ai/src/teachonce_ai/review_profile.py`
- Modify: `ai/src/teachonce_ai/build.py`
- Modify: `ai/src/teachonce_ai/local_pipeline.py`
- Modify: `ai/fixtures/backend/gmail-to-sheets-review-catalog.json`
- Modify: `ai/tests/test_gmail_to_sheets_e2e.py`
- Modify: `ai/tests/test_plan_build_pipeline.py`

**Interfaces:**
- Changes `create_review_profile(catalog: CapabilityCatalogSnapshot, mcp: ReadOnlyN8nMcpPort) -> TargetRuntimeProfile`.
- BuildService receives `CapabilityCatalogSnapshot` and resolves each IR capability to installed MCP definitions before model generation.
- Removes `_BINDINGS`, `_CONTROL_NODE_TYPES`, and `_REVIEW_NODE_TYPES` from `review_profile.py`.

- [ ] **Step 1: Write failing dynamic-resolution tests**

```python
def test_review_profile_comes_from_catalog_bindings():
    profile = create_review_profile(chat_catalog(), chat_mcp())
    assert profile.review_node_bindings[0].node_type == "n8n-nodes-base.exampleTrigger"


def test_build_rejects_report_node_that_does_not_match_catalog_binding():
    result = build_with_catalog(noop_candidate(), gmail_catalog())
    assert result.diagnostics[0].code == "BUILD_CAPABILITY_BINDING_MISMATCH"
```

- [ ] **Step 2: Run tests and verify they fail on current hardcoded mappings**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_plan_build_pipeline.py ai/tests/test_gmail_to_sheets_e2e.py -v`

- [ ] **Step 3: Implement one binding resolver**

Add `resolve_n8n_bindings(catalog, mcp, capability_ids)` in `review_profile.py`. For each capability, require exactly one applicable n8n binding, fetch its MCP definition, intersect binding versions with installed versions, and return safe binding/profile data. Emit `MCP_NODE_UNRESOLVED` or `NODE_VERSION_INCOMPATIBLE` before model generation when resolution fails.

- [ ] **Step 4: Pass catalog through BuildService and pipeline**

Use resolved catalog bindings for `nodeDefinitions`, provenance node type IDs, and `_require_review_node_bindings`. Keep profile prohibitions as an independent second gate.

- [ ] **Step 5: Migrate Gmail review catalog data**

Add applications and runtime bindings for Gmail Trigger, Gmail attachment read, Google Sheets read/append, Manual Trigger, and NoOp. Delete all Gmail-specific production mapping constants.

- [ ] **Step 6: Run targeted tests**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_plan_build_pipeline.py ai/tests/test_gmail_to_sheets_e2e.py ai/tests/test_local_pipeline.py -q`

- [ ] **Step 7: Commit**

```bash
git add ai/src/teachonce_ai/review_profile.py ai/src/teachonce_ai/build.py ai/src/teachonce_ai/local_pipeline.py ai/fixtures/backend/gmail-to-sheets-review-catalog.json ai/tests
```

### Task 3: Prevent Generic Capability Substitution During Planning

**Files:**
- Modify: `ai/src/teachonce_ai/plan.py`
- Modify: `ai/tests/test_plan_service.py`

**Interfaces:**
- Plan validation maps approved action IDs to observed application hosts from `InteractionPacket`.
- A step with observed provenance is valid only when its capability declares the observed application in `CapabilityDefinition.applications`.

- [ ] **Step 1: Write failing substitution test**

```python
def test_plan_rejects_noop_for_observed_gmail_action(packet, catalog, policy):
    output = gmail_plan_output(capability="n8n.noOp")
    with pytest.raises(PlanModelError):
        call_plan(RecordingModel(output), FakeRetrieval(), packet, catalog, policy)
    assert model.requests[1]["payload"]["validationDiagnostics"][0]["message"] == (
        "capability does not match observed application"
    )
```

- [ ] **Step 2: Run test and verify current PlanService accepts the substitution**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_plan_service.py -k observed_application -v`

- [ ] **Step 3: Implement application matching**

Normalize each action URL to its lowercase hostname. For each observed step, require all referenced action hostnames to appear in the selected capability's `applications`. Capabilities with no observed provenance or no declared applications keep existing behavior. Add the safe semantic message to `_SAFE_SEMANTIC_ERRORS` and instruct the model not to replace application-specific actions with generic capabilities.

- [ ] **Step 4: Run planning tests**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_plan_service.py ai/tests/contracts/test_plan_build_contracts.py -q`

- [ ] **Step 5: Commit**

```bash
git add ai/src/teachonce_ai/plan.py ai/tests/test_plan_service.py
```

### Task 4: Prove Non-Gmail Extensibility And Complete Verification

**Files:**
- Create: `ai/fixtures/backend/chat-to-transform-review-catalog.json`
- Modify: `ai/tests/test_gmail_to_sheets_e2e.py`
- Modify: `ai/LOCAL_MCP.md`

**Interfaces:**
- Adds a catalog-only non-Gmail binding fixture.
- Produces `test_non_gmail_binding_requires_no_source_mapping_change()`.

- [ ] **Step 1: Write failing non-Gmail proof**

```python
def test_non_gmail_binding_requires_no_source_mapping_change():
    catalog = load_catalog("chat-to-transform-review-catalog.json")
    profile = create_review_profile(catalog, chat_mcp())
    result = build_chat_candidate(catalog, profile)
    assert result.importable
    assert result.workflow.nodes[0]["type"] == "n8n-nodes-base.exampleTrigger"
```

- [ ] **Step 2: Add the catalog fixture only**

Define `chat.message_received` with application `chat.example.com` and binding `n8n-nodes-base.exampleTrigger` version `1`. Do not add its capability or node type to production Python constants.

- [ ] **Step 3: Run Gmail and non-Gmail deterministic E2E tests**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_gmail_to_sheets_e2e.py -v`

- [ ] **Step 4: Document catalog onboarding and limitations**

Document the four onboarding requirements: capability, application host, approved runtime binding/version, and deterministic fixture. State that remote API correctness still requires sandbox credentials and explicit execution approval.

- [ ] **Step 5: Run full verification**

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests -q`

Run: `uv run --python 3.12 --no-project --with-editable './ai[test]' ruff check ai/src ai/tests`

Run: `git diff --check`

- [ ] **Step 6: Commit**

```bash
git add ai/fixtures/backend/chat-to-transform-review-catalog.json ai/tests/test_gmail_to_sheets_e2e.py ai/LOCAL_MCP.md
```

## Plan Self-Review

- Spec coverage: contracts, planning application matching, MCP binding resolution, deterministic Build enforcement, Gmail migration, non-Gmail proof, safety, diagnostics, and documentation are covered.
- Placeholder scan: no deferred implementation markers remain.
- Type consistency: Task 1 defines catalog bindings; Task 2 consumes them in profile/build resolution; Task 3 consumes application declarations; Task 4 proves data-only extension.

## Execution Handoff

Plan complete and saved to `docs/superpowers/plans/2026-09-13-dynamic-capability-node-binding.md`.

1. **Subagent-Driven (recommended)**: fresh worker and review per task.
2. **Inline Execution**: execute task-by-task in this session.
