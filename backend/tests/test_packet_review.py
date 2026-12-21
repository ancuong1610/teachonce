import json

import pytest
from teachonce_ai.backend_packet import adapt_backend_packet

from app.packet import build_packet
from app.recordings import RecordedSession


def packet(nodes, events, *, approved=True, allowed=True, description=""):
    session = {
        "id": "test",
        "version": "1.0",
        "workflowName": "Check invoices",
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
        "events": [{"type": 2, "timestamp": 1100, "data": {"node": {"childNodes": nodes}}}],
        "captures": [],
    }
    if approved is not None:
        session["review"] = {
            "approved": approved,
            "allowedForAI": allowed,
            "taskDescription": description,
            "reviewedAt": 4000,
        }
    for i, data in enumerate(events):
        session["events"].append({"type": 3, "timestamp": 1200 + i, "data": data})
    return build_packet(RecordedSession.model_validate(session), "a" * 32)


def control(key, tag="button", text="", **attrs):
    return {
        "id": key,
        "tagName": tag,
        "attributes": attrs,
        "childNodes": [{"id": key + 100, "type": 3, "textContent": text}],
    }


def click(key):
    return {"source": 2, "type": 2, "id": key}


def test_reviewed_buttons_and_description_survive_adapter():
    description = "Add invoice rows. " * 20
    data = packet(
        [control(1, text="Delete"), control(2, text="Ignored", **{"aria-label": "Search"})],
        [click(1), click(2)],
        description=description,
    )
    assert data["goalHint"]["summary"] == description.strip()
    result = adapt_backend_packet(data)
    assert result.user_annotations == [{"kind": "task_description", "text": description.strip()}]
    assert [a.target.visible_text for a in result.actions] == ["Delete", "Search"]
    assert result.privacy.reviewed_by_user and result.privacy.allowed_for_ai


@pytest.mark.parametrize("approved,allowed", [(None, False), (True, False)])
def test_no_ai_permission(approved, allowed):
    data = packet(
        [control(1, text="Hidden")],
        [click(1)],
        approved=approved,
        allowed=allowed,
        description="Hidden",
    )
    assert "Hidden" not in json.dumps(data)
    assert data["actions"][0]["target"] == "button"
    assert data["privacy"]["reviewedByUser"] is bool(approved)
    assert not data["privacy"]["allowedForAI"]
    assert data["session"]["taskName"] == "Recorded task"
    assert data["phases"][0]["label"] == "Phase 1"


@pytest.mark.parametrize("secret", ["PIN 1234", "passphrase open sesame"])
def test_secret_labels_are_filtered(secret):
    data = packet([control(1, text=secret)], [click(1)], description=secret)
    assert secret not in json.dumps(data)
    assert data["actions"][0]["target"] == "button"


def test_private_values_do_not_become_targets():
    nodes = [
        control(1, "div", "Hidden", role="gridcell"),
        control(2, "div", "Hidden", role="textbox", **{"aria-label": "Invoice number"}),
        control(3, "textarea", "Hidden"),
        control(4, "div", "Hidden", role="button", contenteditable="true"),
        control(5, "button", "Bearer Hidden"),
        control(6, "div", "Hidden"),
    ]
    typing = {"source": 5, "id": 2, "text": "Hidden"}
    data = packet(
        nodes,
        [click(1), typing, typing, click(3), click(4), click(5), click(6)],
        description="password=Hidden",
    )
    assert "Hidden" not in json.dumps(data)
    assert [a["target"] for a in data["actions"]] == [
        "gridcell",
        "Invoice number",
        "textarea",
        "button",
        "button",
        "element",
    ]
    assert data["goalHint"]["userAnnotations"] == []
    adapt_backend_packet(data)


def test_rrweb_mutations_update_and_discard_control_labels():
    nodes = [control(1, "div", "Before", role="menuitem")]
    data = packet(
        nodes,
        [
            {"source": 0, "texts": [{"id": 101, "value": "After"}]},
            click(1),
            {"source": 0, "attributes": [{"id": 1, "attributes": {"aria-label": "Options"}}]},
            click(1),
            {"source": 0, "removes": [{"id": 1}], "adds": [{"node": control(2, text="New")}]},
            click(1),
            click(2),
        ],
    )
    assert [a["target"] for a in data["actions"]] == ["After", "Options", "element", "New"]


def test_controls_nested_in_gridcell_do_not_leak_data():
    parent = control(1, "div", role="gridcell")
    parent["childNodes"].append(control(2, "a", "Hidden"))
    data = packet([parent], [click(2)])
    assert data["actions"][0]["target"] == "a"
