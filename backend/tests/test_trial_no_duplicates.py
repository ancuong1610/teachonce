import pytest

from app import trial_runner as t

DOC = {"__rl": True, "mode": "id", "value": "sheet1"}
TAB = {"__rl": True, "mode": "name", "value": "Invoices"}


def _workflow():
    credentials = {"googleSheetsOAuth2Api": {"id": "s1", "name": "Sheets"}}
    append = {"resource": "sheet", "operation": "append", "documentId": DOC, "sheetName": TAB,
              "columns": {"mappingMode": "autoMapInputData", "value": {}},
              "options": {"handlingExtraData": "error", "cellFormat": "RAW"}}

    def link(name):
        return {"main": [[{"node": name, "type": "main", "index": 0}]]}

    return {
        "nodes": [
            {"name": "Start", "type": "n8n-nodes-base.manualTrigger", "parameters": {}},
            {"name": "Pick", "type": "n8n-nodes-base.set",
             "parameters": {"assignments": {"assignments": [{"name": "From"}, {"name": "Subject"}]}}},
            {"name": "Append", "type": "n8n-nodes-base.googleSheets", "typeVersion": 4.5,
             "credentials": credentials, "parameters": append},
        ],
        "connections": {"Start": link("Pick"), "Pick": link("Append")},
    }


def _prepared():
    return t.prepare_trial_workflow(_workflow(), workflow_id=t.trial_workflow_id())


def _check(workflow):
    t.validate_trial_workflow(
        workflow, spreadsheet="sheets", expected_spreadsheet_id="sheet1",
        expected_sheet_name="Invoices", expected_sheets_credential_id="s1",
    )


def test_trial_reads_the_sheet_and_filters_before_appending():
    workflow = _prepared()
    links = {k: [(x["node"], x["index"]) for x in v["main"][0]]
             for k, v in workflow["connections"].items()}
    assert links["Pick"] == [(t.TRIAL_SKIP_NODE, 0), (t.TRIAL_READ_NODE, 0)]
    assert links[t.TRIAL_READ_NODE] == [(t.TRIAL_SKIP_NODE, 1)]
    assert links[t.TRIAL_SKIP_NODE] == [("Append", 0)]
    _check(workflow)


def test_a_changed_filter_is_refused():
    workflow = _prepared()
    workflow["nodes"][-1]["parameters"]["joinMode"] = "keepEverything"
    with pytest.raises(t.TrialSafetyError):
        _check(workflow)


def _with_amount():
    workflow = _workflow()
    workflow["nodes"][1]["parameters"]["assignments"]["assignments"].append({"name": "Amount"})
    workflow["nodes"][2]["parameters"]["options"] = {"handlingExtraData": "insertInNewColumn", "cellFormat": "RAW"}
    return t.prepare_trial_workflow(workflow, workflow_id=t.trial_workflow_id())


def test_amount_does_not_identify_a_row_and_an_old_header_gets_it():
    workflow = _with_amount()
    assert workflow["nodes"][-1]["parameters"]["fieldsToMatchString"] == "From, Subject"
    _check(workflow)


def test_headers_are_only_added_when_amount_is_written():
    workflow = _prepared()
    workflow["nodes"][2]["parameters"]["options"]["handlingExtraData"] = "insertInNewColumn"
    with pytest.raises(t.TrialSafetyError):
        _check(workflow)
