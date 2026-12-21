import re
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from app.recordings import RecordedSession

# Never copy arbitrary hosts (which can include tenant names), DOM text or attributes.
APPLICATIONS = {
    "mail.google.com",
    "gmail.google.com",
    "docs.google.com",
    "excel.cloud.microsoft",
    "excel.office.com",
    "office.live.com",
    "onedrive.live.com",
    "www.office.com",
    "www.microsoft365.com",
}
TAGS = {"a", "button", "input", "select", "textarea", "form"}
UNSAFE = re.compile(
    r"password|secret|token|api[ _-]?key|private[ _-]?key|bearer|authorization|"
    r"gh[pousr]_|github_pat_|xox[baprs]-|sk-|AIza|[\w-]{24}|[^\w ,()'-]",
    re.I,
)


def label(value, fallback):
    value = value.strip()
    return fallback if not value or len(value) > 160 or UNSAFE.search(value) else value


def application(url):
    try:
        host = urlsplit(url).hostname if isinstance(url, str) else None
    except ValueError:
        host = None
    if host and host.endswith(".sharepoint.com"):
        return "sharepoint.com"
    return host if host in APPLICATIONS else "unknown.invalid"


def iso(ms):
    return (datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=ms)).isoformat()


def index_nodes(nodes, root):
    pending = [root]
    while pending:
        node = pending.pop()
        if not isinstance(node, dict):
            continue
        children = node.get("childNodes")
        if isinstance(children, list):
            pending.extend(children)
        tag = node.get("tagName")
        if isinstance(node.get("id"), int) and isinstance(tag, str) and tag in TAGS:
            attrs = node.get("attributes")
            submit = isinstance(attrs, dict) and attrs.get("type") == "submit"
            nodes[node["id"]] = (tag, submit)


def entries(data, key):
    items = data.get(key)
    return [x for x in items if isinstance(x, dict)] if isinstance(items, list) else []


def interactions(session):
    host = application(session.href)
    nodes = {}
    pos = 0
    previous_input = None
    for index, event in sorted(enumerate(session.events), key=lambda pair: pair[1].timestamp):
        while pos + 1 < len(session.phases) and event.timestamp >= session.phases[pos + 1].at:
            pos += 1
            previous_input = None
        data = event.data
        if event.type == 4:  # Meta
            host = application(data.get("href", session.href))
            previous_input = None
            yield pos, index, event.timestamp, host, "navigate", "page"
        elif event.type == 2:  # FullSnapshot
            previous_input = None
            nodes.clear()
            index_nodes(nodes, data.get("node"))
        elif event.type == 5 and data.get("tag") in ("submit", "teachonce-submit"):
            previous_input = None
            yield pos, index, event.timestamp, host, "submit", "form"
        elif event.type == 3:  # IncrementalSnapshot
            source, node_id = data.get("source"), data.get("id")
            if source == 0:  # Mutation
                for item in entries(data, "removes"):
                    if isinstance(item.get("id"), int):
                        nodes.pop(item["id"], None)
                for item in entries(data, "adds"):
                    index_nodes(nodes, item.get("node"))
                continue
            if not isinstance(node_id, int):
                continue
            tag, submit = nodes.get(node_id, ("element", False))
            if source == 2 and data.get("type") == 2:  # MouseInteraction.Click
                previous_input = None
                kind = "submit" if submit and tag in ("input", "button") else "click"
            elif source == 5:  # Input
                if previous_input == node_id:
                    continue
                previous_input = node_id
                kind = "select" if tag == "select" else "type"
            else:
                continue
            yield pos, index, event.timestamp, host, kind, tag


def build_packet(session: RecordedSession, recording_id: str):
    task = label(session.workflowName, "Recorded task")
    keep_ids = all(label(p.id, "") for p in session.phases)
    phases = [
        {
            "phaseId": p.id if keep_ids else f"phase_{n}",
            "sequence": n,
            "label": label(p.title, f"Phase {n}"),
            "actionIds": [],
        }
        for n, p in enumerate(session.phases, 1)
    ]
    actions = []
    for pos, index, ms, host, kind, target in interactions(session):
        phase = phases[pos]
        action_id = f"action_{index}"
        phase["actionIds"].append(action_id)
        actions.append(
            {
                "actionId": action_id,
                "phaseId": phase["phaseId"],
                "sequence": len(phase["actionIds"]),
                "timestampMs": ms,
                "sourceEventIndex": index,
                "kind": kind,
                "application": host,
                "target": target,
                "input": (
                    {"classification": "sensitive", "capturePolicy": "masked"}
                    if kind in ("type", "select")
                    else None
                ),
                "result": {"downloadRef": None},
                "evidenceRefs": [f"evt_{index}"],
                "confidence": 0.7 if kind == "submit" else 1.0,
            }
        )
    return {
        "schemaVersion": "1.0.0",
        "packetId": f"packet_{recording_id}",
        "session": {
            "sessionId": label(session.id, recording_id),
            "taskName": task,
            "locale": "und",
            "timezone": "UTC",
            "startedAt": iso(session.startedAt),
            "endedAt": iso(session.endedAt),
            "rrwebEventCount": len(session.events),
        },
        "privacy": {"reviewedByUser": False, "credentialsIncluded": False, "allowedForAI": False},
        "goalHint": {"summary": task, "userAnnotations": []},
        "availableConnections": [],
        "phases": phases,
        "actions": actions,
        "captures": [],
    }
