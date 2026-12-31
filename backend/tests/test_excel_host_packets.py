import json

import pytest
from teachonce_ai.backend_packet import adapt_backend_packet

from app.packet import build_packet
from app.recordings import RecordedSession


TENANT = "acme-synthetic-tenant"
SECRET_PATH = "/sites/finance-secret/workbook.xlsx"
SECRET_QUERY = "token=fake-query-secret-999"
SECRET_FRAGMENT = "frag-secret-888"

# (url, expected_host, expected_path)
HOST_CASES = [
    pytest.param(
        f"https://{TENANT}.sharepoint.com/:x:/r/sites/finance-secret/workbook.xlsx?{SECRET_QUERY}#{SECRET_FRAGMENT}",
        "sharepoint.com",
        "/:x:/",
        id="sharepoint-x-path",
    ),
    pytest.param(
        f"https://{TENANT}.sharepoint.com/sites/finance-secret/_layouts/15/Doc.aspx?file=workbook.xlsx&{SECRET_QUERY}#{SECRET_FRAGMENT}",
        "sharepoint.com",
        "/:x:/",
        id="sharepoint-doc-xlsx",
    ),
    pytest.param(
        f"https://www.office.com/:x:/s/finance-secret/workbook.xlsm?{SECRET_QUERY}#{SECRET_FRAGMENT}",
        "www.office.com",
        "/:x:/",
        id="www-office-x-path",
    ),
    pytest.param(
        f"https://www.microsoft365.com/_layouts/15/Doc.aspx?file=workbook.xlsm&{SECRET_QUERY}#{SECRET_FRAGMENT}",
        "www.microsoft365.com",
        "/:x:/",
        id="www-microsoft365-doc-xlsm",
    ),
    pytest.param(
        f"https://office.live.com/:x:/edit/workbook.xlsx?{SECRET_QUERY}#{SECRET_FRAGMENT}",
        "office.live.com",
        "/:x:/",
        id="office-live-x-path",
    ),
    pytest.param(
        f"https://{TENANT}.sharepoint.com{SECRET_PATH}?{SECRET_QUERY}#{SECRET_FRAGMENT}",
        "sharepoint.com",
        "/",
        id="sharepoint-library-path",
    ),
    pytest.param(
        f"https://{TENANT}.sharepoint.com/sites/home?{SECRET_QUERY}#{SECRET_FRAGMENT}",
        "sharepoint.com",
        "/",
        id="sharepoint-landing",
    ),
    pytest.param(
        f"https://{TENANT}.sharepoint.com/_layouts/15/Doc.aspx?file=workbook.xlsx&file=other.xlsx&{SECRET_QUERY}",
        "sharepoint.com",
        "/",
        id="sharepoint-duplicate-file",
    ),
    pytest.param(
        f"https://{TENANT}.sharepoint.com/_layouts/15/Doc.aspx?file=notes.docx&{SECRET_QUERY}",
        "sharepoint.com",
        "/",
        id="sharepoint-other-extension",
    ),
    pytest.param(
        f"http://{TENANT}.sharepoint.com/:x:/r/workbook.xlsx?{SECRET_QUERY}",
        "sharepoint.com",
        "/",
        id="sharepoint-non-https",
    ),
    pytest.param(
        f"https://www.office.com/launch/excel?{SECRET_QUERY}#{SECRET_FRAGMENT}",
        "www.office.com",
        "/",
        id="www-office-landing",
    ),
    pytest.param(
        f"https://excel.office.com/open/file?{SECRET_QUERY}#{SECRET_FRAGMENT}",
        "excel.office.com",
        "/",
        id="excel-office",
    ),
    pytest.param(
        f"https://onedrive.live.com/edit.aspx?{SECRET_QUERY}#{SECRET_FRAGMENT}",
        "onedrive.live.com",
        "/",
        id="onedrive-live",
    ),
    pytest.param(
        f"https://sharepoint.com.evil.example/:x:/r/workbook.xlsx?{SECRET_QUERY}",
        "unknown.invalid",
        "/",
        id="lookalike-sharepoint-prefix",
    ),
    pytest.param(
        f"https://notsharepoint.com{SECRET_PATH}?{SECRET_QUERY}",
        "unknown.invalid",
        "/",
        id="lookalike-notsharepoint",
    ),
    pytest.param(
        f"https://excel.office.com.evil.example/open?{SECRET_QUERY}",
        "unknown.invalid",
        "/",
        id="lookalike-excel-prefix",
    ),
]


def _session(initial_href, events, *, approved=True, allowed=True):
    return RecordedSession.model_validate(
        {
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
    )


def _no_url_leak(dumped: str) -> None:
    for secret in (
        TENANT,
        SECRET_PATH,
        "finance-secret",
        "workbook.xlsx",
        "workbook.xlsm",
        "other.xlsx",
        "notes.docx",
        "Doc.aspx",
        "/sites/home",
        "/launch/excel",
        "/open/file",
        "/edit.aspx",
        SECRET_QUERY,
        "fake-query-secret-999",
        SECRET_FRAGMENT,
        "frag-secret-888",
        "evil.example",
        "notsharepoint.com",
    ):
        assert secret not in dumped


@pytest.mark.parametrize("office_url,expected_host,expected_path", HOST_CASES)
def test_gmail_meta_navigation_and_initial_click(office_url, expected_host, expected_path):
    gmail_url = f"https://mail.google.com/mail/u/0/#inbox?{SECRET_QUERY}"
    events = [
        {"type": 4, "timestamp": 1100, "data": {"href": gmail_url}},
        {"type": 4, "timestamp": 1200, "data": {"href": office_url}},
        {"type": 4, "timestamp": 1300, "data": {"href": gmail_url}},
    ]
    data = build_packet(_session(gmail_url, events), "a" * 32)
    _no_url_leak(json.dumps(data))

    adapted = adapt_backend_packet(data)
    assert [(a.kind, a.application.url.host, a.application.url.path) for a in adapted.actions] == [
        ("navigate", "mail.google.com", "/"),
        ("navigate", expected_host, expected_path),
        ("navigate", "mail.google.com", "/"),
    ]
    assert adapted.privacy.allowed_for_ai is True
    assert adapted.privacy.reviewed_by_user is True

    click_events = [
        {
            "type": 2,
            "timestamp": 1100,
            "data": {"node": {"id": 1, "tagName": "button", "attributes": {}, "childNodes": []}},
        },
        {"type": 3, "timestamp": 1200, "data": {"source": 2, "type": 2, "id": 1}},
    ]
    init_data = build_packet(_session(office_url, click_events), "b" * 32)
    _no_url_leak(json.dumps(init_data))
    init_adapted = adapt_backend_packet(init_data)
    assert [
        (a.kind, a.application.url.host, a.application.url.path) for a in init_adapted.actions
    ] == [("click", expected_host, expected_path)]


@pytest.mark.parametrize("approved,allowed", [(False, True), (True, False)])
def test_unapproved_or_not_allowed_suppresses_marker(approved, allowed):
    workbook_url = f"https://{TENANT}.sharepoint.com/:x:/r/sites/finance-secret/workbook.xlsx?{SECRET_QUERY}"
    session = _session(
        workbook_url,
        [{"type": 4, "timestamp": 1100, "data": {"href": workbook_url}}],
        approved=True,
        allowed=allowed,
    )
    if not approved:
        session = session.model_copy(update={"review": session.review.model_copy(update={"approved": False})})
    data = build_packet(session, "c" * 32)
    _no_url_leak(json.dumps(data))
    assert data["actions"][0]["application"] == "sharepoint.com"
    assert data["privacy"]["reviewedByUser"] is approved
    assert data["privacy"]["allowedForAI"] is False
    with pytest.raises(ValueError):
        adapt_backend_packet(data)
