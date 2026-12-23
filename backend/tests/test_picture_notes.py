from app.packet import build_packet
from app.recordings import RecordedSession


def session(caption, allowed=True):
    return RecordedSession.model_validate(
        {
            "id": "s1",
            "version": "1.0",
            "workflowName": "w",
            "href": "https://mail.google.com",
            "startedAt": 1000,
            "endedAt": 2000,
            "events": [],
            "phases": [{"id": "p1", "at": 1000, "title": "Open"}],
            "captures": [
                {"id": "c1", "at": 1100, "phaseId": "p1", "thumb": "", "caption": caption}
            ],
            "privacy": {
                "maskAllInputs": True,
                "maskTextClass": "rr-mask",
                "blockClass": "rr-block",
                "ignoreClass": "rr-ignore",
                "collectFonts": False,
            },
            "review": {"approved": True, "allowedForAI": allowed, "reviewedAt": 2000},
        }
    )


def notes(packet):
    return [a["text"] for a in packet["goalHint"]["userAnnotations"] if a["kind"] == "picture_note"]


def test_picture_note_reaches_the_packet_with_its_step():
    assert notes(build_packet(session("the invoice total"), "r")) == ["Step 1: the invoice total"]


def test_picture_note_is_scrubbed_and_needs_consent():
    assert "hunter2" not in str(notes(build_packet(session("password: hunter2"), "r")))
    assert notes(build_packet(session("total", allowed=False), "r")) == []
