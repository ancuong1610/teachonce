from copy import deepcopy

import pytest

from teachonce_ai.contracts.runtime_profile import TargetRuntimeProfile
from teachonce_ai.minimal_checker import check_workflow

PROFILE_PAYLOAD = {
    "schemaVersion": "2.0.0",
    "profileId": "n8n-2-38-7-policy-v1",
    "profileVersion": "1.0.0",
    "runtime": "n8n",
    "runtimeVersion": "2.38.7",
    "knownNodeVersions": {
        "n8n-nodes-base.manualTrigger": [1],
        "n8n-nodes-base.noOp": [1],
    },
    "supportedCredentialTypes": [],
    "requiredWorkflowFields": [
        "name",
        "nodes",
        "active",
        "pinData",
        "settings",
        "nodeGroups",
        "connections",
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
    "prohibitedOperations": [
        {
            "ruleId": "set_keep_only",
            "nodeType": "n8n-nodes-base.set",
            "parameterPath": "parameters.keepOnly",
            "prohibitedValues": [True],
        }
    ],
    "prohibitedPolicyVersion": "1.0.0",
    "metadataVersion": "n8n-2.38.7-mcp-server-0.1.0",
}


@pytest.fixture
def profile():
    return TargetRuntimeProfile.model_validate(PROFILE_PAYLOAD)


@pytest.fixture
def workflow():
    return {
        "name": "Manual trigger draft",
        "nodes": [
            {
                "id": "manual_1",
                "name": "Manual Trigger",
                "type": "n8n-nodes-base.manualTrigger",
                "typeVersion": 1,
                "position": [0, 0],
                "parameters": {},
            },
            {
                "id": "noop_1",
                "name": "No Operation",
                "type": "n8n-nodes-base.noOp",
                "typeVersion": 1,
                "position": [200, 0],
                "parameters": {},
            },
        ],
        "active": False,
        "pinData": {},
        "settings": {"executionOrder": "v1"},
        "nodeGroups": [],
        "connections": {
            "Manual Trigger": {
                "main": [[{"node": "No Operation", "type": "main", "index": 0}]]
            }
        },
    }


def codes(diagnostics):
    return [diagnostic.code for diagnostic in diagnostics]


def test_reports_missing_required_root_field(profile, workflow):
    del workflow["settings"]

    diagnostics = check_workflow(workflow, profile)

    assert [(item.code, item.path) for item in diagnostics] == [
        ("WORKFLOW_REQUIRED_FIELD", "/settings")
    ]


def test_rejects_active_workflow(profile, workflow):
    workflow["active"] = True

    diagnostics = check_workflow(workflow, profile)

    assert ("WORKFLOW_ACTIVE", "/active") in [(item.code, item.path) for item in diagnostics]


@pytest.mark.parametrize("parameter", ["documentId", "messageId", "workspace_id"])
def test_rejects_static_runtime_resource_id(profile, workflow, parameter):
    workflow["nodes"][1]["parameters"] = {parameter: "resource_123"}

    diagnostics = check_workflow(workflow, profile)

    assert ("RUNTIME_RESOURCE_ID_PROHIBITED", f"/nodes/1/parameters/{parameter}") in [
        (item.code, item.path) for item in diagnostics
    ]


def test_allows_field_mapping_identifiers(profile, workflow):
    workflow["nodes"][1]["parameters"] = {
        "fieldsUi": {"fieldValues": [{"fieldId": "Vendor", "fieldValue": "name"}]}
    }

    diagnostics = check_workflow(workflow, profile)

    assert "RUNTIME_RESOURCE_ID_PROHIBITED" not in codes(diagnostics)


def test_allows_empty_resource_locator(profile, workflow):
    workflow["nodes"][1]["parameters"] = {
        "documentId": {"__rl": True, "mode": "list", "value": ""}
    }

    diagnostics = check_workflow(workflow, profile)

    assert "RUNTIME_RESOURCE_ID_PROHIBITED" not in codes(diagnostics)


@pytest.mark.parametrize(
    ("field", "value", "code", "path"),
    [
        ("nodes", {}, "WORKFLOW_NODES_INVALID", "/nodes"),
        ("connections", [], "WORKFLOW_CONNECTIONS_INVALID", "/connections"),
    ],
)
def test_rejects_malformed_graph_roots(profile, workflow, field, value, code, path):
    workflow[field] = value

    diagnostics = check_workflow(workflow, profile)

    assert (code, path) in [(item.code, item.path) for item in diagnostics]


@pytest.mark.parametrize(
    ("field", "value", "code"),
    [
        ("id", "manual_1", "NODE_DUPLICATE_ID"),
        ("name", "Manual Trigger", "NODE_DUPLICATE_NAME"),
    ],
)
def test_rejects_duplicate_node_identity(profile, workflow, field, value, code):
    duplicate = deepcopy(workflow["nodes"][1])
    duplicate[field] = value
    workflow["nodes"].append(duplicate)

    diagnostics = check_workflow(workflow, profile)

    assert (code, "/nodes/2") in [(item.code, item.path) for item in diagnostics]


@pytest.mark.parametrize("field", ["id", "name", "type", "typeVersion"])
def test_rejects_node_missing_required_identity_or_type_field(profile, workflow, field):
    del workflow["nodes"][1][field]

    diagnostics = check_workflow(workflow, profile)

    assert ("NODE_REQUIRED_FIELD", f"/nodes/1/{field}") in [
        (item.code, item.path) for item in diagnostics
    ]


@pytest.mark.parametrize(
    ("mutation", "code", "path"),
    [
        (
            lambda value: value.update({"Unknown": {"custom": []}}),
            "CONNECTION_UNKNOWN_SOURCE",
            "/connections/Unknown",
        ),
        (
            lambda value: value["Manual Trigger"]["custom"].append(
                [{"node": "Unknown", "type": "main", "index": 0}]
            ),
            "CONNECTION_UNKNOWN_TARGET",
            "/connections/Manual Trigger/custom/0/0/node",
        ),
    ],
)
def test_rejects_unknown_connection_nodes(profile, workflow, mutation, code, path):
    workflow["connections"]["Manual Trigger"]["custom"] = []
    mutation(workflow["connections"])

    diagnostics = check_workflow(workflow, profile)

    assert (code, path) in [(item.code, item.path) for item in diagnostics]


@pytest.mark.parametrize(
    ("mutation", "code", "path"),
    [
        (
            lambda value: value["nodes"][0].update(
                {"credentials": {"gmailOAuth2": {"id": "1"}}}
            ),
            "NODE_CREDENTIALS_PROHIBITED",
            "/nodes/0/credentials",
        ),
        (
            lambda value: value["nodes"][0]["parameters"].update(
                {"apiKey": "sk-abcdefghijklmnopqrstuvwxyz"}
            ),
            "SECRET_MATERIAL_PROHIBITED",
            "/nodes/0/parameters/apiKey",
        ),
    ],
)
def test_rejects_credentials_and_secret_material(profile, workflow, mutation, code, path):
    mutation(workflow)

    diagnostics = check_workflow(workflow, profile)

    assert (code, path) in [(item.code, item.path) for item in diagnostics]


@pytest.mark.parametrize(
    ("field", "value", "path"),
    [
        ("parameters", {"value": "sk-abcdefghijklmnopqrstuvwxyz"}, "/nodes/0/parameters/value"),
        ("settings", {"value": "sk-abcdefghijklmnopqrstuvwxyz"}, "/settings/value"),
        ("pinData", {"value": "sk-abcdefghijklmnopqrstuvwxyz"}, "/pinData/value"),
    ],
)
def test_rejects_secret_shaped_scalar_material(profile, workflow, field, value, path):
    if field == "parameters":
        workflow["nodes"][0][field] = value
    else:
        workflow[field] = value

    diagnostics = check_workflow(workflow, profile)

    assert ("SECRET_MATERIAL_PROHIBITED", path) in [
        (item.code, item.path) for item in diagnostics
    ]


def test_rejects_prohibited_node_and_operation(profile, workflow):
    workflow["nodes"][1].update({
        "type": "n8n-nodes-base.code",
        "parameters": {"keepOnly": True},
    })
    workflow["nodes"].append({
        "id": "set_1",
        "name": "Set values",
        "type": "n8n-nodes-base.set",
        "typeVersion": 3.5,
        "position": [400, 0],
        "parameters": {"keepOnly": True},
    })

    diagnostics = check_workflow(workflow, profile)

    assert ("NODE_TYPE_PROHIBITED", "/nodes/1/type") in [
        (item.code, item.path) for item in diagnostics
    ]
    assert ("OPERATION_PROHIBITED", "/nodes/2/parameters/keepOnly") in [
        (item.code, item.path) for item in diagnostics
    ]


def test_rejects_incompatible_known_node_version(profile, workflow):
    workflow["nodes"][0]["typeVersion"] = 2

    diagnostics = check_workflow(workflow, profile)

    assert ("NODE_VERSION_INCOMPATIBLE", "/nodes/0/typeVersion") in [
        (item.code, item.path) for item in diagnostics
    ]


def test_rejects_boolean_known_node_version(profile, workflow):
    workflow["nodes"][0]["typeVersion"] = True

    diagnostics = check_workflow(workflow, profile)

    assert ("NODE_VERSION_INCOMPATIBLE", "/nodes/0/typeVersion") in [
        (item.code, item.path) for item in diagnostics
    ]


def test_warns_for_unknown_node_type(profile, workflow):
    workflow["nodes"][1]["type"] = "n8n-nodes-base.unknown"

    diagnostics = check_workflow(workflow, profile)

    assert [(item.severity, item.code, item.path) for item in diagnostics] == [
        ("warning", "NODE_TYPE_UNKNOWN", "/nodes/1/type")
    ]


def test_accepts_inactive_manual_trigger_to_no_operation_graph(profile, workflow):
    diagnostics = check_workflow(workflow, profile)

    assert diagnostics == []


@pytest.mark.parametrize("settings", [{}, {"executionOrder": "v0"}])
def test_rejects_missing_or_wrong_execution_order(profile, workflow, settings):
    workflow["settings"] = settings

    diagnostics = check_workflow(workflow, profile)

    assert [(item.code, item.path) for item in diagnostics] == [
        ("WORKFLOW_EXECUTION_ORDER_INVALID", "/settings/executionOrder")
    ]
