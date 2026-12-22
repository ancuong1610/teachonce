from .contracts.runtime_profile import (
    BASELINE_PROHIBITED_NODE_TYPES,
    TargetRuntimeProfile,
)
from .n8n_versions import profile_id_prefix
from .ports import CapabilityCatalogSnapshot, ReadOnlyN8nMcpPort


class BindingResolutionError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def resolve_n8n_bindings(
    catalog: CapabilityCatalogSnapshot,
    mcp: ReadOnlyN8nMcpPort,
    capability_pairs: set[tuple[str, str]],
):
    capabilities = {
        (item.capability_id, item.version): item for item in catalog.capabilities
    }
    resolved = {}
    for capability_pair in sorted(capability_pairs):
        capability = capabilities.get(capability_pair)
        bindings = (
            [item for item in capability.runtime_bindings if item.runtime == "n8n"]
            if capability
            else []
        )
        if len(bindings) != 1:
            raise BindingResolutionError(
                "MCP_NODE_UNRESOLVED",
                "Capability requires exactly one n8n runtime binding",
            )
        binding = bindings[0]
        try:
            definition = mcp.get_node_definition(binding.node_type)
        except Exception as error:
            raise BindingResolutionError(
                "MCP_NODE_UNRESOLVED", "Bound n8n node is not installed"
            ) from error
        versions = [
            version
            for version in binding.allowed_versions
            if version in definition.versions
        ]
        if not versions:
            raise BindingResolutionError(
                "NODE_VERSION_INCOMPATIBLE",
                "Bound n8n node has no installed allowed version",
            )
        _require_parameter_paths(binding, definition, versions)
        resolved[capability_pair] = (binding, definition, versions)
    return resolved


def create_review_profile(
    catalog: CapabilityCatalogSnapshot, mcp: ReadOnlyN8nMcpPort
) -> TargetRuntimeProfile:
    capability_pairs = {
        (capability.capability_id, capability.version)
        for capability in catalog.capabilities
        if any(binding.runtime == "n8n" for binding in capability.runtime_bindings)
    }
    catalog_bindings = resolve_n8n_bindings(catalog, mcp, capability_pairs)
    resolved = []
    definitions = {}
    for (capability_id, _), (binding, _, versions) in catalog_bindings.items():
        definitions.setdefault(binding.node_type, [])
        definitions[binding.node_type] = sorted(set((*definitions[binding.node_type], *versions)))
        resolved.append({"capabilityId": capability_id, "nodeType": binding.node_type})
    binding_types = set(definitions)
    return TargetRuntimeProfile.model_validate({
        "schemaVersion": "2.0.0",
        "profileId": f"{profile_id_prefix(mcp.catalog.runtime_version)}-review-v2",
        "profileVersion": "2.0.0",
        "runtime": "n8n",
        "runtimeVersion": mcp.catalog.runtime_version,
        "knownNodeVersions": {
            node_type: versions for node_type, versions in definitions.items()
        },
        "supportedCredentialTypes": [],
        "requiredWorkflowFields": [
            "name", "nodes", "active", "pinData", "settings", "nodeGroups", "connections"
        ],
        "prohibitedNodeTypes": sorted(BASELINE_PROHIBITED_NODE_TYPES - binding_types),
        "prohibitedOperations": [],
        "prohibitedPolicyVersion": "2.0.0",
        "metadataVersion": mcp.metadata_version,
        "artifactMode": "review",
        "reviewNodeBindings": resolved,
    })


def _require_parameter_paths(binding, definition, versions) -> None:
    for version in versions:
        properties = {
            property_["name"]: property_
            for property_ in definition.version_properties.get(str(version), definition.properties)
            if isinstance(property_.get("name"), str)
        }
        for parameter in binding.parameter_bindings:
            root, *nested = parameter.parameter_path.split(".")
            property_ = properties.get(root)
            options = property_.get("options") if property_ is not None else None
            valid_nested = (
                property_ is not None
                and property_.get("type") == "resourceLocator"
                and nested == ["value"]
            ) or (
                property_ is not None
                and property_.get("type") == "resourceMapper"
                and nested in (["mappingMode"], ["value"])
            ) or (
                property_ is not None
                and property_.get("type") == "collection"
                and len(nested) == 1
                and isinstance(options, list)
                and any(
                    isinstance(option, dict) and option.get("name") == nested[0]
                    for option in options
                )
            )
            if property_ is None or (nested and not valid_nested):
                raise BindingResolutionError(
                    "MCP_PARAMETER_UNRESOLVED",
                    "Catalog parameter path is not available from the MCP node definition",
                )
