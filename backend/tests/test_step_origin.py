from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from app.ai_provider import _to_backend_draft_result
from app.draft_provider import DraftResult, Step
from tests.test_drafts import RECORDING_ID, env  # noqa: F401


def _fake_ai_result(steps: list[object], *, goal: str = "Copy invoice rows") -> SimpleNamespace:
    return SimpleNamespace(
        goal=goal,
        steps=steps,
        questions=[],
        model_dump_json=lambda by_alias=True: '{"ok": true}',
    )


@pytest.mark.parametrize("origin", ["recorded", "added", None])
def test_step_origin_accepts_valid_values(origin):
    step = Step(id="s1", label="Open Gmail", effect="read", app="gmail", origin=origin)
    assert step.origin == origin


def test_step_origin_defaults_to_none_when_omitted():
    step = Step(id="s1", label="Open Gmail", effect="read", app="gmail")
    assert step.origin is None


@pytest.mark.parametrize(
    "bad_origin",
    ["inferred", "manual", "RECORDED", "", 123, True, ["recorded"], {"origin": "recorded"}],
)
def test_step_origin_rejects_invalid_values(bad_origin):
    with pytest.raises(ValidationError):
        Step(id="s1", label="Open Gmail", effect="read", app="gmail", origin=bad_origin)


@pytest.mark.parametrize("origin", ["recorded", "added", None])
def test_to_backend_draft_result_preserves_origin(origin):
    ai_step = SimpleNamespace(
        id="s1",
        label="Read inbox",
        effect="read",
        app="gmail",
        origin=origin,
    )
    result = _to_backend_draft_result(_fake_ai_result([ai_step]))
    assert result.steps[0].origin == origin


def test_to_backend_draft_result_legacy_missing_origin_defaults_to_none():
    legacy_step = SimpleNamespace(id="s1", label="Read inbox", effect="read", app="gmail")
    result = _to_backend_draft_result(_fake_ai_result([legacy_step]))
    assert result.steps[0].origin is None


def test_api_persists_and_returns_step_origin_in_detail_and_list(env, monkeypatch):  # noqa: F811
    collection, _, client = env
    provider = Mock()
    provider.create_draft.return_value = DraftResult(
        goal="Copy invoice rows",
        steps=[
            Step(id="s1", label="Open Gmail", effect="read", app="gmail", origin="recorded"),
            Step(id="s2", label="Add summary email", effect="send", app="gmail", origin="added"),
            Step(id="s3", label="Append row", effect="write", app="excel", origin=None),
        ],
        questions=[],
        state={"provider": "ai", "draft": "{}"},
    )
    monkeypatch.setattr("app.drafts.get_draft_provider", lambda: provider)

    create = client.post("/api/v1/drafts", json={"recordingId": RECORDING_ID})
    assert create.status_code == 202
    draft_id = create.json()["draftId"]

    detail = client.get(f"/api/v1/drafts/{draft_id}")
    assert detail.status_code == 200
    detail_origins = [s.get("origin") for s in detail.json()["steps"]]
    assert detail_origins == ["recorded", "added", None]

    stored = collection.find_one({"draftId": draft_id})
    stored_origins = [s.get("origin") for s in stored["steps"]]
    assert stored_origins == ["recorded", "added", None]

    listed = client.get("/api/v1/drafts")
    assert listed.status_code == 200
    matching = [d for d in listed.json() if d["draftId"] == draft_id]
    assert len(matching) == 1
    assert [s.get("origin") for s in matching[0]["steps"]] == ["recorded", "added", None]
