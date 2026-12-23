# TeachOnce AI Contracts

This directory contains the versioned contracts shared by Backend, Frontend, and AI.

## Contract boundaries

- Backend sends `Structured Interaction Packet v1`.
- AI returns `Process Draft v1`, `Clarification Question v1`, `Workflow IR v1`, and `n8n Artifact v1`.
- JSON Schema validates transport shape. Python models additionally validate cross-field semantics.

## Ordering

Use `sequence` for logical order. Treat `observedAt` only as evidence metadata. An action must reference the active `phaseId` and `phaseRevision`.

## Privacy

Do not send raw rrweb, Base64 screenshots, credentials, or unapproved input values to AI. Evidence uses authorized object references.

## Verify

Run from the repository root:

```bash
uv run --python 3.12 --no-project --with-editable './ai[test]' python -m teachonce_ai.contracts.schema_export
uv run --python 3.12 --no-project --with-editable './ai[test]' pytest ai/tests/contracts -v
uv run --python 3.12 --no-project --with-editable './ai[test]' ruff check ai
git diff --exit-code -- ai/schemas
git diff --check -- ai/src/teachonce_ai ai/tests ai/fixtures ai/README.md
```

## Local runtime

The local build path is import-only. It uses these process environment variables;
keep the OpenRouter key outside source, fixtures, prompts, and logs:

```text
OPENROUTER_API_KEY
TEACHONCE_PLAN_MODEL=thinkingmachines/inkling:free
TEACHONCE_BUILD_MODEL=google/gemma-4-31b-it:free
```

The supported n8n versions (`2.36.7`, `2.38.7`) are defined once in
`src/teachonce_ai/n8n_versions.py`. The version is read from the container
(default name `n8n`, override with `TEACHONCE_N8N_CONTAINER`); any other version
is refused. Do not use `latest`. The adapter checks the container version and imports workflows with
`active: false`; it does not execute or activate them.

### Local pipeline

Run from the repository root with a backend interaction packet. Set the
OpenRouter variables above for live model calls. `--model-fixture` is only for
local tests and offline demos; it uses no credentials or network calls.

```bash
uv run --python 3.12 --no-project --with-editable './ai[test]' \
  python -m teachonce_ai.local_pipeline \
  --packet ai/fixtures/backend/interaction-packet.json \
  --manual-review --output-dir local-pipeline-output
```

Manual review writes `workflow-draft.json` and `result.json` to the output
directory, then stops. To continue, save a valid `WorkflowConfirmation` JSON
that matches that persisted draft's ID, revision, hash, catalog, and policy:

```bash
uv run --python 3.12 --no-project --with-editable './ai[test]' \
  python -m teachonce_ai.local_pipeline \
  --packet ai/fixtures/backend/interaction-packet.json \
  --manual-review --confirmation confirmation.json \
  --output-dir local-pipeline-output
```

For local demos, auto-confirm creates the same validated confirmation with
actor `local-auto-confirm` and a UTC timestamp before building:

```bash
uv run --python 3.12 --no-project --with-editable './ai[test]' \
  python -m teachonce_ai.local_pipeline \
  --packet ai/fixtures/backend/interaction-packet.json \
  --auto-confirm --import-inactive --output-dir local-pipeline-output
```

`--import-inactive` is rejected for draft-only manual review. It only imports
an `active: false` workflow after confirmation and a successful build. The
pipeline has no credential binding, activation, or execution behavior.

The manual Docker smoke is opt-in and is not part of the unit-test suite. With
the pinned local container already running, use:

```bash
TEACHONCE_RUN_DOCKER_SMOKE=1 uv run --python 3.12 --no-project \
  --with-editable './ai[test]' python ai/tests/manual/import_inactive_smoke.py
```

This milestone does not provide credential binding, manual execution,
execution-log retrieval, activation, rollback, n8n Cloud integration, or
production orchestration. Backend packet ingress, persistence, confirmation
transport, RAG transport, and OAuth MCP transport are also deferred. Gmail,
Google Sheets, HTTP Request, Code, and other external-side-effect nodes remain
prohibited by policy v1.

## Backend drafting entry module

The back end calls `teachonce_ai.drafting` instead of invoking `PlanService` or
the compiler directly. Set `OPENROUTER_API_KEY` and `TEACHONCE_PLAN_MODEL` in
the process environment, then construct dependencies once per request or
worker:

```python
from teachonce_ai.drafting import (
    DraftResult,
    answer_questions,
    apply_trial_setup,
    build_trial_workflow,
    create_draft,
    load_drafting_dependencies,
    trial_requirements,
)

deps = load_drafting_dependencies(task="gmail-to-excel")
draft = create_draft(packet, draft_id="draft_123", dependencies=deps)

# Persist the JSON payload (never show workflowDraft to end users).
stored = draft.model_dump(mode="json", by_alias=True)

# Restore on the next request.
restored = DraftResult.model_validate(stored)
updated = answer_questions(restored, answers, packet=packet, dependencies=deps)

# Inspect unresolved slots ([{key, app, kind, text}]) before trial setup, then compile.
slots = trial_requirements(updated, deps)
workflow_json = build_trial_workflow(
    updated,
    confirmation={"confirmed": True, "actorId": "user-1", "confirmedAt": "2026-12-21T20:00:00Z"},
    dependencies=deps,
)

# Attach trial credential and resource IDs (never secrets); workflow stays inactive.
ready_for_trial = apply_trial_setup(
    workflow_json,
    {
        "gmailCredentialId": "<gmail-credential-id>",
        "excelCredentialId": "<excel-credential-id>",
        "workbookId": "<workbook-id>",
        "worksheetId": "<worksheet-id>",
        "labelId": "<gmail-label-id>",
    },
)
```

`DraftResult` round-trips cleanly through `model_dump(mode="json", by_alias=True)`
and `DraftResult.model_validate(...)`. `answer_questions`,
`build_trial_workflow`, `apply_trial_setup`, and `build_run_workflow` never
call the model. Errors are raised as `DraftingError` with a fixed safe `code`
and `message`.

### Building a live runnable workflow

For `gmail-to-excel` drafts, `build_run_workflow` combines
`build_trial_workflow` and `apply_trial_setup` in one call:

```python
from teachonce_ai.drafting import build_run_workflow

runnable = build_run_workflow(
    updated,
    confirmation={"confirmed": True, "actorId": "user-1", "confirmedAt": "2026-12-21T20:00:00Z"},
    setup={
        "gmailCredentialId": "<gmail-credential-id>",
        "excelCredentialId": "<excel-credential-id>",
        "workbookId": "<workbook-id>",
        "worksheetId": "<worksheet-id>",
        "labelId": "<gmail-label-id>",
    },
    dependencies=deps,
)
```

It returns the full `gmail-to-excel` workflow with `active: false`, a single
manual trigger, all steps enabled, the five setup IDs applied, and the
confirmed `sendTo` address preserved on the summary email node. Any other task
or draft raises `DraftingError` (`UNSUPPORTED_TASK`).

## Changing a contract

Update the Pydantic model, regenerate JSON Schema, update the golden fixtures, and run the full verification command. Compatible additions increment the minor version. Breaking changes increment the major version and require coordinated consumer migration.
