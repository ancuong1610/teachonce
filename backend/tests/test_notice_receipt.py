"""Read-only API coverage for the existing fixed completion-notice state."""

import pytest

from test_runs import BASE, DRAFT_ID, env  # noqa: F401


def _saved_run(history, **extra):
    record = {
        "_id": "1" * 32, "draftId": DRAFT_ID, "lineageId": DRAFT_ID,
        "trigger": "manual", "status": "succeeded",
        "startedAt": "2026-12-29T12:00:00+00:00",
        "finishedAt": "2026-12-29T12:00:01+00:00",
        "counts": {"found": 0, "written": 0, "skipped": 0},
        "errorCode": None, "leaseHeld": False, **extra,
    }
    history.rows.append(record)
    return record


@pytest.mark.parametrize("notice", ["attempted", "sent"])
def test_fixed_completion_notice_is_visible_in_detail_and_history(env, notice):  # noqa: F811
    client, _, history = env
    saved = _saved_run(history, noNewInvoicesEmail=notice, reconnectApp="gmail")
    detail = client.get(f"/api/v1/runs/{saved['_id']}")
    listed = client.get(BASE)
    assert detail.status_code == listed.status_code == 200
    receipt = detail.json()
    assert receipt["noNewInvoicesEmail"] == notice
    assert listed.json() == [receipt]
    assert receipt["status"] == "succeeded"
    assert receipt["error"] is None
    assert receipt["counts"] == saved["counts"]
    assert receipt["needsReview"] is False
    assert receipt["reconnectApp"] == "gmail"
    assert saved["leaseHeld"] is False
    assert saved["noNewInvoicesEmail"] == notice
    assert detail.headers["cache-control"] == listed.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("extra", [
    {}, {"noNewInvoicesEmail": None}, {"noNewInvoicesEmail": "PRIVATE-NOTICE-DETAIL"},
    {"noNewInvoicesEmail": {"message": "PRIVATE-NOTICE-DETAIL"}},
])
def test_legacy_and_invalid_notice_values_are_not_exposed(env, extra):  # noqa: F811
    client, _, history = env
    saved = _saved_run(history, **extra)
    detail = client.get(f"/api/v1/runs/{saved['_id']}")
    listed = client.get(BASE)
    assert detail.status_code == listed.status_code == 200
    assert "noNewInvoicesEmail" not in detail.json()
    assert listed.json() == [detail.json()]
    assert "PRIVATE-NOTICE-DETAIL" not in detail.text + listed.text
