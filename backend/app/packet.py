import re
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qsl, urlsplit

from app.recordings import RecordedSession

# Never copy arbitrary hosts (which can include tenant names).
APPLICATIONS = {
    "mail.google.com",
    "gmail.google.com",
    "docs.google.com",
    "sheets.google.com",
    "excel.cloud.microsoft",
    "excel.office.com",
    "office.live.com",
    "onedrive.live.com",
    "www.office.com",
    "www.microsoft365.com",
}
TAGS = {"a", "button", "input", "select", "textarea", "form"}
ROLES = {
    "button",
    "link",
    "menuitem",
    "tab",
    "textbox",
    "gridcell",
    "columnheader",
    "checkbox",
    "radio",
    "option",
    "combobox",
}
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


REMOVED = "[removed]"
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_PREFIXED = re.compile(r"\b(?:gh[pousr]_|github_pat_|xox[baprs]-|sk-|AIza)[\w-]{6,}", re.I)
_JWT = re.compile(r"\beyJ[\w-]{5,}\.[\w-]{5,}\.[\w-]*|\b[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,}\b")
_BEARER = re.compile(r"\bbearer\s+(?:\[removed\]|[\w.~+/=-]{8,})", re.I)
_LABELLED = re.compile(
    r"((?<![A-Za-z0-9])(?:password|passphrase|pin|secret|token|api[ _-]?key|private[ _-]?key)"
    r"(?![A-Za-z0-9]))"
    r"(?:\s*[:=]\s*|\s+is\s+)"
    r"(\"[^\"]*\"|'[^']*'|\u201c[^\u201d]*\u201d|\S+)",
    re.I,
)
# "PIN 1234", "password hunter2": no separator, so only a value with a digit counts.
_BARE = re.compile(r"(\b(?:password|passphrase|pin)\b)\s+(?=\S*\d)\S+", re.I)
# A label directly followed by an address: the address is the secret, not a recipient.
_LABELLED_ADDRESS = re.compile(
    r"((?<![A-Za-z0-9])(?:password|passphrase|pin|secret|token|api[ _-]?key|private[ _-]?key)"
    r"(?![A-Za-z0-9]))\s+(?=[\"'\u201c]?[A-Za-z0-9._%+-]+@)(\"[^\"]*\"|'[^']*'|\u201c[^\u201d]*\u201d|\S+)",
    re.I,
)
_PEM = re.compile(r"-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----")
_LONG = re.compile(r"[\w+/=-]{24,}")


def _clean_free_text(value, limit=1000):
    if not isinstance(value, str):
        return "", False
    value = "".join(
        " " if c.isspace() else ("" if unicodedata.category(c) in ("Cc", "Cf", "Co", "Cs") else c)
        for c in value
    )
    value = re.sub(r" +", " ", value).strip()
    if not value or len(value) > limit:
        return "", False
    found = False

    def mark():
        nonlocal found
        found = True

    def removed(match):
        mark()
        return REMOVED

    def labelled(match):
        mark()
        # "label is [removed]", never "label: [removed]": the AI contract refuses the latter.
        return f"{match.group(1)} is {REMOVED}"

    def jwt(match):
        text = match.group()
        if text.startswith("eyJ") or any(c.isdigit() for c in text):
            mark()
            return REMOVED
        return text

    def long_secret(match):
        text = match.group()
        if any(c.isalpha() for c in text) and any(c.isdigit() for c in text):
            mark()
            return REMOVED
        return text

    def redact(segment):
        segment = _PEM.sub(removed, segment)
        segment = _PREFIXED.sub(removed, segment)
        segment = _JWT.sub(jwt, segment)
        segment = _BEARER.sub(removed, segment)
        segment = _LABELLED.sub(labelled, segment)
        segment = _BARE.sub(labelled, segment)
        return _LONG.sub(long_secret, segment)

    # Secret removal wins over keeping addresses: do it before addresses are set aside.
    value = _LABELLED.sub(labelled, value)
    value = _LABELLED_ADDRESS.sub(labelled, value)
    out, last = [], 0
    for m in EMAIL.finditer(value):  # addresses are kept as typed
        out.append(redact(value[last : m.start()]))
        out.append(m.group())
        last = m.end()
    out.append(redact(value[last:]))
    return re.sub(r" +", " ", "".join(out)).strip(), found


def has_secret(value, limit=1000) -> bool:
    """Return True if free text contains any secret-looking part."""
    _, found = _clean_free_text(value, limit=limit)
    return found


def description_text(value, limit=1000):
    """The user's own task description: free text, only secret-looking parts removed."""
    cleaned, _ = _clean_free_text(value, limit=limit)
    return cleaned


GENERIC_OFFICE_HOSTS = {"sharepoint.com", "office.live.com", "www.office.com", "www.microsoft365.com"}


def _excel_workbook(parts):
    if parts.scheme != "https" or parts.username is not None:
        return False
    if parts.path.startswith("/:x:/"):
        return True
    if not parts.path.lower().endswith("/_layouts/15/doc.aspx"):
        return False
    try:
        params = parse_qsl(parts.query, keep_blank_values=True, max_num_fields=100)
    except ValueError:
        return False
    files = [value for key, value in params if key.lower() == "file"]
    return len(files) == 1 and files[0].lower().endswith((".xlsx", ".xlsm"))


def application(url, *, allowed=False):
    try:
        parts = urlsplit(url if isinstance(url, str) else "")
        host = parts.hostname
    except ValueError:
        return "unknown.invalid"
    if host and host.endswith(".sharepoint.com"):
        host = "sharepoint.com"
    elif host not in APPLICATIONS:
        return "unknown.invalid"
    # Emit a constant marker, never the source path, tenant or file name.
    if allowed and host in GENERIC_OFFICE_HOSTS and _excel_workbook(parts):
        return f"https://{host}/:x:/"
    return host


def iso(ms):
    return (datetime(1970, 1, 1, tzinfo=UTC) + timedelta(milliseconds=ms)).isoformat()


@dataclass
class Node:
    parent: int | None
    tag: str
    attrs: dict
    text: str
    children: dict = field(default_factory=dict)


def insert_child(parent_node, key, next_id=None):
    parent_node.children.pop(key, None)
    if type(next_id) is int and next_id in parent_node.children:
        children = {}
        for child_id in parent_node.children:
            if child_id == next_id:
                children[key] = None
            children[child_id] = None
        parent_node.children = children
    else:
        parent_node.children[key] = None


def index_nodes(nodes, root, parent=None, next_id=None):
    pending = [(root, parent, next_id)]
    while pending:
        item, parent, before = pending.pop()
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
                insert_child(nodes[parent], key, before)
        else:
            key = None
        pending.extend((child, key, None) for child in reversed(entries(item, "childNodes")))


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
        next_id = item.get("nextId")
        index_nodes(
            nodes,
            item.get("node"),
            parent if type(parent) is int else None,
            next_id if type(next_id) is int else None,
        )
    for item in entries(data, "attributes"):
        key, attrs = item.get("id"), item.get("attributes")
        if type(key) is int and key in nodes and isinstance(attrs, dict):
            nodes[key].attrs.update(attrs)
    for item in entries(data, "texts"):
        key = item.get("id")
        if type(key) is int and key in nodes:
            nodes[key].text = label(item.get("value"), "")


def node_role(node):
    role = node.attrs.get("role")
    if isinstance(role, str):
        role = role.lower()
        if role in ROLES:
            return role
    return ""


def node_tag(node):
    tag = node.tag.lower()
    return tag if tag in TAGS else ""


def is_editable(node, tag=None, role=None):
    tag = node_tag(node) if tag is None else tag
    role = node_role(node) if role is None else role
    return (
        tag in ("input", "select", "textarea")
        or role in ("textbox", "gridcell", "combobox")
        or node.attrs.get("contenteditable") not in (None, False, "false")
    )


def descendant_text(nodes, root_id):
    parts = []
    seen = {root_id}
    pending = list(reversed(list(nodes[root_id].children)))
    while pending:
        key = pending.pop()
        if key in seen or key not in nodes:
            continue
        seen.add(key)
        node = nodes[key]
        if node_tag(node) or node_role(node) or is_editable(node):
            continue
        if node.text:
            parts.append(node.text)
        pending.extend(reversed(list(node.children)))
    return " ".join(parts)


def control(nodes, key, allowed, typing):
    # A click may land on an icon inside a button.
    nearest = None
    seen = set()
    editable = typing
    while key in nodes and key not in seen:
        seen.add(key)
        node = nodes[key]
        role = node_role(node)
        tag = node_tag(node)
        editable |= is_editable(node, tag, role)
        if (tag or role) and nearest is None:
            nearest = (key, node, tag, role)
        key = node.parent
    if nearest is None:
        return "", False, False, "element"
    node_key, node, tag, role = nearest
    target = label(node.attrs.get("aria-label"), "") if allowed else ""
    no_text = tag in ("form", "a") or role in ("link", "option")
    if allowed and not target and not editable and not no_text:
        target = label(descendant_text(nodes, node_key), "")
    input_type = node.attrs.get("type")
    input_type = input_type.lower() if isinstance(input_type, str) else ""
    submit = input_type == "submit"
    checkable = (tag == "input" and input_type in ("checkbox", "radio")) or role in (
        "checkbox",
        "radio",
    )
    return tag, submit, checkable, target or tag or role


def entries(data, key):
    items = data.get(key)
    return [x for x in items if isinstance(x, dict)] if isinstance(items, list) else []


def phase_cut_id(event):
    if event.type != 5 or event.data.get("tag") != "teachonce-phase-cut":
        return None
    payload = event.data.get("payload")
    phase_id = payload.get("id") if isinstance(payload, dict) else None
    return phase_id if isinstance(phase_id, str) else None


def interactions(session, allowed):
    host = application(session.href, allowed=allowed)
    nodes = {}
    pos = 0
    previous_input = None
    cut_at = None
    ordered = sorted(enumerate(session.events), key=lambda pair: pair[1].timestamp)
    phase_index = {phase.id: i for i, phase in enumerate(session.phases)}
    cut_phases = set()
    for _, event in ordered:
        cut_id = phase_cut_id(event)
        if cut_id in phase_index:
            cut_phases.add(phase_index[cut_id])
    for index, event in ordered:
        cut_id = phase_cut_id(event)
        if cut_id is not None:
            target_pos = phase_index.get(cut_id)
            if target_pos is not None and target_pos > pos:
                pos = target_pos
                previous_input = None
                cut_at = event.timestamp
            continue
        while (
            pos + 1 < len(session.phases)
            and (pos + 1) not in cut_phases
            and (cut_at is None or event.timestamp > cut_at)
            and (
                event.timestamp > session.phases[pos + 1].at
                or (
                    event.timestamp == session.phases[pos + 1].at
                    and session.phases[pos + 1].at > session.phases[pos].at
                )
            )
        ):
            pos += 1
            previous_input = None
        data = event.data
        if event.type == 4:  # Meta
            nodes.clear()
            host = application(data.get("href", session.href), allowed=allowed)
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
            tag, submit, checkable, target = control(nodes, node_id, allowed, source == 5)
            if source == 2 and data.get("type") == 2:  # MouseInteraction.Click
                previous_input = None
                kind = "submit" if submit and tag in ("input", "button") else "click"
            elif source == 5:  # Input
                if checkable or previous_input == node_id:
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
    description = description_text(review.taskDescription) if allowed else ""
    annotations = [{"kind": "task_description", "text": description}] if description else []
    for n, p in enumerate(session.phases, 1):
        for capture in session.captures:
            if allowed and capture.phaseId == p.id:
                note = description_text(capture.caption, limit=200)
                if note:
                    annotations.append({"kind": "picture_note", "text": f"Step {n}: {note}"})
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
