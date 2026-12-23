"""Upload invented recording data to the local manual-check API."""

import json
import time
from urllib.request import Request, urlopen
from uuid import uuid4


def main():
    now = time.time_ns() // 1_000_000
    session = {
        "id": uuid4().hex,
        "version": "1.0",
        "workflowName": "Demo invoice recording",
        "href": "https://mail.google.com/",
        "startedAt": now,
        "endedAt": now + 2,
        "events": [{"type": 4, "timestamp": now, "data": {"href": "https://mail.google.com/"}}],
        "phases": [{"id": "demo", "at": now, "title": "Review invented invoices"}],
        "captures": [],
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
            "taskDescription": "Copy invented invoice rows into a test sheet.",
            "reviewedAt": now + 3,
        },
    }
    request = Request(
        "http://127.0.0.1:8000/api/v1/recordings",
        data=json.dumps(session).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urlopen(request, timeout=15) as response:
        recording_id = json.load(response)["recordingId"]
    print(f"http://localhost:5173/drafts/new?recording={recording_id}")


if __name__ == "__main__":
    main()
