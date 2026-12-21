import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from app.recordings import RecordedSession

# Never copy arbitrary hosts (which can include tenant names).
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
ROLES = {"button", "link", "menuitem", "tab", "textbox", "gridcell", "columnheader"}
UNSAFE = re.compile(
    r"password|passphrase|\bpin\b|secret|token|api[ _-]?key|private[ _-]?key|bearer|authorization|"
    r"gh[pousr]_|github_pat_|xox[baprs]-|sk-|AIza|[\w-]{24}|[^\w ,()'.!?-]|[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}",
    re.I,
)


def label(value, fallback, limit=160):
    if not isinstance(value, str):
        return fallback
    value = value.strip()
    return fallback if not value or len(value) > limit or UNSAFE.search(value) else value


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


@dataclass
class Node:
    parent: int | None
    tag: str
    attrs: dict
    text: str
    children: dict = field(default_factory=dict)


def index_nodes(nodes, root, parent=None):
    pending = [(root, parent)]
    while pending:
        item, parent = pending.pop()
        if not isinstance(item, dict):
            continue
        key = item.get("id")
        if type(key) is int:
            tag, attrs = item.get("tagName"), item.get("attributes")
            nodes[key] = Node(
                parent,
                tag if isinstance(tag, str) else "",
                dict(attrs) if isinstance(attrs, dict) else {},
                label(item.get("textContent"), "") if item.get("type") == 3 else "",
            )
            if parent in nodes:
                nodes[parent].children[key] = None
        else:
            key = None
        pending.extend((child, key) for child in reversed(entries(item, "childNodes")))


def mutate(nodes, data):
    pending = [x.get("id") for x in entries(data, "removes")]
    while pending:
        key = pending.pop()
        node = nodes.pop(key, None) if type(key) is int else None
        if node:
            if node.parent in nodes:
                nodes[node.parent].children.pop(key, None)
            pending.extend(node.children)
    for item in entries(data, "adds"):
        parent = item.get("parentId")
        index_nodes(nodes, item.get("node"), parent if type(parent) is int else None)
    for item in entries(data, "attributes"):
        key, attrs = item.get("id"), item.get("attributes")
        if type(key) is int and key in nodes and isinstance(attrs, dict):
            nodes[key].attrs.update(attrs)
    for item in entries(data, "texts"):
        key = item.get("id")
        if type(key) is int and key in nodes:
            nodes[key].text = label(item.get("value"), "")


def control(nodes, key, allowed, typing):
    # A click may land on an icon inside a button. Never use descendant page text.
    nearest = None
    seen = set()
    editable = typing
    while key in nodes and key not in seen:
        seen.add(key)
        node = nodes[key]
        attrs = node.attrs
        role = attrs.get("role")
        role = role if isinstance(role, str) and role in ROLES else ""
        tag = node.tag if node.tag in TAGS else ""
        editable |= (
            tag in ("input", "select", "textarea")
            or role in ("textbox", "gridcell")
            or attrs.get("contenteditable") not in (None, False, "false")
        )
        if (tag or role) and nearest is None:
            nearest = (node, tag, role)
        key = node.parent
    if nearest is None:
        return "", False, "element"
    node, tag, role = nearest
    target = label(node.attrs.get("aria-label"), "") if allowed else ""
    if allowed and not target and not editable:
        text = " ".join(nodes[i].text for i in node.children if i in nodes and nodes[i].text)
        target = label(text, "")
    return tag, node.attrs.get("type") == "submit", target or tag or role


def entries(data, key):
    items = data.get(key)
    return [x for x in items if isinstance(x, dict)] if isinstance(items, list) else []


def interactions(session, allowed):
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
            nodes.clear()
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
                mutate(nodes, data)
                continue
            if type(node_id) is not int or source not in (2, 5):
                continue
            tag, submit, target = control(nodes, node_id, allowed, source == 5)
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
            yield pos, index, event.timestamp, host, kind, target


def build_packet(session: RecordedSession, recording_id: str):
    review = session.review
    reviewed = bool(review and review.approved)
    allowed = bool(review and review.approved and review.allowedForAI)
    task = label(session.workflowName, "Recorded task") if allowed else "Recorded task"
    description = label(review.taskDescription, "", limit=1000) if allowed else ""
    annotations = [{"kind": "task_description", "text": description}] if description else []
    keep_ids = all(label(p.id, "") for p in session.phases)
    phases = [
        {
            "phaseId": p.id if keep_ids else f"phase_{n}",
            "sequence": n,
            "label": label(p.title, f"Phase {n}") if allowed else f"Phase {n}",
            "actionIds": [],
        }
        for n, p in enumerate(session.phases, 1)
    ]
    actions = []
    for pos, index, ms, host, kind, target in interactions(session, allowed):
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
        "privacy": {
            "reviewedByUser": reviewed,
            "credentialsIncluded": False,
            "allowedForAI": allowed,
        },
        "goalHint": {"summary": description or task, "userAnnotations": annotations},
        "availableConnections": [],
        "phases": phases,
        "actions": actions,
        "captures": [],
    }
