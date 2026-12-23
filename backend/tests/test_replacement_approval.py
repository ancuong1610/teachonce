from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, datetime
from threading import Barrier, Event, Lock
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError

from app import drafts, runs, schedules
from app.core.config import settings
from app.main import app

OLD = "1" * 32
NEW = "2" * 32
OTHER = "3" * 32
NOW = datetime(2026, 3, 1, 5, 40, tzinfo=UTC)
DUE = datetime(2026, 3, 1, 6, 0, tzinfo=UTC)
SCHEDULE_CFG = {"revision": 7, "enabled": True, "time": "07:00", "timezone": "Europe/Berlin"}


def _matches(doc: dict, query: dict) -> bool:
    return all(doc.get(k) == v for k, v in query.items())


class DraftsFake:
    def __init__(self):
        self.lock = Lock()
        self.docs: dict[str, dict] = {}

    def insert_one(self, doc: dict):
        with self.lock:
            self.docs[doc["draftId"]] = deepcopy(doc)

    def find_one(self, query: dict):
        with self.lock:
            doc = self.docs.get(query.get("draftId"))
            if doc is None or not _matches(doc, query):
                return None
            return deepcopy(doc)

    def find_one_and_update(
        self,
        query: dict,
        update: dict,
        return_document=ReturnDocument.BEFORE,
    ):
        with self.lock:
            doc = self.docs.get(query.get("draftId"))
            if doc is None or not _matches(doc, query):
                return None
            before = deepcopy(doc)
            for key, value in update.get("$set", {}).items():
                doc[key] = deepcopy(value)
            for key, delta in update.get("$inc", {}).items():
                doc[key] = doc.get(key, 0) + delta
            after = deepcopy(doc)
            return after if return_document == ReturnDocument.AFTER else before


class SchedulesFake:
    def __init__(self):
        self.lock = Lock()
        self.rows: list[dict] = []

    def find_one(self, query: dict):
        with self.lock:
            for row in self.rows:
                if _matches(row, query):
                    return deepcopy(row)
            return None

    def find_one_and_update(
        self,
        query: dict,
        updates: dict,
        *,
        upsert: bool = False,
        return_document=ReturnDocument.BEFORE,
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
                return deepcopy(row) if return_document == ReturnDocument.AFTER else None
            return None


def _draft_doc(
    draft_id: str,
    *,
    status: str = "tested",
    revision: int = 5,
    replaces: str | None = None,
    trial_status: str = "succeeded",
) -> dict:
    return {
        "draftId": draft_id,
        "recordingId": "a" * 32,
        "replacesDraftId": replaces,
        "replacedByDraftId": None,
        "revision": revision,
        "status": status,
        "goal": "Copy invoices",
        "steps": [],
        "questions": [],
        "trialResult": {"status": trial_status} if status in ("tested", "approved") else None,
        "error": None,
        "state": {"plan": "v1"},
        "failedFrom": None,
        "startedAt": None,
    }


@pytest.fixture
def env(monkeypatch):
    draft_store = DraftsFake()
    schedule_store = SchedulesFake()
    monkeypatch.setattr(drafts, "drafts_collection", lambda: draft_store)
    monkeypatch.setattr(schedules, "drafts_collection", lambda: draft_store)
    monkeypatch.setattr(runs, "drafts_collection", lambda: draft_store)
    monkeypatch.setattr(schedules, "schedules_collection", lambda: schedule_store)
    monkeypatch.setattr(schedules, "_now", lambda: NOW)
    for name in (
        "container_name", "gmail_credential_id", "excel_credential_id", "workbook_id",
        "worksheet_id", "label_id",
    ):
        monkeypatch.setattr(settings, f"live_run_{name}", "synthetic-only")
    monkeypatch.setattr(settings, "live_run_enabled", True)
    monkeypatch.setattr(runs, "get_run_runner", lambda _: Mock())
    return TestClient(app), draft_store, schedule_store


def _decide(client: TestClient, draft_id: str, revision: int, decision: str = "approve"):
    return client.post(
        f"/api/v1/drafts/{draft_id}/decision",
        json={"revision": revision, "decision": decision},
    )


def test_approve_replacement_moves_schedule_and_marks_old_replaced(env):
    client, draft_store, schedule_store = env
    draft_store.insert_one(_draft_doc(OLD, status="approved", revision=7))
    draft_store.insert_one(_draft_doc(NEW, status="tested", revision=3, replaces=OLD))

    assert client.put(f"/api/v1/drafts/{OLD}/schedule", json=SCHEDULE_CFG).status_code == 200
    assert len(schedule_store.rows) == 1

    resp = _decide(client, NEW, 3)
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "approved"
    assert body["revision"] == 4
    assert body["replacesDraftId"] == OLD
    assert body["replacedByDraftId"] is None

    old_view = client.get(f"/api/v1/drafts/{OLD}").json()
    assert old_view["status"] == "replaced"
    assert old_view["revision"] == 8
    assert old_view["replacedByDraftId"] == NEW

    # Schedule moved, not duplicated, settings preserved.
    assert len(schedule_store.rows) == 1
    assert schedule_store.rows[0]["_id"] == OLD
    assert schedule_store.rows[0]["draftId"] == NEW
    assert schedule_store.rows[0]["revision"] == 4
    assert client.get(f"/api/v1/drafts/{NEW}/schedule").json() == {
        "enabled": True,
        "time": "07:00",
        "timezone": "Europe/Berlin",
        "nextRunAt": DUE.isoformat(),
    }

    # Repeated approve on already-approved replacement pointing to already-replaced old draft is a no-op 200.
    retry = _decide(client, NEW, 4)
    assert retry.status_code == 200
    assert retry.json()["revision"] == 4
    assert client.get(f"/api/v1/drafts/{OLD}").json()["revision"] == 8
    assert len(schedule_store.rows) == 1


@pytest.mark.parametrize("old_status", ["ready", "tested", "rejected", None])
def test_approve_replacement_skips_transfer_when_old_not_approved(env, old_status):
    client, draft_store, schedule_store = env
    if old_status is not None:
        draft_store.insert_one(_draft_doc(OLD, status=old_status, revision=4))
    draft_store.insert_one(_draft_doc(NEW, status="tested", revision=2, replaces=OLD))

    resp = _decide(client, NEW, 2)
    assert resp.status_code == 200
    assert resp.json()["status"] == "approved"
    assert resp.json()["replacedByDraftId"] is None
    assert len(schedule_store.rows) == 0

    if old_status is None:
        assert draft_store.find_one({"draftId": OLD}) is None
    else:
        old_doc = draft_store.find_one({"draftId": OLD})
        assert old_doc["status"] == old_status
        assert old_doc["revision"] == 4
        assert old_doc["replacedByDraftId"] is None


def test_schedule_transfer_failure_returns_503_and_retry_finishes(env, monkeypatch):
    client, draft_store, schedule_store = env
    draft_store.insert_one(_draft_doc(OLD, status="approved", revision=7))
    draft_store.insert_one(_draft_doc(NEW, status="tested", revision=3, replaces=OLD))
    assert client.put(f"/api/v1/drafts/{OLD}/schedule", json=SCHEDULE_CFG).status_code == 200

    real_update = schedule_store.find_one_and_update
    fail_once = {"active": True}

    def flaky_schedule_update(*args, **kwargs):
        if fail_once["active"]:
            fail_once["active"] = False
            raise PyMongoError("mongo down")
        return real_update(*args, **kwargs)

    monkeypatch.setattr(schedule_store, "find_one_and_update", flaky_schedule_update)

    first = _decide(client, NEW, 3)
    assert first.status_code == 503
    assert first.json()["detail"]

    # Replacement is approved, old draft is still approved with claim hidden from GET.
    new_view = client.get(f"/api/v1/drafts/{NEW}").json()
    assert new_view["status"] == "approved"
    assert new_view["revision"] == 4
    old_view = client.get(f"/api/v1/drafts/{OLD}").json()
    assert old_view["status"] == "approved"
    assert old_view["revision"] == 7
    assert old_view["replacedByDraftId"] is None

    # Retrying approve with current revision finishes step (b).
    second = _decide(client, NEW, 4)
    assert second.status_code == 200
    assert second.json()["status"] == "approved"
    assert second.json()["revision"] == 4

    old_after = client.get(f"/api/v1/drafts/{OLD}").json()
    assert old_after["status"] == "replaced"
    assert old_after["revision"] == 8
    assert old_after["replacedByDraftId"] == NEW
    assert len(schedule_store.rows) == 1
    assert schedule_store.rows[0]["draftId"] == NEW


def test_old_draft_replace_failure_after_transfer_returns_503_and_retry_is_idempotent(env, monkeypatch):
    client, draft_store, schedule_store = env
    draft_store.insert_one(_draft_doc(OLD, status="approved", revision=7))
    draft_store.insert_one(_draft_doc(NEW, status="tested", revision=3, replaces=OLD))
    assert client.put(f"/api/v1/drafts/{OLD}/schedule", json=SCHEDULE_CFG).status_code == 200

    real_update = draft_store.find_one_and_update
    fail_once = {"active": True}

    def flaky_draft_update(query, update, return_document=ReturnDocument.BEFORE):
        if fail_once["active"] and query.get("draftId") == OLD and update.get("$set", {}).get("status") == "replaced":
            fail_once["active"] = False
            raise PyMongoError("mongo down")
        return real_update(query, update, return_document=return_document)

    monkeypatch.setattr(draft_store, "find_one_and_update", flaky_draft_update)

    first = _decide(client, NEW, 3)
    assert first.status_code == 503
    assert len(schedule_store.rows) == 1
    assert schedule_store.rows[0]["draftId"] == NEW
    assert client.get(f"/api/v1/drafts/{OLD}").json()["status"] == "approved"

    second = _decide(client, NEW, 4)
    assert second.status_code == 200
    old_after = client.get(f"/api/v1/drafts/{OLD}").json()
    assert old_after["status"] == "replaced"
    assert old_after["revision"] == 8
    assert old_after["replacedByDraftId"] == NEW
    assert len(schedule_store.rows) == 1


def test_repeated_approve_without_replaces_stays_409(env):
    client, draft_store, _ = env
    draft_store.insert_one(_draft_doc(OLD, status="tested", revision=2))
    assert _decide(client, OLD, 2).status_code == 200
    repeat = _decide(client, OLD, 3)
    assert repeat.status_code == 409
    assert repeat.json() == {"detail": drafts.WRONG_STATE_DETAIL}


def test_second_replacement_after_first_returns_409_and_is_not_approved(env):
    client, draft_store, _ = env
    draft_store.insert_one(_draft_doc(OLD, status="approved", revision=7))
    draft_store.insert_one(_draft_doc(NEW, status="tested", revision=3, replaces=OLD))
    draft_store.insert_one(_draft_doc(OTHER, status="tested", revision=3, replaces=OLD))

    assert _decide(client, NEW, 3).status_code == 200
    second = _decide(client, OTHER, 3)
    assert second.status_code == 409
    assert second.json() == {"detail": "Another change was approved in the meantime."}

    assert client.get(f"/api/v1/drafts/{OTHER}").json()["status"] == "tested"
    assert client.get(f"/api/v1/drafts/{OLD}").json()["replacedByDraftId"] == NEW


def test_concurrent_replacement_approvals_only_first_wins(env, monkeypatch):
    client, draft_store, schedule_store = env
    draft_store.insert_one(_draft_doc(OLD, status="approved", revision=7))
    draft_store.insert_one(_draft_doc(NEW, status="tested", revision=3, replaces=OLD))
    draft_store.insert_one(_draft_doc(OTHER, status="tested", revision=3, replaces=OLD))
    assert client.put(f"/api/v1/drafts/{OLD}/schedule", json=SCHEDULE_CFG).status_code == 200

    real_update = draft_store.find_one_and_update
    gate = Barrier(2)

    def synchronized_update(query, update, return_document=ReturnDocument.BEFORE):
        if (
            query.get("draftId") == OLD
            and query.get("status") == "approved"
            and query.get("replacedByDraftId") is None
            and "replacedByDraftId" in update.get("$set", {})
            and "status" not in update.get("$set", {})
        ):
            gate.wait(3)
        return real_update(query, update, return_document=return_document)

    monkeypatch.setattr(draft_store, "find_one_and_update", synchronized_update)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(_decide, client, NEW, 3),
            pool.submit(_decide, client, OTHER, 3),
        ]
        results = {NEW: futures[0].result(), OTHER: futures[1].result()}

    statuses = sorted(r.status_code for r in results.values())
    assert statuses == [200, 409]
    winner = next(did for did, r in results.items() if r.status_code == 200)
    loser = next(did for did, r in results.items() if r.status_code == 409)
    assert results[loser].json() == {"detail": "Another change was approved in the meantime."}

    assert client.get(f"/api/v1/drafts/{winner}").json()["status"] == "approved"
    assert client.get(f"/api/v1/drafts/{loser}").json()["status"] == "tested"
    old_view = client.get(f"/api/v1/drafts/{OLD}").json()
    assert old_view["status"] == "replaced"
    assert old_view["replacedByDraftId"] == winner
    assert len(schedule_store.rows) == 1
    assert schedule_store.rows[0]["draftId"] == winner


def test_rejected_replacement_never_holds_claim(env):
    client, draft_store, _ = env
    draft_store.insert_one(_draft_doc(OLD, status="approved", revision=7))
    draft_store.insert_one(_draft_doc(NEW, status="tested", revision=3, replaces=OLD))
    draft_store.insert_one(_draft_doc(OTHER, status="tested", revision=3, replaces=OLD))

    reject = _decide(client, NEW, 3, decision="reject")
    assert reject.status_code == 200
    assert reject.json()["status"] == "rejected"
    assert draft_store.find_one({"draftId": OLD})["replacedByDraftId"] is None

    # Another replacement can still be approved.
    approve_other = _decide(client, OTHER, 3)
    assert approve_other.status_code == 200
    assert client.get(f"/api/v1/drafts/{OLD}").json()["replacedByDraftId"] == OTHER


def test_failed_approve_cas_releases_claim(env, monkeypatch):
    client, draft_store, _ = env
    draft_store.insert_one(_draft_doc(OLD, status="approved", revision=7))
    draft_store.insert_one(_draft_doc(NEW, status="tested", revision=3, replaces=OLD))
    draft_store.insert_one(_draft_doc(OTHER, status="tested", revision=3, replaces=OLD))

    real_update = draft_store.find_one_and_update
    fail_approve = {"active": True}

    def fail_new_approve(query, update, return_document=ReturnDocument.BEFORE):
        if (
            fail_approve["active"]
            and query.get("draftId") == NEW
            and update.get("$set", {}).get("status") == "approved"
        ):
            fail_approve["active"] = False
            raise PyMongoError("storage blip")
        return real_update(query, update, return_document=return_document)

    monkeypatch.setattr(draft_store, "find_one_and_update", fail_new_approve)

    failed = _decide(client, NEW, 3)
    assert failed.status_code == 503
    old_doc = draft_store.find_one({"draftId": OLD})
    assert old_doc["status"] == "approved"
    assert old_doc["revision"] == 7
    assert old_doc["replacedByDraftId"] is None
    assert draft_store.find_one({"draftId": NEW})["status"] == "tested"

    # Second replacement can now claim and win.
    assert _decide(client, OTHER, 3).status_code == 200
    assert client.get(f"/api/v1/drafts/{OLD}").json()["replacedByDraftId"] == OTHER


def test_failed_trial_approve_never_claims_old_draft(env):
    client, draft_store, _ = env
    draft_store.insert_one(_draft_doc(OLD, status="approved", revision=7))
    draft_store.insert_one(
        _draft_doc(NEW, status="tested", revision=3, replaces=OLD, trial_status="failed")
    )

    resp = _decide(client, NEW, 3)
    assert resp.status_code == 409
    assert draft_store.find_one({"draftId": OLD})["replacedByDraftId"] is None


def test_replaced_draft_returns_409_on_mutating_endpoints(env):
    client, draft_store, _ = env
    draft_store.insert_one(_draft_doc(OLD, status="approved", revision=7))
    draft_store.insert_one(_draft_doc(NEW, status="tested", revision=3, replaces=OLD))
    assert _decide(client, NEW, 3).status_code == 200

    old_get = client.get(f"/api/v1/drafts/{OLD}")
    assert old_get.status_code == 200
    assert old_get.json()["status"] == "replaced"
    assert old_get.json()["replacedByDraftId"] == NEW
    rev = old_get.json()["revision"]

    assert client.post(f"/api/v1/drafts/{OLD}/runs", json={"revision": rev}).status_code == 409
    assert client.get(f"/api/v1/drafts/{OLD}/schedule").status_code == 409
    assert client.put(
        f"/api/v1/drafts/{OLD}/schedule",
        json={**SCHEDULE_CFG, "revision": rev},
    ).status_code == 409
    assert client.post(
        f"/api/v1/drafts/{OLD}/changes",
        json={"revision": rev, "message": "Change time to 08:00"},
    ).status_code == 409
    assert client.post(
        f"/api/v1/drafts/{OLD}/trial",
        json={"revision": rev, "confirmed": True},
    ).status_code == 409
    assert _decide(client, OLD, rev, decision="approve").status_code == 409
    assert _decide(client, OLD, rev, decision="reject").status_code == 409


def test_concurrent_same_replacement_does_not_release_approved_claim(env, monkeypatch):
    client, draft_store, schedule_store = env
    draft_store.insert_one(_draft_doc(OLD, status="approved", revision=7))
    draft_store.insert_one(_draft_doc(NEW, status="tested", revision=3, replaces=OLD))
    draft_store.insert_one(_draft_doc(OTHER, status="tested", revision=3, replaces=OLD))
    assert client.put(f"/api/v1/drafts/{OLD}/schedule", json=SCHEDULE_CFG).status_code == 200

    real_claim = drafts._claim_old_draft
    real_finalize = drafts._finalize_replacement

    a_claimed = Event()
    b_checked_claim = Event()
    a_approved_and_paused = Event()
    allow_a_finalize = Event()
    thread_state = {"claim_calls": 0, "lock": Lock()}

    def staged_claim(collection, old_draft_id, new_draft_id):
        with thread_state["lock"]:
            thread_state["claim_calls"] += 1
            call_no = thread_state["claim_calls"]
        if new_draft_id == NEW and call_no == 1:
            result = real_claim(collection, old_draft_id, new_draft_id)
            assert result is True
            a_claimed.set()
            assert b_checked_claim.wait(timeout=3)
            return result
        if new_draft_id == NEW and call_no == 2:
            assert a_claimed.wait(timeout=3)
            result = real_claim(collection, old_draft_id, new_draft_id)
            assert result is True
            b_checked_claim.set()
            assert a_approved_and_paused.wait(timeout=3)
            return result
        return real_claim(collection, old_draft_id, new_draft_id)

    def staged_finalize(collection, old_draft_id, new_draft_id):
        if new_draft_id == NEW:
            a_approved_and_paused.set()
            assert allow_a_finalize.wait(timeout=3)
        return real_finalize(collection, old_draft_id, new_draft_id)

    monkeypatch.setattr(drafts, "_claim_old_draft", staged_claim)
    monkeypatch.setattr(drafts, "_finalize_replacement", staged_finalize)

    with ThreadPoolExecutor(max_workers=2) as pool:
        future_a = pool.submit(_decide, client, NEW, 3)
        # Server workers can enter in a different order than submitted requests.
        assert a_claimed.wait(timeout=3)
        future_b = pool.submit(_decide, client, NEW, 3)

        # Wait until B finishes and fails with 409 while A is still paused before finalize.
        res_b = future_b.result(timeout=5)
        assert res_b.status_code == 409
        assert res_b.json() == {"detail": drafts.STALE_REVISION_DETAIL}

        # Claim must still be held by NEW so OTHER cannot claim OLD while NEW is approved.
        old_mid = draft_store.find_one({"draftId": OLD})
        assert old_mid["status"] == "approved"
        assert old_mid["replacedByDraftId"] == NEW
        other_resp = _decide(client, OTHER, 3)
        assert other_resp.status_code == 409
        assert other_resp.json() == {"detail": drafts.ANOTHER_CHANGE_APPROVED_DETAIL}

        allow_a_finalize.set()
        res_a = future_a.result(timeout=5)
        assert res_a.status_code == 200

    assert client.get(f"/api/v1/drafts/{NEW}").json()["status"] == "approved"
    assert client.get(f"/api/v1/drafts/{OTHER}").json()["status"] == "tested"
    old_final = client.get(f"/api/v1/drafts/{OLD}").json()
    assert old_final["status"] == "replaced"
    assert old_final["replacedByDraftId"] == NEW
    assert len(schedule_store.rows) == 1
    assert schedule_store.rows[0]["draftId"] == NEW


def test_approve_write_raises_after_apply_keeps_claim_and_retry_finalizes(env, monkeypatch):
    client, draft_store, schedule_store = env
    draft_store.insert_one(_draft_doc(OLD, status="approved", revision=7))
    draft_store.insert_one(_draft_doc(NEW, status="tested", revision=3, replaces=OLD))
    draft_store.insert_one(_draft_doc(OTHER, status="tested", revision=3, replaces=OLD))
    assert client.put(f"/api/v1/drafts/{OLD}/schedule", json=SCHEDULE_CFG).status_code == 200

    real_update = draft_store.find_one_and_update
    fail_once = {"active": True}

    def apply_then_raise(query, update, return_document=ReturnDocument.BEFORE):
        result = real_update(query, update, return_document=return_document)
        if (
            fail_once["active"]
            and query.get("draftId") == NEW
            and update.get("$set", {}).get("status") == "approved"
        ):
            fail_once["active"] = False
            raise PyMongoError("network drop after commit")
        return result

    monkeypatch.setattr(draft_store, "find_one_and_update", apply_then_raise)

    first = _decide(client, NEW, 3)
    assert first.status_code == 503
    assert draft_store.find_one({"draftId": NEW})["status"] == "approved"
    assert draft_store.find_one({"draftId": NEW})["revision"] == 4
    old_doc = draft_store.find_one({"draftId": OLD})
    assert old_doc["status"] == "approved"
    assert old_doc["replacedByDraftId"] == NEW

    # Another replacement cannot steal the claim while NEW is approved.
    blocked = _decide(client, OTHER, 3)
    assert blocked.status_code == 409
    assert blocked.json() == {"detail": drafts.ANOTHER_CHANGE_APPROVED_DETAIL}

    # Retrying approve on NEW finishes finalization.
    retry = _decide(client, NEW, 4)
    assert retry.status_code == 200
    assert retry.json()["status"] == "approved"
    old_after = client.get(f"/api/v1/drafts/{OLD}").json()
    assert old_after["status"] == "replaced"
    assert old_after["replacedByDraftId"] == NEW
    assert len(schedule_store.rows) == 1
    assert schedule_store.rows[0]["draftId"] == NEW


def test_approve_write_and_reread_both_fail_keeps_claim(env, monkeypatch):
    client, draft_store, _ = env
    draft_store.insert_one(_draft_doc(OLD, status="approved", revision=7))
    draft_store.insert_one(_draft_doc(NEW, status="tested", revision=3, replaces=OLD))
    draft_store.insert_one(_draft_doc(OTHER, status="tested", revision=3, replaces=OLD))

    real_update = draft_store.find_one_and_update
    real_find = draft_store.find_one
    state = {"fail_write": True, "fail_reread": False}

    def flaky_update(query, update, return_document=ReturnDocument.BEFORE):
        if (
            state["fail_write"]
            and query.get("draftId") == NEW
            and update.get("$set", {}).get("status") == "approved"
        ):
            state["fail_write"] = False
            state["fail_reread"] = True
            raise PyMongoError("write error")
        return real_update(query, update, return_document=return_document)

    def flaky_find(query):
        if state["fail_reread"] and query.get("draftId") == NEW:
            state["fail_reread"] = False
            raise PyMongoError("read error")
        return real_find(query)

    monkeypatch.setattr(draft_store, "find_one_and_update", flaky_update)
    monkeypatch.setattr(draft_store, "find_one", flaky_find)

    first = _decide(client, NEW, 3)
    assert first.status_code == 503
    old_doc = draft_store.find_one({"draftId": OLD})
    assert old_doc["status"] == "approved"
    assert old_doc["replacedByDraftId"] == NEW

    # Claim is held so OTHER is blocked; NEW can approve again and continue.
    assert _decide(client, OTHER, 3).status_code == 409
    retry = _decide(client, NEW, 3)
    assert retry.status_code == 200
    assert client.get(f"/api/v1/drafts/{OLD}").json()["status"] == "replaced"
    assert client.get(f"/api/v1/drafts/{OLD}").json()["replacedByDraftId"] == NEW


def test_rejecting_replacement_releases_claim_it_holds(env):
    client, draft_store, _ = env
    old = _draft_doc(OLD, status="approved", revision=7)
    old["replacedByDraftId"] = NEW
    draft_store.insert_one(old)
    draft_store.insert_one(_draft_doc(NEW, status="tested", revision=3, replaces=OLD))
    draft_store.insert_one(_draft_doc(OTHER, status="tested", revision=3, replaces=OLD))

    # OTHER cannot claim while NEW holds the stale claim.
    assert _decide(client, OTHER, 3).status_code == 409

    reject = _decide(client, NEW, 3, decision="reject")
    assert reject.status_code == 200
    assert reject.json()["status"] == "rejected"
    assert draft_store.find_one({"draftId": OLD})["replacedByDraftId"] is None

    # After rejection clears the claim, OTHER can approve and replace OLD.
    approve_other = _decide(client, OTHER, 3)
    assert approve_other.status_code == 200
    assert client.get(f"/api/v1/drafts/{OLD}").json()["replacedByDraftId"] == OTHER
