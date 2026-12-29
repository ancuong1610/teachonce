"""Tests for expired Gmail authorization reporting in fixed notification emails."""

from __future__ import annotations

import json
from typing import Any

import pytest

from app import live_runner, runs
from app.connection_bindings import mark_reconnect
from app.live_runner import (
    send_failure_email,
    send_no_new_invoices_email,
    send_notification_email,
)
from app.runs import LiveRunSettings
from app.trial_runner import DockerExecutionResult


class _FakeCollection:
    """Minimal in-memory Mongo collection subset for notice reconnect tests."""

    def __init__(self, docs: list[dict[str, Any]] | None = None, *, fail_update: bool = False) -> None:
        self.docs: list[dict[str, Any]] = [dict(d) for d in (docs or [])]
        self.fail_update = fail_update

    def _matches(self, doc: dict[str, Any], query: dict[str, Any]) -> bool:
        for key, expected in query.items():
            if key == "$or":
                if not any(self._matches(doc, clause) for clause in expected):
                    return False
                continue
            if "." in key:
                parts = key.split(".")
                value: Any = doc
                for part in parts:
                    if not isinstance(value, dict) or part not in value:
                        value = None
                        break
                    value = value[part]
                actual_exists = value is not None
                actual = value
            else:
                actual_exists = key in doc
                actual = doc.get(key)
            if isinstance(expected, dict):
                if "$exists" in expected:
                    if actual_exists != expected["$exists"]:
                        return False
                if "$ne" in expected:
                    if actual == expected["$ne"]:
                        return False
            else:
                if actual != expected:
                    return False
        return True

    def _apply_set(self, doc: dict[str, Any], fields: dict[str, Any]) -> None:
        for key, value in fields.items():
            doc[key] = value

    def find_one(self, query: dict[str, Any]) -> dict[str, Any] | None:
        for doc in self.docs:
            if self._matches(doc, query):
                return doc
        return None

    def find_one_and_update(
        self, query: dict[str, Any], update: dict[str, Any]
    ) -> dict[str, Any] | None:
        doc = self.find_one(query)
        if doc is None:
            return None
        if "$set" in update:
            self._apply_set(doc, update["$set"])
        return dict(doc)

    def update_one(self, query: dict[str, Any], update: dict[str, Any]) -> None:
        if self.fail_update:
            raise RuntimeError("db unavailable")
        doc = self.find_one(query)
        if doc is not None and "$set" in update:
            self._apply_set(doc, update["$set"])


def _auth_401_result(node_name: str, *, returncode: int = 1) -> DockerExecutionResult:
    payload = {
        "finished": False,
        "status": "error",
        "data": {
            "resultData": {
                "runData": {
                    node_name: [
                        {
                            "executionStatus": "error",
                            "error": {
                                "httpCode": "401",
                                "message": "Authorization failed - please check your credentials",
                            },
                        }
                    ]
                }
            }
        },
    }
    return DockerExecutionResult(
        stage="execute",
        status="ok",
        returncode=returncode,
        stdout=json.dumps(payload),
        stderr="",
    )


def _success_result(send_name: str) -> DockerExecutionResult:
    payload = {
        "finished": True,
        "status": "success",
        "data": {
            "resultData": {
                "runData": {
                    "Start": [{"executionStatus": "success", "data": {"main": [[{"json": {}}]]}}],
                    send_name: [{"executionStatus": "success", "data": {"main": [[{"json": {"id": "1"}}]]}}],
                }
            }
        },
    }
    return DockerExecutionResult(
        stage="execute",
        status="ok",
        returncode=0,
        stdout=json.dumps(payload),
        stderr="",
    )


def _make_setup(container: str = "teachonce-n8n-test", gmail_id: str = "cred-gmail-1") -> LiveRunSettings:
    return LiveRunSettings(
        spreadsheet="excel",
        container=container,
        gmail_credential_id=gmail_id,
        excel_credential_id="cred-excel-1",
        workbook_id="wb-1",
        worksheet_id="sh-1",
        timeout_seconds=60,
    )


def _make_draft(draft_id: str = "draft-1", send_to: str = "ops@example.com") -> dict[str, Any]:
    return {
        "draftId": draft_id,
        "status": "approved",
        "revision": 1,
        "state": {
            "actions": [
                {
                    "type": "gmail.send",
                    "params": {"to": send_to},
                }
            ]
        },
    }


def test_failure_notice_401_fires_callback(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    monkeypatch.setattr(
        live_runner,
        "execute_workflow_in_container",
        lambda *a, **kw: (calls.append(1) or _auth_401_result("Send failure email", returncode=1)),
    )
    fired: list[str] = []
    sent = send_failure_email(
        container="teachonce-n8n-test",
        gmail_credential_id="cred-gmail-1",
        send_to="ops@example.com",
        on_auth_expired=lambda: fired.append("gmail"),
    )
    assert sent is False
    assert fired == ["gmail"]
    assert len(calls) == 1


def test_no_new_invoices_notice_401_fires_callback(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    monkeypatch.setattr(
        live_runner,
        "execute_workflow_in_container",
        lambda *a, **kw: (calls.append(1) or _auth_401_result("Send no new invoices email", returncode=1)),
    )
    fired: list[str] = []
    sent = send_no_new_invoices_email(
        container="teachonce-n8n-test",
        gmail_credential_id="cred-gmail-1",
        send_to="ops@example.com",
        on_auth_expired=lambda: fired.append("gmail"),
    )
    assert sent is False
    assert fired == ["gmail"]
    assert len(calls) == 1


@pytest.mark.parametrize(
    "result",
    [
        DockerExecutionResult(stage="execute", status="ok", returncode=1, stdout="", stderr="HTTP 401 unauthorized"),
        DockerExecutionResult(
            stage="execute",
            status="ok",
            returncode=124,
            stdout=_auth_401_result("Send failure email", returncode=124).stdout,
            stderr="",
        ),
        DockerExecutionResult(stage="execute", status="ok", returncode=1, stdout="{not-json", stderr=""),
        _auth_401_result("Start", returncode=1),
        DockerExecutionResult(
            stage="execute",
            status="ok",
            returncode=1,
            stdout=json.dumps(
                {
                    "finished": False,
                    "status": "error",
                    "data": {
                        "resultData": {
                            "runData": {
                                "Send failure email": [
                                    {
                                        "executionStatus": "error",
                                        "error": {"httpCode": "500", "message": "Internal Server Error"},
                                    }
                                ]
                            }
                        }
                    },
                }
            ),
            stderr="",
        ),
    ],
)
def test_notice_negative_classifier_cases(
    monkeypatch: pytest.MonkeyPatch, result: DockerExecutionResult
) -> None:
    monkeypatch.setattr(live_runner, "execute_workflow_in_container", lambda *a, **kw: result)
    fired: list[str] = []
    sent = send_notification_email(
        kind="failure",
        container="teachonce-n8n-test",
        gmail_credential_id="cred-gmail-1",
        send_to="ops@example.com",
        on_auth_expired=lambda: fired.append("gmail"),
    )
    assert sent is False
    assert fired == []


def test_notice_backward_compatible_bool_and_callback_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        live_runner,
        "execute_workflow_in_container",
        lambda *a, **kw: _success_result("Send no new invoices email"),
    )
    assert send_no_new_invoices_email(
        container="teachonce-n8n-test",
        gmail_credential_id="cred-gmail-1",
        send_to="ops@example.com",
    ) is True

    calls = 0

    def _boom_exec(*a: Any, **kw: Any) -> DockerExecutionResult:
        nonlocal calls
        calls += 1
        return _auth_401_result("Send failure email", returncode=1)

    monkeypatch.setattr(live_runner, "execute_workflow_in_container", _boom_exec)

    def _bad_cb() -> None:
        raise RuntimeError("callback failed")

    assert send_failure_email(
        container="teachonce-n8n-test",
        gmail_credential_id="cred-gmail-1",
        send_to="ops@example.com",
        on_auth_expired=_bad_cb,
    ) is False
    assert calls == 1


def test_runs_failure_email_401_marks_gmail_and_receipt(monkeypatch: pytest.MonkeyPatch) -> None:
    setup = _make_setup()
    draft = _make_draft()
    run_doc = {
        "_id": "run-1",
        "draftId": "draft-1",
        "status": "failed",
        "errorCode": "run_failed",
        "counts": {"found": 1, "appended": 0},
        "leaseHeld": False,
    }
    runs_col = _FakeCollection([run_doc])
    drafts_col = _FakeCollection([draft])
    marked: list[tuple[str, str, str]] = []

    monkeypatch.setattr(runs, "drafts_collection", lambda: drafts_col)
    monkeypatch.setattr(runs, "_draft_notice_recipient", lambda state: "ops@example.com")
    monkeypatch.setattr(
        runs,
        "mark_reconnect",
        lambda app, *, container, credential_id: marked.append((app, container, credential_id)) or True,
    )
    monkeypatch.setattr(
        live_runner,
        "execute_workflow_in_container",
        lambda *a, **kw: _auth_401_result("Send failure email", returncode=1),
    )

    runs._maybe_send_failure_email(runs_col, "run-1", "draft-1", setup)
    assert marked == [("gmail", setup.container, setup.gmail_credential_id)]
    saved = runs_col.find_one({"_id": "run-1"})
    assert saved is not None
    assert saved["reconnectApp"] == "gmail"
    assert saved["failureEmail"] == "not_sent"
    assert saved["status"] == "failed"
    assert saved["errorCode"] == "run_failed"
    assert saved["counts"] == {"found": 1, "appended": 0}
    assert saved["leaseHeld"] is False

    # Second call is a no-op (at-most-once durable claim)
    runs._maybe_send_failure_email(runs_col, "run-1", "draft-1", setup)
    assert len(marked) == 1


def test_runs_no_new_invoices_401_marks_gmail_and_receipt(monkeypatch: pytest.MonkeyPatch) -> None:
    setup = _make_setup()
    draft = _make_draft()
    run_doc = {
        "_id": "run-2",
        "draftId": "draft-1",
        "status": "succeeded",
        "counts": {"found": 0, "appended": 0},
        "leaseHeld": False,
    }
    runs_col = _FakeCollection([run_doc])
    drafts_col = _FakeCollection([draft])
    marked: list[tuple[str, str, str]] = []

    monkeypatch.setattr(runs, "drafts_collection", lambda: drafts_col)
    monkeypatch.setattr(runs, "_draft_notice_recipient", lambda state: "ops@example.com")
    monkeypatch.setattr(
        runs,
        "mark_reconnect",
        lambda app, *, container, credential_id: marked.append((app, container, credential_id)) or True,
    )
    monkeypatch.setattr(
        live_runner,
        "execute_workflow_in_container",
        lambda *a, **kw: _auth_401_result("Send no new invoices email", returncode=1),
    )

    runs._maybe_send_no_new_invoices_email(runs_col, "run-2", draft["state"], setup)
    assert marked == [("gmail", setup.container, setup.gmail_credential_id)]
    saved = runs_col.find_one({"_id": "run-2"})
    assert saved is not None
    assert saved["reconnectApp"] == "gmail"
    assert saved["noNewInvoicesEmail"] == "attempted"
    assert saved["status"] == "succeeded"
    assert saved["counts"] == {"found": 0, "appended": 0}


def test_runs_notice_401_preserves_existing_sheets_hint_and_unknown_lease(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    setup = _make_setup()
    draft = _make_draft()
    run_doc = {
        "_id": "run-3",
        "draftId": "draft-1",
        "status": "failed",
        "errorCode": "run_outcome_unknown",
        "counts": {"found": 1, "appended": 0},
        "leaseHeld": True,
        "reconnectApp": "sheets",
    }
    runs_col = _FakeCollection([run_doc])
    drafts_col = _FakeCollection([draft])
    marked: list[str] = []

    monkeypatch.setattr(runs, "drafts_collection", lambda: drafts_col)
    monkeypatch.setattr(runs, "_draft_notice_recipient", lambda state: "ops@example.com")
    monkeypatch.setattr(
        runs,
        "mark_reconnect",
        lambda app, *, container, credential_id: marked.append(app) or True,
    )
    monkeypatch.setattr(
        live_runner,
        "execute_workflow_in_container",
        lambda *a, **kw: _auth_401_result("Send failure email", returncode=1),
    )

    runs._maybe_send_failure_email(runs_col, "run-3", "draft-1", setup)
    assert marked == ["gmail"]
    saved = runs_col.find_one({"_id": "run-3"})
    assert saved is not None
    assert saved["reconnectApp"] == "sheets"
    assert saved["errorCode"] == "run_outcome_unknown"
    assert saved["leaseHeld"] is True


def test_runs_notice_401_does_not_mark_replaced_grant(monkeypatch: pytest.MonkeyPatch) -> None:
    bindings_col = _FakeCollection(
        [
            {
                "_id": "gmail",
                "grantStatus": "granted",
                "n8nCredentialId": "cred-gmail-new",
                "container": "teachonce-n8n-test",
                "account": "ops@example.com",
                "subject": "sub-new",
                "version": 2,
            }
        ]
    )
    monkeypatch.setattr(
        "app.connection_bindings.bindings_collection",
        lambda: bindings_col,
    )
    setup = _make_setup(gmail_id="cred-gmail-old")
    draft = _make_draft()
    run_doc = {
        "_id": "run-4",
        "draftId": "draft-1",
        "status": "failed",
        "errorCode": "run_failed",
    }
    runs_col = _FakeCollection([run_doc])
    drafts_col = _FakeCollection([draft])

    monkeypatch.setattr(runs, "drafts_collection", lambda: drafts_col)
    monkeypatch.setattr(runs, "_draft_notice_recipient", lambda state: "ops@example.com")
    monkeypatch.setattr(runs, "mark_reconnect", mark_reconnect)
    monkeypatch.setattr(
        live_runner,
        "execute_workflow_in_container",
        lambda *a, **kw: _auth_401_result("Send failure email", returncode=1),
    )

    runs._maybe_send_failure_email(runs_col, "run-4", "draft-1", setup)
    binding = bindings_col.find_one({"_id": "gmail"})
    assert binding is not None
    assert binding["n8nCredentialId"] == "cred-gmail-new"
    assert binding["grantStatus"] == "granted"


def test_runs_notice_callback_db_failure_keeps_semantics(monkeypatch: pytest.MonkeyPatch) -> None:
    setup = _make_setup()
    draft = _make_draft()
    run_doc = {
        "_id": "run-5",
        "draftId": "draft-1",
        "status": "failed",
        "errorCode": "run_failed",
    }
    runs_col = _FakeCollection([run_doc], fail_update=True)
    drafts_col = _FakeCollection([draft])

    monkeypatch.setattr(runs, "drafts_collection", lambda: drafts_col)
    monkeypatch.setattr(runs, "_draft_notice_recipient", lambda state: "ops@example.com")
    monkeypatch.setattr(
        runs,
        "mark_reconnect",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("mark failed")),
    )
    monkeypatch.setattr(
        live_runner,
        "execute_workflow_in_container",
        lambda *a, **kw: _auth_401_result("Send failure email", returncode=1),
    )

    runs._maybe_send_failure_email(runs_col, "run-5", "draft-1", setup)
    saved = runs_col.find_one({"_id": "run-5"})
    assert saved is not None
    assert saved["failureEmail"] == "not_sent"
    assert "reconnectApp" not in saved
