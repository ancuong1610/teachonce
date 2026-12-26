"""Safe trial runner that imports and executes an inactive workflow in n8n via Docker CLI."""

from __future__ import annotations

import copy
import errno
import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    import fcntl
except ImportError:
    # Windows does not provide fcntl; msvcrt.locking is byte-range based and
    # unreliable for indefinite blocking waits, so fall back to the thread lock.
    fcntl = None  # type: ignore[assignment]

TRIAL_GMAIL_SEARCH_LIMIT = 5
# The n8n server in the container holds 5679, so `n8n execute` needs its own broker port.
TRIAL_RUNNERS_BROKER_PORT = "5690"
DEFAULT_TRIAL_TIMEZONE = "Europe/Berlin"
TRIAL_WORKFLOW_NAME_PREFIX = "TeachOnce trial "
# The n8n instance saves runs of other workflows, so the trial workflow itself must
# keep email content out of the execution history.
TRIAL_NO_SAVE_SETTINGS: dict[str, Any] = {
    "saveDataSuccessExecution": "none",
    "saveDataErrorExecution": "none",
    "saveManualExecutions": False,
    "saveExecutionProgress": False,
}

# Only these workflow settings may reach the user's n8n (no errorWorkflow etc.).
ALLOWED_TRIAL_SETTING_KEYS = frozenset(
    {"executionOrder", "timezone", *TRIAL_NO_SAVE_SETTINGS}
)

# Timeout budgets (in seconds).
# Assumes the n8n image provides `timeout` supporting `-k`.
SETUP_TIMEOUT_SECONDS = 30
CLEANUP_TIMEOUT_SECONDS = 30
CONTAINER_TIMEOUT_MARGIN_SECONDS = 15
CONTAINER_KILL_GRACE_SECONDS = 5
MIN_TRIAL_TIMEOUT_SECONDS = 30

WORKFLOW_ID_PATTERN = re.compile(r"^trial_[a-f0-9]{24}$")
CONTAINER_NAME_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$")

ALLOWED_NODE_TYPES = frozenset(
    {
        "n8n-nodes-base.manualTrigger",
        "n8n-nodes-base.gmail",
        "n8n-nodes-base.set",
        "n8n-nodes-base.microsoftExcel",
        "n8n-nodes-base.googleSheets",
        "n8n-nodes-base.noOp",
    }
)

# A trial appends rows, so a second trial must leave out the ones already there.
# A plain Merge node: `n8n execute` gets no task runner for a Code node.
# A Merge node stays forbidden apart from this exact one.
_MERGE_TYPE = "n8n-nodes-base.merge"
TRIAL_READ_NODE = "TeachOnce: read the test sheet"
TRIAL_SKIP_NODE = "TeachOnce: leave out rows already there"


def _picked_fields(node: Mapping[str, Any] | None) -> list[str]:
    assignments = ((node or {}).get("parameters") or {}).get("assignments") or {}
    if (node or {}).get("type") != "n8n-nodes-base.set":
        return []
    names = [str(a["name"]) for a in assignments.get("assignments") or [] if a.get("name")]
    # An expression must never reach the Merge node's parameters.
    if any(n.startswith("=") for n in names):
        return []
    # Amount does not identify a row: rows written without it must still match.
    return [n for n in names if n != "Amount"]


def _skip_parameters(fields: list[str]) -> dict[str, Any]:
    return {
        "mode": "combine",
        "combineBy": "combineByFields",
        "fieldsToMatchString": ", ".join(fields),
        "joinMode": "keepNonMatches",
        "outputDataFrom": "input1",
        # A missing detail is null here and "" when read back from the sheet.
        "options": {"fuzzyCompare": True},
    }


def _read_parameters(append: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "resource": "sheet",
        "operation": "read",
        "documentId": copy.deepcopy(append.get("documentId")),
        "sheetName": copy.deepcopy(append.get("sheetName")),
        "options": {},
    }


def _feeding_nodes(workflow: Mapping[str, Any], target: str) -> list[str]:
    return [
        source
        for source, outputs in (workflow.get("connections") or {}).items()
        for group in outputs.get("main", [])
        for link in group or []
        if link.get("node") == target
    ]


def _skip_rows_already_there(workflow: dict[str, Any]) -> None:
    """Put a sheet read and a filter in front of the Google Sheets append, in place."""
    appends = [n for n in workflow["nodes"] if _is_sheets_append_node(n)]
    if len(appends) != 1:
        return  # Nothing to filter; the validator decides whether this may run.
    append = appends[0]
    feeding = _feeding_nodes(workflow, append.get("name"))
    source = next((n for n in workflow["nodes"] if [n.get("name")] == feeding), None)
    fields = _picked_fields(source)
    if not fields:
        return

    def to(node: str, index: int = 0) -> dict[str, Any]:
        return {"node": node, "type": "main", "index": index}

    connections = workflow["connections"]
    for group in connections[feeding[0]]["main"]:
        links = [link for link in group or [] if link.get("node") != append["name"]]
        if len(links) != len(group or []):
            group[:] = links + [to(TRIAL_SKIP_NODE), to(TRIAL_READ_NODE)]
    connections[TRIAL_READ_NODE] = {"main": [[to(TRIAL_SKIP_NODE, 1)]]}
    connections[TRIAL_SKIP_NODE] = {"main": [[to(append["name"])]]}
    read = {
        "name": TRIAL_READ_NODE,
        "type": _SHEETS_TYPE,
        "typeVersion": append.get("typeVersion"),
        "position": [0, 0],
        "parameters": _read_parameters(append.get("parameters") or {}),
        # One read however many emails, and an empty sheet still carries on.
        "executeOnce": True,
        "alwaysOutputData": True,
    }
    if "credentials" in append:
        read["credentials"] = copy.deepcopy(append["credentials"])
    workflow["nodes"] += [
        read,
        {
            "name": TRIAL_SKIP_NODE,
            "type": _MERGE_TYPE,
            "typeVersion": 3,
            "position": [0, 0],
            "parameters": _skip_parameters(fields),
        },
    ]

_MANUAL_TRIGGER_TYPE = "n8n-nodes-base.manualTrigger"
_GMAIL_TYPE = "n8n-nodes-base.gmail"
_EXCEL_TYPE = "n8n-nodes-base.microsoftExcel"
_SET_TYPE = "n8n-nodes-base.set"
_SHEETS_TYPE = "n8n-nodes-base.googleSheets"
_GMAIL_CREDENTIAL_TYPE = "gmailOAuth2"
_EXCEL_CREDENTIAL_TYPE = "microsoftExcelOAuth2Api"
_SHEETS_CREDENTIAL_TYPE = "googleSheetsOAuth2Api"

_IMPORT_SUCCESS_RE = re.compile(r"\bSuccessfully imported 1 workflow\.")
_IMPORT_FAILURE_MARKER = "An error occurred while importing workflows"
_EXPORT_FAILURE_MARKER = "Error exporting workflows"
_EXECUTE_FAILURE_MARKERS = (
    "Execution was NOT successful",
    "Error executing workflow",
)
# 124: timeout fired, 137: SIGKILL (-k grace), 143: SIGTERM (image `timeout -k` exit).
_TIMEOUT_EXIT_CODES = frozenset({124, 137, 143})
_BROKER_PORT_IN_USE_MARKER = "Task Broker's port"
_BROKER_PORT_IN_USE_SUFFIX = "is already in use"

_AUTH_EXPIRED_NEEDLES = (
    "invalid_grant",
    "token has been expired",
    "expired or revoked",
    "unauthorized",
    "authentication failed",
    "re-authenticate",
    "refresh token",
)
_NOT_FOUND_NEEDLES = (
    "itemnotfound",
    "workbook not found",
    "worksheet not found",
    "sheet not found",
    "sheet with name",
    "spreadsheet not found",
    "table not found",
    "resource could not be found",
    "requested entity was not found",
)

TrialErrorCategory = Literal["auth_expired", "not_found", "timeout", "other"]
CommandRunner = Callable[..., Any]


def max_trial_duration_seconds(trial_timeout_seconds: int) -> int:
    """Return the upper bound (seconds) for one complete trial run."""
    return (3 * SETUP_TIMEOUT_SECONDS) + (2 * trial_timeout_seconds) + CLEANUP_TIMEOUT_SECONDS


def max_live_duration_seconds(
    live_timeout_seconds: int,
    *,
    lock_wait_seconds: int = 0,
) -> int:
    """Return the upper bound (seconds) for one complete live run."""
    return (
        lock_wait_seconds
        + (3 * SETUP_TIMEOUT_SECONDS)
        + (2 * live_timeout_seconds)
        + CONTAINER_KILL_GRACE_SECONDS
        + CLEANUP_TIMEOUT_SECONDS
    )


def container_timeout_seconds(host_timeout_seconds: int) -> int:
    """Return a container-side `timeout` such that inner + kill grace < host timeout."""
    if isinstance(host_timeout_seconds, bool) or host_timeout_seconds < MIN_TRIAL_TIMEOUT_SECONDS:
        raise ValueError(
            f"trial timeout must be at least {MIN_TRIAL_TIMEOUT_SECONDS} seconds."
        )
    max_inner = host_timeout_seconds - CONTAINER_KILL_GRACE_SECONDS - 1
    preferred = host_timeout_seconds - CONTAINER_TIMEOUT_MARGIN_SECONDS
    return min(preferred, max_inner)


class TrialSafetyError(ValueError):
    """Raised when a workflow fails pre-import trial safety checks."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def validate_container_name(container: str) -> None:
    """Raise TrialSafetyError unless container matches the strict Docker name pattern."""
    if not isinstance(container, str) or not CONTAINER_NAME_PATTERN.fullmatch(container):
        raise TrialSafetyError("invalid_container_name")


@dataclass(frozen=True)
class TrialExecutionResult:
    status: Literal["succeeded", "failed", "timeout"]
    error_category: TrialErrorCategory | None = None
    gmail_count: int | None = None
    rows_written: int = 0
    all_already_there: bool = False
    failed_node_type: Literal["gmail", "excel", "sheets", "other"] | None = None
    unconfirmed: bool = False


@dataclass(frozen=True)
class DockerExecutionResult:
    """Raw outcome of importing and executing one workflow inside an n8n container."""

    stage: Literal["lock", "setup", "import", "execute"]
    status: Literal["ok", "lock_busy", "failed", "timeout", "guard_rejected"]
    returncode: int | None = None
    stdout: str = ""
    stderr: str = ""


LOCK_POLL_INTERVAL_SECONDS = 0.05
_locks_guard = threading.Lock()
_container_locks: dict[str, threading.Lock] = {}
_active_drafts: set[str] = set()


def _get_container_lock(container: str) -> threading.Lock:
    with _locks_guard:
        lock = _container_locks.get(container)
        if lock is None:
            lock = threading.Lock()
            _container_locks[container] = lock
        return lock


def _container_lock_dir() -> str:
    uid = os.getuid() if hasattr(os, "getuid") else None
    name = f"teachonce-locks-{uid}" if uid is not None else "teachonce-locks"
    return os.path.join(tempfile.gettempdir(), name)


def _container_lock_path(container: str) -> str:
    digest = hashlib.sha256(container.encode("utf-8")).hexdigest()
    return os.path.join(_container_lock_dir(), f"container-{digest}.lock")


def _ensure_secure_lock_dir(lock_dir: str) -> None:
    try:
        os.mkdir(lock_dir, 0o700)
    except FileExistsError:
        pass
    try:
        st = os.lstat(lock_dir)
    except OSError:
        raise TrialSafetyError("unsafe_lock_directory") from None
    if not stat.S_ISDIR(st.st_mode):
        raise TrialSafetyError("unsafe_lock_directory")
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        raise TrialSafetyError("unsafe_lock_directory")
    if (st.st_mode & 0o077) != 0:
        raise TrialSafetyError("unsafe_lock_directory")


def _open_container_lock_file(lock_path: str) -> int:
    _ensure_secure_lock_dir(os.path.dirname(lock_path))
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(lock_path, flags, 0o600)
    except OSError:
        raise TrialSafetyError("unsafe_lock_file") from None
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            raise TrialSafetyError("unsafe_lock_file")
        if hasattr(os, "getuid") and fst.st_uid != os.getuid():
            raise TrialSafetyError("unsafe_lock_file")
        if (fst.st_mode & 0o022) != 0:
            raise TrialSafetyError("unsafe_lock_file")
        return fd
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        raise


def _try_flock(fd: int, deadline: float | None) -> bool:
    assert fcntl is not None
    if deadline is None:
        fcntl.flock(fd, fcntl.LOCK_EX)
        return True
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError as exc:
            if exc.errno not in (errno.EAGAIN, errno.EACCES):
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(LOCK_POLL_INTERVAL_SECONDS, remaining))


@contextmanager
def _acquire_container_lock(container: str, lock_timeout_seconds: float | None = None):
    deadline = (
        None
        if lock_timeout_seconds is None
        else time.monotonic() + max(0.0, lock_timeout_seconds)
    )
    container_lock = _get_container_lock(container)
    if deadline is None:
        acquired = container_lock.acquire()
    else:
        acquired = container_lock.acquire(timeout=max(0.0, deadline - time.monotonic()))
    if not acquired:
        yield False
        return

    fd: int | None = None
    try:
        if fcntl is not None:
            fd = _open_container_lock_file(_container_lock_path(container))
            if not _try_flock(fd, deadline):
                os.close(fd)
                fd = None
                yield False
                return
        yield True
    finally:
        if fd is not None:
            try:
                if fcntl is not None:
                    fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(fd)
            except OSError:
                pass
        container_lock.release()


@contextmanager
def _draft_guard(draft_id: str):
    with _locks_guard:
        if draft_id in _active_drafts:
            raise TrialSafetyError("draft_already_testing")
        _active_drafts.add(draft_id)
    try:
        yield
    finally:
        with _locks_guard:
            _active_drafts.discard(draft_id)


def trial_workflow_id(_draft_id: str | None = None) -> str:
    """Return a fresh, strictly formatted n8n workflow id for every trial run."""
    workflow_id = f"trial_{uuid.uuid4().hex[:24]}"
    if not WORKFLOW_ID_PATTERN.fullmatch(workflow_id):
        raise TrialSafetyError("invalid_workflow_id")
    return workflow_id


def _is_gmail_search_node(node: Mapping[str, Any]) -> bool:
    params = node.get("parameters")
    return (
        node.get("type") == _GMAIL_TYPE
        and isinstance(params, Mapping)
        and params.get("resource") == "message"
        and params.get("operation") == "getAll"
    )


def _is_gmail_mark_node(node: Mapping[str, Any]) -> bool:
    params = node.get("parameters")
    return (
        node.get("type") == _GMAIL_TYPE
        and isinstance(params, Mapping)
        and params.get("resource") == "message"
        and params.get("operation") == "addLabels"
    )


def _is_gmail_send_node(node: Mapping[str, Any]) -> bool:
    params = node.get("parameters")
    return (
        node.get("type") == _GMAIL_TYPE
        and isinstance(params, Mapping)
        and params.get("resource") == "message"
        and params.get("operation") == "send"
    )


def _is_excel_append_node(node: Mapping[str, Any]) -> bool:
    params = node.get("parameters")
    return (
        node.get("type") == _EXCEL_TYPE
        and isinstance(params, Mapping)
        and params.get("resource") == "worksheet"
        and params.get("operation") == "append"
    )


def _is_sheets_append_node(node: Mapping[str, Any]) -> bool:
    params = node.get("parameters")
    return (
        node.get("type") == _SHEETS_TYPE
        and isinstance(params, Mapping)
        and params.get("resource") == "sheet"
        and params.get("operation") == "append"
    )


def validate_timezone(timezone: str) -> str:
    """Return the IANA timezone name if zoneinfo knows it, else raise ValueError."""
    if not isinstance(timezone, str) or not timezone.strip() or timezone != timezone.strip():
        raise ValueError("invalid timezone")
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise ValueError("invalid timezone") from None
    return timezone


def trial_workflow_name(timezone: str = DEFAULT_TRIAL_TIMEZONE, now: datetime | None = None) -> str:
    zone = ZoneInfo(validate_timezone(timezone))
    moment = now.astimezone(zone) if now is not None else datetime.now(zone)
    return f"{TRIAL_WORKFLOW_NAME_PREFIX}{moment.strftime('%Y-%m-%d %H:%M')}"


def prepare_trial_workflow(
    workflow: Mapping[str, Any],
    *,
    workflow_id: str,
    timezone: str = DEFAULT_TRIAL_TIMEZONE,
    now: datetime | None = None,
    preview: bool = False,
) -> dict[str, Any]:
    """Return a deep copy hardened for trial execution without mutating the original."""
    if not WORKFLOW_ID_PATTERN.fullmatch(workflow_id):
        raise TrialSafetyError("invalid_workflow_id")

    copy_wf = copy.deepcopy(dict(workflow))
    copy_wf["id"] = workflow_id
    copy_wf["active"] = False
    copy_wf["name"] = trial_workflow_name(timezone, now)
    existing_settings = copy_wf.get("settings")
    kept = (
        {
            key: value
            for key, value in existing_settings.items()
            if key == "executionOrder"
        }
        if isinstance(existing_settings, Mapping)
        else {}
    )
    copy_wf["settings"] = {
        **kept,
        **TRIAL_NO_SAVE_SETTINGS,
        "timezone": timezone,
    }

    nodes = copy_wf.get("nodes")
    if not isinstance(nodes, list):
        raise TrialSafetyError("invalid_workflow")

    for node in nodes:
        if not isinstance(node, dict):
            raise TrialSafetyError("invalid_workflow")
        if _is_gmail_search_node(node):
            params = dict(node.get("parameters") or {})
            params["returnAll"] = False
            params["limit"] = TRIAL_GMAIL_SEARCH_LIMIT
            node["parameters"] = params
        elif _is_gmail_mark_node(node) or _is_gmail_send_node(node):
            node["disabled"] = True

    if preview:
        _cut_before_append(copy_wf)
    else:
        _skip_rows_already_there(copy_wf)
    return copy_wf


def _cut_before_append(workflow: dict[str, Any]) -> None:
    """Keep only what leads up to the sheet append, in place: a preview writes nothing."""
    appends = [n for n in workflow["nodes"] if _is_sheets_append_node(n)]
    if len(appends) != 1:
        raise TrialSafetyError("missing_sheets_node")
    keep: set[str] = set()
    pending = _feeding_nodes(workflow, appends[0].get("name"))
    while pending:
        name = pending.pop()
        if name not in keep:
            keep.add(name)
            pending += _feeding_nodes(workflow, name)
    workflow["nodes"] = [n for n in workflow["nodes"] if n.get("name") in keep]
    workflow["connections"] = {
        source: {
            "main": [
                [link for link in group or [] if link.get("node") in keep]
                for group in outputs.get("main", [])
            ]
        }
        for source, outputs in (workflow.get("connections") or {}).items()
        if source in keep
    }


_PREVIEW_NODE_TYPES = frozenset({_MANUAL_TRIGGER_TYPE, _GMAIL_TYPE, _SET_TYPE})


def _validate_node_credentials(
    node: Mapping[str, Any],
    *,
    expected_gmail_credential_id: str,
    expected_excel_credential_id: str = "",
    expected_sheets_credential_id: str = "",
    spreadsheet: Literal["excel", "sheets"] = "excel",
) -> None:
    credentials = node.get("credentials")
    if credentials is None:
        return
    if not isinstance(credentials, Mapping):
        raise TrialSafetyError("disallowed_credential")

    if spreadsheet == "sheets":
        allowed = {
            _GMAIL_CREDENTIAL_TYPE: expected_gmail_credential_id,
            _SHEETS_CREDENTIAL_TYPE: expected_sheets_credential_id,
        }
    else:
        allowed = {
            _GMAIL_CREDENTIAL_TYPE: expected_gmail_credential_id,
            _EXCEL_CREDENTIAL_TYPE: expected_excel_credential_id,
        }
    for cred_type, cred_ref in credentials.items():
        expected_id = allowed.get(cred_type)
        actual_id = cred_ref.get("id") if isinstance(cred_ref, Mapping) else None
        if (
            not isinstance(expected_id, str)
            or not expected_id
            or not isinstance(actual_id, str)
            or not actual_id
            or actual_id != expected_id
        ):
            raise TrialSafetyError("disallowed_credential")


_EXACT_LOCATOR_KEYS = frozenset({"__rl", "mode", "value"})
_ALLOWED_SHEETS_APPEND_PARAM_KEYS = frozenset(
    {"resource", "operation", "documentId", "sheetName", "columns", "options"}
)
_ALLOWED_SHEETS_COLUMNS_KEYS = frozenset({"mappingMode", "value"})
# Required exactly: never add or rewrite headers, and keep email text literal.
_SHEETS_APPEND_OPTIONS = {"handlingExtraData": "error", "cellFormat": "RAW"}


def _is_id_locator(locator: Any, expected_id: Any, *, exact_keys: bool = False) -> bool:
    """True only for a literal resource locator: __rl true, mode "id", exact non-expression id."""
    return (
        isinstance(expected_id, str)
        and bool(expected_id)
        and not expected_id.startswith("=")
        and isinstance(locator, Mapping)
        and (not exact_keys or set(locator) == _EXACT_LOCATOR_KEYS)
        and locator.get("__rl") is True
        and locator.get("mode") == "id"
        and locator.get("value") == expected_id
    )


def _is_name_locator(locator: Any, expected_name: Any) -> bool:
    """True only for a literal resource locator: __rl true, mode "name", exact non-expression name."""
    return (
        isinstance(expected_name, str)
        and bool(expected_name)
        and not expected_name.startswith("=")
        and isinstance(locator, Mapping)
        and set(locator) == _EXACT_LOCATOR_KEYS
        and locator.get("__rl") is True
        and locator.get("mode") == "name"
        and locator.get("value") == expected_name
    )


def _has_allowed_sheets_params(params: Mapping[str, Any]) -> bool:
    if not set(params) <= _ALLOWED_SHEETS_APPEND_PARAM_KEYS:
        return False
    return params.get("options") == _SHEETS_APPEND_OPTIONS


def _has_auto_map_columns(params: Mapping[str, Any]) -> bool:
    columns = params.get("columns")
    if not isinstance(columns, Mapping) or set(columns) != _ALLOWED_SHEETS_COLUMNS_KEYS:
        return False
    value = columns.get("value")
    return (
        columns.get("mappingMode") == "autoMapInputData"
        and isinstance(value, Mapping)
        and len(value) == 0
    )


def validate_trial_workflow(
    workflow: Mapping[str, Any],
    *,
    expected_workbook_id: str = "",
    expected_worksheet_id: str | None = None,
    expected_gmail_credential_id: str | None = None,
    expected_excel_credential_id: str | None = None,
    spreadsheet: Literal["excel", "sheets"] = "excel",
    expected_spreadsheet_id: str = "",
    expected_sheet_name: str | None = None,
    expected_sheets_credential_id: str | None = None,
    preview: bool = False,
) -> None:
    """Enforce all trial safety invariants as an allowlist immediately before import."""
    if not isinstance(workflow, Mapping):
        raise TrialSafetyError("invalid_workflow")
    if workflow.get("active") is not False:
        raise TrialSafetyError("workflow_active")

    workflow_id = workflow.get("id")
    if not isinstance(workflow_id, str) or not WORKFLOW_ID_PATTERN.fullmatch(workflow_id):
        raise TrialSafetyError("invalid_workflow_id")

    name = workflow.get("name")
    if not isinstance(name, str) or not name.startswith(TRIAL_WORKFLOW_NAME_PREFIX):
        raise TrialSafetyError("invalid_workflow_name")

    wf_settings = workflow.get("settings")
    if not isinstance(wf_settings, Mapping):
        raise TrialSafetyError("execution_data_saved")
    if any(key not in ALLOWED_TRIAL_SETTING_KEYS for key in wf_settings):
        raise TrialSafetyError("disallowed_setting")
    for key, expected in TRIAL_NO_SAVE_SETTINGS.items():
        value = wf_settings.get(key)
        if value != expected or isinstance(value, bool) != isinstance(expected, bool):
            raise TrialSafetyError("execution_data_saved")
    try:
        validate_timezone(wf_settings.get("timezone"))  # type: ignore[arg-type]
    except ValueError:
        raise TrialSafetyError("invalid_timezone") from None

    nodes = workflow.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        raise TrialSafetyError("invalid_workflow")

    manual_trigger_count = 0
    has_target_append = False
    disallowed_target_type = _EXCEL_TYPE if spreadsheet == "sheets" else _SHEETS_TYPE

    for node in nodes:
        if not isinstance(node, Mapping):
            raise TrialSafetyError("invalid_workflow")
        node_type = node.get("type")
        is_skip_node = (
            spreadsheet == "sheets"
            and node_type == _MERGE_TYPE
            and node.get("typeVersion") == 3
            and node.get("name") == TRIAL_SKIP_NODE
        )
        if is_skip_node:
            sources = _feeding_nodes(workflow, TRIAL_SKIP_NODE)
            picked = [f for n in nodes if n.get("name") in sources for f in _picked_fields(n)]
            if not picked or node.get("parameters") != _skip_parameters(picked):
                raise TrialSafetyError("disallowed_node_type")

        if not is_skip_node and (
            not isinstance(node_type, str)
            or node_type not in ALLOWED_NODE_TYPES
            or node_type == disallowed_target_type
        ):
            raise TrialSafetyError("disallowed_node_type")

        # A preview may only read: no spreadsheet node at all, and Gmail search only.
        if preview and (
            node_type not in _PREVIEW_NODE_TYPES
            or (node_type == _GMAIL_TYPE and not _is_gmail_search_node(node))
        ):
            raise TrialSafetyError("preview_would_write")

        continue_on_fail = node.get("continueOnFail")
        if continue_on_fail is not None and continue_on_fail is not False:
            raise TrialSafetyError("continue_on_fail_enabled")

        on_error = node.get("onError")
        if on_error is not None and on_error != "stopWorkflow":
            raise TrialSafetyError("disallowed_on_error")

        _validate_node_credentials(
            node,
            expected_gmail_credential_id=expected_gmail_credential_id or "",
            expected_excel_credential_id=expected_excel_credential_id or "",
            expected_sheets_credential_id=expected_sheets_credential_id or "",
            spreadsheet=spreadsheet,
        )

        if node_type == _MANUAL_TRIGGER_TYPE:
            manual_trigger_count += 1
        elif "trigger" in node_type.casefold():
            raise TrialSafetyError("non_manual_trigger")

        if node_type == _GMAIL_TYPE:
            if _is_gmail_search_node(node):
                params = node.get("parameters") or {}
                if params.get("returnAll") is not False:
                    raise TrialSafetyError("gmail_return_all_enabled")
                limit = params.get("limit")
                if (
                    isinstance(limit, bool)
                    or not isinstance(limit, int)
                    or limit != TRIAL_GMAIL_SEARCH_LIMIT
                ):
                    raise TrialSafetyError("gmail_limit_not_capped")
            elif _is_gmail_mark_node(node) or _is_gmail_send_node(node):
                if node.get("disabled") is not True:
                    raise TrialSafetyError("side_effect_node_enabled")
            else:
                raise TrialSafetyError("disallowed_gmail_operation")

        if node_type == _EXCEL_TYPE:
            if not _is_excel_append_node(node):
                raise TrialSafetyError("disallowed_excel_operation")
            has_target_append = True
            params = node.get("parameters") or {}
            if not _is_id_locator(params.get("workbook"), expected_workbook_id):
                raise TrialSafetyError("workbook_mismatch")
            if expected_worksheet_id is not None and not _is_id_locator(
                params.get("worksheet"), expected_worksheet_id
            ):
                raise TrialSafetyError("worksheet_mismatch")

        if node_type == _SHEETS_TYPE and node.get("name") == TRIAL_READ_NODE:
            params = node.get("parameters") or {}
            if params != _read_parameters(params) or not (
                _is_id_locator(params.get("documentId"), expected_spreadsheet_id, exact_keys=True)
                and (
                    expected_sheet_name is None
                    or _is_name_locator(params.get("sheetName"), expected_sheet_name)
                )
            ):
                raise TrialSafetyError("disallowed_sheets_operation")
        elif node_type == _SHEETS_TYPE:
            if not _is_sheets_append_node(node):
                raise TrialSafetyError("disallowed_sheets_operation")
            has_target_append = True
            params = node.get("parameters") or {}
            if not _has_allowed_sheets_params(params):
                raise TrialSafetyError("disallowed_sheets_operation")
            if not _is_id_locator(
                params.get("documentId"), expected_spreadsheet_id, exact_keys=True
            ):
                raise TrialSafetyError("spreadsheet_mismatch")
            if expected_sheet_name is not None and not _is_name_locator(
                params.get("sheetName"), expected_sheet_name
            ):
                raise TrialSafetyError("sheet_name_mismatch")
            if not _has_auto_map_columns(params):
                raise TrialSafetyError("disallowed_sheets_operation")

    if manual_trigger_count != 1:
        raise TrialSafetyError("non_manual_trigger")
    if not preview and not has_target_append:
        raise TrialSafetyError(
            "missing_sheets_node" if spreadsheet == "sheets" else "missing_excel_node"
        )


def _default_run_command(command: list[str], *, timeout: int) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        capture_output=True,
        check=False,
        encoding="utf-8",
        timeout=timeout,
    )


def _invoke_command(
    runner: CommandRunner,
    command: list[str],
    *,
    timeout: int,
) -> tuple[int, str, str]:
    result = runner(command, timeout=timeout)
    if isinstance(result, Mapping):
        return (
            int(result["returncode"]),
            str(result.get("stdout", "")),
            str(result.get("stderr", "")),
        )
    return int(result.returncode), str(result.stdout or ""), str(result.stderr or "")


def _classify_structured_error(error: Any) -> TrialErrorCategory:
    """Classify an error solely from structured fields (httpCode, name, description)."""
    if not isinstance(error, Mapping):
        return "other"

    http_code = error.get("httpCode")
    if http_code is not None and not isinstance(http_code, bool):
        code_str = str(http_code).strip()
        if code_str == "401":
            return "auth_expired"
        if code_str == "404":
            return "not_found"

    parts: list[str] = []
    for field in ("name", "description"):
        value = error.get(field)
        if isinstance(value, str) and value:
            parts.append(value.casefold())

    if not parts:
        return "other"

    combined = "\n".join(parts)
    if any(needle in combined for needle in _AUTH_EXPIRED_NEEDLES):
        return "auth_expired"
    if any(needle in combined for needle in _NOT_FOUND_NEEDLES):
        return "not_found"
    return "other"


def _classify_structured_errors(errors: list[Any]) -> TrialErrorCategory:
    for err in errors:
        category = _classify_structured_error(err)
        if category != "other":
            return category
    return "other"


def _has_result_data(obj: Any) -> bool:
    if not isinstance(obj, Mapping):
        return False
    raw_data = obj.get("data")
    return isinstance(raw_data, Mapping) and isinstance(raw_data.get("resultData"), Mapping)


def _extract_json_payload(stdout: str) -> dict[str, Any] | None:
    """Decode the first JSON object from stdout that contains data.resultData."""
    if not stdout:
        return None
    decoder = json.JSONDecoder()
    idx = 0
    while True:
        start = stdout.find("{", idx)
        if start == -1:
            return None
        try:
            parsed, end = decoder.raw_decode(stdout, start)
        except json.JSONDecodeError:
            idx = start + 1
            continue
        if _has_result_data(parsed):
            return parsed
        idx = end


def _count_node_output_items(run_data: Mapping[str, Any], node_name: str) -> int | None:
    runs = run_data.get(node_name)
    if not isinstance(runs, list) or not runs:
        return None
    ran = False
    total = 0
    for run in runs:
        if not isinstance(run, Mapping):
            continue
        data = run.get("data")
        if not isinstance(data, Mapping):
            continue
        main = data.get("main")
        if not isinstance(main, list):
            continue
        ran = True
        for branch in main:
            if isinstance(branch, list):
                total += len(branch)
    return total if ran else None


def _node_error_objects(run_data: Mapping[str, Any], node_name: str) -> list[Any]:
    runs = run_data.get(node_name)
    if not isinstance(runs, list):
        return []
    errors: list[Any] = []
    for run in runs:
        if not isinstance(run, Mapping):
            continue
        err = run.get("error")
        if err:
            errors.append(err)
    return errors


def _import_succeeded(returncode: int, stdout: str, stderr: str) -> bool:
    if returncode != 0:
        return False
    combined = f"{stdout}\n{stderr}"
    if _IMPORT_FAILURE_MARKER in combined:
        return False
    return _IMPORT_SUCCESS_RE.search(combined) is not None


def _same_json(expected: Any, actual: Any) -> bool:
    # JSON numbers have no integer/float distinction, but Python bools compare as integers.
    if isinstance(expected, bool) or isinstance(actual, bool):
        return expected is actual
    if isinstance(expected, dict) and isinstance(actual, dict):
        return expected.keys() == actual.keys() and all(
            _same_json(value, actual[key]) for key, value in expected.items()
        )
    if isinstance(expected, list) and isinstance(actual, list):
        return len(expected) == len(actual) and all(
            _same_json(before, after) for before, after in zip(expected, actual)
        )
    return expected == actual


def _node_execution_fields(node: dict[str, Any], *, include_id: bool) -> dict[str, Any]:
    fields = dict(node)
    if not include_id:
        fields.pop("id", None)
    credentials = fields.get("credentials")
    if isinstance(credentials, dict):
        # n8n refreshes the database display name even when it keeps the approved ID.
        fields["credentials"] = {
            cred_type: {key: value for key, value in ref.items() if key != "name"}
            if isinstance(ref, dict) and isinstance(ref.get("id"), str) and ref["id"]
            else ref
            for cred_type, ref in credentials.items()
        }
    return fields


def _matches_imported_workflow(expected: dict[str, Any], export: str) -> bool:
    workflows = json.loads(export)
    if not isinstance(workflows, list) or len(workflows) != 1:
        return False
    actual = workflows[0]
    if (
        not isinstance(actual, dict)
        or actual.get("active") is not False
        or actual.get("activeVersionId") is not None
    ):
        return False

    for key in ("id", "name", "settings", "connections"):
        if not _same_json(expected.get(key), actual.get(key)):
            return False
    for key in ("staticData", "pinData"):
        # n8n can export an absent data column as null or an empty object.
        before, after = expected.get(key), actual.get(key)
        if before is None:
            before = {}
        if after is None:
            after = {}
        if not _same_json(before, after):
            return False

    expected_nodes = expected.get("nodes")
    actual_nodes = actual.get("nodes")
    if (
        not isinstance(expected_nodes, list)
        or not isinstance(actual_nodes, list)
        or len(expected_nodes) != len(actual_nodes)
    ):
        return False
    for before, after in zip(expected_nodes, actual_nodes):
        if not isinstance(before, dict) or not isinstance(after, dict):
            return False
        # n8n assigns missing node IDs during import.
        include_id = bool(before.get("id"))
        if not _same_json(
            _node_execution_fields(before, include_id=include_id),
            _node_execution_fields(after, include_id=include_id),
        ):
            return False
    return True


def _has_execute_failure_marker(stdout: str, stderr: str) -> bool:
    combined = f"{stdout}\n{stderr}"
    return any(marker in combined for marker in _EXECUTE_FAILURE_MARKERS)


def _parse_execution_result(
    workflow: Mapping[str, Any],
    returncode: int,
    stdout: str,
    stderr: str,
    *,
    spreadsheet: Literal["excel", "sheets"] = "excel",
) -> TrialExecutionResult:
    if returncode in _TIMEOUT_EXIT_CODES:
        return TrialExecutionResult(
            status="timeout",
            error_category="timeout",
            unconfirmed=True,
        )

    target_node_kind: Literal["excel", "sheets"] = "sheets" if spreadsheet == "sheets" else "excel"
    is_target_node = _is_sheets_append_node if spreadsheet == "sheets" else _is_excel_append_node

    gmail_names = {
        str(n.get("name"))
        for n in workflow.get("nodes", [])
        if isinstance(n, Mapping) and _is_gmail_search_node(n) and n.get("name")
    }
    target_names = {
        str(n.get("name"))
        for n in workflow.get("nodes", [])
        if isinstance(n, Mapping) and is_target_node(n) and n.get("name")
    }

    read_names = {TRIAL_READ_NODE} if spreadsheet == "sheets" else set()
    payload = _extract_json_payload(stdout)
    gmail_count: int | None = None
    gmail_ran = False
    target_ran = False
    rows_written = 0
    failed_node_type: Literal["gmail", "excel", "sheets", "other"] | None = None
    structured_errors: list[Any] = []
    run_data: Mapping[str, Any] | None = None
    all_runs_succeeded = True

    if payload is not None:
        raw_data = payload.get("data")
        result_data = raw_data.get("resultData") if isinstance(raw_data, Mapping) else None
        if isinstance(result_data, Mapping):
            raw_run_data = result_data.get("runData")
            if isinstance(raw_run_data, Mapping):
                run_data = raw_run_data
                for name, runs in run_data.items():
                    if not isinstance(runs, list):
                        all_runs_succeeded = False
                        failed_node_type = (
                            "gmail"
                            if name in gmail_names
                            else target_node_kind
                            if name in target_names and failed_node_type is None
                            else failed_node_type or "other"
                        )
                        continue
                    for run in runs:
                        if not isinstance(run, Mapping) or run.get("executionStatus") != "success":
                            all_runs_succeeded = False
                            if name in gmail_names:
                                failed_node_type = "gmail"
                            elif name in target_names or name in read_names:
                                failed_node_type = failed_node_type or target_node_kind
                            else:
                                failed_node_type = failed_node_type or "other"
                for name in gmail_names:
                    count = _count_node_output_items(run_data, name)
                    if count is not None:
                        gmail_ran = True
                        gmail_count = (gmail_count or 0) + count
                    node_errs = _node_error_objects(run_data, name)
                    if node_errs:
                        failed_node_type = "gmail"
                        structured_errors.extend(node_errs)
                for name in target_names:
                    count = _count_node_output_items(run_data, name)
                    if count is not None:
                        target_ran = True
                        rows_written += count
                    node_errs = _node_error_objects(run_data, name)
                    if node_errs:
                        failed_node_type = failed_node_type or target_node_kind
                        structured_errors.extend(node_errs)
                for name in run_data:
                    if name in gmail_names or name in target_names:
                        continue
                    node_errs = _node_error_objects(run_data, name)
                    if node_errs:
                        kind = target_node_kind if name in read_names else "other"
                        failed_node_type = failed_node_type or kind
                        structured_errors.extend(node_errs)

            result_error = result_data.get("error")
            if result_error:
                structured_errors.append(result_error)
                if failed_node_type is None:
                    failed_node_type = "other"

        top_error = payload.get("error")
        if top_error:
            structured_errors.append(top_error)
            if failed_node_type is None:
                failed_node_type = "other"

    logged_failure = _has_execute_failure_marker(stdout, stderr)
    combined_output = f"{stdout}\n{stderr}"
    broker_port_conflict = (
        _BROKER_PORT_IN_USE_MARKER in combined_output
        and _BROKER_PORT_IN_USE_SUFFIX in combined_output
    )

    if returncode != 0 or structured_errors or logged_failure or broker_port_conflict:
        category = _classify_structured_errors(structured_errors)
        unconfirmed = broker_port_conflict or (
            category == "other" and not (gmail_ran and gmail_count == 0 and not target_ran)
        )
        return TrialExecutionResult(
            status="failed",
            error_category=category,
            gmail_count=gmail_count,
            rows_written=rows_written,
            failed_node_type=failed_node_type or "other",
            unconfirmed=unconfirmed,
        )

    # Positive proof of success:
    # 1. Parsed JSON payload with data.resultData.runData mapping
    # 2. finished is True, status is "success", and every node run has executionStatus "success"
    # 3. No error at top level or in any node (checked above)
    # 4. Gmail search node ran
    # 5. Either Gmail returned 0 emails, OR target append node ran with output (> 0 items)
    if (
        payload is None
        or run_data is None
        or payload.get("finished") is not True
        or payload.get("status") != "success"
        or not all_runs_succeeded
        or not gmail_ran
    ):
        return TrialExecutionResult(
            status="failed",
            error_category="other",
            gmail_count=gmail_count,
            rows_written=rows_written,
            failed_node_type=failed_node_type or "other",
            unconfirmed=True,
        )

    all_already_there = not target_ran and _count_node_output_items(run_data, TRIAL_SKIP_NODE) == 0
    if gmail_count != 0 and not (all_already_there or (target_ran and rows_written > 0)):
        return TrialExecutionResult(
            status="failed",
            error_category="other",
            gmail_count=gmail_count,
            rows_written=rows_written,
            failed_node_type=target_node_kind,
            unconfirmed=True,
        )

    return TrialExecutionResult(
        status="succeeded",
        error_category=None,
        gmail_count=gmail_count,
        rows_written=rows_written,
        failed_node_type=None,
        unconfirmed=False,
        all_already_there=bool(gmail_count) and all_already_there,
    )


# Gmail names the same things differently in its short and its full message. Both are
# shown under the short names. A column that reads the body (the amount) comes first.
_PREVIEW_SOURCES = (
    ("text", "snippet"),
    ("headers", "From"),
    ("from", "From"),
    ("From", "From"),
    ("subject", "Subject"),
    ("Subject", "Subject"),
    ("date", "internalDate"),
    ("internalDate", "internalDate"),
)
_PREVIEW_TEXT_LIMIT = 500
_JSON_FIELD_RE = re.compile(r"\$json\.([A-Za-z_][A-Za-z0-9_]*)")


def _preview_source(expression: str) -> str | None:
    fields = _JSON_FIELD_RE.findall(expression)
    return next(
        (shown for field, shown in _PREVIEW_SOURCES if field in fields),
        fields[0] if fields else None,
    )


def _preview_email(item: Mapping[str, Any], columns: list[dict[str, str | None]]) -> dict[str, str]:
    sender = item.get("from")
    values = {
        "From": item.get("From", sender.get("text") if isinstance(sender, Mapping) else None),
        "Subject": item.get("Subject", item.get("subject")),
        "internalDate": item.get("internalDate", item.get("date")),
        "snippet": item.get("snippet", item.get("text")),
    }
    # Show the line of the body that a cell was taken from, however far down it is.
    body = item.get("text")
    for column in columns:
        if column["source"] == "snippet" and column["value"] and isinstance(body, str):
            line = next((line for line in body.splitlines() if column["value"] in line), None)
            if line is not None:
                values["snippet"] = line.strip()
                break
    for column in columns:
        if column["source"] and column["source"] not in values:
            values[column["source"]] = item.get(column["source"])
    return {name: _shown(value) for name, value in values.items() if value is not None}


@dataclass(frozen=True)
class PreviewResult:
    """One real email and the row it would become. Shown to the user, never stored."""

    status: Literal["succeeded", "failed", "timeout"]
    error_category: TrialErrorCategory | None = None
    email_count: int = 0
    email: dict[str, str] | None = None
    columns: list[dict[str, str | None]] | None = None


def _output_items(run_data: Mapping[str, Any], node_name: str) -> list[Mapping[str, Any]]:
    items: list[Mapping[str, Any]] = []
    for run in run_data.get(node_name) or []:
        for branch in ((run.get("data") or {}).get("main")) or []:
            items += [i["json"] for i in branch or [] if isinstance(i.get("json"), Mapping)]
    return items


def _shown(value: Any) -> str:
    return "" if value is None else str(value)[:_PREVIEW_TEXT_LIMIT]


def _parse_preview_result(
    workflow: Mapping[str, Any], returncode: int, stdout: str, stderr: str
) -> PreviewResult:
    if returncode in _TIMEOUT_EXIT_CODES:
        return PreviewResult(status="timeout", error_category="timeout")
    payload = _extract_json_payload(stdout)
    result_data = ((payload or {}).get("data") or {}).get("resultData") or {}
    run_data = result_data.get("runData")
    runs = (
        [run for node_runs in run_data.values() for run in node_runs]
        if isinstance(run_data, Mapping)
        else []
    )
    errors = [run["error"] for run in runs if run.get("error")]
    errors += [e for e in (result_data.get("error"), (payload or {}).get("error")) if e]
    if (
        returncode != 0
        or errors
        or _has_execute_failure_marker(stdout, stderr)
        or payload is None
        or payload.get("finished") is not True
        or payload.get("status") != "success"
        or any(run.get("executionStatus") != "success" for run in runs)
    ):
        return PreviewResult(status="failed", error_category=_classify_structured_errors(errors))

    nodes = workflow.get("nodes") or []
    search = next((n for n in nodes if _is_gmail_search_node(n)), None)
    set_node = next((n for n in nodes if n.get("type") == _SET_TYPE), None)
    if (
        search is None
        or set_node is None
        or not isinstance(run_data, Mapping)
        or search.get("name") not in run_data
    ):
        return PreviewResult(status="failed", error_category="other")
    emails = _output_items(run_data, search.get("name"))
    if not emails:
        return PreviewResult(status="succeeded")
    rows = _output_items(run_data, set_node.get("name"))
    if len(rows) != len(emails):
        return PreviewResult(status="failed", error_category="other")

    # Gmail returns the newest email first, and Set keeps the order.
    columns: list[dict[str, str | None]] = []
    assignments = (set_node.get("parameters") or {}).get("assignments") or {}
    for assignment in assignments.get("assignments") or []:
        columns.append(
            {
                "name": str(assignment.get("name")),
                "source": _preview_source(str(assignment.get("value") or "")),
                "value": _shown(rows[0].get(assignment.get("name"))),
            }
        )
    return PreviewResult(
        status="succeeded",
        email_count=len(emails),
        email=_preview_email(emails[0], columns),
        columns=columns,
    )


def run_preview_workflow(
    workflow: Mapping[str, Any],
    *,
    container: str,
    draft_id: str,
    expected_gmail_credential_id: str,
    expected_sheets_credential_id: str,
    timeout_seconds: int = 120,
    runner: CommandRunner | None = None,
) -> PreviewResult:
    """Validate, import, and execute a read-only preview workflow in n8n."""
    validate_container_name(container)
    validate_trial_workflow(
        workflow,
        spreadsheet="sheets",
        expected_gmail_credential_id=expected_gmail_credential_id,
        expected_sheets_credential_id=expected_sheets_credential_id,
        preview=True,
    )
    # Its own key: a preview still reading must not fail a test (the container lock queues them).
    with _draft_guard(f"preview:{draft_id}"):
        result = execute_workflow_in_container(
            workflow,
            container=container,
            workflow_id=str(workflow["id"]),
            timeout_seconds=timeout_seconds,
            runner=runner,
            temp_prefix="teachonce-preview",
        )
    if result.status == "timeout":
        return PreviewResult(status="timeout", error_category="timeout")
    if result.status != "ok" or result.returncode is None:
        return PreviewResult(status="failed", error_category="other")
    return _parse_preview_result(workflow, result.returncode, result.stdout, result.stderr)


def execute_workflow_in_container(
    workflow: Mapping[str, Any],
    *,
    container: str,
    workflow_id: str,
    timeout_seconds: int,
    runner: CommandRunner | None = None,
    lock_timeout_seconds: float | None = None,
    temp_prefix: str = "teachonce-trial",
    before_execute: Callable[[], bool] | None = None,
) -> DockerExecutionResult:
    """Lock, import, verify, execute, and clean up one inactive n8n workflow."""
    validate_container_name(container)
    if isinstance(timeout_seconds, bool) or timeout_seconds < MIN_TRIAL_TIMEOUT_SECONDS:
        raise TrialSafetyError("invalid_timeout")
    if workflow.get("id") != workflow_id or workflow.get("active") is not False:
        return DockerExecutionResult(stage="setup", status="failed")

    cmd_runner = runner or _default_run_command
    inner_timeout = container_timeout_seconds(timeout_seconds)

    with _acquire_container_lock(container, lock_timeout_seconds) as acquired:
        if not acquired:
            return DockerExecutionResult(stage="lock", status="lock_busy")

        stage: Literal["setup", "import", "execute"] = "setup"
        host_path: str | None = None
        container_path = f"/tmp/{temp_prefix}-{uuid.uuid4().hex}.json"
        export_path = f"{container_path}.export"
        try:
            workflow_json = json.dumps(workflow, sort_keys=True, separators=(",", ":"))
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", suffix=".json", delete=False
            ) as tmp:
                host_path = tmp.name
                tmp.write(workflow_json)

            cp_rc, _, _ = _invoke_command(
                cmd_runner,
                ["docker", "cp", host_path, f"{container}:{container_path}"],
                timeout=SETUP_TIMEOUT_SECONDS,
            )
            if cp_rc != 0:
                return DockerExecutionResult(stage="setup", status="failed", returncode=cp_rc)

            chown_rc, _, _ = _invoke_command(
                cmd_runner,
                [
                    "docker",
                    "exec",
                    "--user",
                    "root",
                    container,
                    "chown",
                    "node:node",
                    container_path,
                ],
                timeout=SETUP_TIMEOUT_SECONDS,
            )
            if chown_rc != 0:
                return DockerExecutionResult(stage="setup", status="failed", returncode=chown_rc)

            stage = "import"
            imp_rc, imp_out, imp_err = _invoke_command(
                cmd_runner,
                [
                    "docker",
                    "exec",
                    container,
                    "timeout",
                    "-k",
                    str(CONTAINER_KILL_GRACE_SECONDS),
                    str(inner_timeout),
                    "n8n",
                    "import:workflow",
                    f"--input={container_path}",
                ],
                timeout=timeout_seconds,
            )
            if imp_rc in _TIMEOUT_EXIT_CODES:
                return DockerExecutionResult(
                    stage="import",
                    status="timeout",
                    returncode=imp_rc,
                    stdout=imp_out,
                    stderr=imp_err,
                )
            if not _import_succeeded(imp_rc, imp_out, imp_err):
                return DockerExecutionResult(
                    stage="import",
                    status="failed",
                    returncode=imp_rc,
                    stdout=imp_out,
                    stderr=imp_err,
                )

            try:
                # The CLI can repair credential references during import. Read back the
                # saved draft while still holding the container lock, before any execution.
                # A private file keeps CLI log lines separate from the JSON read-back.
                export_rc, export_json, export_err = _invoke_command(
                    cmd_runner,
                    [
                        "docker",
                        "exec",
                        container,
                        "timeout",
                        "-k",
                        str(CONTAINER_KILL_GRACE_SECONDS),
                        str(container_timeout_seconds(SETUP_TIMEOUT_SECONDS)),
                        "sh",
                        "-c",
                        'output=$1; shift; umask 077; n8n "$@" --output="$output" >&2 && cat "$output"',
                        "sh",
                        export_path,
                        "export:workflow",
                        f"--id={workflow_id}",
                    ],
                    timeout=SETUP_TIMEOUT_SECONDS,
                )
                verified = (
                    export_rc == 0
                    and _EXPORT_FAILURE_MARKER not in export_err
                    and _matches_imported_workflow(json.loads(workflow_json), export_json)
                )
            except (OSError, ValueError, RecursionError, subprocess.TimeoutExpired):
                verified = False
            if not verified:
                return DockerExecutionResult(stage="import", status="failed")

            if before_execute is not None:
                try:
                    allowed = bool(before_execute())
                except Exception:
                    allowed = False
                if not allowed:
                    return DockerExecutionResult(stage="import", status="guard_rejected")

            stage = "execute"
            exec_rc, exec_out, exec_err = _invoke_command(
                cmd_runner,
                [
                    "docker",
                    "exec",
                    "-e",
                    f"N8N_RUNNERS_BROKER_PORT={TRIAL_RUNNERS_BROKER_PORT}",
                    container,
                    "timeout",
                    "-k",
                    str(CONTAINER_KILL_GRACE_SECONDS),
                    str(inner_timeout),
                    "n8n",
                    "execute",
                    f"--id={workflow_id}",
                    "--rawOutput",
                ],
                timeout=timeout_seconds,
            )
            return DockerExecutionResult(
                stage="execute",
                status="ok",
                returncode=exec_rc,
                stdout=exec_out,
                stderr=exec_err,
            )
        except subprocess.TimeoutExpired:
            return DockerExecutionResult(stage=stage, status="timeout")
        except OSError:
            return DockerExecutionResult(stage=stage, status="failed")
        finally:
            if host_path is not None:
                try:
                    os.unlink(host_path)
                except OSError:
                    pass
            try:
                _invoke_command(
                    cmd_runner,
                    [
                        "docker",
                        "exec",
                        "--user",
                        "root",
                        container,
                        "rm",
                        "-f",
                        container_path,
                        export_path,
                    ],
                    timeout=CLEANUP_TIMEOUT_SECONDS,
                )
            except (OSError, subprocess.TimeoutExpired):
                pass


def run_trial_workflow(
    workflow: Mapping[str, Any],
    *,
    container: str,
    draft_id: str,
    expected_workbook_id: str = "",
    expected_worksheet_id: str | None = None,
    expected_gmail_credential_id: str | None = None,
    expected_excel_credential_id: str | None = None,
    spreadsheet: Literal["excel", "sheets"] = "excel",
    expected_spreadsheet_id: str = "",
    expected_sheet_name: str | None = None,
    expected_sheets_credential_id: str | None = None,
    timeout_seconds: int = 120,
    runner: CommandRunner | None = None,
) -> TrialExecutionResult:
    """Validate, import, and execute a hardened trial workflow in n8n."""
    validate_container_name(container)
    if isinstance(timeout_seconds, bool) or timeout_seconds < MIN_TRIAL_TIMEOUT_SECONDS:
        raise TrialSafetyError("invalid_timeout")

    validate_trial_workflow(
        workflow,
        expected_workbook_id=expected_workbook_id,
        expected_worksheet_id=expected_worksheet_id,
        expected_gmail_credential_id=expected_gmail_credential_id,
        expected_excel_credential_id=expected_excel_credential_id,
        spreadsheet=spreadsheet,
        expected_spreadsheet_id=expected_spreadsheet_id,
        expected_sheet_name=expected_sheet_name,
        expected_sheets_credential_id=expected_sheets_credential_id,
    )
    workflow_id = str(workflow["id"])

    with _draft_guard(draft_id):
        result = execute_workflow_in_container(
            workflow,
            container=container,
            workflow_id=workflow_id,
            timeout_seconds=timeout_seconds,
            runner=runner,
            lock_timeout_seconds=None,
            temp_prefix="teachonce-trial",
        )

    if result.status == "timeout":
        return TrialExecutionResult(
            status="timeout",
            error_category="timeout",
            unconfirmed=True,
        )
    if result.status != "ok" or result.returncode is None:
        return TrialExecutionResult(
            status="failed",
            error_category="other",
        )
    return _parse_execution_result(
        workflow, result.returncode, result.stdout, result.stderr, spreadsheet=spreadsheet
    )
