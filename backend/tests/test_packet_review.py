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
    # Without a digit ("open sesame") a bare phrase is ordinary text in a description.
    description = secret if any(c.isdigit() for c in secret) else ""
    data = packet([control(1, text=secret)], [click(1)], description=description)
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
    assert data["goalHint"]["userAnnotations"] == [
        {"kind": "task_description", "text": "password is [removed]"}
    ]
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


def text_node(key, value):
    return {"id": key, "type": 3, "textContent": value}


def element(key, tag, children=(), **attrs):
    return {"id": key, "tagName": tag, "attributes": attrs, "childNodes": list(children)}


def test_realistic_rrweb_fixture_nested_span_submit_checkbox_and_same_ms_phase_cut():
    session = {
        "id": "rec_1",
        "version": "1.0",
        "workflowName": "Approve invoice",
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
        "review": {
            "approved": True,
            "allowedForAI": True,
            "taskDescription": "Check and send",
            "reviewedAt": 4000,
        },
        "phases": [
            {"id": "first", "at": 999, "title": "Select"},
            {"id": "second", "at": 1200, "title": "Send"},
        ],
        "events": [
            {
                "type": 2,
                "timestamp": 1100,
                "data": {
                    "node": {
                        "id": 1,
                        "type": 0,
                        "childNodes": [
                            element(
                                2,
                                "form",
                                [
                                    element(3, "input", type="CheckBox", **{"aria-label": "Approve"}),
                                    element(
                                        4,
                                        "button",
                                        [element(5, "span", [text_node(6, "Send")])],
                                        type="SUBMIT",
                                    ),
                                ],
                            )
                        ],
                    }
                },
            },
            # Click checkbox + rrweb Input event with isChecked in same ms as phase cut
            {"type": 3, "timestamp": 1200, "data": click(3)},
            {"type": 3, "timestamp": 1200, "data": {"source": 5, "id": 3, "isChecked": True}},
            # Phase cut in the exact same millisecond (1200)
            {
                "type": 5,
                "timestamp": 1200,
                "data": {"tag": "teachonce-phase-cut", "payload": {"id": "second", "title": "Send"}},
            },
            # Click on nested span inside submit button in the same millisecond after cut
            {"type": 3, "timestamp": 1200, "data": click(5)},
        ],
        "captures": [],
    }
    data = build_packet(RecordedSession.model_validate(session), "b" * 32)
    result = adapt_backend_packet(data)
    assert [(a.phase_id, a.kind, a.target.visible_text) for a in result.actions] == [
        ("first", "click", "Approve"),
        ("second", "submit", "Send"),
    ]


def test_nested_controls_and_editable_descendants_are_excluded_and_limits_apply():
    outer_button = element(
        1,
        "button",
        [
            element(2, "span", [text_node(3, "Save")]),
            element(4, "a", [element(5, "span", [text_node(6, "Cancel")])]),
            element(7, "div", [text_node(8, "Secret")], contenteditable="true"),
            element(9, "span", [text_node(10, "draft")]),
        ],
    )
    long_button = element(
        11,
        "button",
        [
            element(12, "span", [text_node(13, "a " * 45)]),
            element(14, "span", [text_node(15, "b " * 45)]),
        ],
    )
    unsafe_button = element(
        16,
        "button",
        [
            element(17, "span", [text_node(18, "Open")]),
            element(19, "span", [text_node(20, "password=123")]),
        ],
    )
    unsafe_joined = element(
        21,
        "button",
        [
            element(22, "span", [text_node(23, "pass")]),
            element(24, "span", [text_node(25, "word")]),
        ],
    )
    data = packet(
        [outer_button, long_button, unsafe_button, unsafe_joined],
        [click(1), click(4), click(11), click(16), click(21)],
    )
    assert [a["target"] for a in data["actions"]] == [
        "Save draft",
        "a",
        "button",
        "Open",
        "pass word",
    ]
    # Also ensure joined text with unsafe token fails back to tag
    unsafe_joined_single = element(
        30,
        "button",
        [
            element(31, "span", [text_node(32, "API")]),
            element(33, "span", [text_node(34, "KEY")]),
        ],
    )
    data2 = packet([unsafe_joined_single], [click(30)])
    assert data2["actions"][0]["target"] == "button"


def test_mutation_next_id_preserves_sibling_order():
    btn = element(1, "button", [element(3, "span", [text_node(30, "World")])])
    data = packet(
        [btn],
        [
            {
                "source": 0,
                "adds": [
                    {
                        "parentId": 1,
                        "nextId": 3,
                        "node": element(2, "span", [text_node(20, "Hello")]),
                    }
                ],
            },
            click(1),
        ],
    )
    assert data["actions"][0]["target"] == "Hello World"


def test_nested_labels_absent_without_ai_permission():
    btn = element(1, "button", [element(2, "span", [text_node(3, "SecretLabel")])], type="submit")
    data = packet([btn], [click(2)], approved=True, allowed=False)
    assert "SecretLabel" not in json.dumps(data)
    assert data["actions"][0]["kind"] == "submit"
    assert data["actions"][0]["target"] == "button"


def test_radio_and_aria_roles_controls_and_input_suppression():
    nodes = [
        element(1, "input", type="RADIO", **{"aria-label": "Option A"}),
        element(2, "div", [element(3, "span", [text_node(4, "Agree")])], role="checkbox"),
        element(5, "div", [element(6, "span", [text_node(7, "Monthly")])], role="radio"),
        element(8, "div", [element(9, "span", [text_node(10, "EUR")])], role="option"),
        element(11, "div", [element(12, "span", [text_node(13, "Hidden")])], role="combobox"),
    ]
    data = packet(
        nodes,
        [
            click(1),
            {"source": 5, "id": 1, "isChecked": True},
            click(3),
            {"source": 5, "id": 2, "isChecked": True},
            click(6),
            {"source": 5, "id": 5, "isChecked": True},
            click(9),
            click(12),
        ],
    )
    assert "Hidden" not in json.dumps(data)
    assert [(a["kind"], a["target"]) for a in data["actions"]] == [
        ("click", "Option A"),
        ("click", "Agree"),
        ("click", "Monthly"),
        ("click", "option"),
        ("click", "combobox"),
    ]


def test_form_a_link_and_option_never_read_descendant_text():
    nodes = [
        element(1, "form", [element(2, "span", [text_node(3, "Secret form")])]),
        element(4, "a", [element(5, "span", [text_node(6, "Invoice subject")])]),
        element(7, "div", [element(8, "span", [text_node(9, "Email subject")])], role="link"),
        element(10, "div", [element(11, "span", [text_node(12, "Account EUR")])], role="option"),
    ]
    data = packet(nodes, [click(2), click(5), click(8), click(11)])
    assert [a["target"] for a in data["actions"]] == ["form", "a", "link", "option"]
    dumped = json.dumps(data)
    for secret in ("Secret form", "Invoice subject", "Email subject", "Account EUR"):
        assert secret not in dumped


def test_equal_phase_timestamps_do_not_skip_phase():
    session = {
        "id": "eq",
        "version": "1.0",
        "workflowName": "Equal timestamps",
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
        "review": {"approved": True, "allowedForAI": True, "reviewedAt": 4000},
        "phases": [
            {"id": "p1", "at": 999, "title": "First"},
            {"id": "p2", "at": 1500, "title": "Second"},
            {"id": "p3", "at": 1500, "title": "Third"},
        ],
        "events": [
            {"type": 3, "timestamp": 1200, "data": click(1)},
            {"type": 3, "timestamp": 1500, "data": click(2)},
            {"type": 3, "timestamp": 1500, "data": click(3)},
        ],
        "captures": [],
    }
    data = build_packet(RecordedSession.model_validate(session), "c" * 32)
    assert [a["phaseId"] for a in data["actions"]] == ["p1", "p2", "p2"]


def test_phase_cut_skips_middle_phase_without_cut():
    session = {
        "id": "skip",
        "version": "1.0",
        "workflowName": "Skip middle",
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
        "review": {"approved": True, "allowedForAI": True, "reviewedAt": 4000},
        "phases": [
            {"id": "p1", "at": 999, "title": "First"},
            {"id": "p2", "at": 1500, "title": "Middle"},
            {"id": "p3", "at": 2000, "title": "Third"},
        ],
        "events": [
            {"type": 3, "timestamp": 1200, "data": click(1)},
            {
                "type": 5,
                "timestamp": 2000,
                "data": {"tag": "teachonce-phase-cut", "payload": {"id": "p3"}},
            },
            {"type": 3, "timestamp": 2000, "data": click(2)},
        ],
        "captures": [],
    }
    data = build_packet(RecordedSession.model_validate(session), "d" * 32)
    assert [a["phaseId"] for a in data["actions"]] == ["p1", "p3"]


def test_shared_timestamp_event_after_t_moves_past_all_phases_at_t():
    session = {
        "id": "shared_after",
        "version": "1.0",
        "workflowName": "Shared timestamp after",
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
        "review": {"approved": True, "allowedForAI": True, "reviewedAt": 4000},
        "phases": [
            {"id": "p1", "at": 999, "title": "First"},
            {"id": "p2", "at": 1500, "title": "Second"},
            {"id": "p3", "at": 1500, "title": "Third"},
        ],
        "events": [
            {"type": 3, "timestamp": 1200, "data": click(1)},
            {"type": 3, "timestamp": 1500, "data": click(2)},
            {"type": 3, "timestamp": 2000, "data": click(3)},
        ],
        "captures": [],
    }
    data = build_packet(RecordedSession.model_validate(session), "e" * 32)
    assert [a["phaseId"] for a in data["actions"]] == ["p1", "p2", "p3"]


def described_packet(text, **kwargs):
    return packet([control(1, text="Save")], [click(1)], description=text, **kwargs)


def described(text, **kwargs):
    return described_packet(text, **kwargs)["goalHint"]


@pytest.mark.parametrize(
    "text",
    [
        'Copy the "paid" invoices',
        "Copy invoices / receipts from Gmail",
        "Steps: open Gmail, then Excel",
        "Rechnungen für die Donaudampfschifffahrtsgesellschaftskapitänsmütze kopieren",
        "Tôi chép hóa đơn từ nhà cung cấp Acme vào Excel gồm người gửi, tiêu đề và ngày",
        "Copy invoices & receipts (all of them); it's 50% done!",
        "Look at the token column and the password field in the sheet",
    ],
)
def test_description_keeps_normal_text(text):
    goal = described(text)
    assert goal["summary"] == text
    adapt_backend_packet(described_packet(text))
    assert goal["userAnnotations"] == [{"kind": "task_description", "text": text}]


def test_description_line_breaks_and_control_characters():
    goal = described("Copy invoices\r\nto Excel\t\tnow\n\nplease\x00\u200b\u202e\ue000")
    assert goal["summary"] == "Copy invoices to Excel now please"


def test_description_emails_are_kept_as_typed():
    text = "Send it to anna.meyer@example.com and copy from billing@acme-corp.com"
    assert described(text)["summary"] == text
    long_local = "averyveryverylongusername123456@example.com"
    assert described(f"mail {long_local}")["summary"] == f"mail {long_local}"


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Use ghp_abcdefghijklmnopqrstuvwxyz0123456789 for the repo", "Use [removed] for the repo"),
        ("Use github_pat_11ABCDEFG0abcdefghijkl_mnopqrstuv now", "Use [removed] now"),
        ("Slack xoxb-1234567890-abcdefghijkl here", "Slack [removed] here"),
        ("key sk-abcdefghij1234567890 saved", "key [removed] saved"),
        ("Maps AIzaSyA1234567890abcdefghijklmnopqrstuv saved", "Maps [removed] saved"),
        ("jwt eyJhbGciOiJIUzI1.eyJzdWIiOiIxMjM0.SflKxwRJSMeKKF2QT4 here", "jwt [removed] here"),
        ("header Bearer abcdef123456 sent", "header [removed] sent"),
        ("password: hunter2hunter and more", "password is [removed] and more"),
        ("the PIN = 4711 works", "the PIN is [removed] works"),
        ("secret is blue-horse ok", "secret is [removed] ok"),
        ("token: abc123 ok", "token is [removed] ok"),
        ("api key = zz-99-yy ok", "api key is [removed] ok"),
        ("id A1b2C3d4E5f6G7h8I9j0K1l2M3n4 ok", "id [removed] ok"),
    ],
)
def test_description_removes_only_the_secret(text, expected):
    assert described(text)["summary"] == expected


@pytest.mark.parametrize(
    "text, expected",
    [
        ("password: login-test@example.test, then Excel!", "password is [removed] then Excel!"),
        ("password is a@b.com ok", "password is [removed] ok"),
        ('token = "a@b.com" ok', "token is [removed] ok"),
        ("token =a@b.com ok", "token is [removed] ok"),
        ("pin a@b.com ok", "pin is [removed] ok"),
        ("Send it to anna@example.com", "Send it to anna@example.com"),
        ("Send the password reset to anna@example.com", "Send the password reset to anna@example.com"),
    ],
)
def test_secret_removal_wins_over_keeping_addresses(text, expected):
    from app.packet import description_text

    assert description_text(text) == expected


def test_description_with_removed_parts_passes_the_ai_contract():
    for text in ("Token: abc123 for Gmail", "password=hunter2hunter", "Bearer abcdef123456", "api_key=x1"):
        adapt_backend_packet(described_packet(text))


def test_description_permission_denied_or_unusable_gives_nothing():
    for approved, allowed in [(None, False), (True, False)]:
        data = packet([control(1, text="Save")], [click(1)], approved=approved, allowed=allowed,
                      description="Copy invoices")
        assert "Copy invoices" not in json.dumps(data)
    from app.packet import description_text

    assert description_text(None) == "" and description_text(5) == ""
    assert description_text("  \n\t ") == "" and description_text("x" * 1001) == ""
    assert description_text("x" * 1000) == "x" * 1000


AWKWARD = [
    "ghp_abcdefghijklmnopqrstuvwxyz0123456789", "github_pat_11ABCDEFG0abcdefghijkl_mnopqrstuv",
    "xoxb-1234567890-abcdefghijkl", "sk-abcdefghij1234567890", "AIzaSyA1234567890abcdefghijklmn",
    "eyJhbGciOiJIUzI1.eyJzdWIiOiIxMjM0.SflKxwRJSMeKKF2QT4", "Bearer abcdef123456",
    "Bearer", "bearer [removed]", "PIN 1234", "password hunter2", "password:", "token =",
    "Token: abc", "-token: abc", "_api_key=abc", "api key is x1", "secret : 'a \"b\" c'",
    'say "he said \'password: x\'" ok', "passphrase: \u201cnested \"q\"\u201d", "password",
    "pin\n:\n1234", "x@y.com token: x@y.com", "[removed]", "password: [removed]",
    "-----BEGIN PRIVATE KEY----- abc", "private key: abc", "a" * 24 + "1", "😀 \ue000 \u200d",
]


@pytest.mark.parametrize("text", AWKWARD)
def test_no_description_can_make_the_recording_fail(text):
    for body in (text, f"Copy invoices. {text}", f"{text} then Excel"):
        data = described_packet(body)
        assert adapt_backend_packet(data)  # the real AI InteractionPacket contract


def test_fixture_descriptions_pass_the_contract():
    import pathlib

    root = pathlib.Path(__file__).parents[2] / "ai" / "fixtures" / "intent"
    for path in root.glob("*.json"):
        case = json.loads(path.read_text("utf-8"))
        if case["description"]:
            adapt_backend_packet(described_packet(case["description"]))
