import json
import os
import subprocess
import tempfile
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from .contracts.build_result import BuildDiagnostic, N8nWorkflowCandidate
from .contracts.common import reject_secret_payload
from .contracts.runtime_profile import TargetRuntimeProfile
from .minimal_checker import check_workflow
from .n8n_versions import DEFAULT_N8N_VERSION, mcp_metadata_version, profile_id_prefix


@dataclass(frozen=True)
class RuntimeImportResult:
    imported: bool
    diagnostics: list[BuildDiagnostic]


class N8nImportRuntimePort(Protocol):
    def import_inactive(
        self, workflow: N8nWorkflowCandidate, profile: TargetRuntimeProfile
    ) -> RuntimeImportResult: ...


CommandRunner = Callable[[list[str]], Any]

def import_profile(version: str) -> TargetRuntimeProfile:
    return TargetRuntimeProfile.model_validate({
        "schemaVersion": "2.0.0",
        "profileId": f"{profile_id_prefix(version)}-policy-v1",
        "profileVersion": "1.0.0",
        "runtime": "n8n",
        "runtimeVersion": version,
        "knownNodeVersions": {
            "n8n-nodes-base.manualTrigger": [1],
            "n8n-nodes-base.noOp": [1],
        },
        "supportedCredentialTypes": [],
        "requiredWorkflowFields": [
            "name", "nodes", "active", "pinData", "settings", "nodeGroups", "connections"
        ],
        "prohibitedNodeTypes": [
            "n8n-nodes-base.code",
            "n8n-nodes-base.executeCommand",
            "n8n-nodes-base.httpRequest",
            "n8n-nodes-base.googleSheets",
            "n8n-nodes-base.gmail",
            "n8n-nodes-base.slack",
            "n8n-nodes-base.dataTable",
            "n8n-nodes-base.executeWorkflow",
            "n8n-nodes-base.webhook",
        ],
        "prohibitedOperations": [],
        "prohibitedPolicyVersion": "1.0.0",
        "metadataVersion": mcp_metadata_version(version, "0.1.0"),
    })


_IMPORT_PROFILE = import_profile(DEFAULT_N8N_VERSION)


_DEFAULT_CONTAINER = "n8n"
_CONTAINER_ENV = "TEACHONCE_N8N_CONTAINER"


class LocalN8nCliRuntime:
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

    def import_inactive(
        self, workflow: N8nWorkflowCandidate, profile: TargetRuntimeProfile = _IMPORT_PROFILE
    ) -> RuntimeImportResult:
        reject_secret_payload(workflow)
        workflow_data = workflow.model_dump(mode="json", by_alias=True, exclude_none=False)
        diagnostics = check_workflow(workflow_data, profile)
        if any(diagnostic.severity == "error" for diagnostic in diagnostics):
            return RuntimeImportResult(False, diagnostics)

        version = self._command(["docker", "exec", self._container, "n8n", "--version"])
        if version is None:
            return RuntimeImportResult(
                False, [_error("RUNTIME_VERSION_CHECK_FAILED", "Docker unavailable")]
            )
        if version[0] != 0:
            return RuntimeImportResult(False, [_error("RUNTIME_VERSION_CHECK_FAILED", version[2])])
        if version[1].strip() != profile.runtime_version:
            return RuntimeImportResult(
                False,
                [_error("RUNTIME_VERSION_MISMATCH", version[1].strip())],
            )

        host_path: str | None = None
        container_path = f"/tmp/teachonce-{uuid.uuid4().hex}.json"
        workflow_data.setdefault("id", f"teachonce-{uuid.uuid4().hex}")
        imported = False
        diagnostics = []
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", suffix=".json", delete=False
            ) as artifact:
                json.dump(workflow_data, artifact, sort_keys=True, separators=(",", ":"))
                host_path = artifact.name

            copy = self._command(["docker", "cp", host_path, f"{self._container}:{container_path}"])
            if copy is None or copy[0] != 0:
                diagnostics.append(_error("RUNTIME_COPY_FAILED", _stderr(copy)))
            else:
                ownership = self._command(
                    [
                        "docker",
                        "exec",
                        "--user",
                        "root",
                        self._container,
                        "chown",
                        "node:node",
                        container_path,
                    ]
                )
                if ownership is None or ownership[0] != 0:
                    diagnostics.append(_error("RUNTIME_OWNERSHIP_FAILED", _stderr(ownership)))
                else:
                    imported_result = self._command(
                        [
                            "docker",
                            "exec",
                            self._container,
                            "n8n",
                            "import:workflow",
                            f"--input={container_path}",
                        ]
                    )
                    if imported_result is None or imported_result[0] != 0:
                        diagnostics.append(
                            _error("RUNTIME_IMPORT_FAILED", _stderr(imported_result))
                        )
                    else:
                        imported = True
        except (OSError, TypeError, ValueError) as error:
            diagnostics.append(_error("RUNTIME_ARTIFACT_WRITE_FAILED", str(error)))
        finally:
            if host_path is not None:
                os.unlink(host_path)
                cleanup = self._command(
                    [
                        "docker",
                        "exec",
                        "--user",
                        "root",
                        self._container,
                        "rm",
                        "-f",
                        container_path,
                    ]
                )
                if cleanup is None or cleanup[0] != 0:
                    diagnostics.append(_warning("RUNTIME_CLEANUP_FAILED", _stderr(cleanup)))

        return RuntimeImportResult(imported, diagnostics)

    def _command(self, command: list[str]) -> tuple[int, str, str] | None:
        try:
            result = self._runner(command)
        except OSError:
            return None
        if isinstance(result, Mapping):
            return result["returncode"], result.get("stdout", ""), result.get("stderr", "")
        return result.returncode, result.stdout, result.stderr


def _run_command(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, check=False, text=True)


def _error(code: str, message: str) -> BuildDiagnostic:
    return BuildDiagnostic(severity="error", code=code, message=message or code)


def _warning(code: str, message: str) -> BuildDiagnostic:
    return BuildDiagnostic(severity="warning", code=code, message=message or code)


def _stderr(result: tuple[int, str, str] | None) -> str:
    return "Docker unavailable" if result is None else result[2]
