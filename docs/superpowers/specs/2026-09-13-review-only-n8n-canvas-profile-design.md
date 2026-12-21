# Review-Only n8n Canvas Profile v2

## Goal

Generate and import an inactive, non-executable Gmail-to-Google-Sheets workflow so a user can inspect the exact node choices and wiring on the local n8n canvas. This is a review artifact, not a runnable automation.

## Profile Separation

The current `n8n-2-38-7-policy-v1` import profile remains the default and continues to permit only credential-free local nodes. A new `n8n-2-38-7-review-v2` profile is used only when the caller explicitly passes `--review-only`.

The review profile permits a narrow allowlist of installed n8n node types needed for the Gmail-to-Sheets draft:

- Gmail Trigger.
- Gmail message/attachment read.
- Google Sheets read and append.
- Manual approval/control and non-effectful transform nodes already permitted by the default profile.

Exact node versions and parameter schemas are taken from the local read-only MCP catalog, never hard-coded from a guessed API surface.

## Safety Boundaries

Both profiles reject credential objects, secret-shaped values, resource IDs, activation, execution, mutation, and deletion. The review import uses the existing local n8n CLI only to import an inactive workflow. It cannot create or bind n8n credentials, resolve Gmail labels or Google Sheet IDs, activate the workflow, or invoke it.

The review profile is additionally non-executable by construction:

- Imported workflow has `active: false`.
- `BuildResult.executable` stays false.
- Every credential/resource-dependent parameter remains unset or is represented by a connection slot, never a runtime value.
- `--import-inactive` is required in addition to `--review-only` to reach the canvas.

## Generation

The review-only Build Agent receives the confirmed IR, the exact local MCP node definitions, and the review profile. It must use only the allowlisted node types and versions. Its output is validated by contract validation, MCP static node/workflow validation, the deterministic checker, and the review profile before import.

If the confirmed IR lacks a specific Gmail filter or Google Sheet target, the workflow may contain the corresponding unbound node and connection slot, but must include a review diagnostic. Missing information never causes invented values.

## CLI Behavior

`--review-only` is rejected without `--import-inactive` and cannot be combined with ordinary safe import behavior. Successful review imports return `stage: "imported"` with the standard inactive runtime result plus a `REVIEW_ONLY_ARTIFACT` diagnostic. The workflow is visible in n8n but remains non-executable.

The default CLI behavior is unchanged.

## Verification

- Unit tests prove default profile still rejects Gmail/Google Sheets.
- Unit tests prove review profile accepts only the explicit allowlist and still rejects credentials, secret material, active workflows, and non-review node types.
- MCP tests use local catalog definitions rather than fabricated versions.
- An opt-in Docker smoke test imports an inactive Gmail-to-Sheets review workflow and verifies it is inactive and contains no credential bindings.
- Full offline suite remains Docker-independent.

## Non-Goals

- Credential creation, selection, storage, or binding.
- Gmail filter/resource resolution.
- Google Sheets document/tab resolution.
- Workflow execution, activation, production deployment, or automatic mutation.
- Turning the review profile into the default profile.
