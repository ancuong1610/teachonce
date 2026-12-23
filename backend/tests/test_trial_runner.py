import copy
import json
import logging
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from gridfs.errors import NoFile
from pymongo import ReturnDocument

from app import ai_provider, trial_runner
from app.core.config import settings
from app.draft_provider import TrialNotConfiguredError
from app.drafts import TRIAL_NOT_CONFIGURED_CODE, TRIAL_NOT_CONFIGURED_MESSAGE
from app.main import app


class FakeDraftsCollection:
    def __init__(self):
        self._lock = threading.Lock()
        self._docs: dict[str, dict] = {}

    def insert_one(self, doc: dict):
        with self._lock:
            self._docs[doc["draftId"]] = copy.deepcopy(doc)

    def find_one(self, query: dict):
        with self._lock:
            doc = self._docs.get(query.get("draftId"))
            if doc is None or not all(doc.get(k) == v for k, v in query.items()):
                return None
            return copy.deepcopy(doc)

    def find_one_and_update(
        self,
        query: dict,
        update: dict,
        return_document=ReturnDocument.BEFORE,
    ):
        with self._lock:
            doc = self._docs.get(query.get("draftId"))
            if doc is None or not all(doc.get(k) == v for k, v in query.items()):
                return None
            before = copy.deepcopy(doc)
            for key, value in update.get("$set", {}).items():
                doc[key] = copy.deepcopy(value)
            for key, delta in update.get("$inc", {}).items():
                doc[key] = doc.get(key, 0) + delta
            after = copy.deepcopy(doc)
            return after if return_document == ReturnDocument.AFTER else before


class FakeRecordings:
    def __init__(self, items: dict[str, bytes]):
        self._items = items

    def get(self, key: str):
        if key not in self._items:
            raise NoFile()
        result = Mock()
        result.read.return_value = self._items[key]
        return result


RECORDING_ID = "d" * 32
TRIAL_SETTINGS = {
    "trial_container_name": "teachonce-trial-n8n",
    "trial_gmail_credential_id": "cred-gmail-SECRETID-123",
    "trial_excel_credential_id": "cred-excel-SECRETID-456",
    "trial_workbook_id": "wb-TEST-SECRETID-789",
    "trial_worksheet_id": "ws-TEST-SECRETID-012",
    "trial_label_id": "Label_SECRETID_999",
    "trial_timeout_seconds": 30,
}


def _make_approved_session() -> dict:
    return {
        "id": "rec_trial_test",
        "version": "1.0",
        "workflowName": "Copy invoice emails to Excel",
        "href": "https://mail.google.com/",
        "startedAt": 1000,
        "endedAt": 3000,
        "privacy": {
            "maskAllInputs": True,
            "maskTextClass": "rr-mask",
            "blockClass": "rr-block",
            "ignoreClass": "rr-ignore",
            "collectFonts": False,
        },
        "phases": [{"id": "first", "at": 999, "title": "Check inbox"}],
        "events": [
            {"type": 4, "timestamp": 1100, "data": {"href": "https://mail.google.com/"}},
            {"type": 4, "timestamp": 1200, "data": {"href": "https://excel.cloud.microsoft/"}},
        ],
        "captures": [],
        "review": {
            "approved": True,
            "allowedForAI": True,
            "taskDescription": "Copy invoice emails from Acme into Excel with sender, subject and date, and email a summary",
            "reviewedAt": 3200,
        },
    }


def _load_ai_test_helpers():
    pytest.importorskip("teachonce_ai")
    ai_tests_dir = str(Path(__file__).resolve().parents[2] / "ai" / "tests")
    if ai_tests_dir not in sys.path:
        sys.path.insert(0, ai_tests_dir)
    from intent_helpers import DESCRIBED, FakeIntentModel
    from test_gmail_to_excel_e2e import ExcelReviewMcp

    return DESCRIBED, FakeIntentModel, ExcelReviewMcp


SUMMARY_ADDRESS = "owner@example.com"


def _ready_intent(base_intent: dict) -> dict:
    """The model only suggests; the user answers search, columns and address later."""
    intent = copy.deepcopy(base_intent)
    intent["summaryEmailTo"] = None
    return intent


def _summary_answers(questions, address: str = SUMMARY_ADDRESS) -> list[dict]:
    assert sorted(q["id"].split("_", 2)[2] for q in questions) == [
        "columns", "query", "summary_email",
    ]
    values = {
        "query": "from:acme subject:invoice",
        "columns": ["From", "Subject", "Received date"],
        "summary_email": address,
    }
    return [{"questionId": q["id"], "value": values[q["id"].split("_", 2)[2]]} for q in questions]


def _answer_summary_via_api(client, draft_id: str) -> dict:
    draft = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert draft["status"] == "needs_answers"
    resp = client.post(
        f"/api/v1/drafts/{draft_id}/answers",
        json={"revision": draft["revision"], "answers": _summary_answers(draft["questions"])},
    )
    assert resp.status_code == 202
    return client.get(f"/api/v1/drafts/{draft_id}").json()


def _ready_state_via_provider(provider, packet, draft_id: str):
    """create_draft, then answer the summary question like a user; returns the ready result."""
    draft_res = provider.create_draft(packet, draft_id=draft_id)
    questions = [{"id": q.id} for q in draft_res.questions]
    return provider.answer_questions(
        draft_res.state, _summary_answers(questions), packet=packet,
    )


def _valid_trial_workflow(workbook_id: str = "wb-TEST-SECRETID-789") -> dict:
    return {
        "id": trial_runner.trial_workflow_id("draft_1"),
        "name": "TeachOnce trial 2026-12-21 10:00",
        "active": False,
        "settings": {
            "executionOrder": "v1",
            **trial_runner.TRIAL_NO_SAVE_SETTINGS,
            "timezone": "Europe/Berlin",
        },
        "nodes": [
            {
                "name": "Manual Trigger",
                "type": "n8n-nodes-base.manualTrigger",
                "typeVersion": 1,
                "parameters": {},
            },
            {
                "name": "Search Gmail",
                "type": "n8n-nodes-base.gmail",
                "typeVersion": 2.2,
                "parameters": {
                    "resource": "message",
                    "operation": "getAll",
                    "returnAll": False,
                    "limit": 5,
                },
            },
            {
                "name": "Append Excel",
                "type": "n8n-nodes-base.microsoftExcel",
                "typeVersion": 2.2,
                "parameters": {
                    "resource": "worksheet",
                    "operation": "append",
                    "workbook": {"__rl": True, "mode": "id", "value": workbook_id},
                    "worksheet": {"__rl": True, "mode": "id", "value": "ws-1"},
                },
            },
            {
                "name": "Mark Handled",
                "type": "n8n-nodes-base.gmail",
                "typeVersion": 2.2,
                "disabled": True,
                "parameters": {"resource": "message", "operation": "addLabels", "labelIds": ["Label_1"]},
            },
            {
                "name": "Send Summary",
                "type": "n8n-nodes-base.gmail",
                "typeVersion": 2.2,
                "disabled": True,
                "parameters": {"resource": "message", "operation": "send", "sendTo": "a@example.com"},
            },
        ],
        "connections": {},
    }


def _configure_trial_settings(monkeypatch, overrides: dict | None = None):
    values = {**TRIAL_SETTINGS, **(overrides or {})}
    for key, value in values.items():
        monkeypatch.setattr(settings, key, value)


def _export_response(workflow: dict) -> dict:
    return {"returncode": 0, "stdout": json.dumps([workflow]), "stderr": ""}


class FakeDockerRunner:
    def __init__(
        self,
        execute_response: dict | Exception,
        *,
        import_response: dict | None = None,
    ):
        self.commands: list[list[str]] = []
        self.captured_workflows: list[dict] = []
        self.captured_host_paths: list[Path] = []
        self._execute_response = execute_response
        self._import_response = (
            import_response
            if import_response is not None
            else {"returncode": 0, "stdout": "Successfully imported 1 workflow.\n", "stderr": ""}
        )

    def __call__(self, command: list[str], *, timeout: int = 120):
        self.commands.append(command)
        if command[:2] == ["docker", "cp"]:
            host_path = Path(command[2])
            self.captured_host_paths.append(host_path)
            self.captured_workflows.append(json.loads(host_path.read_text(encoding="utf-8")))
            return {"returncode": 0, "stdout": "", "stderr": ""}
        if "import:workflow" in command:
            return self._import_response
        if "export:workflow" in command:
            return _export_response(self.captured_workflows[-1])
        if "execute" in command:
            if isinstance(self._execute_response, Exception):
                raise self._execute_response
            return self._execute_response
        return {"returncode": 0, "stdout": "", "stderr": ""}


def _workflow_with_credential_refs() -> dict:
    workflow = _valid_trial_workflow()
    workflow["nodes"][1]["credentials"] = {
        "gmailOAuth2": {"id": "expected-gmail", "name": "Gmail account"},
    }
    workflow["nodes"][2]["credentials"] = {
        "microsoftExcelOAuth2Api": {"id": "expected-excel", "name": "Microsoft Excel account"},
    }
    return workflow


@pytest.mark.parametrize(
    "change_export",
    [
        pytest.param(lambda wf: wf.update(active=True), id="active"),
        pytest.param(lambda wf: wf.update(activeVersionId="published"), id="published"),
        pytest.param(lambda wf: wf.update(id="other-workflow"), id="wrong-workflow"),
        pytest.param(
            lambda wf: wf["nodes"][1]["credentials"]["gmailOAuth2"].update(id="matched-by-name"),
            id="repaired-gmail-id",
        ),
        pytest.param(
            lambda wf: wf["nodes"][2]["credentials"]["microsoftExcelOAuth2Api"].update(
                id="matched-by-name"
            ),
            id="repaired-excel-id",
        ),
        pytest.param(
            lambda wf: wf["nodes"][1]["credentials"].update(
                otherType=wf["nodes"][1]["credentials"].pop("gmailOAuth2")
            ),
            id="credential-type",
        ),
        pytest.param(
            lambda wf: wf["nodes"][2]["parameters"]["worksheet"].update(value="other-sheet"),
            id="worksheet",
        ),
        pytest.param(
            lambda wf: wf["nodes"][4]["parameters"].update(sendTo="other@example.com"),
            id="recipient",
        ),
        pytest.param(lambda wf: wf["nodes"][3].update(disabled=1), id="changed-disabled-flag"),
        pytest.param(lambda wf: wf["settings"].update(errorWorkflow="other"), id="settings"),
        pytest.param(lambda wf: wf.update(connections={"unexpected": {}}), id="connections"),
        pytest.param(lambda wf: wf.update(pinData={"unexpected": [{}]}), id="pinned-data"),
    ],
)
def test_shared_runner_blocks_execution_when_import_rewrites_workflow(change_export):
    workflow = _workflow_with_credential_refs()
    underlying_runner = FakeDockerRunner({"returncode": 0})

    def runner(command, *, timeout):
        response = underlying_runner(command, timeout=timeout)
        if "export:workflow" in command:
            actual = copy.deepcopy(underlying_runner.captured_workflows[-1])
            change_export(actual)
            return _export_response(actual)
        return response

    result = trial_runner.execute_workflow_in_container(
        workflow, container="n8n-test", workflow_id=workflow["id"], timeout_seconds=30, runner=runner
    )

    assert result == trial_runner.DockerExecutionResult(stage="import", status="failed")
    assert not any("execute" in cmd for cmd in underlying_runner.commands)
    export_command = next(cmd for cmd in underlying_runner.commands if "export:workflow" in cmd)
    assert export_command[-2:] == ["export:workflow", f"--id={workflow['id']}"]
    assert underlying_runner.commands[-1][-2:] == [
        export_command[-3].removesuffix(".export"), export_command[-3]
    ]


@pytest.mark.parametrize("export_result", [
    {"returncode": 0, "stdout": "private text that is not JSON"},
    {"returncode": 0, "stdout": "[]"},
    {"returncode": 1, "stderr": "private error text"},
    subprocess.TimeoutExpired(cmd=["docker"], timeout=30),
])
def test_shared_runner_blocks_execution_when_export_fails(export_result):
    workflow = _workflow_with_credential_refs()
    underlying_runner = FakeDockerRunner({"returncode": 0})

    def runner(command, *, timeout):
        response = underlying_runner(command, timeout=timeout)
        if "export:workflow" not in command:
            return response
        if isinstance(export_result, Exception):
            raise export_result
        return export_result

    result = trial_runner.execute_workflow_in_container(
        workflow, container="n8n-test", workflow_id=workflow["id"], timeout_seconds=30, runner=runner
    )

    assert result == trial_runner.DockerExecutionResult(stage="import", status="failed")
    assert not any("execute" in cmd for cmd in underlying_runner.commands)
    assert "rm" in underlying_runner.commands[-1]


def test_shared_runner_allows_n8n_metadata_and_credential_display_name_update():
    workflow = _workflow_with_credential_refs()
    workflow["nodes"][0]["typeVersion"] = 1.0
    underlying_runner = FakeDockerRunner({"returncode": 0})

    def runner(command, *, timeout):
        response = underlying_runner(command, timeout=timeout)
        if "export:workflow" in command:
            actual = copy.deepcopy(underlying_runner.captured_workflows[-1])
            actual.update(versionId="new", activeVersionId=None, staticData=None, pinData={})
            actual["nodes"][0].update(id="assigned-by-n8n", typeVersion=1)
            actual["nodes"][1]["credentials"]["gmailOAuth2"]["name"] = "Updated name"
            return _export_response(actual)
        return response

    result = trial_runner.execute_workflow_in_container(
        workflow, container="n8n-test", workflow_id=workflow["id"], timeout_seconds=30, runner=runner
    )

    assert result == trial_runner.DockerExecutionResult(stage="execute", status="ok", returncode=0)


@pytest.mark.parametrize(
    ("mutator", "expected_code"),
    [
        (lambda wf: wf.__setitem__("active", True), "workflow_active"),
        (
            lambda wf: wf["nodes"].__setitem__(
                0, {"name": "Gmail Trigger", "type": "n8n-nodes-base.gmailTrigger", "parameters": {}}
            ),
            "disallowed_node_type",
        ),
        (
            lambda wf: wf["nodes"].pop(0),
            "non_manual_trigger",
        ),
        (lambda wf: wf["nodes"][1]["parameters"].__setitem__("limit", 50), "gmail_limit_not_capped"),
        (lambda wf: wf["nodes"][1]["parameters"].__setitem__("returnAll", True), "gmail_return_all_enabled"),
        (lambda wf: wf["nodes"][1]["parameters"].pop("returnAll", None), "gmail_return_all_enabled"),
        (lambda wf: wf["nodes"][1]["parameters"].__setitem__("returnAll", "false"), "gmail_return_all_enabled"),
        (lambda wf: wf["nodes"][1].__setitem__("continueOnFail", True), "continue_on_fail_enabled"),
        (lambda wf: wf["nodes"][2].__setitem__("continueOnFail", "true"), "continue_on_fail_enabled"),
        (lambda wf: wf["nodes"][1].__setitem__("onError", "continueRegularOutput"), "disallowed_on_error"),
        (lambda wf: wf["nodes"][2].__setitem__("onError", "continueErrorOutput"), "disallowed_on_error"),
        (lambda wf: wf["nodes"][3].__setitem__("disabled", False), "side_effect_node_enabled"),
        (lambda wf: wf["nodes"][4].pop("disabled", None), "side_effect_node_enabled"),
        (
            lambda wf: wf["nodes"][2]["parameters"]["workbook"].__setitem__("value", "wrong-wb"),
            "workbook_mismatch",
        ),
        (
            lambda wf: wf["nodes"].append(
                {
                    "name": "Delete Gmail",
                    "type": "n8n-nodes-base.gmail",
                    "typeVersion": 2.2,
                    "parameters": {"resource": "message", "operation": "delete"},
                }
            ),
            "disallowed_gmail_operation",
        ),
        (
            lambda wf: wf["nodes"].append(
                {
                    "name": "Label Op",
                    "type": "n8n-nodes-base.gmail",
                    "typeVersion": 2.2,
                    "parameters": {"resource": "label", "operation": "getAll"},
                }
            ),
            "disallowed_gmail_operation",
        ),
        (
            lambda wf: wf["nodes"][2]["parameters"].__setitem__("operation", "clear"),
            "disallowed_excel_operation",
        ),
        (
            lambda wf: wf["nodes"][2]["parameters"]["worksheet"].__setitem__("value", "wrong-ws"),
            "worksheet_mismatch",
        ),
        (
            lambda wf: wf["nodes"][1].__setitem__(
                "credentials", {"gmailOAuth2": {"id": "other-cred"}}
            ),
            "disallowed_credential",
        ),
        (
            lambda wf: wf["nodes"][1].__setitem__(
                "credentials", {"httpBasicAuth": {"id": "cred-gmail-SECRETID-123"}}
            ),
            "disallowed_credential",
        ),
        (
            lambda wf: wf["nodes"].append(
                {"name": "Shell", "type": "n8n-nodes-base.executeCommand", "parameters": {}}
            ),
            "disallowed_node_type",
        ),
    ],
)
def test_validate_trial_workflow_refuses_every_unsafe_mutation(mutator, expected_code):
    wf = _valid_trial_workflow()
    mutator(wf)
    with pytest.raises(trial_runner.TrialSafetyError) as exc_info:
        trial_runner.validate_trial_workflow(
            wf,
            expected_workbook_id="wb-TEST-SECRETID-789",
            expected_worksheet_id="ws-1",
            expected_gmail_credential_id="cred-gmail-SECRETID-123",
            expected_excel_credential_id="cred-excel-SECRETID-456",
        )
    assert exc_info.value.code == expected_code


def test_prepare_trial_workflow_does_not_mutate_original():
    original = _valid_trial_workflow()
    original["nodes"][1]["parameters"]["returnAll"] = True
    original["nodes"][1]["parameters"]["limit"] = 50
    original["nodes"][3]["disabled"] = False
    original["nodes"][4]["disabled"] = False
    snapshot = copy.deepcopy(original)

    prepared = trial_runner.prepare_trial_workflow(
        original,
        workflow_id=trial_runner.trial_workflow_id("draft_keep_clean"),
    )

    assert original == snapshot
    assert prepared["nodes"][1]["parameters"]["returnAll"] is False
    assert prepared["nodes"][1]["parameters"]["limit"] == 5
    assert prepared["nodes"][3]["disabled"] is True
    assert prepared["nodes"][4]["disabled"] is True
    assert trial_runner.WORKFLOW_ID_PATTERN.fullmatch(prepared["id"])


def test_missing_trial_settings_raises_and_restores_draft(monkeypatch):
    INTENT, FakeIntentModel, ExcelReviewMcp = _load_ai_test_helpers()
    from teachonce_ai import drafting

    collection = FakeDraftsCollection()
    recs = FakeRecordings({RECORDING_ID: json.dumps(_make_approved_session()).encode()})
    monkeypatch.setattr("app.drafts.drafts_collection", lambda: collection)
    monkeypatch.setattr("app.drafts.recordings", lambda: recs)
    monkeypatch.setattr(settings, "draft_provider", "ai")
    monkeypatch.setattr(ai_provider, "_cached_deps", {})
    _configure_trial_settings(monkeypatch, {"trial_workbook_id": ""})

    model = FakeIntentModel(_ready_intent(INTENT))
    deps = replace(drafting.load_drafting_dependencies("gmail-to-excel", model=model), mcp=ExcelReviewMcp())
    monkeypatch.setattr(drafting, "load_drafting_dependencies", lambda task="gmail-to-excel": deps)

    client = TestClient(app)
    draft_id = client.post("/api/v1/drafts", json={"recordingId": RECORDING_ID}).json()["draftId"]
    ready = _answer_summary_via_api(client, draft_id)
    assert ready["status"] == "ready"

    provider = ai_provider.AiDraftProvider(dependencies=deps)
    with pytest.raises(TrialNotConfiguredError):
        provider.run_trial(collection.find_one({"draftId": draft_id})["state"], confirmation={"confirmed": True})

    trial_resp = client.post(
        f"/api/v1/drafts/{draft_id}/trial",
        json={"revision": ready["revision"], "confirmed": True},
    )
    assert trial_resp.status_code == 202
    after = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert after["status"] == "ready"
    assert after["error"] == {
        "code": TRIAL_NOT_CONFIGURED_CODE,
        "message": TRIAL_NOT_CONFIGURED_MESSAGE,
    }


def _setup_ai_ready_draft(monkeypatch, runner: FakeDockerRunner):
    INTENT, FakeIntentModel, ExcelReviewMcp = _load_ai_test_helpers()
    from teachonce_ai import drafting

    collection = FakeDraftsCollection()
    recs = FakeRecordings({RECORDING_ID: json.dumps(_make_approved_session()).encode()})
    monkeypatch.setattr("app.drafts.drafts_collection", lambda: collection)
    monkeypatch.setattr("app.drafts.recordings", lambda: recs)
    monkeypatch.setattr(settings, "draft_provider", "ai")
    monkeypatch.setattr(ai_provider, "_cached_deps", {})
    _configure_trial_settings(monkeypatch)

    model = FakeIntentModel(_ready_intent(INTENT))
    deps = replace(drafting.load_drafting_dependencies("gmail-to-excel", model=model), mcp=ExcelReviewMcp())
    monkeypatch.setattr(drafting, "load_drafting_dependencies", lambda task="gmail-to-excel": deps)
    monkeypatch.setattr(
        "app.drafts.get_draft_provider",
        lambda: ai_provider.AiDraftProvider(dependencies=deps, trial_runner=runner),
    )

    client = TestClient(app)
    draft_id = client.post("/api/v1/drafts", json={"recordingId": RECORDING_ID}).json()["draftId"]
    ready = _answer_summary_via_api(client, draft_id)
    assert ready["status"] == "ready"
    return client, collection, draft_id, ready


def _assert_no_leaks(text: str, extra_secrets: tuple[str, ...] = ()):
    for secret in (
        *TRIAL_SETTINGS.values(),
        *extra_secrets,
    ):
        if isinstance(secret, str) and len(secret) > 4:
            assert secret not in text


def test_trial_success_with_rows_and_cleanup(monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    captured_workflows: list[dict] = []
    captured_host_paths: list[Path] = []
    commands: list[list[str]] = []

    def dynamic_runner(command: list[str], *, timeout: int = 120):
        commands.append(command)
        if command[:2] == ["docker", "cp"]:
            host_path = Path(command[2])
            captured_host_paths.append(host_path)
            captured_workflows.append(json.loads(host_path.read_text(encoding="utf-8")))
            return {"returncode": 0, "stdout": "", "stderr": ""}
        if "import:workflow" in command:
            return {"returncode": 0, "stdout": "Successfully imported 1 workflow.\n", "stderr": ""}
        if "export:workflow" in command:
            return _export_response(captured_workflows[-1])
        if "execute" in command:
            wf = captured_workflows[0]
            gmail_name = next(
                n["name"]
                for n in wf["nodes"]
                if n["type"] == "n8n-nodes-base.gmail" and n["parameters"].get("operation") == "getAll"
            )
            excel_name = next(
                n["name"]
                for n in wf["nodes"]
                if n["type"] == "n8n-nodes-base.microsoftExcel"
            )
            execute_stdout = json.dumps(
                {
                    "finished": True,
                    "status": "success",
                    "data": {
                        "resultData": {
                            "runData": {
                                gmail_name: [
                                    {
                                        "executionStatus": "success",
                                        "data": {"main": [[{"json": {"id": "m1"}}, {"json": {"id": "m2"}}]]},
                                    }
                                ],
                                excel_name: [
                                    {
                                        "executionStatus": "success",
                                        "data": {"main": [[{"json": {"row": 1}}, {"json": {"row": 2}}]]},
                                    }
                                ],
                            }
                        }
                    },
                }
            )
            return {"returncode": 0, "stdout": execute_stdout, "stderr": ""}
        return {"returncode": 0, "stdout": "", "stderr": ""}

    client, collection, draft_id, ready = _setup_ai_ready_draft(monkeypatch, dynamic_runner)
    original_state = copy.deepcopy(collection.find_one({"draftId": draft_id})["state"])

    resp = client.post(
        f"/api/v1/drafts/{draft_id}/trial",
        json={"revision": ready["revision"], "confirmed": True},
    )
    assert resp.status_code == 202
    tested = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert tested["status"] == "tested"
    assert tested["trialResult"]["status"] == "succeeded"
    assert tested["trialResult"]["rowsWritten"] == 2

    # Verify workflow hardened just before import
    assert len(captured_workflows) == 1
    wf = captured_workflows[0]
    assert wf["active"] is False
    assert trial_runner.WORKFLOW_ID_PATTERN.fullmatch(wf["id"])
    for node in wf["nodes"]:
        params = node.get("parameters") or {}
        if node.get("type") == "n8n-nodes-base.gmail" and params.get("operation") == "getAll":
            assert params["returnAll"] is False
            assert params["limit"] == 5
        if node.get("type") == "n8n-nodes-base.gmail" and params.get("operation") in ("addLabels", "send"):
            assert node["disabled"] is True

    # Verify broker port, --rawOutput, container-side timeout, cleanup on host and container
    imp_cmd = next(c for c in commands if "import:workflow" in c)
    assert "timeout" in imp_cmd
    exec_cmd = next(c for c in commands if "execute" in c)
    assert trial_runner.TRIAL_RUNNERS_BROKER_PORT == "5690"
    env_idx = exec_cmd.index(f"N8N_RUNNERS_BROKER_PORT={trial_runner.TRIAL_RUNNERS_BROKER_PORT}")
    assert exec_cmd[env_idx - 1] == "-e"
    assert env_idx < exec_cmd.index("teachonce-trial-n8n")
    assert "--rawOutput" in exec_cmd
    timeout_idx = exec_cmd.index("timeout")
    assert exec_cmd[timeout_idx + 1] == "-k"
    assert int(exec_cmd[timeout_idx + 3]) < settings.trial_timeout_seconds
    assert not captured_host_paths[0].exists()
    assert commands[-1][:7] == ["docker", "exec", "--user", "root", "teachonce-trial-n8n", "rm", "-f"]

    # Verify disabled steps reported as skipped with exact message
    skipped = [s for s in tested["trialResult"]["steps"] if s["status"] == "skipped"]
    assert len(skipped) == 2
    assert all(s["summary"] == "Happens after you approve." for s in skipped)

    # Stored approved draft state was not mutated
    assert collection.find_one({"draftId": draft_id})["state"] == original_state
    _assert_no_leaks(json.dumps(tested))
    _assert_no_leaks(caplog.text)


def test_trial_no_matching_emails(monkeypatch):
    def run_with_dynamic_names(command: list[str], *, timeout: int = 120):
        runner.commands.append(command)
        if command[:2] == ["docker", "cp"]:
            host_path = Path(command[2])
            runner.captured_workflows.append(json.loads(host_path.read_text(encoding="utf-8")))
            return {"returncode": 0, "stdout": "", "stderr": ""}
        if "import:workflow" in command:
            return {"returncode": 0, "stdout": "Successfully imported 1 workflow.\n", "stderr": ""}
        if "export:workflow" in command:
            return _export_response(runner.captured_workflows[-1])
        if "execute" in command:
            wf = runner.captured_workflows[0]
            gmail_name = next(
                n["name"]
                for n in wf["nodes"]
                if n["type"] == "n8n-nodes-base.gmail" and n["parameters"].get("operation") == "getAll"
            )
            payload = {
                "finished": True,
                "status": "success",
                "data": {
                    "resultData": {
                        "runData": {
                            gmail_name: [
                                {"executionStatus": "success", "data": {"main": [[]]}}
                            ]
                        }
                    }
                },
            }
            return {"returncode": 0, "stdout": json.dumps(payload), "stderr": ""}
        return {"returncode": 0, "stdout": "", "stderr": ""}

    runner = FakeDockerRunner({"returncode": 0, "stdout": "", "stderr": ""})
    INTENT, FakeIntentModel, ExcelReviewMcp = _load_ai_test_helpers()
    from teachonce_ai import drafting

    _configure_trial_settings(monkeypatch)
    model = FakeIntentModel(_ready_intent(INTENT))
    deps = replace(drafting.load_drafting_dependencies("gmail-to-excel", model=model), mcp=ExcelReviewMcp())
    provider = ai_provider.AiDraftProvider(dependencies=deps, trial_runner=run_with_dynamic_names)
    from app.packet import build_packet
    from app.recordings import RecordedSession

    packet = build_packet(RecordedSession.model_validate(_make_approved_session()), RECORDING_ID)
    draft_res = _ready_state_via_provider(provider, packet, "draft_no_emails")
    result = provider.run_trial(draft_res.state, confirmation={"confirmed": True})
    assert result.trialResult.status == "succeeded"
    assert result.trialResult.rowsWritten == 0
    assert result.trialResult.message == "No matching emails were found. Nothing was written."


def test_trial_counts_rows_written_from_excel_node(monkeypatch):
    captured: list[dict] = []

    def run_with_rows(command: list[str], *, timeout: int = 120):
        if command[:2] == ["docker", "cp"]:
            captured.append(json.loads(Path(command[2]).read_text(encoding="utf-8")))
            return {"returncode": 0, "stdout": "", "stderr": ""}
        if "import:workflow" in command:
            return {"returncode": 0, "stdout": "Successfully imported 1 workflow.\n", "stderr": ""}
        if "export:workflow" in command:
            return _export_response(captured[-1])
        if "execute" in command:
            wf = captured[0]
            gmail_name = next(
                n["name"]
                for n in wf["nodes"]
                if n["type"] == "n8n-nodes-base.gmail" and n["parameters"].get("operation") == "getAll"
            )
            excel_name = next(
                n["name"]
                for n in wf["nodes"]
                if n["type"] == "n8n-nodes-base.microsoftExcel"
            )
            payload = {
                "finished": True,
                "status": "success",
                "data": {
                    "resultData": {
                        "runData": {
                            gmail_name: [
                                {
                                    "executionStatus": "success",
                                    "data": {"main": [[{"json": {"id": "m1"}}, {"json": {"id": "m2"}}]]},
                                }
                            ],
                            excel_name: [
                                {
                                    "executionStatus": "success",
                                    "data": {
                                        "main": [
                                            [{"json": {"ok": True}}, {"json": {"ok": True}}, {"json": {"ok": True}}]
                                        ]
                                    },
                                }
                            ],
                        }
                    }
                },
            }
            return {"returncode": 0, "stdout": json.dumps(payload), "stderr": ""}
        return {"returncode": 0, "stdout": "", "stderr": ""}

    INTENT, FakeIntentModel, ExcelReviewMcp = _load_ai_test_helpers()
    from teachonce_ai import drafting

    _configure_trial_settings(monkeypatch)
    model = FakeIntentModel(_ready_intent(INTENT))
    deps = replace(drafting.load_drafting_dependencies("gmail-to-excel", model=model), mcp=ExcelReviewMcp())
    provider = ai_provider.AiDraftProvider(dependencies=deps, trial_runner=run_with_rows)
    from app.packet import build_packet
    from app.recordings import RecordedSession

    packet = build_packet(RecordedSession.model_validate(_make_approved_session()), RECORDING_ID)
    draft_res = _ready_state_via_provider(provider, packet, "draft_with_rows")
    result = provider.run_trial(draft_res.state, confirmation={"confirmed": True})
    assert result.trialResult.status == "succeeded"
    assert result.trialResult.rowsWritten == 3


@pytest.mark.parametrize(
    ("error_obj", "expected_message"),
    [
        (
            {"httpCode": 401, "name": "NodeApiError", "description": "invalid_grant SECRET_EMAIL_BODY"},
            "Sign-in expired. Reconnect your account and try again.",
        ),
        (
            {"httpCode": "404", "name": "NodeApiError", "description": "ItemNotFound SECRET_EMAIL_BODY"},
            "The test workbook or worksheet could not be found.",
        ),
        (
            {"name": "Error", "description": "boom SECRET_EMAIL_BODY"},
            "We could not confirm the trial. Check the test file.",
        ),
    ],
)
def test_trial_excel_failure_maps_safely_without_leaking(monkeypatch, caplog, error_obj, expected_message):
    caplog.set_level(logging.INFO)
    execute_stdout = json.dumps(
        {
            "data": {
                "resultData": {
                    "error": error_obj,
                    "runData": {},
                }
            }
        }
    )
    runner = FakeDockerRunner({"returncode": 0, "stdout": execute_stdout, "stderr": ""})
    client, _, draft_id, ready = _setup_ai_ready_draft(monkeypatch, runner)

    client.post(f"/api/v1/drafts/{draft_id}/trial", json={"revision": ready["revision"], "confirmed": True})
    tested = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert tested["status"] == "tested"
    assert tested["trialResult"]["status"] == "failed"
    assert tested["trialResult"]["message"] == expected_message
    _assert_no_leaks(json.dumps(tested), extra_secrets=("SECRET_EMAIL_BODY", "invalid_grant", "ItemNotFound"))
    _assert_no_leaks(caplog.text, extra_secrets=("SECRET_EMAIL_BODY", "invalid_grant", "ItemNotFound"))


def test_trial_invoice_404_not_classified_as_workbook_not_found(monkeypatch):
    execute_stdout = json.dumps(
        {
            "data": {
                "resultData": {
                    "error": {"name": "NodeOperationError", "description": "Unexpected failure"},
                    "runData": {
                        "Search Gmail": [
                            {
                                "data": {
                                    "main": [
                                        [{"json": {"subject": "Invoice 404", "body": "ItemNotFound 404"}}]
                                    ]
                                }
                            }
                        ]
                    },
                }
            }
        }
    )
    runner = FakeDockerRunner({"returncode": 0, "stdout": execute_stdout, "stderr": "404 in email text"})
    client, _, draft_id, ready = _setup_ai_ready_draft(monkeypatch, runner)

    client.post(f"/api/v1/drafts/{draft_id}/trial", json={"revision": ready["revision"], "confirmed": True})
    tested = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert tested["trialResult"]["status"] == "failed"
    assert tested["trialResult"]["message"] == "We could not confirm the trial. Check the test file."


def test_trial_exit_zero_with_logged_failure_for_execute(monkeypatch):
    logged = (
        "Execution was NOT successful. See log message for details.\n"
        "Execution error:\n"
        "====================================\n"
        '{"data":{"resultData":{"runData":{}}}}\n'
    )
    runner = FakeDockerRunner({"returncode": 0, "stdout": logged, "stderr": ""})
    client, _, draft_id, ready = _setup_ai_ready_draft(monkeypatch, runner)

    client.post(f"/api/v1/drafts/{draft_id}/trial", json={"revision": ready["revision"], "confirmed": True})
    tested = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert tested["trialResult"]["status"] == "failed"
    assert tested["trialResult"]["message"] == "We could not confirm the trial. Check the test file."


def test_trial_exit_zero_with_logged_failure_for_import(monkeypatch):
    runner = FakeDockerRunner(
        {"returncode": 0, "stdout": "", "stderr": ""},
        import_response={
            "returncode": 0,
            "stdout": "An error occurred while importing workflows. See log messages for details.\n",
            "stderr": "",
        },
    )
    client, _, draft_id, ready = _setup_ai_ready_draft(monkeypatch, runner)

    client.post(f"/api/v1/drafts/{draft_id}/trial", json={"revision": ready["revision"], "confirmed": True})
    tested = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert tested["trialResult"]["status"] == "failed"
    assert not any("execute" in cmd for cmd in runner.commands)


def test_trial_exit_zero_with_no_output(monkeypatch):
    runner = FakeDockerRunner({"returncode": 0, "stdout": "", "stderr": ""})
    client, _, draft_id, ready = _setup_ai_ready_draft(monkeypatch, runner)

    client.post(f"/api/v1/drafts/{draft_id}/trial", json={"revision": ready["revision"], "confirmed": True})
    tested = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert tested["trialResult"]["status"] == "failed"
    assert tested["trialResult"]["message"] == "We could not confirm the trial. Check the test file."


def test_extract_json_payload_uses_raw_decode():
    stdout = (
        'noise {bad json {"ok": true, "nested": {"a": 1}} '
        '{"finished": true, "status": "success", "data": {"resultData": {"runData": {}}}} '
        'trailing {"data": {"resultData": {"runData": {"ignored": []}}}}'
    )
    assert trial_runner._extract_json_payload(stdout) == {
        "finished": True,
        "status": "success",
        "data": {"resultData": {"runData": {}}},
    }


def test_import_proof_line_accepted_on_stderr():
    assert trial_runner._import_succeeded(0, "", "Successfully imported 1 workflow.\n") is True
    assert (
        trial_runner._import_succeeded(
            0,
            "An error occurred while importing workflows.",
            "Successfully imported 1 workflow.\n",
        )
        is False
    )


@pytest.mark.parametrize(
    "payload_mutator",
    [
        lambda p: p.pop("finished"),
        lambda p: p.__setitem__("finished", False),
        lambda p: p.pop("status"),
        lambda p: p.__setitem__("status", "error"),
        lambda p: p["data"]["resultData"]["runData"]["Search Gmail"][0].pop("executionStatus"),
        lambda p: p["data"]["resultData"]["runData"]["Search Gmail"][0].__setitem__("executionStatus", "error"),
        lambda p: p["data"]["resultData"]["runData"]["Append Excel"][0].pop("executionStatus"),
        lambda p: p["data"]["resultData"]["runData"]["Manual Trigger"][0].pop("executionStatus"),
    ],
)
def test_execution_result_requires_finished_status_and_node_execution_status(payload_mutator):
    wf = _valid_trial_workflow()
    payload = {
        "finished": True,
        "status": "success",
        "data": {
            "resultData": {
                "runData": {
                    "Manual Trigger": [{"executionStatus": "success", "data": {"main": [[{}]]}}],
                    "Search Gmail": [
                        {"executionStatus": "success", "data": {"main": [[{"json": {"id": "m1"}}]]}}
                    ],
                    "Append Excel": [
                        {"executionStatus": "success", "data": {"main": [[{"json": {"row": 1}}]]}}
                    ],
                }
            }
        },
    }
    payload_mutator(payload)
    result = trial_runner._parse_execution_result(wf, 0, json.dumps(payload), "")
    assert result.status == "failed"
    assert result.unconfirmed is True


def test_validate_trial_workflow_allows_explicit_safe_error_settings():
    wf = _valid_trial_workflow()
    wf["nodes"][1]["continueOnFail"] = False
    wf["nodes"][1]["onError"] = "stopWorkflow"
    trial_runner.validate_trial_workflow(
        wf,
        expected_workbook_id="wb-TEST-SECRETID-789",
        expected_worksheet_id="ws-1",
    )


def test_trial_timeout_minimum_and_inner_plus_kill_grace():
    from pydantic import ValidationError
    from app.core.config import Settings

    with pytest.raises(ValidationError):
        Settings(trial_timeout_seconds=29)
    valid = Settings(trial_timeout_seconds=30)
    assert valid.trial_timeout_seconds == 30

    with pytest.raises(ValueError):
        trial_runner.container_timeout_seconds(29)
    for host in (30, 31, 60, 120):
        inner = trial_runner.container_timeout_seconds(host)
        assert inner > 0
        assert inner + trial_runner.CONTAINER_KILL_GRACE_SECONDS < host

    wf = _valid_trial_workflow()
    runner = FakeDockerRunner({"returncode": 0, "stdout": "", "stderr": ""})
    with pytest.raises(trial_runner.TrialSafetyError) as exc_info:
        trial_runner.run_trial_workflow(
            wf,
            container="teachonce-trial-n8n",
            draft_id="draft_short_timeout",
            expected_workbook_id="wb-TEST-SECRETID-789",
            timeout_seconds=29,
            runner=runner,
        )
    assert exc_info.value.code == "invalid_timeout"
    assert runner.commands == []


def test_ai_provider_validates_container_name_before_build_trial_workflow(monkeypatch):
    INTENT, FakeIntentModel, ExcelReviewMcp = _load_ai_test_helpers()
    from teachonce_ai import drafting

    _configure_trial_settings(monkeypatch, {"trial_container_name": "-invalid;name"})
    model = FakeIntentModel(_ready_intent(INTENT))
    deps = replace(drafting.load_drafting_dependencies("gmail-to-excel", model=model), mcp=ExcelReviewMcp())
    build_called = False

    def spy_build(*args, **kwargs):
        nonlocal build_called
        build_called = True
        raise AssertionError("build_trial_workflow must not be called with invalid container")

    monkeypatch.setattr(drafting, "build_trial_workflow", spy_build)
    runner = FakeDockerRunner({"returncode": 0, "stdout": "", "stderr": ""})
    provider = ai_provider.AiDraftProvider(dependencies=deps, trial_runner=runner)

    from app.packet import build_packet
    from app.recordings import RecordedSession

    packet = build_packet(RecordedSession.model_validate(_make_approved_session()), RECORDING_ID)
    draft_res = _ready_state_via_provider(provider, packet, "draft_bad_container")
    result = provider.run_trial(draft_res.state, confirmation={"confirmed": True})

    assert build_called is False
    assert runner.commands == []
    assert result.trialResult.status == "failed"


def test_trial_workflow_id_is_fresh_every_run():
    first = trial_runner.trial_workflow_id("same_draft")
    second = trial_runner.trial_workflow_id("same_draft")
    assert first != second
    assert trial_runner.WORKFLOW_ID_PATTERN.fullmatch(first)
    assert trial_runner.WORKFLOW_ID_PATTERN.fullmatch(second)


def test_trial_container_timeout_exit_code_124(monkeypatch):
    runner = FakeDockerRunner({"returncode": 124, "stdout": "", "stderr": ""})
    client, _, draft_id, ready = _setup_ai_ready_draft(monkeypatch, runner)

    client.post(f"/api/v1/drafts/{draft_id}/trial", json={"revision": ready["revision"], "confirmed": True})
    tested = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert tested["trialResult"]["status"] == "failed"
    assert tested["trialResult"]["message"] == "Some rows may have been written. Check the test file."


@pytest.mark.parametrize("code", [124, 137, 143])
def test_timeout_exit_codes_are_timeouts(code):
    result = trial_runner._parse_execution_result({"nodes": []}, code, "", "")
    assert result.status == "timeout"
    assert result.unconfirmed is True


def test_broker_port_in_use_is_unconfirmed_failure():
    msg = "n8n Task Broker's port 5679 is already in use. Do you have another instance of n8n running already?\n"
    result = trial_runner._parse_execution_result({"nodes": []}, 1, "", msg)
    assert result.status == "failed"
    assert result.unconfirmed is True
    # Even with exit 0 it must never count as success.
    result0 = trial_runner._parse_execution_result({"nodes": []}, 0, msg, "")
    assert result0.status == "failed"
    assert result0.unconfirmed is True


def test_extract_json_payload_skips_plain_leading_lines():
    stdout = (
        "Error tracking disabled because this release is older than 6 weeks.\n"
        '{"finished": true, "status": "success", "data": {"resultData": {"runData": {}}}}\n'
    )
    assert trial_runner._extract_json_payload(stdout) == {
        "finished": True,
        "status": "success",
        "data": {"resultData": {"runData": {}}},
    }


@pytest.mark.parametrize(
    "mutator",
    [
        lambda wf: wf.pop("settings"),
        lambda wf: wf["settings"].pop("saveDataSuccessExecution"),
        lambda wf: wf["settings"].__setitem__("saveDataErrorExecution", "all"),
        lambda wf: wf["settings"].__setitem__("saveManualExecutions", True),
        lambda wf: wf["settings"].__setitem__("saveManualExecutions", 0),
        lambda wf: wf["settings"].__setitem__("saveExecutionProgress", True),
    ],
)
def test_validate_refuses_workflow_that_saves_execution_data(mutator):
    wf = _valid_trial_workflow()
    mutator(wf)
    with pytest.raises(trial_runner.TrialSafetyError) as exc_info:
        trial_runner.validate_trial_workflow(wf, expected_workbook_id="wb-TEST-SECRETID-789")
    assert exc_info.value.code == "execution_data_saved"


@pytest.mark.parametrize("tz", [None, "", "Mars/Base", "europe/berlin "])
def test_validate_refuses_missing_or_invalid_timezone(tz):
    wf = _valid_trial_workflow()
    wf["settings"]["timezone"] = tz
    with pytest.raises(trial_runner.TrialSafetyError) as exc_info:
        trial_runner.validate_trial_workflow(wf, expected_workbook_id="wb-TEST-SECRETID-789")
    assert exc_info.value.code == "invalid_timezone"


def test_validate_refuses_workflow_without_trial_name():
    wf = _valid_trial_workflow()
    wf["name"] = "My invoices"
    with pytest.raises(trial_runner.TrialSafetyError) as exc_info:
        trial_runner.validate_trial_workflow(wf, expected_workbook_id="wb-TEST-SECRETID-789")
    assert exc_info.value.code == "invalid_workflow_name"


def test_prepare_sets_no_save_settings_timezone_and_name():
    from datetime import UTC, datetime

    original = {**_valid_trial_workflow(), "name": "Draft", "settings": {"executionOrder": "v1", "saveManualExecutions": True}}
    prepared = trial_runner.prepare_trial_workflow(
        original,
        workflow_id=trial_runner.trial_workflow_id("d"),
        now=datetime(2026, 12, 21, 21, 30, tzinfo=UTC),
    )
    assert prepared["settings"] == {
        "executionOrder": "v1",
        "saveDataSuccessExecution": "none",
        "saveDataErrorExecution": "none",
        "saveManualExecutions": False,
        "saveExecutionProgress": False,
        "timezone": "Europe/Berlin",
    }
    assert prepared["name"] == "TeachOnce trial 2026-12-21 22:30"
    assert original["name"] == "Draft"
    custom = trial_runner.prepare_trial_workflow(
        original, workflow_id=trial_runner.trial_workflow_id("d"), timezone="Asia/Ho_Chi_Minh"
    )
    assert custom["settings"]["timezone"] == "Asia/Ho_Chi_Minh"
    with pytest.raises(ValueError):
        trial_runner.prepare_trial_workflow(
            original, workflow_id=trial_runner.trial_workflow_id("d"), timezone="Nowhere/Land"
        )


def test_timezone_setting_defaults_and_is_validated():
    from pydantic import ValidationError
    from app.core.config import Settings

    assert Settings().trial_timezone == "Europe/Berlin"
    assert Settings(TEACHONCE_TRIAL_TIMEZONE="Asia/Ho_Chi_Minh").trial_timezone == "Asia/Ho_Chi_Minh"
    with pytest.raises(ValidationError):
        Settings(TEACHONCE_TRIAL_TIMEZONE="Not/AZone")


def test_trial_only_touches_its_own_workflow_and_temp_file(monkeypatch):
    runner = FakeDockerRunner({"returncode": 0, "stdout": "", "stderr": ""})
    client, _, draft_id, ready = _setup_ai_ready_draft(monkeypatch, runner)
    client.post(f"/api/v1/drafts/{draft_id}/trial", json={"revision": ready["revision"], "confirmed": True})

    wf = runner.captured_workflows[0]
    assert wf["name"].startswith("TeachOnce trial ")
    assert wf["settings"]["timezone"] == "Europe/Berlin"
    own_id = wf["id"]
    assert all(cmd[0] == "docker" for cmd in runner.commands)
    n8n_subcommands = [
        arg
        for cmd in runner.commands
        for arg in cmd
        if arg in {"import:workflow", "export:workflow", "execute"}
    ]
    assert n8n_subcommands == ["import:workflow", "export:workflow", "execute"]
    export_cmd = next(c for c in runner.commands if "export:workflow" in c)
    assert f"--id={own_id}" in export_cmd
    exec_cmd = next(c for c in runner.commands if "execute" in c)
    assert f"--id={own_id}" in exec_cmd
    assert not any("--activeState" in a or "update:workflow" in a or "delete" in a
                   for cmd in runner.commands for a in cmd)


def test_settings_enforces_draft_timeout_exceeds_trial():
    from pydantic import ValidationError
    from app.core.config import Settings

    minimum = trial_runner.max_trial_duration_seconds(120)
    with pytest.raises(ValidationError):
        Settings(draft_timeout_seconds=minimum, trial_timeout_seconds=120)
    valid = Settings(draft_timeout_seconds=minimum + 1, trial_timeout_seconds=120)
    assert valid.draft_timeout_seconds == minimum + 1


def test_ai_provider_passes_configured_container_never_n8n(monkeypatch):
    INTENT, FakeIntentModel, ExcelReviewMcp = _load_ai_test_helpers()
    from teachonce_ai import drafting

    _configure_trial_settings(monkeypatch, {"trial_container_name": "teachonce-trial-custom"})
    model = FakeIntentModel(_ready_intent(INTENT))
    deps = replace(drafting.load_drafting_dependencies("gmail-to-excel", model=model), mcp=ExcelReviewMcp())
    captured_containers: list[str | None] = []
    real_build = drafting.build_trial_workflow

    def spy_build(*args, **kwargs):
        captured_containers.append(kwargs.get("container"))
        return real_build(*args, **kwargs)

    monkeypatch.setattr(drafting, "build_trial_workflow", spy_build)
    runner = FakeDockerRunner({"returncode": 0, "stdout": "", "stderr": ""})
    provider = ai_provider.AiDraftProvider(dependencies=deps, trial_runner=runner)

    from app.packet import build_packet
    from app.recordings import RecordedSession

    packet = build_packet(RecordedSession.model_validate(_make_approved_session()), RECORDING_ID)
    draft_res = _ready_state_via_provider(provider, packet, "draft_container_check")
    provider.run_trial(draft_res.state, confirmation={"confirmed": True})

    assert captured_containers == ["teachonce-trial-custom"]
    assert all("n8n" != arg for cmd in runner.commands for arg in cmd[:4])


def test_trial_timeout_message(monkeypatch):
    runner = FakeDockerRunner(subprocess.TimeoutExpired(cmd=["docker"], timeout=30))
    client, _, draft_id, ready = _setup_ai_ready_draft(monkeypatch, runner)

    client.post(f"/api/v1/drafts/{draft_id}/trial", json={"revision": ready["revision"], "confirmed": True})
    tested = client.get(f"/api/v1/drafts/{draft_id}").json()
    assert tested["status"] == "tested"
    assert tested["trialResult"]["status"] == "failed"
    assert tested["trialResult"]["message"] == "Some rows may have been written. Check the test file."


def test_two_trials_at_once_are_serialized_per_container_and_blocked_per_draft():
    active_lock = threading.Lock()
    active = 0
    max_active = 0
    thread_workflow = threading.local()

    def slow_runner(command: list[str], *, timeout: int = 120):
        nonlocal active, max_active
        if command[:2] == ["docker", "cp"]:
            thread_workflow.value = json.loads(Path(command[2]).read_text(encoding="utf-8"))
        if "import:workflow" in command:
            return {"returncode": 0, "stdout": "Successfully imported 1 workflow.\n", "stderr": ""}
        if "export:workflow" in command:
            return _export_response(thread_workflow.value)
        if "execute" in command:
            with active_lock:
                active += 1
                max_active = max(max_active, active)
            time.sleep(0.05)
            with active_lock:
                active -= 1
        return {"returncode": 0, "stdout": "", "stderr": ""}

    # 1. Two different drafts on the same container are serialized
    errors: list[Exception] = []
    threads = []
    for idx in (1, 2):
        wf = _valid_trial_workflow()
        wf["id"] = trial_runner.trial_workflow_id(f"concurrent_draft_{idx}")

        def target(workflow=wf, draft=f"concurrent_draft_{idx}"):
            try:
                trial_runner.run_trial_workflow(
                    workflow,
                    container="teachonce-trial-n8n-locktest",
                    draft_id=draft,
                    expected_workbook_id="wb-TEST-SECRETID-789",
                    runner=slow_runner,
                )
            except Exception as exc:
                errors.append(exc)

        t = threading.Thread(target=target)
        threads.append(t)
        t.start()

    for t in threads:
        t.join()

    assert errors == []
    assert max_active == 1

    # 2. Same draft cannot start a second trial while already testing
    started = threading.Event()
    release = threading.Event()
    same_errors: list[Exception] = []

    underlying_runner = FakeDockerRunner({"returncode": 0, "stdout": "", "stderr": ""})

    def blocking_runner(command: list[str], *, timeout: int = 120):
        if "execute" in command:
            started.set()
            release.wait(timeout=2)
        return underlying_runner(command, timeout=timeout)

    wf_same = _valid_trial_workflow()
    wf_same["id"] = trial_runner.trial_workflow_id("same_draft_guard")

    t1 = threading.Thread(
        target=lambda: trial_runner.run_trial_workflow(
            wf_same,
            container="teachonce-trial-n8n-same",
            draft_id="same_draft_guard",
            expected_workbook_id="wb-TEST-SECRETID-789",
            runner=blocking_runner,
        )
    )
    t1.start()
    assert started.wait(timeout=2)
    try:
        with pytest.raises(trial_runner.TrialSafetyError) as exc_info:
            trial_runner.run_trial_workflow(
                wf_same,
                container="teachonce-trial-n8n-same",
                draft_id="same_draft_guard",
                expected_workbook_id="wb-TEST-SECRETID-789",
                runner=blocking_runner,
            )
        assert exc_info.value.code == "draft_already_testing"
    finally:
        release.set()
        t1.join()
    assert same_errors == []


_EXPECTED_IDS = dict(
    expected_workbook_id="wb-TEST-SECRETID-789",
    expected_worksheet_id="ws-1",
    expected_gmail_credential_id="cred-gmail-SECRETID-123",
    expected_excel_credential_id="cred-excel-SECRETID-456",
)


def test_prepare_drops_every_setting_outside_allowlist():
    original = _valid_trial_workflow()
    original["settings"] = {
        "executionOrder": "v1",
        "errorWorkflow": "other_workflow_id",
        "callerPolicy": "any",
        "executionTimeout": 99,
        "saveManualExecutions": True,
    }
    prepared = trial_runner.prepare_trial_workflow(
        original, workflow_id=trial_runner.trial_workflow_id("d")
    )
    assert set(prepared["settings"]) <= trial_runner.ALLOWED_TRIAL_SETTING_KEYS
    assert "errorWorkflow" not in prepared["settings"]
    assert prepared["settings"]["saveManualExecutions"] is False
    assert prepared["settings"]["executionOrder"] == "v1"
    trial_runner.validate_trial_workflow(prepared, **_EXPECTED_IDS)


@pytest.mark.parametrize("key", ["errorWorkflow", "callerPolicy", "executionTimeout", "unknown"])
def test_validate_rejects_non_allowlisted_setting(key):
    wf = _valid_trial_workflow()
    wf["settings"][key] = "x"
    with pytest.raises(trial_runner.TrialSafetyError) as exc_info:
        trial_runner.validate_trial_workflow(wf, **_EXPECTED_IDS)
    assert exc_info.value.code == "disallowed_setting"


def test_validate_rejects_empty_expected_credential_ids():
    wf = _valid_trial_workflow()
    wf["nodes"][1]["credentials"] = {"gmailOAuth2": {"id": ""}}
    wf["nodes"][2]["credentials"] = {"microsoftExcelOAuth2Api": {"id": ""}}
    with pytest.raises(trial_runner.TrialSafetyError) as exc_info:
        trial_runner.validate_trial_workflow(
            wf,
            expected_workbook_id="wb-TEST-SECRETID-789",
            expected_worksheet_id="ws-1",
            expected_gmail_credential_id="",
            expected_excel_credential_id="",
        )
    assert exc_info.value.code == "disallowed_credential"
    # missing (None) expected ids are rejected too
    with pytest.raises(trial_runner.TrialSafetyError):
        trial_runner.validate_trial_workflow(
            wf, expected_workbook_id="wb-TEST-SECRETID-789", expected_worksheet_id="ws-1"
        )


@pytest.mark.parametrize("bad", ["", None, "other", 5])
def test_validate_rejects_bad_workflow_credential_id(bad):
    wf = _valid_trial_workflow()
    wf["nodes"][1]["credentials"] = {"gmailOAuth2": {"id": bad}}
    with pytest.raises(trial_runner.TrialSafetyError) as exc_info:
        trial_runner.validate_trial_workflow(wf, **_EXPECTED_IDS)
    assert exc_info.value.code == "disallowed_credential"


def test_validate_accepts_matching_credential_ids():
    wf = _valid_trial_workflow()
    wf["nodes"][1]["credentials"] = {"gmailOAuth2": {"id": "cred-gmail-SECRETID-123"}}
    wf["nodes"][2]["credentials"] = {"microsoftExcelOAuth2Api": {"id": "cred-excel-SECRETID-456"}}
    trial_runner.validate_trial_workflow(wf, **_EXPECTED_IDS)


@pytest.mark.parametrize("field", ["workbook", "worksheet"])
@pytest.mark.parametrize(
    "locator",
    [
        {"__rl": True, "mode": "list", "value": "SAME"},
        {"__rl": True, "mode": "url", "value": "SAME"},
        {"mode": "id", "value": "SAME"},
        {"__rl": False, "mode": "id", "value": "SAME"},
        {"__rl": "true", "mode": "id", "value": "SAME"},
        {"__rl": True, "value": "SAME"},
    ],
)
def test_validate_rejects_excel_locator_not_literal_id(field, locator):
    wf = _valid_trial_workflow()
    expected = _EXPECTED_IDS["expected_workbook_id" if field == "workbook" else "expected_worksheet_id"]
    wf["nodes"][2]["parameters"][field] = {**locator, "value": expected}
    with pytest.raises(trial_runner.TrialSafetyError) as exc_info:
        trial_runner.validate_trial_workflow(wf, **_EXPECTED_IDS)
    assert exc_info.value.code == f"{field}_mismatch"


@pytest.mark.parametrize("bad_id", ["", "=wb-TEST-SECRETID-789", "={{ $json.id }}"])
def test_validate_rejects_empty_or_expression_expected_excel_ids(bad_id):
    wf = _valid_trial_workflow(workbook_id=bad_id)
    with pytest.raises(trial_runner.TrialSafetyError) as exc_info:
        trial_runner.validate_trial_workflow(wf, **{**_EXPECTED_IDS, "expected_workbook_id": bad_id})
    assert exc_info.value.code == "workbook_mismatch"
    wf = _valid_trial_workflow()
    wf["nodes"][2]["parameters"]["worksheet"]["value"] = bad_id
    with pytest.raises(trial_runner.TrialSafetyError) as exc_info:
        trial_runner.validate_trial_workflow(wf, **{**_EXPECTED_IDS, "expected_worksheet_id": bad_id})
    assert exc_info.value.code == "worksheet_mismatch"


def test_real_pipeline_workflow_passes_hardened_validation(monkeypatch):
    DESCRIBED, FakeIntentModel, ExcelReviewMcp = _load_ai_test_helpers()
    from teachonce_ai import drafting

    _configure_trial_settings(monkeypatch)
    model = FakeIntentModel(_ready_intent(DESCRIBED))
    deps = replace(drafting.load_drafting_dependencies("gmail-to-excel", model=model), mcp=ExcelReviewMcp())
    runner = FakeDockerRunner({"returncode": 0, "stdout": "", "stderr": ""})
    provider = ai_provider.AiDraftProvider(dependencies=deps, trial_runner=runner)

    from app.packet import build_packet
    from app.recordings import RecordedSession

    packet = build_packet(RecordedSession.model_validate(_make_approved_session()), RECORDING_ID)
    draft_res = _ready_state_via_provider(provider, packet, "draft_real_validate")
    provider.run_trial(draft_res.state, confirmation={"confirmed": True})

    assert runner.captured_workflows, "workflow must reach import, i.e. pass validation"
    wf = runner.captured_workflows[0]
    assert set(wf["settings"]) <= trial_runner.ALLOWED_TRIAL_SETTING_KEYS
    excel = [n for n in wf["nodes"] if n["type"] == "n8n-nodes-base.microsoftExcel"]
    assert excel
    for node in excel:
        for field in ("workbook", "worksheet"):
            assert node["parameters"][field]["mode"] == "id"
            assert node["parameters"][field]["__rl"] is True
