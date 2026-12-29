"""Real runs one email at a time: discover, then one n8n job per Gmail message.

Every job is derived from the approved workflow (already passed through
validate_live_workflow), so query, cap, columns, sheet, label and credentials
are the approved ones. The message id is the only value that varies.
"""

from __future__ import annotations

import copy
import hashlib
import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from app.live_ledger import LiveLedger
from app.live_runner import LiveSafetyError, _find_role_names, _single_run_output_count
from app.trial_runner import (
    _BROKER_PORT_IN_USE_MARKER,
    _BROKER_PORT_IN_USE_SUFFIX,
    _TIMEOUT_EXIT_CODES,
    DockerExecutionResult,
    _classify_structured_errors,
    _extract_json_payload,
    _has_execute_failure_marker,
    _node_error_objects,
)

logger = logging.getLogger(__name__)

# Two unconfirmed appends in a row look like the sheet, not the email.
MAX_UNCONFIRMED_IN_A_ROW = 2
MESSAGE_ID_PATTERN = re.compile(r"[0-9a-f]{10,32}")
GET_NODE_NAME = "Get email"
NOTHING_NEW = "Nothing new to add. Every matching email was already written."

JobKind = Literal["discover", "write", "label", "summary"]
Execute = Callable[[Mapping[str, Any]], DockerExecutionResult]


@dataclass(frozen=True)
class Email:
    id: str
    sender: str
    subject: str


@dataclass(frozen=True)
class JobOutcome:
    """handled: appended and labelled. written: appended, or known to be, but not labelled."""

    result: Literal["handled", "written", "not_appended", "unknown"]
    stop: bool = False  # the same failure would hit every remaining email
    reconnect: Literal["gmail", "sheets"] | None = None


@dataclass
class PerEmailResult:
    status: Literal["succeeded", "failed", "unknown"] = "succeeded"
    found: int = 0
    written: int = 0
    already_written: int = 0
    held: list[Email] = field(default_factory=list)
    not_done: int = 0
    reconnect: Literal["gmail", "sheets"] | None = None
    busy: bool = False  # the executor was taken before anything ran


def job_workflow_id(lineage: str, kind: JobKind) -> str:
    """One fixed id per lineage and template, overwritten by each job."""
    return "live_" + hashlib.sha256(f"{lineage}:{kind}".encode()).hexdigest()[:24]


def _source_nodes(source: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    names = _find_role_names(source, spreadsheet="sheets")
    by_name = {node["name"]: node for node in source["nodes"]}
    return {role: by_name[name] for role, name in names.items()}


def _job(source: Mapping[str, Any], workflow_id: str, nodes: list[dict]) -> dict[str, Any]:
    return {
        "id": workflow_id,
        "name": source["name"],
        "active": False,
        "settings": copy.deepcopy(source["settings"]),
        "pinData": {},
        "nodeGroups": [],
        "nodes": nodes,
        "connections": {
            before["name"]: {"main": [[{"node": after["name"], "type": "main", "index": 0}]]}
            for before, after in zip(nodes, nodes[1:])
        },
    }


def _literal_id(message_id: str) -> str:
    if not MESSAGE_ID_PATTERN.fullmatch(message_id):
        raise LiveSafetyError("invalid_message_id")
    return message_id


def _label_node(source_label: Mapping[str, Any], message_id: str) -> dict:
    node = copy.deepcopy(dict(source_label))
    node["parameters"]["messageId"] = _literal_id(message_id)
    return node


def discover_workflow(source: Mapping[str, Any], *, lineage: str) -> dict[str, Any]:
    """The approved search alone. Reads ids, sender and subject; changes nothing."""
    nodes = _source_nodes(source)
    search = copy.deepcopy(dict(nodes["search"]))
    search["parameters"]["simple"] = True
    return _job(source, job_workflow_id(lineage, "discover"),
                [copy.deepcopy(dict(nodes["trigger"])), search])


def write_workflow(source: Mapping[str, Any], *, lineage: str, message_id: str) -> dict[str, Any]:
    """Get one email, map it, append one row, label it. Strictly in that order."""
    nodes = _source_nodes(source)
    get = copy.deepcopy(dict(nodes["search"]))
    get["name"] = GET_NODE_NAME
    get["parameters"] = {
        "resource": "message",
        "operation": "get",
        "messageId": _literal_id(message_id),
        "simple": nodes["search"]["parameters"].get("simple", True),
    }
    return _job(source, job_workflow_id(lineage, "write"), [
        copy.deepcopy(dict(nodes["trigger"])),
        get,
        copy.deepcopy(dict(nodes["map"])),
        copy.deepcopy(dict(nodes["sheets"])),
        _label_node(nodes["label"], message_id),
    ])


def label_workflow(source: Mapping[str, Any], *, lineage: str, message_id: str) -> dict[str, Any]:
    """For a row that was written while labelling failed."""
    nodes = _source_nodes(source)
    return _job(source, job_workflow_id(lineage, "label"), [
        copy.deepcopy(dict(nodes["trigger"])), _label_node(nodes["label"], message_id),
    ])


def summary_message(result: PerEmailResult) -> str:
    if not (result.written or result.held or result.not_done):
        return NOTHING_NEW
    lines = [f"Added: {result.written}."]
    if result.held:
        lines.append(f"Held back: {len(result.held)}. Open TeachOnce and check the sheet.")
    if result.not_done:
        lines.append(f"Not done: {result.not_done}.")
    return "\n".join(lines)


def summary_workflow(
    source: Mapping[str, Any], *, lineage: str, result: PerEmailResult,
) -> dict[str, Any]:
    """The approved summary mail, with the fixed count lines in place of its text."""
    nodes = _source_nodes(source)
    send = copy.deepcopy(dict(nodes["send"]))
    send["parameters"]["message"] = summary_message(result)
    return _job(source, job_workflow_id(lineage, "summary"),
                [copy.deepcopy(dict(nodes["trigger"])), send])


def _run_data(docker: DockerExecutionResult) -> tuple[Mapping[str, Any], bool] | None:
    """Return (runData, whole execution succeeded), or None when nothing is readable."""
    if (docker.stage != "execute" or docker.status != "ok" or docker.returncode is None
            or docker.returncode in _TIMEOUT_EXIT_CODES):
        return None
    combined = f"{docker.stdout}\n{docker.stderr}"
    if _BROKER_PORT_IN_USE_MARKER in combined and _BROKER_PORT_IN_USE_SUFFIX in combined:
        return None
    payload = _extract_json_payload(docker.stdout)
    data = payload.get("data") if isinstance(payload, Mapping) else None
    result = data.get("resultData") if isinstance(data, Mapping) else None
    run_data = result.get("runData") if isinstance(result, Mapping) else None
    if not isinstance(run_data, Mapping):
        return None
    ok = (
        docker.returncode == 0
        and not _has_execute_failure_marker("", docker.stderr)
        and payload.get("finished") is True
        and payload.get("status") == "success"
        and not payload.get("error")
        and not result.get("error")
    )
    return run_data, ok


def _node_succeeded(run_data: Mapping[str, Any], name: str) -> bool:
    return (
        _single_run_output_count(run_data, name) == 1
        and run_data[name][0].get("executionStatus") == "success"
        and not run_data[name][0].get("error")
    )


def _refused(run_data: Mapping[str, Any], name: str, codes: set[str]) -> tuple[bool, bool]:
    """(sign-in expired, failure that would hit every email) for one node's errors."""
    errors = _node_error_objects(run_data, name)
    expired = _classify_structured_errors(errors) == "auth_expired"
    shared = any(isinstance(e, Mapping) and str(e.get("httpCode")) in codes for e in errors)
    return expired, expired or shared


def _sheet_unusable(run_data: Mapping[str, Any], name: str) -> bool:
    """Errors the Sheets node raises before it writes: the tab or a column is gone."""
    for error in _node_error_objects(run_data, name):
        message = error.get("message") if isinstance(error, Mapping) else None
        if isinstance(message, str) and (
            message == "Unexpected fields in node input"
            or (message.startswith("Sheet with name ") and message.endswith(" not found"))
        ):
            return True
    return False


def parse_write_job(job: Mapping[str, Any], docker: DockerExecutionResult) -> JobOutcome:
    trigger, get, mapped, append, label = (node["name"] for node in job["nodes"])
    if docker.stage != "execute":  # nothing was executed
        return JobOutcome("not_appended", stop=True)
    read = _run_data(docker)
    if read is None:
        return JobOutcome("unknown")
    run_data, ok = read

    if append in run_data:
        if not _node_succeeded(run_data, append):
            if _sheet_unusable(run_data, append):
                return JobOutcome("not_appended", stop=True)
            expired, stop = _refused(run_data, append, {"401", "403", "404", "429"})
            return JobOutcome("unknown", stop=stop, reconnect="sheets" if expired else None)
        if ok and label in run_data and _node_succeeded(run_data, label):
            return JobOutcome("handled")
        expired, stop = _refused(run_data, label, {"401", "403", "429"})
        return JobOutcome("written", stop=stop, reconnect="gmail" if expired else None)

    # The append node never ran. Believe that only when the run shows why.
    if set(run_data) <= {trigger, get, mapped}:
        if _node_error_objects(run_data, get) or _node_error_objects(run_data, mapped):
            expired, stop = _refused(run_data, get, {"401", "403", "429"})
            return JobOutcome("not_appended", stop=stop, reconnect="gmail" if expired else None)
        if ok and _single_run_output_count(run_data, get) == 0:  # the email is gone
            return JobOutcome("not_appended")
    return JobOutcome("unknown")


def parse_label_job(job: Mapping[str, Any], docker: DockerExecutionResult) -> JobOutcome:
    label = job["nodes"][-1]["name"]
    if docker.stage != "execute":
        return JobOutcome("written", stop=True)
    read = _run_data(docker)
    if read is None:
        return JobOutcome("written")
    run_data, ok = read
    if ok and label in run_data and _node_succeeded(run_data, label):
        return JobOutcome("handled")
    expired, stop = _refused(run_data, label, {"401", "403", "429"})
    return JobOutcome("written", stop=stop, reconnect="gmail" if expired else None)


def summary_sent(job: Mapping[str, Any], docker: DockerExecutionResult) -> bool:
    read = _run_data(docker)
    send = job["nodes"][-1]["name"]
    return read is not None and read[1] and send in read[0] and _node_succeeded(read[0], send)


def summary_reconnect(
    job: Mapping[str, Any], docker: DockerExecutionResult,
) -> Literal["gmail"] | None:
    """Return 'gmail' only when the summary Send node reports expired auth."""
    read = _run_data(docker)
    if read is None:
        return None
    send = job["nodes"][-1]["name"]
    errors = _node_error_objects(read[0], send)
    return "gmail" if _classify_structured_errors(errors) == "auth_expired" else None


def _header(item: Mapping[str, Any], name: str) -> str:
    value = item.get(name, item.get(name.lower()))
    if isinstance(value, Mapping):
        value = value.get("text")
    return value if isinstance(value, str) else ""


def parse_discover_job(job: Mapping[str, Any], docker: DockerExecutionResult) -> list[Email] | None:
    """The matching emails, or None when the search cannot be trusted."""
    search = job["nodes"][-1]["name"]
    read = _run_data(docker)
    if read is None or not read[1]:
        return None
    runs = read[0].get(search)
    if not isinstance(runs, list) or len(runs) != 1:
        return None
    try:
        (items,) = runs[0]["data"]["main"]
        emails = [
            Email(item["json"]["id"], _header(item["json"], "From"), _header(item["json"], "Subject"))
            for item in items
        ]
    except (KeyError, TypeError, ValueError):
        return None
    if not all(isinstance(e.id, str) and MESSAGE_ID_PATTERN.fullmatch(e.id) for e in emails):
        return None
    return list({email.id: email for email in emails}.values())


def run_per_email(
    source: Mapping[str, Any],
    *,
    lineage: str,
    run_id: str,
    ledger: LiveLedger,
    execute: Execute,
    may_continue: Callable[[], bool],
) -> PerEmailResult:
    """Write every new matching email once. One bad email never stops the others.

    may_continue is asked before each job: consent and bindings unchanged, and
    enough time left. An exception from execute or the ledger leaves the current
    email reserved, which holds it.
    """
    if not may_continue():
        return PerEmailResult(status="failed")
    discover = discover_workflow(source, lineage=lineage)
    docker = execute(discover)
    emails = parse_discover_job(discover, docker)
    if emails is None:
        read = _run_data(docker)
        expired = read is not None and _refused(read[0], discover["nodes"][-1]["name"], set())[0]
        return PerEmailResult(
            status="failed", reconnect="gmail" if expired else None,
            busy=docker.status == "lock_busy",
        )

    result = PerEmailResult(found=len(emails))
    unconfirmed = in_a_row = 0

    def run_job(job, parse, crashed: str) -> JobOutcome:
        try:
            return parse(job, execute(job))
        except Exception as error:  # keep what the earlier jobs did
            logger.warning("Live job crashed: run_id=%s error_type=%s", run_id, type(error).__name__)
            return JobOutcome(crashed, stop=True)

    for index, email in enumerate(emails):
        if not may_continue():
            result.not_done += len(emails) - index
            break
        claim = ledger.claim(email.id, run_id)
        if claim == "held":
            result.held.append(email)
            continue
        if claim == "written":
            result.already_written += 1
            job = label_workflow(source, lineage=lineage, message_id=email.id)
            outcome = run_job(job, parse_label_job, "written")
            if outcome.result == "handled":
                ledger.mark(email.id, "handled")
        else:
            job = write_workflow(source, lineage=lineage, message_id=email.id)
            outcome = run_job(job, parse_write_job, "unknown")
            in_a_row = in_a_row + 1 if outcome.result == "unknown" else 0
            if outcome.result == "not_appended":
                ledger.release(email.id, run_id)
                result.not_done += 1
            elif outcome.result == "unknown":
                ledger.mark(email.id, "unknown")
                result.held.append(email)
                unconfirmed += 1
            else:
                result.written += 1
                ledger.mark(email.id, outcome.result)
        result.reconnect = result.reconnect or outcome.reconnect
        if outcome.stop or in_a_row >= MAX_UNCONFIRMED_IN_A_ROW:
            result.not_done += len(emails) - index - 1
            break

    if unconfirmed:
        result.status = "unknown"
    elif result.not_done:
        result.status = "failed"
    return result
