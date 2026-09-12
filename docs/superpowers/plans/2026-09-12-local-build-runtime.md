# Local Build Runtime Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans. Steps use checkbox syntax.

**Goal:** Generate safe n8n candidates with OpenRouter, check them locally, and import a smoke draft inactive into Docker n8n 2.38.7.

**Architecture:** Build owns generation; deterministic Python owns safety; a Backend-only Docker CLI adapter owns import. n8n MCP is excluded from this path.

**Tech Stack:** Python 3.12, Pydantic, stdlib `urllib`, `subprocess`, `tempfile`, pytest, Ruff, Docker n8n 2.38.7.

**Spec:** `docs/superpowers/specs/2026-09-12-local-build-runtime-design.md`

## Global Constraints

- No provider SDK, HTTP dependency, MCP transport, credentials, activation, or execution.
- OpenRouter key is read only from `OPENROUTER_API_KEY`; never log it.
- Runtime requires Docker container `n8n` with `n8nio/n8n:2.38.7` and never passes `--activeState=fromJson`.
- Candidates must pass local checks and have `active: false` before Docker is invoked.
- First imported workflow is `Manual Trigger -> No Operation`; it is not executed.
- Do not modify user-owned `.gitignore`, `docs/architecture.md`, or Gmail fixture.

---

### Task 1: Local Minimal Checker

**Files:**
- Create: `ai/src/teachonce_ai/minimal_checker.py`
- Create: `ai/tests/test_minimal_checker.py`

**Produces:** `MINIMAL_CHECKER_VERSION` and `check_workflow(workflow: Mapping[str, Any], profile: TargetRuntimeProfile) -> list[BuildDiagnostic]`.

- [ ] Write failing tests for missing required root fields, `active: true`, malformed `nodes`/`connections`, duplicate node IDs/names, unknown source/target, credentials/secret material, prohibited nodes/operations, incompatible known version, unknown node warning, and a valid inactive Manual Trigger -> No Operation graph.
- [ ] Run `uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/test_minimal_checker.py -q`; verify RED because module is absent.
- [ ] Implement only deterministic checks. Iterate every connection output group without assuming `main`; emit stable error/warning diagnostics with JSON paths. Resolve prohibited operation paths through mappings only.
- [ ] Run focused tests, full `pytest ai/tests -q`, and `ruff check ai`; review the task diff.

### Task 2: OpenRouter Structured Model Adapter

**Files:**
- Create: `ai/src/teachonce_ai/adapters/__init__.py`
- Create: `ai/src/teachonce_ai/adapters/openrouter.py`
- Create: `ai/tests/test_openrouter_adapter.py`

**Produces:** `OpenRouterStructuredModel(model_id, api_key, request_sender)` implementing `StructuredModelPort.generate(request, *, max_output_tokens)`.

- [ ] Write failing fake-sender tests asserting a POST to the OpenRouter chat-completions endpoint, exact pinned model ID, bearer header not included in raised errors, JSON-object content parsing, malformed/non-object output rejection, HTTP failure, and timeout failure.
- [ ] Run `pytest ai/tests/test_openrouter_adapter.py -q`; verify RED because adapter module is absent.
- [ ] Implement with `urllib.request` behind injectable `request_sender`; serialize the Plan/Build request as one user JSON message, request JSON-object output, parse the first choice content as a mapping, and raise a small adapter error with safe status text only.
- [ ] Run focused/full tests and Ruff; no live OpenRouter request is made by automated tests.

### Task 3: Build Service Without MCP

**Files:**
- Create: `ai/src/teachonce_ai/build.py`
- Create: `ai/tests/test_plan_build_pipeline.py`

**Produces:** `BuildService(model, skill_text).build(ir, profile, context, *, build_id) -> BuildResult`.

- [ ] Write failing tests using a recording `StructuredModelPort`: one generation call, immutable IR hash in request, full report coverage, checker-safe result is `IMPORTABLE_DRAFT`, malformed/unsafe candidate is `BUILD_FAILED`, and no candidate JSON returns on failure.
- [ ] Run `pytest ai/tests/test_plan_build_pipeline.py -q`; verify RED because `BuildService` is absent.
- [ ] Implement one bounded generation call, candidate/report parsing, exact IR-step coverage, local checker call, deterministic provenance/hash generation, and safe failure diagnostics. Do not use retrieval or MCP in this local milestone.
- [ ] Run focused/full tests and Ruff; review the task diff.

### Task 4: Docker n8n Inactive Import Runtime

**Files:**
- Create: `ai/src/teachonce_ai/runtime.py`
- Create: `ai/tests/test_local_n8n_runtime.py`
- Create: `ai/tests/manual/import_inactive_smoke.py`

**Produces:** `N8nImportRuntimePort`, `RuntimeImportResult`, and `LocalN8nCliRuntime`.

- [ ] Write failing tests with an injected command runner. Assert version check invokes `docker exec n8n n8n --version`; candidate is copied with `docker cp`; import invokes `docker exec n8n n8n import:workflow --input=<temporary path>` without `--activeState`; active/unsafe candidate and wrong version never reach import.
- [ ] Run `pytest ai/tests/test_local_n8n_runtime.py -q`; verify RED because runtime module is absent.
- [ ] Implement temporary canonical artifact creation, argument-array command execution, `finally` cleanup of host/container temporary paths, and structured import diagnostics. Never execute a workflow.
- [ ] Create the manual smoke script that imports a fixed inactive Manual Trigger -> No Operation candidate only when `TEACHONCE_RUN_DOCKER_SMOKE=1` is set; otherwise it exits without Docker calls.
- [ ] Run unit tests/Ruff, then run the manual smoke once against the local `n8n` container and verify `docker exec n8n n8n --version` is `2.38.7` and health is `{"status":"ok"}`.

### Task 5: Schemas, Fixtures, and Documentation

**Files:**
- Modify: `ai/src/teachonce_ai/contracts/schema_export.py`
- Modify: `ai/tests/contracts/test_schema_exports.py`
- Create: `ai/fixtures/local-runtime/manual-trigger-noop.json`
- Modify: `ai/README.md`

- [ ] Add v2 Build roots to schema export and write a failing drift test; preserve existing v1 schemas byte-for-byte.
- [ ] Add the inactive Manual Trigger -> No Operation fixture; validate it with `N8nWorkflowCandidate` and `check_workflow`.
- [ ] Document local-only environment variables, Docker pin, import-only limitation, manual smoke command, and explicit production deferrals.
- [ ] Run schema export, full tests, Ruff, and `git diff --check` scoped to changed AI/docs files.
