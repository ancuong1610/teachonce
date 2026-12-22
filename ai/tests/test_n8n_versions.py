import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from teachonce_ai import n8n_versions
from teachonce_ai.adapters.local_n8n_catalog import LocalN8nCatalog
from teachonce_ai.contracts.n8n_mcp import NodeCatalog
from teachonce_ai.contracts.runtime_profile import TargetRuntimeProfile
from teachonce_ai.runtime import LocalN8nCliRuntime, import_profile

NODES = [{
    "name": "n8n-nodes-base.noOp", "version": 1, "displayName": "No Operation",
    "description": "x", "group": ["transform"], "properties": [],
}]


class Runner:
    def __init__(self, version):
        self.version = version
        self.commands = []

    def __call__(self, command):
        if command[-1] == "--version":
            return {"returncode": 0, "stdout": f"{self.version}\n", "stderr": ""}
        self.commands.append(command)
        if command[:2] == ["docker", "cp"]:
            Path(command[3]).write_text(json.dumps(NODES), encoding="utf-8")
        return {"returncode": 0, "stdout": "", "stderr": ""}


def test_supported_versions_are_defined_once():
    assert n8n_versions.SUPPORTED_N8N_VERSIONS == ("2.36.7", "2.38.7")
    assert n8n_versions.is_supported_n8n_version("2.36.7")
    assert not n8n_versions.is_supported_n8n_version("2.37.0")
    assert not n8n_versions.is_supported_n8n_version(None)


@pytest.mark.parametrize("version", n8n_versions.SUPPORTED_N8N_VERSIONS)
def test_catalog_records_the_version_read_from_the_container(version):
    catalog = LocalN8nCatalog(Runner(version))
    assert catalog.catalog.runtime_version == version
    assert catalog.metadata_version == f"n8n-{version}-mcp-server-0.2.0"


def test_catalog_refuses_an_unsupported_container_version():
    with pytest.raises(RuntimeError):
        LocalN8nCatalog(Runner("2.37.0"))


def test_node_catalog_contract_accepts_only_supported_versions():
    assert NodeCatalog(runtimeVersion="2.36.7", catalogHash="a", nodeCount=0)
    with pytest.raises(ValidationError):
        NodeCatalog(runtimeVersion="2.37.0", catalogHash="a", nodeCount=0)


def test_import_profile_per_version_and_contract_check():
    profile = import_profile("2.36.7")
    assert profile.runtime_version == "2.36.7"
    assert profile.metadata_version == "n8n-2.36.7-mcp-server-0.1.0"
    payload = profile.model_dump(by_alias=True, mode="json")
    payload["runtimeVersion"] = "2.37.0"
    with pytest.raises(ValidationError):
        TargetRuntimeProfile.model_validate(payload)


def test_draft_profile_for_one_version_is_refused_on_another_container():
    runner = Runner("2.36.7")
    workflow = {
        "name": "w", "active": False, "pinData": {}, "nodeGroups": [], "connections": {},
        "settings": {"executionOrder": "v1"},
        "nodes": [{"id": "m", "name": "Manual Trigger", "type": "n8n-nodes-base.manualTrigger",
                   "typeVersion": 1, "position": [0, 0], "parameters": {}}],
    }
    from teachonce_ai.contracts.build_result import N8nWorkflowCandidate
    result = LocalN8nCliRuntime(runner).import_inactive(
        N8nWorkflowCandidate.model_validate(workflow), import_profile("2.38.7")
    )
    assert result.imported is False
    assert [d.code for d in result.diagnostics] == ["RUNTIME_VERSION_MISMATCH"]
