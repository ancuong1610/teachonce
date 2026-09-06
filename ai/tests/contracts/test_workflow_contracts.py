import sys
from copy import deepcopy

import pytest
from pydantic import ValidationError

from teachonce_ai.contracts.workflow_ir import WorkflowIR


def valid_ir() -> dict:
    return {
        "irVersion": "1.0.0",
        "workflowId": "wf_001",
        "revision": 1,
        "status": "confirmed",
        "name": "Import daily report",
        "goal": "Append unique rows to the Orders sheet",
        "trigger": {
            "capability": "gmail.email_received",
            "connectionRef": "conn_gmail_test",
            "config": {"filter": "from:reports@example.com has:attachment filename:csv"},
        },
        "steps": [
            {
                "stepId": "step_001",
                "capability": "gmail.get_attachment",
                "dependsOn": [],
                "config": {"selection": "first_csv"},
                "inputMapping": {},
                "evidenceActionIds": ["act_004"],
            },
            {
                "stepId": "step_002",
                "capability": "approval.request",
                "dependsOn": ["step_001"],
                "config": {"preview": True},
                "inputMapping": {},
                "evidenceActionIds": [],
            },
            {
                "stepId": "step_003",
                "capability": "google_sheets.append_rows",
                "dependsOn": ["step_002"],
                "connectionRef": "conn_sheets_test",
                "config": {"spreadsheetRef": "sheet_daily_orders", "sheetName": "Orders"},
                "inputMapping": {"rows": "$step_001.rows"},
                "evidenceActionIds": ["act_014"],
            },
        ],
        "errorPolicy": {"default": "stop_and_notify_owner"},
        "source": {
            "packetId": "pkt_001",
            "draftId": "draft_001",
            "confirmedQuestionIds": ["q_001"],
        },
    }


def test_accepts_write_after_approval():
    assert WorkflowIR.model_validate(valid_ir()).status == "confirmed"


def test_accepts_chain_deeper_than_python_recursion_limit():
    payload = valid_ir()
    depth = sys.getrecursionlimit() + 100
    payload["steps"] = [
        {
            "stepId": f"step_{index}",
            "capability": (
                "approval.request"
                if index == 0
                else "google_sheets.append_rows"
                if index == depth - 1
                else "table.parse"
            ),
            "dependsOn": [] if index == 0 else [f"step_{index - 1}"],
            "connectionRef": "conn_sheets_test" if index == depth - 1 else None,
            "config": {},
            "inputMapping": {},
            "evidenceActionIds": [],
        }
        for index in range(depth)
    ]
    payload["steps"].reverse()
    assert len(WorkflowIR.model_validate(payload).steps) == depth


def test_accepts_converging_dag():
    payload = valid_ir()
    steps = [
        {
            "stepId": "approval",
            "capability": "approval.request",
            "dependsOn": [],
            "config": {},
            "inputMapping": {},
            "evidenceActionIds": [],
        }
    ]
    previous = ["approval"]
    for layer in range(16):
        current = [f"layer_{layer}_left", f"layer_{layer}_right"]
        steps.extend(
            {
                "stepId": step_id,
                "capability": "table.parse",
                "dependsOn": previous,
                "config": {},
                "inputMapping": {},
                "evidenceActionIds": [],
            }
            for step_id in current
        )
        previous = current
    steps.append({
        "stepId": "write",
        "capability": "google_sheets.append_rows",
        "dependsOn": previous,
        "connectionRef": "conn_sheets_test",
        "config": {},
        "inputMapping": {},
        "evidenceActionIds": [],
    })
    payload["steps"] = steps
    assert WorkflowIR.model_validate(payload).steps[-1].step_id == "write"


def test_step_array_order_does_not_define_dependencies():
    payload = valid_ir()
    payload["steps"].reverse()
    workflow = WorkflowIR.model_validate(payload)
    assert workflow.steps[0].step_id == "step_003"


def test_accepts_write_with_indirect_approval_ancestor():
    payload = valid_ir()
    payload["steps"].insert(2, {
        "stepId": "step_between",
        "capability": "table.parse",
        "dependsOn": ["step_002"],
        "config": {},
        "inputMapping": {},
        "evidenceActionIds": [],
    })
    payload["steps"][3]["dependsOn"] = ["step_between"]
    assert WorkflowIR.model_validate(payload).steps[3].step_id == "step_003"


def test_accepts_explicit_null_step_connection_reference():
    payload = deepcopy(valid_ir())
    payload["steps"][0]["connectionRef"] = None
    assert WorkflowIR.model_validate(payload).steps[0].connection_ref is None


def test_rejects_unknown_dependency():
    payload = deepcopy(valid_ir())
    payload["steps"][2]["dependsOn"] = ["step_missing"]
    with pytest.raises(ValidationError, match="unknown dependency"):
        WorkflowIR.model_validate(payload)


def test_rejects_write_without_approval_ancestor():
    payload = deepcopy(valid_ir())
    payload["steps"][2]["dependsOn"] = ["step_001"]
    with pytest.raises(ValidationError, match="approval ancestor"):
        WorkflowIR.model_validate(payload)


def test_rejects_n8n_credential_id():
    payload = deepcopy(valid_ir())
    payload["trigger"]["connectionRef"] = "n8n-credential-id:42"
    with pytest.raises(ValidationError, match="logical connection reference"):
        WorkflowIR.model_validate(payload)


@pytest.mark.parametrize("connection_ref", ["conn_", "conn_bad.ref", "conn_bad ref"])
@pytest.mark.parametrize("location", ["trigger", "step"])
def test_rejects_malformed_logical_connection_reference(connection_ref, location):
    payload = deepcopy(valid_ir())
    target = payload["trigger"] if location == "trigger" else payload["steps"][2]
    target["connectionRef"] = connection_ref
    with pytest.raises(ValidationError, match="logical connection reference"):
        WorkflowIR.model_validate(payload)


@pytest.mark.parametrize("location", ["trigger", "step_config", "input_mapping"])
def test_rejects_secret_shaped_workflow_payload(location):
    payload = deepcopy(valid_ir())
    if location == "trigger":
        payload["trigger"]["config"] = {"nested": {"accessToken": "secret-value"}}
    elif location == "step_config":
        payload["steps"][0]["config"] = {"nested": {"password": "secret-value"}}
    else:
        payload["steps"][0]["inputMapping"] = {"file": "Bearer abcdefghijklmnop"}
    with pytest.raises(ValidationError, match="secret-shaped payload content"):
        WorkflowIR.model_validate(payload)


def test_rejects_duplicate_step_id():
    payload = deepcopy(valid_ir())
    payload["steps"][1]["stepId"] = "step_001"
    with pytest.raises(ValidationError, match="duplicate stepId"):
        WorkflowIR.model_validate(payload)


def test_rejects_workflow_cycle():
    payload = deepcopy(valid_ir())
    payload["steps"][0]["dependsOn"] = ["step_003"]
    with pytest.raises(ValidationError, match="workflow graph contains cycle"):
        WorkflowIR.model_validate(payload)


def test_rejects_unconfirmed_workflow():
    payload = deepcopy(valid_ir())
    payload["status"] = "draft"
    with pytest.raises(ValidationError, match="must be confirmed"):
        WorkflowIR.model_validate(payload)
