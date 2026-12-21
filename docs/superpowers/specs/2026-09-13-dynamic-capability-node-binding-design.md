# Dynamic Capability-to-Node Binding Design

## Goal

Make Plan and Build behavior capability-driven so future backend packets can produce correct n8n node types without Gmail-specific source-code mappings. Preserve fail-closed planning, static validation, credential isolation, inactive imports, and exact local n8n schema grounding.

## Source Of Truth

The capability catalog owns semantic-to-runtime bindings. Every capability definition may declare one or more n8n node bindings. A binding identifies an installed node type, allowed versions, and optional operation constraints. The catalog remains ordinary validated data, so adding a supported integration changes catalog data and tests rather than PlanService or BuildService source code.

Example:

```json
{
  "capabilityId": "gmail.email_received",
  "version": "1",
  "risk": "read",
  "runtimeBindings": [
    {
      "runtime": "n8n",
      "nodeType": "n8n-nodes-base.gmailTrigger",
      "allowedVersions": [1.4]
    }
  ]
}
```

No binding may contain credentials, secrets, account identifiers, or resource IDs.

## Planning

PlanService continues to permit only capability/version pairs present in the selected catalog. The prompt explicitly forbids substituting generic capabilities such as Manual Trigger or NoOp for observed application actions unless the catalog/action itself supports those capabilities.

Each planned step must retain authoritative evidence provenance. Planning does not select n8n node IDs or credentials. If no catalog capability can represent an observed action, the draft remains `draft_valid` with a blocking unsupported-capability issue; the model must not approximate it with a generic node.

## Binding Resolution

Before BuildService calls the model, it resolves every confirmed IR capability through the catalog's runtime bindings and the live MCP snapshot:

- At least one n8n binding must exist for every implemented capability.
- The node type must exist in the current MCP catalog.
- The intersection of binding versions and installed versions must be non-empty.
- The resolved node definition is fetched from MCP and sent to Build Agent.
- Any missing node, incompatible version, or ambiguous unsupported binding fails closed before model generation.

The resolved binding set is recorded in build provenance without resource values.

## Building

Build Agent decides graph layout, node names and IDs, static parameters, connections, and implementation report. It may choose only from the resolved bindings supplied for each IR step.

For every report step marked `implemented`, deterministic validation checks that at least one referenced workflow node uses a resolved node type and allowed installed version for that IR capability. Manual Trigger and NoOp are valid only for capabilities whose catalog bindings explicitly permit them.

The model may mark a step `incomplete` when required runtime configuration cannot be safely represented. It may emit connection slots for credential/resource binding, but it may never include credential objects, secret values, account IDs, spreadsheet IDs, channel IDs, or other runtime resource IDs.

## Profiles And Policies

Runtime safety profiles continue to decide which node types and operations are allowed for an artifact mode. Capability bindings do not override profile prohibitions. A node is usable only when both the capability catalog binding and selected runtime profile permit it.

Review-only remains inactive and credential-free. The default safe profile remains unchanged. Future profiles can be generated from an approved catalog subset plus immutable global prohibitions; they must not implicitly enable every node installed in n8n.

## Validation And Diagnostics

Validation order is deterministic:

1. Packet and planning contract validation.
2. Capability/version catalog validation.
3. Runtime binding resolution against live MCP metadata.
4. BuildCandidate schema and implementation report validation.
5. IR-step-to-node binding validation.
6. MCP node and workflow validation.
7. Runtime profile and secret checks.
8. Inactive import.

Failures expose only stable codes, safe field paths, node/capability type identifiers, and sanitized schema messages. Raw model output, parameter values, provider response bodies, credentials, and resource IDs are not returned.

## Backend Contract

Backend packets provide observations and approved business literals, not n8n node types. Optional capability hints are advisory and must match a catalog entry before use. Connection references remain opaque `conn_*` identifiers. Backend must not send credentials or runtime resource IDs.

Adding a new supported domain requires:

1. A catalog capability and n8n runtime binding.
2. A policy entry if the capability has write/control risk.
3. A deterministic reference packet/test.
4. Local MCP confirmation that the bound node/version is installed.

No PlanService or BuildService code change is required.

## Testing

- Contract tests validate binding shape, uniqueness, allowed versions, and secret rejection.
- Planning tests reject generic capability substitution and preserve unsupported actions as blocking drafts.
- Build tests resolve bindings from catalog data and reject wrong node types/versions.
- Existing Gmail-to-Sheets deterministic E2E migrates from source-code mappings to catalog bindings.
- A non-Gmail deterministic E2E fixture, such as Slack message to a local transform, proves extensibility without source changes.
- Default safe-profile regression tests continue to reject external credential-backed nodes.
- OpenRouter remains an optional quality smoke after deterministic tests pass.

## Migration

Add runtime bindings to the review catalog, then switch BuildService resolution to catalog data. Remove `_BINDINGS` and review-specific binding fields only after migrated tests pass. Existing packet schema and default safe profile remain compatible.

## Explicit Trade-Offs

- Catalog maintenance is required for each supported capability, but this replaces hidden prompt guesses with reviewable data.
- New integrations do not work automatically merely because n8n installs a node; they require an approved capability binding.
- Static validation cannot prove remote API behavior or credential permissions. Those require a separate sandbox execution phase and explicit user approval.
- LLM output remains nondeterministic, but deterministic binding checks prevent semantically wrong nodes from being imported.

## Acceptance Criteria

- Gmail-to-Sheets uses catalog bindings and imports Gmail/Gmail Trigger/Google Sheets nodes, never generic substitutes.
- A non-Gmail fixture adds a working node mapping through catalog data only.
- Missing, prohibited, incompatible, or uninstalled bindings fail before import with safe diagnostics.
- No credential, secret, resource ID, activation, or execution guard is weakened.
- Full offline suite remains Docker/network independent; opt-in MCP/OpenRouter smokes remain separate.
