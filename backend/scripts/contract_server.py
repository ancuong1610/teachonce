"""The real API with in-memory storage and fake executors, for the UI contract tests.

Test use only. Routes, validation and serializers are the app's own; MongoDB,
drafting and the live executor are replaced, so nothing outside this process is
read or written. Started by scripts/contract-test.mjs from an empty directory,
so no .env file is picked up.
"""

import os
import subprocess
import sys
from types import SimpleNamespace

import mongomock
import mongomock.gridfs
import pymongo
import uvicorn

PORT = int(sys.argv[1])
DASHBOARD_ORIGIN = "http://localhost:5173"
STORE = mongomock.MongoClient()

os.environ.update(
    TEACHONCE_DRAFT_PROVIDER="simulated",
    TEACHONCE_SPREADSHEET="sheets",
    TEACHONCE_GOOGLE_DASHBOARD_ORIGIN=DASHBOARD_ORIGIN,
)
mongomock.gridfs.enable_gridfs_integration()
pymongo.MongoClient = lambda *_a, **_k: STORE  # before the app imports it

from app import draft_provider, runs  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.main import app  # noqa: E402
from app.trial_runner import PreviewResult  # noqa: E402

LIVE = {
    "live_run_enabled": True,
    "live_run_container_name": "contract-fake",
    "live_run_spreadsheet_id": "fake-sheet",
    "live_run_sheet_name": "Invoices",
    "live_run_label_id": "handled",
}
OUTCOMES = {
    "ok": {"status": "succeeded", "counts": {"found": 2, "written": 2}},
    "held": {
        "status": "unknown", "error_code": "run_outcome_unknown",
        "counts": {"found": 3, "written": 1, "skipped": 2},
        "held": [{"sender": "billing@example.test", "subject": "Invoice 1"}],
        "not_done": 1, "summary_sent": False,
    },
}
current = {"outcome": "ok", "outdated": None, "preview": None, "trialFails": False}


def _never(*_a, **_k):
    raise AssertionError("the contract server must not execute anything")


def _restore(_drafting, _state):
    steps = [SimpleNamespace(capability=c, config=[]) for c in (
        "gmail.search_messages", "google_sheets.append_rows",
        "gmail.mark_processed", "gmail.send_message")]
    return SimpleNamespace(workflow_draft=SimpleNamespace(steps=steps))


# Every way into n8n or Docker is a child process: none may start.
subprocess.Popen = _never
runs._import_drafting = lambda: None
runs.restore_ai_draft = _restore
runs._outdated_reason = lambda _: current["outdated"]


def _preview(_self, _state):
    if current["preview"] is None:
        raise draft_provider.PreviewUnavailableError()
    ok = current["preview"] == "ok"
    return PreviewResult(
        status="succeeded" if ok else "failed",
        error_category=None if ok else "auth_expired",
        email_count=1,
        email={"From": "billing@example.test", "Subject": "Invoice 1",
               "internalDate": "1700000000000", "snippet": "Total 12.00"},
        columns=[{"name": "Amount", "source": "snippet", "value": "12.00"}],
    )


draft_provider.SimulatedDraftProvider.preview_trial = _preview
# The server runs with Google Sheets, so the invented steps must say so too.
draft_provider._SIMULATED_STEPS[:] = [
    s.model_copy(update={"app": "sheets"}) if s.app == "excel" else s
    for s in draft_provider._SIMULATED_STEPS
]
_run_trial = draft_provider.SimulatedDraftProvider.run_trial


def _trial(self, state, **kwargs):
    if current["trialFails"]:
        raise RuntimeError("invented failure")
    return _run_trial(self, state, **kwargs)


draft_provider.SimulatedDraftProvider.run_trial = _trial
runs.extract_confirmed_send_to = lambda *_: "owner@example.test"
runs._maybe_send_failure_email = lambda *_a, **_k: None
runs.get_run_runner = lambda _setup: (lambda **_k: runs.RunOutcome(**OUTCOMES[current["outcome"]]))


@app.post("/__contract__/setup")
def setup(body: dict):
    """Switch the fake world. Each call states the whole of it."""
    current["outcome"] = body.get("outcome", "ok")
    current["outdated"] = body.get("outdated")
    current["preview"] = body.get("preview")
    current["trialFails"] = bool(body.get("trialFails"))
    LIVE["live_run_sheet_name"] = body.get("sheet", "Invoices")
    for key, value in LIVE.items():
        setattr(settings, key, value if body.get("live") else type(value)())
    bindings = STORE.teachonce.google_connections
    bindings.delete_many({})
    for name, grant in body.get("grants", {}).items():
        bindings.insert_one({
            "_id": name, "grantStatus": grant, "container": "contract-fake",
            "n8nCredentialId": f"fake-{name}", "subject": f"subject-{name}",
            "account": f"{name}@example.test", "version": 1,
        })
    settings.google_connections_enabled = bool(body.get("signIn"))
    settings.google_client_id = "fake-client"
    settings.google_client_secret = type(settings.google_client_secret)("fake-secret")
    settings.google_n8n_container_name = "contract-fake"
    return {}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
