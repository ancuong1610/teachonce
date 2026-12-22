import hashlib
import json
import os
import subprocess
import tempfile
from collections.abc import Callable, Mapping
from typing import Any
from uuid import uuid4

from teachonce_ai.contracts.common import reject_secret_payload
from teachonce_ai.contracts.n8n_mcp import NodeCatalog, NodeDefinition
from teachonce_ai.n8n_versions import is_supported_n8n_version, mcp_metadata_version
from teachonce_ai.ports import ExpressionCheckResult, NodeValidationResult, WorkflowValidationResult

from .n8n_parameter_validation import expressions, validate_parameters

CommandRunner = Callable[[list[str]], Any]
_DEFAULT_CONTAINER = "n8n"
_CONTAINER_ENV = "TEACHONCE_N8N_CONTAINER"
_SECRET_NAMES = {
    "secret", "credential", "credentials", "credentialid", "n8ncredentialid",
    "password", "token", "apikey", "privatekey", "authorization",
}


class LocalN8nCatalog:
    def __init__(
        self,
        runner: CommandRunner | None = None,
        *,
        container: str | None = None,
    ) -> None:
        self._runner = runner or _run_command
        self._container = (
            container.strip()
            if isinstance(container, str) and container.strip()
            else os.environ.get(_CONTAINER_ENV, "").strip() or _DEFAULT_CONTAINER
        )
        self._nodes: dict[str, NodeDefinition] = {}
        self._search_text: dict[str, str] = {}
        self._runtime_version = ""
        self._catalog: NodeCatalog | None = None
        self.refresh()

    @property
    def metadata_version(self) -> str:
        return mcp_metadata_version(self._runtime_version, "0.2.0")

    @property
    def runtime_version(self) -> str:
        return self._runtime_version

    @property
    def catalog(self) -> NodeCatalog:
        return self._catalog.model_copy(deep=True)

    def refresh(self) -> NodeCatalog:
        runtime = self._command(["docker", "exec", self._container, "n8n", "--version"])
        runtime_version = runtime[1].strip() if runtime is not None and runtime[0] == 0 else ""
        if not is_supported_n8n_version(runtime_version):
            raise RuntimeError("Local n8n runtime version is unavailable or unsupported")
        host_path = None
        export_path = f"/tmp/teachonce-nodes-{uuid4().hex}.json"
        try:
            self._check([
                "docker",
                "exec",
                self._container,
                "n8n",
                "export:nodes",
                f"--output={export_path}",
            ])
            with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as export_file:
                host_path = export_file.name
            self._check(["docker", "cp", f"{self._container}:{export_path}", host_path])
            with open(host_path, encoding="utf-8") as exported_file:
                exported_nodes = json.load(exported_file)
        finally:
            if host_path is not None:
                os.unlink(host_path)
            self._command([
                "docker",
                "exec",
                "--user",
                "root",
                self._container,
                "rm",
                "-f",
                export_path,
            ])

        if not isinstance(exported_nodes, list):
            raise ValueError("n8n node export must be a list")

        nodes = {}
        search_text = {}
        version_nodes = {}
        for exported_node in exported_nodes:
            node = NodeDefinition.model_validate({
                "nodeType": exported_node["name"],
                "versions": exported_node["version"]
                if isinstance(exported_node["version"], list)
                else [exported_node["version"]],
                "displayName": exported_node["displayName"],
                "group": exported_node["group"],
                "properties": _safe_properties(exported_node["properties"]),
            })
            node.version_properties = {str(version): node.properties for version in node.versions}
            for version in node.versions:
                version_nodes[node.node_type, version] = node
            if node.node_type in nodes:
                previous = nodes[node.node_type]
                node = node.model_copy(update={
                    "versions": sorted(set(previous.versions + node.versions)),
                    "version_properties": {
                        **previous.version_properties, **node.version_properties,
                    },
                })
            nodes[node.node_type] = node
            search_text[node.node_type] = " ".join(
                [
                    node.node_type,
                    node.display_name,
                    exported_node.get("description", ""),
                    *node.group,
                ]
            ).casefold()

        canonical_metadata = sorted(exported_nodes, key=lambda node: node["name"])
        catalog_hash = hashlib.sha256(
            json.dumps(canonical_metadata, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        self._nodes, self._search_text, self._version_nodes = nodes, search_text, version_nodes
        self._catalog = NodeCatalog(
            runtimeVersion=runtime_version, catalogHash=catalog_hash, nodeCount=len(nodes)
        )
        self._runtime_version = runtime_version
        return self._catalog

    def search_nodes(self, query: str) -> list[NodeDefinition]:
        query = query.casefold()
        return [
            node for node_type, node in self._nodes.items() if query in self._search_text[node_type]
        ]

    def get_node_definition(self, node_type: str) -> NodeDefinition:
        if node_type not in self._nodes:
            raise ValueError("Unknown node type")
        return self._nodes[node_type].model_copy(deep=True)

    def validate_node(self, node_json: str) -> NodeValidationResult:
        try:
            candidate = json.loads(node_json)
        except json.JSONDecodeError:
            return _node_result(["Invalid node JSON"])
        if not isinstance(candidate, dict):
            return _node_result(["Node must be an object"])
        try:
            reject_secret_payload(candidate)
        except ValueError:
            return _node_result(["Secret-shaped node payload is not allowed"])

        node_type = candidate.get("type")
        if not isinstance(node_type, str) or node_type not in self._nodes:
            return _node_result(["Unknown node type"])
        version = candidate.get("typeVersion")
        if type(version) not in (int, float) or version not in self._nodes[node_type].versions:
            return _node_result(["Unavailable node version"])
        node = self._version_nodes[node_type, version]

        parameters = candidate.get("parameters", {})
        if not isinstance(parameters, dict):
            return _node_result(["Node parameters must be an object"])
        try:
            errors = validate_parameters(node.properties, parameters, version)
        except (ValueError, TypeError, KeyError):
            errors = ["Parameter schema cannot be validated locally"]
        if expressions(parameters):
            errors.append("Expressions cannot be verified without the n8n expression runtime")
        return _node_result(errors)

    def validate_workflow(self, workflow_json: str) -> WorkflowValidationResult:
        try:
            workflow = json.loads(workflow_json)
        except json.JSONDecodeError:
            return _workflow_result(["Invalid workflow JSON"], 0, 0)
        if not isinstance(workflow, dict) or not isinstance(workflow.get("nodes"), list):
            return _workflow_result(["Workflow nodes must be a list"], 0, 0)

        nodes = workflow["nodes"]
        node_names = set()
        errors = []
        trigger_count = 0
        for node in nodes:
            if not isinstance(node, dict):
                errors.append("Node must be an object")
                continue
            name = node.get("name")
            if not isinstance(name, str) or not name or name in node_names:
                errors.append("Node names must be non-empty unique strings")
            else:
                node_names.add(name)
            result = self.validate_node(json.dumps(node))
            errors.extend(result.errors)
            node_type = node.get("type")
            definition = self._nodes.get(node_type) if isinstance(node_type, str) else None
            if definition is not None and "trigger" in definition.group:
                trigger_count += 1

        connections = workflow.get("connections", {})
        if not isinstance(connections, dict):
            errors.append("Workflow connections must be an object")
        else:
            for source, outputs in connections.items():
                if source not in node_names:
                    errors.append(f"Unknown connection source: {source}")
                try:
                    targets = _connection_targets(outputs)
                except ValueError:
                    errors.append("Invalid connection structure")
                    continue
                for target in targets:
                    if target not in node_names:
                        errors.append(f"Unknown connection target: {target}")
        return _workflow_result(errors, len(nodes), trigger_count)

    def check_expressions(self, candidate_json: str) -> ExpressionCheckResult:
        try:
            candidate = json.loads(candidate_json)
            found = expressions(candidate)
            issues = ["Expression runtime validation unavailable"] if found else []
        except ValueError:
            found, issues = [], ["Invalid candidate JSON"]
        return ExpressionCheckResult(
            valid=not issues, expressionCount=len(found), expressions=[], issues=issues,
            summary="Static expression scan; expressions are never evaluated",
        )

    def _check(self, command: list[str]) -> None:
        result = self._command(command)
        if result is None or result[0] != 0:
            raise RuntimeError("Docker unavailable" if result is None else result[2])

    def _command(self, command: list[str]) -> tuple[int, str, str] | None:
        try:
            result = self._runner(command)
        except OSError:
            return None
        if isinstance(result, Mapping):
            return result["returncode"], result.get("stdout", ""), result.get("stderr", "")
        return result.returncode, result.stdout, result.stderr


def _connection_targets(value: Any) -> list[str]:
    if not isinstance(value, dict):
        raise ValueError("Invalid connections")
    targets = []
    for kind, outputs in value.items():
        if not isinstance(outputs, list):
            raise ValueError("Invalid outputs")
        for edges in outputs:
            if not isinstance(edges, list):
                raise ValueError("Invalid edges")
            for edge in edges:
                if not isinstance(edge, dict) or not isinstance(edge.get("node"), str):
                    raise ValueError("Invalid target")
                if (edge.get("type") != kind or type(edge.get("index")) is not int
                        or edge["index"] < 0):
                    raise ValueError("Invalid edge type or index")
                targets.append(edge["node"])
    return targets


def _safe_metadata(value: Any) -> Any:
    if isinstance(value, list):
        sanitized = [_safe_metadata(item) for item in value]
        return [item for item in sanitized if item is not None]
    if not isinstance(value, dict):
        try:
            return reject_secret_payload(value)
        except ValueError:
            return None
    name = value.get("name")
    if isinstance(name, str) and _is_secret_name(name):
        return None
    sanitized = {
        key: _safe_metadata(nested)
        for key, nested in value.items()
        if not _is_secret_name(key)
    }
    try:
        return reject_secret_payload(sanitized)
    except ValueError:
        return None


def _safe_properties(properties: Any) -> list[dict[str, Any]]:
    if not isinstance(properties, list):
        raise ValueError("Missing property schema")
    return _safe_metadata(properties)


def _is_secret_name(value: str) -> bool:
    normalized = "".join(character for character in value.lower() if character.isalnum())
    return any(normalized.endswith(secret_name) for secret_name in _SECRET_NAMES)


def _node_result(errors: list[str]) -> NodeValidationResult:
    return NodeValidationResult(
        valid=not errors,
        errors=errors,
        warnings=[],
        summary="Node is valid" if not errors else "Node is invalid",
    )


def _workflow_result(
    errors: list[str], node_count: int, trigger_count: int
) -> WorkflowValidationResult:
    return WorkflowValidationResult(
        valid=not errors,
        errors=errors,
        warnings=[],
        nodeCount=node_count,
        triggerCount=trigger_count,
        summary="Workflow is valid" if not errors else "Workflow is invalid",
    )


def _run_command(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, check=False, text=True, timeout=60)
