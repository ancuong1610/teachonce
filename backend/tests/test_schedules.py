from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from threading import Barrier, Event
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app import runs, schedules
from app.core.config import settings
from app.main import app
from test_runs import Collection, _matches

OLD = "a" * 32
NEW = "b" * 32
REVISION = 7
NOW = datetime(2026, 3, 1, 5, 40, tzinfo=UTC)
DUE = datetime(2026, 3, 1, 6, 0, tzinfo=UTC)
CONFIG = {"revision": REVISION, "enabled": True, "time": "07:00", "timezone": "Europe/Berlin"}
UNAVAILABLE_FACTORY = runs.get_run_runner


def _inline(firing):
    firing()
    return True


class ScheduleCollection(Collection):
    def find_one_and_update(
        self, query, updates, *, upsert=False, return_document=ReturnDocument.BEFORE,
    ):
        with self.lock:
            for row in self.rows:
                if _matches(row, query):
                    before = deepcopy(row)
                    row.update(deepcopy(updates["$set"]))
                    return deepcopy(row) if return_document == ReturnDocument.AFTER else before
            if upsert:
                if any(row["_id"] == query["_id"] for row in self.rows):
                    raise DuplicateKeyError("duplicate lineage")
                row = {**query, **updates.get("$setOnInsert", {}), **updates["$set"]}
                self.rows.append(deepcopy(row))
                return row if return_document == ReturnDocument.AFTER else None
        return None


@pytest.fixture
def env(monkeypatch):
    docs, run_history, schedule_history = Collection(), Collection(), ScheduleCollection()
    old = {"draftId": OLD, "status": "approved", "revision": REVISION, "state": {}}
    new = {**old, "draftId": NEW, "replacesDraftId": OLD, "status": "tested"}
    docs.rows = [old, new]
    monkeypatch.setattr(schedules, "drafts_collection", lambda: docs)
    monkeypatch.setattr(runs, "drafts_collection", lambda: docs)
    monkeypatch.setattr(runs, "runs_collection", lambda: run_history)
    monkeypatch.setattr(schedules, "schedules_collection", lambda: schedule_history)
    monkeypatch.setattr(schedules, "_now", lambda: NOW)
    for name in (
        "container_name", "gmail_credential_id", "excel_credential_id", "workbook_id",
        "worksheet_id", "label_id",
    ):
        monkeypatch.setattr(settings, f"live_run_{name}", "synthetic-only")
    monkeypatch.setattr(settings, "live_run_enabled", True)
    monkeypatch.setattr(runs, "get_run_runner", lambda _: Mock())
    return TestClient(app), old, new, schedule_history, run_history


def _path(draft_id=OLD):
    return f"/api/v1/drafts/{draft_id}/schedule"


def test_schedule_update_uses_approved_revision_and_returns_only_public_fields(env):
    client, _, _, _, _ = env
    assert client.get(_path()).json() == schedules.DEFAULT_SCHEDULE
    assert client.put(_path(NEW), json=CONFIG).status_code == 409
    assert client.get(_path(NEW)).status_code == 409
    assert client.put(_path(), json={**CONFIG, "revision": 6}).status_code == 409
    assert client.put(_path(), json=CONFIG).json() == {
        "enabled": True, "time": "07:00", "timezone": "Europe/Berlin", "nextRunAt": DUE.isoformat(),
    }
    assert client.get(_path()).json()["nextRunAt"] == DUE.isoformat()
    disabled = {**CONFIG, "enabled": False, "time": "09:15", "timezone": "America/New_York"}
    assert client.put(_path(), json=disabled).json() == {
        "enabled": False, "time": "09:15", "timezone": "America/New_York", "nextRunAt": None,
    }


@pytest.mark.parametrize("invalid", [
    {"time": "7:00"}, {"time": "24:00"}, {"timezone": "bad sensitive value"}, {"enabled": "true"},
])
def test_invalid_schedule_input_is_redacted(env, invalid):
    client, _, _, _, _ = env
    response = client.put(_path(), json={**CONFIG, **invalid})
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid schedule request"}


def test_dashboard_can_preflight_schedule_put(env):
    client, _, _, _, _ = env
    response = client.options(_path(), headers={
        "Origin": "http://localhost:5173",
        "Access-Control-Request-Method": "PUT",
        "Access-Control-Request-Headers": "content-type",
    })
    assert response.status_code == 200
    assert "PUT" in response.headers["Access-Control-Allow-Methods"]



@pytest.mark.parametrize(("after", "next_run"), [
    # Berlin jumps from 01:59 to 03:00 local on March 29.
    (datetime(2026, 3, 28, 2, 20, tzinfo=UTC), datetime(2026, 3, 30, 0, 30, tzinfo=UTC)),
    # On October 25, 02:30 local first occurs at 00:30 UTC.
    (datetime(2026, 10, 25, 0, 15, tzinfo=UTC), datetime(2026, 10, 25, 0, 30, tzinfo=UTC)),
    (datetime(2026, 10, 25, 0, 45, tzinfo=UTC), datetime(2026, 10, 26, 1, 30, tzinfo=UTC)),
])
def test_daily_schedule_handles_dst_gaps_and_folds(after, next_run):
    assert schedules.next_occurrence(after, "02:30", "Europe/Berlin") == next_run


@pytest.mark.parametrize("configured", [True, False])
def test_transfer_moves_one_schedule_and_retires_old_pointer(env, configured):
    client, _, new, history, _ = env
    if configured:
        client.put(_path(), json=CONFIG)
    assert client.get(_path()).json()["enabled"] == configured

    new.update(status="approved", revision=8)
    moved = schedules.transfer_schedule(OLD, NEW)
    assert moved["enabled"] == configured
    assert schedules.transfer_schedule(OLD, NEW) == moved
    assert client.get(_path(NEW)).json() == moved
    assert client.get(_path()).json() == schedules.DEFAULT_SCHEDULE
    assert client.put(_path(), json=CONFIG).status_code == 409
    assert len(history.rows) == 1
    assert history.rows[0]["_id"] == OLD and history.rows[0]["draftId"] == NEW
    assert history.rows[0]["revision"] == 8


def test_restart_skips_past_firing_and_shows_next_one(env, monkeypatch):
    client, _, _, history, _ = env
    client.put(_path(), json=CONFIG)
    startup = DUE + timedelta(minutes=5)
    reserve = Mock()
    monkeypatch.setattr(runs, "reserve_run", reserve)
    monkeypatch.setattr(schedules, "_now", lambda: startup)
    next_due = DUE + timedelta(days=1)
    assert client.get(_path()).json()["nextRunAt"] == next_due.isoformat()

    schedules._poll(history, startup, startup, Event(), _inline)

    reserve.assert_not_called()
    assert history.rows[0]["nextRunAt"] == schedules._millis(next_due)


def test_current_firing_uses_the_run_lease_and_unknown_keeps_it(env, monkeypatch):
    client, _, _, history, run_history = env
    client.put(_path(), json=CONFIG)
    runner = Mock(return_value=runs.RunOutcome(status="unknown"))
    monkeypatch.setattr(runs, "get_run_runner", lambda _: runner)

    schedules._poll(history, NOW, DUE, Event(), _inline)
    schedules._poll(history, NOW, DUE + timedelta(days=1), Event(), _inline)

    runner.assert_called_once()
    assert len(run_history.rows) == 2
    assert run_history.rows[0]["leaseHeld"]
    assert run_history.rows[1]["errorCode"] == "run_skipped"
    assert not run_history.rows[1]["leaseHeld"]
    run_id = run_history.rows[0]["_id"]
    result = client.get(f"/api/v1/runs/{run_id}").json()
    assert result["trigger"] == "schedule" and result["status"] == "failed"
    assert client.post(f"/api/v1/drafts/{OLD}/runs", json={"revision": REVISION}).status_code == 409


def test_competing_pollers_dispatch_one_firing(env, monkeypatch):
    client, _, _, history, run_history = env
    client.put(_path(), json=CONFIG)
    runner = Mock(return_value=runs.RunOutcome(status="succeeded"))
    monkeypatch.setattr(runs, "get_run_runner", lambda _: runner)
    update = history.find_one_and_update
    gate = Barrier(2)

    def simultaneous_claim(*args, **kwargs):
        gate.wait(3)
        return update(*args, **kwargs)

    monkeypatch.setattr(history, "find_one_and_update", simultaneous_claim)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: schedules._poll(history, NOW, DUE, Event(), _inline), range(2)))
    runner.assert_called_once()
    assert len(run_history.rows) == 1


def test_enabled_schedule_requires_live_setup_but_disabled_can_be_saved(env, monkeypatch):
    client, _, _, history, _ = env
    monkeypatch.setattr(runs, "get_run_runner", UNAVAILABLE_FACTORY)
    failed = client.put(_path(), json=CONFIG)
    assert failed.status_code == 503
    assert failed.json() == {"detail": runs.SETUP_ERROR_DETAIL}
    assert not history.rows
    assert client.put(_path(), json={**CONFIG, "enabled": False}).status_code == 200


def test_missing_executor_skips_firing_and_records_skipped_run(env, monkeypatch):
    client, _, _, history, run_history = env
    assert client.put(_path(), json=CONFIG).status_code == 200
    monkeypatch.setattr(runs, "get_run_runner", UNAVAILABLE_FACTORY)

    schedules._poll(history, NOW, DUE, Event(), _inline)

    assert len(run_history.rows) == 1
    skipped = run_history.rows[0]
    assert skipped["trigger"] == "schedule"
    assert skipped["status"] == "failed"
    assert skipped["errorCode"] == "run_skipped"
    assert not skipped["leaseHeld"]
    assert skipped["counts"] is None
    assert skipped["errorMessage"].startswith("This run was skipped because ")
    assert history.rows[0]["nextRunAt"] > schedules._millis(DUE)


def test_outdated_draft_skips_firing_and_records_skipped_run(env, monkeypatch):
    client, old, _, history, run_history = env
    assert client.put(_path(), json=CONFIG).status_code == 200
    draft_before = deepcopy(old)
    factory = Mock()
    check = Mock(return_value="private preflight detail")
    monkeypatch.setattr(runs, "get_run_runner", factory)
    monkeypatch.setattr(runs, "_outdated_reason", check)
    monkeypatch.setattr(runs, "_draft_notice_recipient", lambda _: None)

    schedules._poll(history, NOW, DUE, Event(), _inline)

    check.assert_called_once_with(old["state"])
    factory.assert_not_called()
    assert len(run_history.rows) == 1
    skipped = run_history.rows[0]
    assert skipped["draftId"] == OLD and skipped["revision"] == REVISION
    assert skipped["trigger"] == "schedule" and skipped["status"] == "failed"
    assert skipped["errorCode"] == "run_skipped"
    assert skipped["errorMessage"] == "This run was skipped because the approved draft is outdated."
    assert not skipped["leaseHeld"] and not skipped["executionStarted"]
    assert skipped["counts"] is None
    assert history.rows[0]["nextRunAt"] == schedules._millis(DUE + timedelta(days=1))
    assert old == draft_before


def test_schedule_change_after_reservation_stops_dispatch(env, monkeypatch):
    client, _, _, history, run_history = env
    client.put(_path(), json=CONFIG)
    runner = Mock()
    monkeypatch.setattr(runs, "get_run_runner", lambda _: runner)
    reserve = runs.reserve_run

    def reserve_and_disable(*args, **kwargs):
        reserved = reserve(*args, **kwargs)
        schedules.put_schedule(OLD, schedules.ScheduleRequest(**{**CONFIG, "enabled": False}))
        return reserved

    monkeypatch.setattr(runs, "reserve_run", reserve_and_disable)
    schedules._poll(history, NOW, DUE, Event(), _inline)

    runner.assert_not_called()
    assert run_history.rows[0]["errorCode"] == "schedule_changed"
    assert not run_history.rows[0]["leaseHeld"]


def test_lifespan_stops_scheduler_worker(env, monkeypatch):
    start, stop = Event(), Event()

    def worker(stop_event, _):
        start.set()
        if stop_event.wait(2):
            stop.set()

    monkeypatch.setattr(schedules, "_worker", worker)
    with TestClient(app):
        assert start.wait(2)
    assert stop.is_set()


def test_slow_scheduled_run_does_not_block_another_draft(env, monkeypatch):
    client, _, new, _, _ = env
    new.pop("replacesDraftId")
    new["status"] = "approved"
    clock = [NOW]
    slow_started, release_slow, fast_finished = Event(), Event(), Event()

    def runner(*, draft_id, **_):
        if draft_id == OLD:
            slow_started.set()
            assert release_slow.wait(3)
        else:
            assert slow_started.wait(3)
            fast_finished.set()
        return runs.RunOutcome(status="succeeded")

    monkeypatch.setattr(schedules, "_now", lambda: clock[0])
    monkeypatch.setattr(schedules, "POLL_SECONDS", 0.02)
    monkeypatch.setattr(runs, "get_run_runner", lambda _: runner)
    assert client.put(_path(), json=CONFIG).status_code == 200
    assert client.put(_path(NEW), json=CONFIG).status_code == 200

    with TestClient(app):
        try:
            clock[0] = DUE
            assert slow_started.wait(2)
            assert fast_finished.wait(2)
        finally:
            release_slow.set()
