# Local Build Runtime Design

**Date:** 2026-09-12
**Status:** Approved in chat
**Scope:** Generate a credential-free n8n candidate from Confirmed Workflow IR, check it locally, and import it inactive into the local n8n 2.38.7 Docker instance.

## Purpose

TeachOnce needs a local end-to-end path before Backend packet transport and paid n8n Cloud API access exist. The path must generate n8n JSON with OpenRouter, reject unsafe JSON deterministically, and prove that n8n 2.38.7 imports the resulting draft without activating or executing it.

```text
ConfirmedWorkflowIR
  -> BuildService
  -> OpenRouter StructuredModelPort
  -> BuildCandidate
  -> local minimal checker
  -> IMPORTABLE_DRAFT
  -> LocalN8nCliRuntime
  -> inactive n8n workflow import
```

## Boundaries

### Build Agent

Build Agent remains responsible for generating n8n candidate JSON from immutable Confirmed Workflow IR and pinned `TargetRuntimeProfile`. It may use only the configured OpenRouter model and sanitized local guidance. It does not receive credentials, call n8n, import workflows, execute workflows, or alter confirmed semantics.

### Local Checker

Trusted deterministic Python code is the import safety authority. It validates required n8n export fields, `active: false`, graph references, duplicate node identities, pinned node metadata when known, secret/credential material, and prohibited policy nodes/operations. It returns only structured diagnostics; it never calls an LLM or n8n.

### Local Runtime

`LocalN8nCliRuntime` is a Backend-runtime-only adapter, not an AI tool. It imports a checker-approved artifact into Docker container `n8n` using n8n CLI and never passes `--activeState=fromJson`.

The exact import command is:

```text
n8n import:workflow --input=<container-artifact-path>
```

n8n 2.38.7 documents `--activeState=false` as the default, which deactivates every imported workflow. The adapter must reject an artifact whose JSON has `active` other than `false` before invoking Docker. It does not provide execute, activate, credential, project, user, or cleanup operations in this milestone.

### n8n MCP

The existing OAuth-protected n8n MCP endpoint remains optional developer tooling. It is not on the Build or import path, does not decide candidate safety, and receives no import or execution tool. Its three validation tools may be retained for manual debugging only.

## Configuration

Local process configuration is injected at startup and is never stored in source, fixtures, prompts, or logs:

```text
OPENROUTER_API_KEY
TEACHONCE_PLAN_MODEL=thinkingmachines/inkling:free
TEACHONCE_BUILD_MODEL=google/gemma-4-31b-it:free
```

The OpenRouter adapter uses the configured exact model ID and OpenRouter's OpenAI-compatible chat-completions endpoint. It requests JSON-object output where supported, parses response content as one JSON object, and raises a transport/output error without logging secrets or raw authorization headers.

The local n8n runtime is fixed to:

```text
Docker container: n8n
Image: n8nio/n8n:2.38.7
Health endpoint: http://localhost:5678/healthz
Named volume: n8n_data
```

Runtime must confirm `docker exec n8n n8n --version` equals `2.38.7` before an import. Docker image tags must remain pinned; `latest` is prohibited.

## Artifact Transfer

After local checking passes, `LocalN8nCliRuntime` serializes the candidate using canonical JSON to a temporary host file, copies it into a unique temporary container path with `docker cp`, and runs the n8n import command with argument arrays, never a shell string. Temporary paths use generated filenames only and must be removed after the command succeeds or fails. The runtime reports command success/failure as structured diagnostics and does not claim an imported workflow is executable, tested, or production-ready.

The initial end-to-end artifact is a fixed safe smoke workflow:

```text
Manual Trigger -> No Operation
```

It contains no credentials, expressions, external calls, triggers exposed to the network, or side effects. Its only runtime acceptance criterion is successful inactive import into local n8n 2.38.7.

## Interfaces

`StructuredModelPort` remains unchanged:

```python
class StructuredModelPort(Protocol):
    @property
    def model_id(self) -> str: ...

    def generate(
        self, request: Mapping[str, JsonValue], *, max_output_tokens: int
    ) -> Mapping[str, Any]: ...
```

Add a narrow local runtime port:

```python
class N8nImportRuntimePort(Protocol):
    def import_inactive(self, workflow: N8nWorkflowCandidate) -> RuntimeImportResult: ...
```

`RuntimeImportResult` contains only `imported: bool` and structured diagnostics. It contains no credential values, execution data, or workflow activation state inferred from n8n.

## Test Strategy

- OpenRouter adapter unit tests use a local fake HTTP server or injected request function; they never call the live provider.
- Test successful JSON content parsing, malformed JSON, non-object content, HTTP failure, timeout, and absence of secret-bearing error messages.
- Local checker tests cover inactive safe candidate acceptance and every blocked condition.
- Local runtime tests inject a command runner and assert argument arrays for `docker cp` and `docker exec n8n n8n import:workflow --input=...`; no Docker process runs in unit tests.
- One manual smoke test runs against the local Docker n8n 2.38.7 container: import the Manual Trigger -> No Operation artifact, then confirm the command succeeds. It does not execute the workflow.

## Deferred

- Backend Interaction Packet ingress, draft persistence, user confirmation transport, RAG transport, and production job orchestration.
- Credential binding, manual test execution, execution-log retrieval, activation, rollback, and production n8n Cloud integration.
- OAuth MCP transport adapter. The existing MCP endpoint is not needed for this local import-only milestone.
- Gmail, Google Sheets, HTTP Request, Code, and all external side-effect nodes remain prohibited by policy v1.
