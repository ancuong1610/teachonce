# Dynamic Plan-Build Runtime Bindings Design

## Goal

Make the existing Plan and Build agents generate dynamic, credential-free n8n review artifacts from Backend packets without Gmail- or Google Sheets-specific source code.

## Problem

The capability catalog currently maps a semantic capability to an n8n node type and version. MCP supplies the installed node's parameter schema. Neither source states how a semantic value flows between planned steps and an n8n node parameter. Build therefore asks an LLM to infer that mapping, which can produce legacy or nonexistent n8n parameters.

Some capabilities require runtime data, such as a Gmail message identifier. A review artifact may represent that data as an unresolved runtime binding, but must not invent a static resource ID or expression.

## Boundaries

- Backend continues to supply observations, approved business literals, and opaque connection references. It supplies no n8n node parameters, credentials, resource IDs, or expressions.
- Plan remains provider-neutral. It never emits n8n node types, versions, parameter names, or expressions.
- Build remains the sole consumer of live MCP node metadata. It cannot change confirmed business intent.
- MCP remains the source of installed node types, versions, and field shapes. It does not define semantic meaning for a field.

## Catalog Contract

Each versioned `runtimeBinding` may declare:

- `parameterBindings`: approved semantic fields and their exact n8n `parameterPath`, with a `static`, `connectionSlot`, or `runtimeInput` mode.
- `runtimeInputs`: named values the capability consumes, including the approved parameter binding and whether the value may remain unresolved in an inactive review artifact.
- `runtimeOutputs`: named values the capability exposes to later steps.
- `connectionSlots`: opaque credential or resource references that Backend binds later.

`parameterPath` is versioned catalog data, never service-specific Plan/Build code. Build verifies each path against the live MCP node schema before applying it. The binding contains no secrets, account identifiers, resource IDs, or expressions. Adding a new integration is a catalog change plus tests.

## Plan Contract

Plan selects only catalog capabilities. For each step it emits:

- approved static business configuration;
- declared runtime inputs, each sourced from a prior step output or marked unresolved;
- declared runtime outputs;
- existing ordering, provenance, and policy data.

Plan cannot invent an intermediate capability merely to satisfy an implementation detail. If the catalog lacks a capability that can expose a required output, the draft records a blocking unsupported capability rather than an inferred step.

## Build Contract

Build resolves each IR capability to an approved runtime binding and its live MCP node definition. It then:

1. Uses `parameterBindings` to compile the permitted static settings, runtime inputs, outputs, and connection slots into n8n parameters.
2. Uses MCP to verify every declared n8n field and exact node version.
3. Creates n8n graph edges only for declared step dependencies/runtime bindings.
4. Emits an inactive, credential-free workflow plus unresolved connection/runtime slots when allowed by the binding.

Build must reject a candidate that introduces an n8n parameter not in MCP metadata, maps an undeclared runtime input, or adds a node not associated with an IR step. If a required runtime input cannot be represented in a review artifact, that step is `incomplete` with a stable diagnostic; Build does not invent an expression or ID. The Build LLM may create a readable name, position, and implementation report, but it never chooses node parameters or runtime mappings.

## Validation

Validation remains fail-closed and runs in this order:

1. Packet, draft, and confirmed IR validation.
2. Catalog runtime-binding validation.
3. Plan runtime input/output dependency validation.
4. MCP node/version and parameter-schema validation.
5. Build candidate mapping, graph, secret, and profile validation.
6. Inactive n8n import.

Only safe schema diagnostics such as unknown parameter names, required field paths, and type names may reach the Build repair attempt. Raw provider messages, values, credentials, and resource IDs remain hidden.

## Status Semantics

- `IMPORTABLE_DRAFT`: inactive, credential-free, structurally valid n8n artifact. It may expose unresolved declared slots and is never executable or production-ready.
- `incomplete`: an IR step has no approved static review-artifact representation. It is reported explicitly; Build does not approximate behavior.
- Executability requires a later Backend-owned binding/expression strategy and explicit runtime approval. It is outside this Build artifact.

## Migration

1. Extend catalog and IR contracts with semantic runtime bindings.
2. Validate binding declarations and Plan dependencies without changing existing node resolution.
3. Make Build generate/validate graph and node settings from the declarations.
4. Convert Gmail-to-Sheets fixture bindings into ordinary catalog data.
5. Add a non-Gmail catalog fixture proving no source-code service mapping is required.
6. Re-run the live inactive import; inspect the imported n8n graph before treating the Backend packet as proven.

## Acceptance Criteria

- A new supported capability is added through catalog data and tests, not Plan/Build service-specific source code.
- Plan never emits n8n implementation details or unapproved intermediate capabilities.
- Build never imports a candidate with non-MCP parameters, credentials, resource IDs, or undeclared data bindings.
- Dynamic runtime data is represented explicitly as a semantic slot or causes an explicit incomplete result.
- Gmail-to-Sheets and a non-Gmail fixture pass deterministic tests; live inactive import remains an opt-in proof.
