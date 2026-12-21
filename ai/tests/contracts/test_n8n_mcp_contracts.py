import pytest
from pydantic import ValidationError

from teachonce_ai.contracts import McpValidationResult, NodeCatalog, NodeDefinition


def test_node_catalog_requires_local_runtime_metadata():
    with pytest.raises(ValidationError, match="runtimeVersion"):
        NodeCatalog.model_validate({"runtimeVersion": "2.38"})


def test_node_definition_rejects_secret_shaped_metadata():
    with pytest.raises(ValidationError, match="secret-shaped"):
        NodeDefinition.model_validate({"nodeType": "x", "parameters": {"token": "x"}})


def test_contracts_accept_exported_node_metadata_and_validation_results():
    node = NodeDefinition.model_validate({
        "nodeType": "n8n-nodes-base.noOp",
        "versions": [1],
        "displayName": "No Operation",
        "group": ["transform"],
        "properties": [{"displayName": "Keep"}],
    })
    catalog = NodeCatalog.model_validate({
        "runtimeVersion": "2.38.7",
        "catalogHash": "a" * 64,
        "nodeCount": 1,
    })
    result = McpValidationResult.model_validate({
        "valid": True,
        "errors": [],
        "warnings": [],
        "summary": "Node is valid",
    })

    assert node.node_type == "n8n-nodes-base.noOp"
    assert catalog.runtime_version == "2.38.7"
    assert result.valid is True
