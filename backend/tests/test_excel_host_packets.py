import json

import pytest
from teachonce_ai.backend_packet import adapt_backend_packet

from app.packet import build_packet
from app.recordings import RecordedSession


TENANT = "acme-synthetic-tenant"
SECRET_PATH = "/sites/finance-secret/workbook.xlsx"
SECRET_QUERY = "token=fake-query-secret-999"
SECRET_FRAGMENT = "frag-secret-888"

HOST_CASES = [
    pytest.param(
        f"https://{TENANT}.sharepoint.com{SECRET_PATH}?{SECRET_QUERY}#{SECRET_FRAGMENT}",
        "sharepoint.com",
        id="sharepoint-workbook",
    ),
    pytest.param(
        f"https://{TENANT}.sharepoint.com/sites/home?{SECRET_QUERY}#{SECRET_FRAGMENT}",
        "sharepoint.com",
        id="sharepoint-landing",
    ),
    pytest.param(
        f"https://www.office.com/launch/excel?{SECRET_QUERY}#{SECRET_FRAGMENT}",
        "www.office.com",
        id="www-office-landing",
    ),
    pytest.param(
        f"https://excel.office.com/open/file?{SECRET_QUERY}#{SECRET_FRAGMENT}",
        "excel.office.com",
        id="excel-office",
    ),
    pytest.param(
        f"https://www.microsoft365.com/apps?{SECRET_QUERY}#{SECRET_FRAGMENT}",
        "www.microsoft365.com",
        id="www-microsoft365",
    ),
    pytest.param(
        f"https://office.live.com/start/Excel.aspx?{SECRET_QUERY}#{SECRET_FRAGMENT}",
        "office.live.com",
        id="office-live",
    ),
    pytest.param(
        f"https://onedrive.live.com/edit.aspx?{SECRET_QUERY}#{SECRET_FRAGMENT}",
        "onedrive.live.com",
        id="onedrive-live",
    ),
    pytest.param(
        f"https://sharepoint.com.evil.example{SECRET_PATH}?{SECRET_QUERY}#{SECRET_FRAGMENT}",
        "unknown.invalid",
        id="lookalike-sharepoint-prefix",
    ),
    pytest.param(
        f"https://notsharepoint.com{SECRET_PATH}?{SECRET_QUERY}#{SECRET_FRAGMENT}",
        "unknown.invalid",
        id="lookalike-notsharepoint",
    ),
    pytest.param(
        f"https://excel.office.com.evil.example/open?{SECRET_QUERY}#{SECRET_FRAGMENT}",
        "unknown.invalid",
        id="lookalike-excel-prefix",
    ),
]


def _session(initial_href, events, *, approved=True, allowed=True):
    session = {
        "id": "host-109-synthetic",
        "version": "1.0",
        "workflowName": "Copy invoice summary",
        "href": initial_href,
        "startedAt": 1000,
        "endedAt": 4000,
        "privacy": {
            "maskAllInputs": True,
            "maskTextClass": "rr-mask",
            "blockClass": "rr-block",
            "ignoreClass": "rr-ignore",
            "collectFonts": False,
        },
        "review": {
            "approved": approved,
            "allowedForAI": allowed,
            "taskDescription": "Synthetic host mapping test",
            "reviewedAt": 5000,
        },
        "phases": [{"id": "p1", "at": 999, "title": "Navigate"}],
        "events": events,
        "captures": [],
    }
    return RecordedSession.model_validate(session)


def _no_url_leak(dumped: str) -> None:
    for secret in (
        TENANT,
        SECRET_PATH,
        "finance-secret",
        "workbook.xlsx",
        "/sites/home",
        "/launch/excel",
        "/open/file",
        "/apps",
        "/start/Excel.aspx",
        "/edit.aspx",
        SECRET_QUERY,
        "fake-query-secret-999",
        SECRET_FRAGMENT,
        "frag-secret-888",
        "evil.example",
        "notsharepoint.com",
    ):
        assert secret not in dumped


@pytest.mark.parametrize("office_url,expected_host", HOST_CASES)
@pytest.mark.parametrize("approved,allowed", [(True, True), (True, False)])
def test_gmail_to_office_meta_navigation_and_initial_href(
    office_url, expected_host, approved, allowed
):
    gmail_url = f"https://mail.google.com/mail/u/0/#inbox?{SECRET_QUERY}"
    events = [
        {"type": 4, "timestamp": 1100, "data": {"href": gmail_url}},
        {"type": 4, "timestamp": 1200, "data": {"href": office_url}},
        {"type": 4, "timestamp": 1300, "data": {"href": gmail_url}},
    ]
    data = build_packet(_session(gmail_url, events, approved=approved, allowed=allowed), "a" * 32)
    _no_url_leak(json.dumps(data))

    if not allowed:
        with pytest.raises(ValueError):
            adapt_backend_packet(data)
        assert [(a["kind"], a["application"], a["target"]) for a in data["actions"]] == [
            ("navigate", "mail.google.com", "page"),
            ("navigate", expected_host, "page"),
            ("navigate", "mail.google.com", "page"),
        ]
        assert data["privacy"]["allowedForAI"] is False
        assert data["privacy"]["reviewedByUser"] is approved
        return

    adapted = adapt_backend_packet(data)
    assert [(a.kind, a.application.name, a.target.visible_text) for a in adapted.actions] == [
        ("navigate", "mail.google.com", "page"),
        ("navigate", expected_host, "page"),
        ("navigate", "mail.google.com", "page"),
    ]
    assert adapted.privacy.allowed_for_ai is allowed
    assert adapted.privacy.reviewed_by_user is approved

    # Initial href also maps directly when an action happens before any meta event.
    initial_events = [
        {
            "type": 2,
            "timestamp": 1100,
            "data": {"node": {"id": 1, "tagName": "button", "attributes": {}, "childNodes": []}},
        },
        {"type": 3, "timestamp": 1200, "data": {"source": 2, "type": 2, "id": 1}},
    ]
    init_data = build_packet(
        _session(office_url, initial_events, approved=approved, allowed=allowed), "b" * 32
    )
    _no_url_leak(json.dumps(init_data))
    init_adapted = adapt_backend_packet(init_data)
    assert [(a.kind, a.application.name) for a in init_adapted.actions] == [("click", expected_host)]


def test_generic_navigation_cannot_distinguish_same_host_landing_vs_workbook():
    landing_url = f"https://{TENANT}.sharepoint.com/sites/home?{SECRET_QUERY}#{SECRET_FRAGMENT}"
    workbook_url = f"https://{TENANT}.sharepoint.com{SECRET_PATH}?{SECRET_QUERY}#{SECRET_FRAGMENT}"

    landing_pkt = build_packet(
        _session(landing_url, [{"type": 4, "timestamp": 1100, "data": {"href": landing_url}}]),
        "c" * 32,
    )
    workbook_pkt = build_packet(
        _session(workbook_url, [{"type": 4, "timestamp": 1100, "data": {"href": workbook_url}}]),
        "c" * 32,
    )

    _no_url_leak(json.dumps(landing_pkt))
    _no_url_leak(json.dumps(workbook_pkt))
    assert landing_pkt["actions"] == workbook_pkt["actions"]

    landing_ai = adapt_backend_packet(landing_pkt)
    workbook_ai = adapt_backend_packet(workbook_pkt)
    assert landing_ai.actions == workbook_ai.actions
    assert landing_ai.actions[0].application.name == "sharepoint.com"
    assert landing_ai.actions[0].kind == "navigate"
