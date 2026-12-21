from collections.abc import Mapping
from typing import Any

from .contracts.build_result import BuildDiagnostic
from .contracts.common import reject_secret_payload
from .contracts.runtime_profile import TargetRuntimeProfile
from .field_references import is_field_reference

MINIMAL_CHECKER_VERSION = "1.0.0"

_SECRET_KEY_PARTS = (
    "secret",
    "credential",
    "password",
    "token",
    "apikey",
    "privatekey",
    "authorization",
)


def check_workflow(
    workflow: Mapping[str, Any], profile: TargetRuntimeProfile
) -> list[BuildDiagnostic]:
    diagnostics: list[BuildDiagnostic] = []

    def add(severity: str, code: str, message: str, path: str) -> None:
        diagnostics.append(BuildDiagnostic(
            severity=severity, code=code, message=message, path=path
        ))

    for field in profile.required_workflow_fields:
        if field not in workflow:
            add(
                "error",
                "WORKFLOW_REQUIRED_FIELD",
                "Required workflow field is missing",
                f"/{field}",
            )

    if "active" in workflow and workflow["active"] is not False:
        add("error", "WORKFLOW_ACTIVE", "Workflow must be inactive", "/active")

    for field in ("settings", "pinData"):
        if field in workflow:
            _check_secret_material(workflow[field], f"/{field}", add)

    settings = workflow.get("settings")
    if (
        isinstance(settings, Mapping)
        and settings.get("executionOrder") != "v1"
    ):
        add(
            "error",
            "WORKFLOW_EXECUTION_ORDER_INVALID",
            "Workflow settings.executionOrder must be 'v1'",
            "/settings/executionOrder",
        )

    nodes = workflow.get("nodes")
    if not isinstance(nodes, list):
        add("error", "WORKFLOW_NODES_INVALID", "Workflow nodes must be a list", "/nodes")
        nodes = []

    connections = workflow.get("connections")
    if not isinstance(connections, Mapping):
        add(
            "error",
            "WORKFLOW_CONNECTIONS_INVALID",
            "Workflow connections must be a mapping",
            "/connections",
        )
        connections = {}

    node_names: set[str] = set()
    node_ids: set[str] = set()
    for index, node in enumerate(nodes):
        node_path = f"/nodes/{index}"
        if not isinstance(node, Mapping):
            add("error", "NODE_INVALID", "Node must be a mapping", node_path)
            continue

        for field in ("id", "name", "type", "typeVersion"):
            if field not in node:
                add(
                    "error",
                    "NODE_REQUIRED_FIELD",
                    "Required node field is missing",
                    f"{node_path}/{field}",
                )

        node_id = node.get("id")
        if isinstance(node_id, str):
            if node_id in node_ids:
                add("error", "NODE_DUPLICATE_ID", "Node ID must be unique", node_path)
            node_ids.add(node_id)

        node_name = node.get("name")
        if isinstance(node_name, str):
            if node_name in node_names:
                add("error", "NODE_DUPLICATE_NAME", "Node name must be unique", node_path)
            node_names.add(node_name)

        if "credentials" in node:
            add(
                "error",
                "NODE_CREDENTIALS_PROHIBITED",
                "Node credentials are prohibited",
                f"{node_path}/credentials",
            )

        _check_secret_material(node, node_path, add)
        _check_runtime_resource_ids(node.get("parameters"), f"{node_path}/parameters", add)

        node_type = node.get("type")
        if not isinstance(node_type, str):
            continue
        if profile.artifact_mode == "review" and node_type not in profile.known_node_versions:
            add("error", "NODE_TYPE_PROHIBITED", "Node type is prohibited", f"{node_path}/type")
            continue
        if node_type in profile.prohibited_node_types:
            add("error", "NODE_TYPE_PROHIBITED", "Node type is prohibited", f"{node_path}/type")
        elif node_type not in profile.known_node_versions:
            add(
                "warning",
                "NODE_TYPE_UNKNOWN",
                "Node type is not in the runtime profile",
                f"{node_path}/type",
            )
        elif (
            isinstance(node.get("typeVersion"), bool)
            or not isinstance(node.get("typeVersion"), (int, float))
            or node["typeVersion"] not in profile.known_node_versions[node_type]
        ):
            add(
                "error",
                "NODE_VERSION_INCOMPATIBLE",
                "Node type version is incompatible with the runtime profile",
                f"{node_path}/typeVersion",
            )

        for rule in profile.prohibited_operations:
            if rule.node_type != node_type:
                continue
            value, path = _mapping_path(node, rule.parameter_path, node_path)
            if value in rule.prohibited_values:
                add("error", "OPERATION_PROHIBITED", "Node operation is prohibited", path)

    for source, output_groups in connections.items():
        source_path = f"/connections/{_pointer_part(source)}"
        if source not in node_names:
            add(
                "error",
                "CONNECTION_UNKNOWN_SOURCE",
                "Connection source does not exist",
                source_path,
            )
        if not isinstance(output_groups, Mapping):
            add("error", "CONNECTION_INVALID", "Connection outputs must be a mapping", source_path)
            continue
        for group, outputs in output_groups.items():
            group_path = f"{source_path}/{_pointer_part(group)}"
            if not isinstance(outputs, list):
                add("error", "CONNECTION_INVALID", "Connection output must be a list", group_path)
                continue
            for output_index, targets in enumerate(outputs):
                output_path = f"{group_path}/{output_index}"
                if not isinstance(targets, list):
                    add(
                        "error",
                        "CONNECTION_INVALID",
                        "Connection targets must be a list",
                        output_path,
                    )
                    continue
                for target_index, target in enumerate(targets):
                    target_path = f"{output_path}/{target_index}"
                    if not isinstance(target, Mapping):
                        add(
                            "error",
                            "CONNECTION_INVALID",
                            "Connection target must be a mapping",
                            target_path,
                        )
                    elif target.get("node") not in node_names:
                        add(
                            "error",
                            "CONNECTION_UNKNOWN_TARGET",
                            "Connection target does not exist",
                            f"{target_path}/node",
                        )

    return diagnostics


def _check_runtime_resource_ids(value, path: str, add) -> None:
    if isinstance(value, Mapping):
        for key, nested in value.items():
            nested_path = f"{path}/{_pointer_part(key)}"
            normalized = "".join(character for character in str(key).lower() if character.isalnum())
            empty_locator = (
                isinstance(nested, Mapping)
                and nested.get("value") in (None, "")
                and set(nested) <= {"__rl", "mode", "value"}
            )
            if (
                normalized.endswith("id")
                and normalized not in {"fieldid", "nodeid", "actionid"}
                and nested not in (None, "", [], {})
                and not empty_locator
                and not is_field_reference(nested)
            ):
                add(
                    "error",
                    "RUNTIME_RESOURCE_ID_PROHIBITED",
                    "Runtime resource IDs are prohibited",
                    nested_path,
                )
            _check_runtime_resource_ids(nested, nested_path, add)
    elif isinstance(value, list):
        for index, nested in enumerate(value):
            _check_runtime_resource_ids(nested, f"{path}/{index}", add)


def _check_secret_material(value: Any, path: str, add: Any) -> None:
    if isinstance(value, Mapping):
        for key, nested_value in value.items():
            key_path = f"{path}/{_pointer_part(key)}"
            normalized_key = "".join(
                character for character in str(key).lower() if character.isalnum()
            )
            if any(part in normalized_key for part in _SECRET_KEY_PARTS):
                if key != "credentials":
                    add(
                        "error",
                        "SECRET_MATERIAL_PROHIBITED",
                        "Secret material is prohibited",
                        key_path,
                    )
                continue
            _check_secret_material(nested_value, key_path, add)
    elif isinstance(value, list):
        for index, nested_value in enumerate(value):
            _check_secret_material(nested_value, f"{path}/{index}", add)
    else:
        try:
            reject_secret_payload(value)
        except ValueError:
            add("error", "SECRET_MATERIAL_PROHIBITED", "Secret material is prohibited", path)


def _mapping_path(value: Mapping[str, Any], dotted_path: str, root_path: str) -> tuple[Any, str]:
    current: Any = value
    path = root_path
    for part in dotted_path.split("."):
        path = f"{path}/{_pointer_part(part)}"
        if not isinstance(current, Mapping) or part not in current:
            return None, path
        current = current[part]
    return current, path


def _pointer_part(value: Any) -> str:
    return str(value).replace("~", "~0").replace("/", "~1")
