"""Opt-in read-only checks against the installed n8n Docker runtime."""

import json
import os

import pytest

from teachonce_ai.adapters.local_n8n_mcp import LocalN8nMcpClient

pytestmark = pytest.mark.skipif(
    os.environ.get("TEACHONCE_DOCKER_SMOKE") != "1",
    reason="Set TEACHONCE_DOCKER_SMOKE=1 to test the local n8n container",
)


def test_real_schema_snapshot_and_validation():
    with LocalN8nMcpClient() as client:
        snapshot = client.catalog
        assert snapshot.runtime_version == "2.38.7" and snapshot.node_count > 0
        assert len(snapshot.catalog_hash) == 64
        definition = client.get_node_definition("n8n-nodes-base.set")
        assert 1 in definition.versions and 3.5 in definition.versions
        props = definition.version_properties["3.5"]
        assert any(p.get("type") == "assignmentCollection" for p in props)
        node = {"name": "Set", "type": definition.node_type, "typeVersion": 3.5,
                "parameters": {"assignments": {"assignments": [
                    {"id": "field_1", "name": "count", "type": "number", "value": 5}
                ]}}}
        assert client.validate_node(json.dumps(node)).valid
        node["parameters"]["assignments"]["assignments"][0]["value"] = "wrong"
        assert not client.validate_node(json.dumps(node)).valid
        assert client.check_expressions('{"value":5}').valid
        assert not client.check_expressions('{"value":"={{ $json.value.toUpperCase() }}"}').valid
        assert not client.validate_workflow(json.dumps({
            "nodes": [{"name": []}], "connections": {},
        })).valid
        assert client.catalog == snapshot
