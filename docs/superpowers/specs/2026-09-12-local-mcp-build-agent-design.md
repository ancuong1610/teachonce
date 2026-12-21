# Local MCP Build Agent Design

## Goal

Ground Build Agent workflow candidates in node schemas exported from the local n8n 2.38.7 runtime. The existing Plan Agent remains responsible for business reasoning and confirmation.

## Boundaries

- Plan Agent produces a confirmed workflow IR before Build Agent runs.
- Build Agent discovers only local n8n node metadata and validates candidates against it.
- The MCP bridge is read-only. It cannot retrieve credentials, resolve resources, execute, activate, import, update, or delete workflows.
- Existing production import policy remains unchanged. Only an importable inactive candidate reaches the existing Docker import runtime.

## Components

### Local MCP Bridge

Runs beside the local n8n container and exposes read-only operations backed by the same n8n 2.38.7 installation:

- list node types and versions
- retrieve a node definition/schema
- validate a node candidate
- validate a workflow candidate

Its node catalog is exported from local n8n and versioned with a canonical hash. V1 has no credential or resource lookup operation.

### MCP Port

`BuildService` receives a narrow MCP port. The port returns catalog metadata, requested node schemas, and validation results. Tests use a fake port; no model receives raw MCP transport details.

### Build Service

Build Service derives needed capabilities from confirmed IR, resolves the matching node definitions through the MCP port, and includes those definitions in the structured model request. It records catalog metadata and used template IDs in build provenance.

After model output, Build Service performs contract validation, MCP validation, and the existing deterministic checker. Any error produces `BUILD_FAILED`; it never imports.

## Data Flow

```text
ConfirmedWorkflowIR
  -> capability requirements
  -> local MCP catalog/schema discovery
  -> structured Build Agent request
  -> candidate contract validation
  -> local MCP validation
  -> deterministic checker
  -> inactive Docker import
```

## Failure Handling

- Missing MCP metadata, unavailable schemas, or bridge errors fail the build safely.
- Node or workflow validation errors are returned as build diagnostics.
- Catalog version/hash is retained in provenance for reproducibility.
- Import remains unavailable until all validation layers pass.

## Testing

- Unit tests assert schemas are grounded into Build Agent requests.
- Unit tests assert MCP validation failures prevent importable results.
- Contract tests cover versioned catalog metadata.
- Existing Docker smoke imports only an inactive, already validated candidate.

## Deferred

- Credential discovery or binding
- Resource IDs such as Gmail labels or Google Sheets tabs
- Workflow execution, activation, mutation, or deletion
- Production cloud MCP configuration
