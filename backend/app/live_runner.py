"""Validated live workflows and fixed Gmail notices using n8n via Docker CLI."""

from __future__ import annotations

import copy
import logging
import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import Any, Literal
from zoneinfo import ZoneInfo

from app.trial_runner import (
    DEFAULT_TRIAL_TIMEZONE,
    MIN_TRIAL_TIMEOUT_SECONDS,
    TRIAL_NO_SAVE_SETTINGS,
    CommandRunner,
    DockerExecutionResult,
    TrialSafetyError,
    _BROKER_PORT_IN_USE_MARKER,
    _BROKER_PORT_IN_USE_SUFFIX,
    _EXCEL_CREDENTIAL_TYPE,
    _GMAIL_CREDENTIAL_TYPE,
    _MANUAL_TRIGGER_TYPE,
    _SHEETS_CREDENTIAL_TYPE,
    _TIMEOUT_EXIT_CODES,
    _classify_structured_errors,
    _count_node_output_items,
    _extract_json_payload,
    _has_allowed_sheets_params,
    _has_auto_map_columns,
    _has_execute_failure_marker,
    _is_excel_append_node,
    _is_gmail_mark_node,
    _is_gmail_search_node,
    _is_gmail_send_node,
    _is_id_locator,
    _is_name_locator,
    _is_sheets_append_node,
    _node_error_objects,
    execute_workflow_in_container,
    validate_container_name,
    validate_timezone,
)

logger = logging.getLogger(__name__)

LIVE_GMAIL_SEARCH_LIMIT_MAX = 50
LIVE_LOCK_WAIT_SECONDS = 30
MAX_NOTIFICATION_EMAIL_TIMEOUT_SECONDS = 60
LIVE_WORKFLOW_NAME_PREFIX = "TeachOnce run "
LIVE_WORKFLOW_ID_PATTERN = re.compile(r"^live_[a-f0-9]{24}$")
LIVE_WORKFLOW_NAME_PATTERN = re.compile(r"^TeachOnce run \d{4}-\d{2}-\d{2} \d{2}:\d{2}$")

_SET_TYPE = "n8n-nodes-base.set"
_GMAIL_CREDENTIAL_NAME = "Gmail account"

_BASE_NODE_KEYS = frozenset({"id", "name", "type", "typeVersion", "position", "parameters"})
_CREDENTIAL_NODE_KEYS = _BASE_NODE_KEYS | {"credentials"}
_SEND_NODE_KEYS = _CREDENTIAL_NODE_KEYS | {"executeOnce"}

_ALLOWED_TRIGGER_PARAM_KEYS = frozenset()
_ALLOWED_SEARCH_PARAM_KEYS = frozenset(
    {"resource", "operation", "filters", "limit", "returnAll", "simple"}
)
_ALLOWED_MAP_PARAM_KEYS = frozenset({"mode", "includeOtherFields", "assignments"})
_ALLOWED_EXCEL_APPEND_PARAM_KEYS = frozenset(
    {"resource", "operation", "dataMode", "workbook", "worksheet"}
)
_ALLOWED_SHEETS_APPEND_PARAM_KEYS = frozenset(
    {"resource", "operation", "documentId", "sheetName", "columns", "options"}
)
_ALLOWED_LABEL_PARAM_KEYS = frozenset({"resource", "operation", "messageId", "labelIds"})
_ALLOWED_SEND_PARAM_KEYS = frozenset(
    {"resource", "operation", "sendTo", "subject", "message", "emailType", "options"}
)
_ALLOWED_SEND_OPTIONS_KEYS: frozenset[str] = frozenset()

FAILURE_EMAIL_SUBJECT = "TeachOnce workflow could not finish"
FAILURE_EMAIL_BODY = (
    "Your TeachOnce workflow could not finish. Please open TeachOnce to see what happened."
)
NO_NEW_INVOICES_EMAIL_SUBJECT = "TeachOnce found no new invoices"
NO_NEW_INVOICES_EMAIL_BODY = "Your TeachOnce workflow finished and found no new invoices."

NoticeKind = Literal["failure", "no_new_invoices"]
_NOTICE_TEMPLATE = {
    "failure": ("Send failure email", FAILURE_EMAIL_SUBJECT, FAILURE_EMAIL_BODY),
    "no_new_invoices": (
        "Send no new invoices email", NO_NEW_INVOICES_EMAIL_SUBJECT, NO_NEW_INVOICES_EMAIL_BODY,
    ),
}


class LiveSafetyError(TrialSafetyError):
    """Raised when a live or notification workflow violates pre-import safety rules."""


@dataclass(frozen=True)
class LiveExecutionResult:
    status: Literal["succeeded", "failed", "unknown"]
    found: int = 0
    written: int = 0
    skipped: int = 0
    verified_apps: tuple[Literal["gmail", "excel", "sheets"], ...] = ()
    error_code: Literal["run_busy", "run_failed", "run_outcome_unknown", "activation_drift"] | None = None


def live_workflow_id() -> str:
    """Return a fresh, strictly formatted n8n workflow id for a live run."""
    workflow_id = f"live_{uuid.uuid4().hex[:24]}"
    if not LIVE_WORKFLOW_ID_PATTERN.fullmatch(workflow_id):
        raise LiveSafetyError("invalid_workflow_id")
    return workflow_id


def live_workflow_name(
    timezone: str = DEFAULT_TRIAL_TIMEZONE,
    now: datetime | None = None,
) -> str:
    zone = ZoneInfo(validate_timezone(timezone))
    moment = now.astimezone(zone) if now is not None else datetime.now(zone)
    return f"{LIVE_WORKFLOW_NAME_PREFIX}{moment.strftime('%Y-%m-%d %H:%M')}"


def _live_settings(timezone: str) -> dict[str, Any]:
    validated_tz = validate_timezone(timezone)
    return {
        "executionOrder": "v1",
        **TRIAL_NO_SAVE_SETTINGS,
        "timezone": validated_tz,
    }


def _is_non_expression_literal(value: Any) -> bool:
    return isinstance(value, str) and bool(value) and not value.startswith("=")


def _validate_exact_settings(wf_settings: Any) -> None:
    if not isinstance(wf_settings, Mapping):
        raise LiveSafetyError("execution_data_saved")
    expected_keys = {"executionOrder", "timezone", *TRIAL_NO_SAVE_SETTINGS}
    if set(wf_settings) != expected_keys:
        raise LiveSafetyError("disallowed_setting")
    if wf_settings.get("executionOrder") != "v1":
        raise LiveSafetyError("invalid_execution_order")
    for key, expected in TRIAL_NO_SAVE_SETTINGS.items():
        value = wf_settings.get(key)
        if value != expected or isinstance(value, bool) != isinstance(expected, bool):
            raise LiveSafetyError("execution_data_saved")
    try:
        validate_timezone(wf_settings.get("timezone"))  # type: ignore[arg-type]
    except ValueError:
        raise LiveSafetyError("invalid_timezone") from None


def _validate_common_node_flags(node: Mapping[str, Any], *, check_retry: bool) -> None:
    disabled = node.get("disabled")
    if disabled is not None and disabled is not False:
        raise LiveSafetyError("node_disabled")

    on_error = node.get("onError")
    if on_error is not None and on_error != "stopWorkflow":
        raise LiveSafetyError("disallowed_on_error")

    continue_on_fail = node.get("continueOnFail")
    if continue_on_fail is not None and continue_on_fail is not False:
        raise LiveSafetyError("continue_on_fail_enabled")

    always_output = node.get("alwaysOutputData")
    if always_output is not None and always_output is not False:
        raise LiveSafetyError("always_output_data_enabled")

    if check_retry:
        retry_on_fail = node.get("retryOnFail")
        if retry_on_fail is not None and retry_on_fail is not False:
            raise LiveSafetyError("retry_on_fail_enabled")


def _validate_exact_credential(
    node: Mapping[str, Any],
    *,
    cred_type: str | None,
    expected_id: str | None,
) -> None:
    credentials = node.get("credentials")
    if cred_type is None:
        if credentials is not None and credentials != {}:
            raise LiveSafetyError("disallowed_credential")
        return
    if (
        not isinstance(credentials, Mapping)
        or set(credentials) != {cred_type}
        or not _is_non_expression_literal(expected_id)
    ):
        raise LiveSafetyError("disallowed_credential")
    ref = credentials.get(cred_type)
    actual_id = ref.get("id") if isinstance(ref, Mapping) else None
    if not _is_non_expression_literal(actual_id) or actual_id != expected_id:
        raise LiveSafetyError("disallowed_credential")


def _validate_node_keys(node: Mapping[str, Any], allowed_keys: frozenset[str]) -> None:
    if not set(node) <= allowed_keys:
        raise LiveSafetyError("disallowed_node_key")


def _validate_param_keys(
    params: Mapping[str, Any],
    allowed_keys: frozenset[str],
    error_code: str,
) -> None:
    if not set(params) <= allowed_keys:
        raise LiveSafetyError(error_code)


def _validate_send_parameters(params: Mapping[str, Any], expected_send_to: str) -> None:
    if not _is_non_expression_literal(expected_send_to):
        raise LiveSafetyError("send_to_mismatch")
    _validate_param_keys(params, _ALLOWED_SEND_PARAM_KEYS, "disallowed_send_parameter")
    send_to = params.get("sendTo")
    if not _is_non_expression_literal(send_to) or send_to != expected_send_to:
        raise LiveSafetyError("send_to_mismatch")
    options = params.get("options")
    if options is not None:
        if not isinstance(options, Mapping):
            raise LiveSafetyError("disallowed_send_parameter")
        _validate_param_keys(options, _ALLOWED_SEND_OPTIONS_KEYS, "disallowed_send_parameter")


def _validate_exact_connections(
    connections: Any,
    expected_edges: Mapping[str, set[str]],
) -> None:
    if not isinstance(connections, Mapping):
        raise LiveSafetyError("invalid_connections")
    if set(connections) != set(expected_edges):
        raise LiveSafetyError("invalid_connections")
    for source, expected_targets in expected_edges.items():
        group = connections.get(source)
        if not isinstance(group, Mapping) or set(group) != {"main"}:
            raise LiveSafetyError("invalid_connections")
        main = group.get("main")
        if not isinstance(main, list) or len(main) != 1 or not isinstance(main[0], list):
            raise LiveSafetyError("invalid_connections")
        actual_targets: list[str] = []
        for edge in main[0]:
            if (
                not isinstance(edge, Mapping)
                or edge.get("type") != "main"
                or edge.get("index") != 0
                or isinstance(edge.get("index"), bool)
                or not isinstance(edge.get("node"), str)
            ):
                raise LiveSafetyError("invalid_connections")
            actual_targets.append(edge["node"])
        if len(actual_targets) != len(expected_targets) or set(actual_targets) != expected_targets:
            raise LiveSafetyError("invalid_connections")


def _node_y_position(node: Mapping[str, Any]) -> int | float:
    pos = node.get("position")
    if not isinstance(pos, (list, tuple)) or len(pos) != 2:
        raise LiveSafetyError("invalid_branch_order")
    y = pos[1]
    if isinstance(y, bool) or not isinstance(y, (int, float)):
        raise LiveSafetyError("invalid_branch_order")
    return y


def prepare_live_workflow(
    workflow: Mapping[str, Any],
    *,
    workflow_id: str,
    timezone: str = DEFAULT_TRIAL_TIMEZONE,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Return a deep copy hardened for live execution without disabling nodes or capping below 50."""
    if not LIVE_WORKFLOW_ID_PATTERN.fullmatch(workflow_id):
        raise LiveSafetyError("invalid_workflow_id")
    if not isinstance(workflow, Mapping):
        raise LiveSafetyError("invalid_workflow")

    copy_wf = copy.deepcopy(dict(workflow))
    copy_wf["id"] = workflow_id
    copy_wf["name"] = live_workflow_name(timezone, now)
    copy_wf["active"] = False
    copy_wf["settings"] = _live_settings(timezone)

    if not isinstance(copy_wf.get("nodes"), list):
        raise LiveSafetyError("invalid_workflow")
    return copy_wf


def validate_live_workflow(
    workflow: Mapping[str, Any],
    *,
    expected_workbook_id: str = "",
    expected_worksheet_id: str = "",
    expected_gmail_credential_id: str,
    expected_excel_credential_id: str = "",
    expected_label_id: str,
    expected_send_to: str,
    spreadsheet: Literal["excel", "sheets"] = "excel",
    expected_spreadsheet_id: str = "",
    expected_sheet_name: str = "",
    expected_sheets_credential_id: str = "",
) -> None:
    """Enforce the strict live-run allowlist immediately before n8n import."""
    if not isinstance(workflow, Mapping):
        raise LiveSafetyError("invalid_workflow")
    if workflow.get("active") is not False:
        raise LiveSafetyError("workflow_active")

    workflow_id = workflow.get("id")
    if not isinstance(workflow_id, str) or not LIVE_WORKFLOW_ID_PATTERN.fullmatch(workflow_id):
        raise LiveSafetyError("invalid_workflow_id")

    name = workflow.get("name")
    if not isinstance(name, str) or not LIVE_WORKFLOW_NAME_PATTERN.fullmatch(name):
        raise LiveSafetyError("invalid_workflow_name")

    _validate_exact_settings(workflow.get("settings"))

    nodes = workflow.get("nodes")
    if not isinstance(nodes, list) or len(nodes) != 6:
        raise LiveSafetyError("invalid_node_count")

    roles: dict[str, Mapping[str, Any]] = {}
    seen_names: set[str] = set()
    target_role = "sheets" if spreadsheet == "sheets" else "excel"

    for node in nodes:
        if not isinstance(node, Mapping):
            raise LiveSafetyError("invalid_workflow")
        node_name = node.get("name")
        if not isinstance(node_name, str) or not node_name or node_name in seen_names:
            raise LiveSafetyError("invalid_node_name")
        seen_names.add(node_name)

        node_type = node.get("type")
        params = node.get("parameters")
        if params is None:
            params = {}
        if not isinstance(params, Mapping):
            raise LiveSafetyError("invalid_workflow")

        if node_type == _MANUAL_TRIGGER_TYPE:
            role = "trigger"
            _validate_node_keys(node, _BASE_NODE_KEYS)
            _validate_common_node_flags(node, check_retry=False)
            _validate_exact_credential(node, cred_type=None, expected_id=None)
            _validate_param_keys(params, _ALLOWED_TRIGGER_PARAM_KEYS, "disallowed_node_parameter")
        elif _is_gmail_search_node(node):
            role = "search"
            _validate_node_keys(node, _CREDENTIAL_NODE_KEYS)
            _validate_common_node_flags(node, check_retry=False)
            _validate_exact_credential(
                node,
                cred_type=_GMAIL_CREDENTIAL_TYPE,
                expected_id=expected_gmail_credential_id,
            )
            _validate_param_keys(params, _ALLOWED_SEARCH_PARAM_KEYS, "disallowed_search_parameter")
            if params.get("simple", True) is not True and not any(
                a.get("name") == "Amount"
                for n in nodes
                if n.get("type") == _SET_TYPE
                for a in n["parameters"]["assignments"]["assignments"]
            ):
                raise LiveSafetyError("disallowed_search_parameter")
            if params.get("returnAll", False) is not False:
                raise LiveSafetyError("gmail_return_all_enabled")
            limit = params.get("limit")
            if (
                isinstance(limit, bool)
                or not isinstance(limit, int)
                or not (1 <= limit <= LIVE_GMAIL_SEARCH_LIMIT_MAX)
            ):
                raise LiveSafetyError("gmail_limit_invalid")
        elif node_type == _SET_TYPE:
            role = "map"
            _validate_node_keys(node, _BASE_NODE_KEYS)
            _validate_common_node_flags(node, check_retry=False)
            _validate_exact_credential(node, cred_type=None, expected_id=None)
            _validate_param_keys(params, _ALLOWED_MAP_PARAM_KEYS, "disallowed_map_parameter")
        elif spreadsheet == "excel" and _is_excel_append_node(node):
            role = "excel"
            _validate_node_keys(node, _CREDENTIAL_NODE_KEYS)
            _validate_common_node_flags(node, check_retry=True)
            _validate_exact_credential(
                node,
                cred_type=_EXCEL_CREDENTIAL_TYPE,
                expected_id=expected_excel_credential_id,
            )
            _validate_param_keys(
                params, _ALLOWED_EXCEL_APPEND_PARAM_KEYS, "disallowed_excel_parameter"
            )
            if not _is_id_locator(params.get("workbook"), expected_workbook_id):
                raise LiveSafetyError("workbook_mismatch")
            if not _is_id_locator(params.get("worksheet"), expected_worksheet_id):
                raise LiveSafetyError("worksheet_mismatch")
        elif spreadsheet == "sheets" and _is_sheets_append_node(node):
            role = "sheets"
            _validate_node_keys(node, _CREDENTIAL_NODE_KEYS)
            _validate_common_node_flags(node, check_retry=True)
            _validate_exact_credential(
                node,
                cred_type=_SHEETS_CREDENTIAL_TYPE,
                expected_id=expected_sheets_credential_id,
            )
            _validate_param_keys(
                params, _ALLOWED_SHEETS_APPEND_PARAM_KEYS, "disallowed_sheets_parameter"
            )
            if not _has_allowed_sheets_params(params):
                raise LiveSafetyError("disallowed_sheets_parameter")
            if not _is_id_locator(
                params.get("documentId"), expected_spreadsheet_id, exact_keys=True
            ):
                raise LiveSafetyError("spreadsheet_mismatch")
            if not _is_name_locator(params.get("sheetName"), expected_sheet_name):
                raise LiveSafetyError("sheet_name_mismatch")
            if not _has_auto_map_columns(params):
                raise LiveSafetyError("disallowed_sheets_parameter")
        elif _is_gmail_mark_node(node):
            role = "label"
            _validate_node_keys(node, _CREDENTIAL_NODE_KEYS)
            _validate_common_node_flags(node, check_retry=True)
            _validate_exact_credential(
                node,
                cred_type=_GMAIL_CREDENTIAL_TYPE,
                expected_id=expected_gmail_credential_id,
            )
            _validate_param_keys(params, _ALLOWED_LABEL_PARAM_KEYS, "disallowed_label_parameter")
            label_ids = params.get("labelIds")
            if (
                not _is_non_expression_literal(expected_label_id)
                or not isinstance(label_ids, list)
                or label_ids != [expected_label_id]
            ):
                raise LiveSafetyError("label_mismatch")
        elif _is_gmail_send_node(node):
            role = "send"
            _validate_node_keys(node, _SEND_NODE_KEYS)
            if node.get("executeOnce") is not True:
                raise LiveSafetyError("send_execute_once_required")
            _validate_common_node_flags(node, check_retry=True)
            _validate_exact_credential(
                node,
                cred_type=_GMAIL_CREDENTIAL_TYPE,
                expected_id=expected_gmail_credential_id,
            )
            _validate_send_parameters(params, expected_send_to)
        else:
            raise LiveSafetyError("disallowed_node")

        if role in roles:
            raise LiveSafetyError("duplicate_node_role")
        roles[role] = node

    if set(roles) != {"trigger", "search", "map", target_role, "label", "send"}:
        raise LiveSafetyError("missing_node_role")

    expected_edges = {
        str(roles["trigger"]["name"]): {str(roles["search"]["name"])},
        str(roles["search"]["name"]): {
            str(roles["map"]["name"]),
            str(roles["label"]["name"]),
        },
        str(roles["map"]["name"]): {str(roles[target_role]["name"])},
        str(roles["label"]["name"]): {str(roles["send"]["name"])},
    }
    _validate_exact_connections(workflow.get("connections"), expected_edges)

    # n8n v1 executes the upper branch first, so map/spreadsheet must sit strictly above label/send.
    if _node_y_position(roles["map"]) >= _node_y_position(roles["label"]):
        raise LiveSafetyError("invalid_branch_order")


def _find_role_names(
    workflow: Mapping[str, Any],
    *,
    spreadsheet: Literal["excel", "sheets"] = "excel",
) -> dict[str, str]:
    names: dict[str, str] = {}
    is_target = _is_sheets_append_node if spreadsheet == "sheets" else _is_excel_append_node
    target_role = "sheets" if spreadsheet == "sheets" else "excel"
    for node in workflow.get("nodes", []):
        if not isinstance(node, Mapping) or not isinstance(node.get("name"), str):
            continue
        name = node["name"]
        if node.get("type") == _MANUAL_TRIGGER_TYPE:
            names["trigger"] = name
        elif _is_gmail_search_node(node):
            names["search"] = name
        elif node.get("type") == _SET_TYPE:
            names["map"] = name
        elif is_target(node):
            names[target_role] = name
        elif _is_gmail_mark_node(node):
            names["label"] = name
        elif _is_gmail_send_node(node):
            names["send"] = name
    return names


def _single_run_output_count(run_data: Mapping[str, Any], node_name: str) -> int | None:
    runs = run_data.get(node_name)
    if not isinstance(runs, list) or len(runs) != 1 or not isinstance(runs[0], Mapping):
        return None
    data = runs[0].get("data")
    main = data.get("main") if isinstance(data, Mapping) else None
    if not isinstance(main, list) or len(main) != 1 or not isinstance(main[0], list):
        return None
    if not all(isinstance(item, Mapping) for item in main[0]):
        return None
    return len(main[0])


def parse_live_execution_result(
    workflow: Mapping[str, Any],
    docker_result: DockerExecutionResult,
    *,
    spreadsheet: Literal["excel", "sheets"] = "excel",
) -> LiveExecutionResult:
    """Interpret a live docker execution strictly: never guess success."""
    target_role: Literal["excel", "sheets"] = "sheets" if spreadsheet == "sheets" else "excel"
    if docker_result.status == "guard_rejected":
        return LiveExecutionResult(status="failed", error_code="activation_drift")
    if docker_result.status == "lock_busy":
        return LiveExecutionResult(status="failed", error_code="run_busy")
    if docker_result.stage in ("setup", "import"):
        if docker_result.status == "failed":
            return LiveExecutionResult(status="failed", error_code="run_failed")
        return LiveExecutionResult(status="unknown", error_code="run_outcome_unknown")
    if docker_result.status != "ok" or docker_result.returncode is None:
        return LiveExecutionResult(status="unknown", error_code="run_outcome_unknown")
    if docker_result.returncode in _TIMEOUT_EXIT_CODES:
        return LiveExecutionResult(status="unknown", error_code="run_outcome_unknown")

    stdout = docker_result.stdout
    stderr = docker_result.stderr
    combined = f"{stdout}\n{stderr}"
    broker_port_conflict = (
        _BROKER_PORT_IN_USE_MARKER in combined
        and _BROKER_PORT_IN_USE_SUFFIX in combined
    )
    logged_failure = _has_execute_failure_marker(stdout, stderr)

    roles = _find_role_names(workflow, spreadsheet=spreadsheet)
    search_name = roles.get("search", "")
    map_name = roles.get("map", "")
    target_name = roles.get(target_role, "")
    label_name = roles.get("label", "")
    send_name = roles.get("send", "")
    trigger_name = roles.get("trigger", "")

    payload = _extract_json_payload(stdout)
    raw_data = payload.get("data") if isinstance(payload, Mapping) else None
    result_data = raw_data.get("resultData") if isinstance(raw_data, Mapping) else None
    run_data = (
        result_data.get("runData")
        if isinstance(result_data, Mapping)
        and isinstance(result_data.get("runData"), Mapping)
        else None
    )

    if run_data is None:
        return LiveExecutionResult(status="unknown", error_code="run_outcome_unknown")

    found = _count_node_output_items(run_data, search_name) or 0
    written = _count_node_output_items(run_data, target_name) or 0
    skipped = max(0, found - written)
    unknown = LiveExecutionResult(
        status="unknown", found=found, written=written, skipped=skipped,
        error_code="run_outcome_unknown",
    )

    all_runs_succeeded = True
    any_error = bool(
        payload.get("error")
        or (isinstance(result_data, Mapping) and result_data.get("error"))
    )
    for runs in run_data.values():
        if not isinstance(runs, list):
            all_runs_succeeded = False
            continue
        for run in runs:
            if not isinstance(run, Mapping) or run.get("executionStatus") != "success":
                all_runs_succeeded = False
            if isinstance(run, Mapping) and run.get("error"):
                any_error = True

    search_errors = _node_error_objects(run_data, search_name) if search_name else []
    map_errors = _node_error_objects(run_data, map_name) if map_name else []

    proved_nothing_written = (
        not broker_port_conflict
        and set(run_data) <= {trigger_name, search_name, map_name}
        and bool(search_errors or map_errors)
    )

    if (
        docker_result.returncode != 0
        or logged_failure
        or broker_port_conflict
        or any_error
        or not all_runs_succeeded
    ):
        if proved_nothing_written:
            return LiveExecutionResult(
                status="failed",
                found=found,
                written=0,
                skipped=found,
                error_code="run_failed",
            )
        return unknown

    if (
        payload.get("finished") is not True
        or payload.get("status") != "success"
        or _single_run_output_count(run_data, trigger_name) != 1
    ):
        return unknown

    search_count = _single_run_output_count(run_data, search_name)
    if search_count == 0 and set(run_data) == {trigger_name, search_name}:
        return LiveExecutionResult(
            status="succeeded",
            found=0,
            written=0,
            skipped=0,
            verified_apps=("gmail",),
        )

    if (
        search_count is not None
        and search_count > 0
        and set(run_data) == set(roles.values())
        and _single_run_output_count(run_data, map_name) == search_count
        and _single_run_output_count(run_data, target_name) == search_count
        and _single_run_output_count(run_data, label_name) == search_count
        and _single_run_output_count(run_data, send_name) == 1
    ):
        return LiveExecutionResult(
            status="succeeded",
            found=search_count,
            written=search_count,
            skipped=0,
            verified_apps=("gmail", target_role),
        )

    return unknown


def run_live_workflow(
    workflow: Mapping[str, Any],
    *,
    container: str,
    expected_workbook_id: str = "",
    expected_worksheet_id: str = "",
    expected_gmail_credential_id: str,
    expected_excel_credential_id: str = "",
    expected_label_id: str,
    expected_send_to: str,
    spreadsheet: Literal["excel", "sheets"] = "excel",
    expected_spreadsheet_id: str = "",
    expected_sheet_name: str = "",
    expected_sheets_credential_id: str = "",
    timeout_seconds: int = 300,
    lock_timeout_seconds: float | None = LIVE_LOCK_WAIT_SECONDS,
    runner: CommandRunner | None = None,
    before_execute: Callable[[], bool] | None = None,
) -> LiveExecutionResult:
    """Validate, import, and execute a hardened live workflow in n8n."""
    validate_container_name(container)
    if isinstance(timeout_seconds, bool) or timeout_seconds < MIN_TRIAL_TIMEOUT_SECONDS:
        raise LiveSafetyError("invalid_timeout")

    validate_live_workflow(
        workflow,
        expected_workbook_id=expected_workbook_id,
        expected_worksheet_id=expected_worksheet_id,
        expected_gmail_credential_id=expected_gmail_credential_id,
        expected_excel_credential_id=expected_excel_credential_id,
        expected_label_id=expected_label_id,
        expected_send_to=expected_send_to,
        spreadsheet=spreadsheet,
        expected_spreadsheet_id=expected_spreadsheet_id,
        expected_sheet_name=expected_sheet_name,
        expected_sheets_credential_id=expected_sheets_credential_id,
    )
    docker_result = execute_workflow_in_container(
        workflow,
        container=container,
        workflow_id=str(workflow["id"]),
        timeout_seconds=timeout_seconds,
        runner=runner,
        lock_timeout_seconds=lock_timeout_seconds,
        temp_prefix="teachonce-live",
        before_execute=before_execute,
    )
    return parse_live_execution_result(workflow, docker_result, spreadsheet=spreadsheet)


def build_notification_workflow(
    *,
    kind: NoticeKind,
    workflow_id: str,
    send_to: str,
    gmail_credential_id: str,
    timezone: str = DEFAULT_TRIAL_TIMEZONE,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Build an inactive two-node workflow that sends a fixed notice."""
    if not LIVE_WORKFLOW_ID_PATTERN.fullmatch(workflow_id):
        raise LiveSafetyError("invalid_workflow_id")
    if not _is_non_expression_literal(send_to):
        raise LiveSafetyError("send_to_mismatch")
    if not _is_non_expression_literal(gmail_credential_id):
        raise LiveSafetyError("disallowed_credential")

    trigger_name = "Start"
    send_name, subject, body = _NOTICE_TEMPLATE[kind]
    return {
        "id": workflow_id,
        "name": live_workflow_name(timezone, now),
        "active": False,
        "settings": _live_settings(timezone),
        "pinData": {},
        "nodeGroups": [],
        "nodes": [
            {
                "id": "step_start",
                "name": trigger_name,
                "type": _MANUAL_TRIGGER_TYPE,
                "typeVersion": 1,
                "position": [0, 0],
                "parameters": {},
            },
            {
                "id": "step_notify",
                "name": send_name,
                "type": "n8n-nodes-base.gmail",
                "typeVersion": 2.1,
                "position": [240, 0],
                "parameters": {
                    "resource": "message",
                    "operation": "send",
                    "sendTo": send_to,
                    "subject": subject,
                    "message": body,
                },
                "credentials": {
                    _GMAIL_CREDENTIAL_TYPE: {
                        "id": gmail_credential_id,
                        "name": _GMAIL_CREDENTIAL_NAME,
                    }
                },
            },
        ],
        "connections": {
            trigger_name: {
                "main": [[{"node": send_name, "type": "main", "index": 0}]]
            }
        },
    }


def validate_notification_workflow(
    workflow: Mapping[str, Any],
    *,
    kind: NoticeKind,
    expected_gmail_credential_id: str,
    expected_send_to: str,
) -> None:
    """Enforce the same strict allowlist for each fixed notification workflow."""
    if not isinstance(workflow, Mapping):
        raise LiveSafetyError("invalid_workflow")
    if workflow.get("active") is not False:
        raise LiveSafetyError("workflow_active")

    workflow_id = workflow.get("id")
    if not isinstance(workflow_id, str) or not LIVE_WORKFLOW_ID_PATTERN.fullmatch(workflow_id):
        raise LiveSafetyError("invalid_workflow_id")

    name = workflow.get("name")
    if not isinstance(name, str) or not LIVE_WORKFLOW_NAME_PATTERN.fullmatch(name):
        raise LiveSafetyError("invalid_workflow_name")

    _validate_exact_settings(workflow.get("settings"))

    nodes = workflow.get("nodes")
    if not isinstance(nodes, list) or len(nodes) != 2:
        raise LiveSafetyError("invalid_node_count")

    roles: dict[str, Mapping[str, Any]] = {}
    seen_names: set[str] = set()
    _, subject, body = _NOTICE_TEMPLATE[kind]
    for node in nodes:
        if not isinstance(node, Mapping):
            raise LiveSafetyError("invalid_workflow")
        node_name = node.get("name")
        if not isinstance(node_name, str) or not node_name or node_name in seen_names:
            raise LiveSafetyError("invalid_node_name")
        seen_names.add(node_name)

        params = node.get("parameters")
        if params is None:
            params = {}
        if not isinstance(params, Mapping):
            raise LiveSafetyError("invalid_workflow")

        if node.get("type") == _MANUAL_TRIGGER_TYPE:
            role = "trigger"
            _validate_node_keys(node, _BASE_NODE_KEYS)
            _validate_common_node_flags(node, check_retry=False)
            _validate_exact_credential(node, cred_type=None, expected_id=None)
            _validate_param_keys(params, _ALLOWED_TRIGGER_PARAM_KEYS, "disallowed_node_parameter")
        elif _is_gmail_send_node(node):
            role = "send"
            _validate_node_keys(node, _CREDENTIAL_NODE_KEYS)
            _validate_common_node_flags(node, check_retry=True)
            _validate_exact_credential(
                node,
                cred_type=_GMAIL_CREDENTIAL_TYPE,
                expected_id=expected_gmail_credential_id,
            )
            _validate_send_parameters(params, expected_send_to)
            if params.get("subject") != subject:
                raise LiveSafetyError("disallowed_send_parameter")
            if params.get("message") != body:
                raise LiveSafetyError("disallowed_send_parameter")
        else:
            raise LiveSafetyError("disallowed_node")

        if role in roles:
            raise LiveSafetyError("duplicate_node_role")
        roles[role] = node

    if set(roles) != {"trigger", "send"}:
        raise LiveSafetyError("missing_node_role")

    _validate_exact_connections(
        workflow.get("connections"),
        {str(roles["trigger"]["name"]): {str(roles["send"]["name"])}},
    )


def _notify_if_auth_expired(
    result: DockerExecutionResult,
    send_name: str,
    on_auth_expired: Callable[[], None] | None,
) -> None:
    if on_auth_expired is None:
        return
    if (
        result.stage != "execute"
        or result.status != "ok"
        or result.returncode is None
        or result.returncode in _TIMEOUT_EXIT_CODES
    ):
        return
    combined = f"{result.stdout}\n{result.stderr}"
    if _BROKER_PORT_IN_USE_MARKER in combined and _BROKER_PORT_IN_USE_SUFFIX in combined:
        return
    payload = _extract_json_payload(result.stdout)
    raw_data = payload.get("data") if isinstance(payload, Mapping) else None
    result_data = raw_data.get("resultData") if isinstance(raw_data, Mapping) else None
    run_data = result_data.get("runData") if isinstance(result_data, Mapping) else None
    if not isinstance(run_data, Mapping):
        return
    errors = _node_error_objects(run_data, send_name)
    if _classify_structured_errors(errors) != "auth_expired":
        return
    try:
        on_auth_expired()
    except Exception:
        logger.warning("Notification auth-expired callback failed")


def send_notification_email(
    *,
    kind: NoticeKind,
    container: str,
    gmail_credential_id: str,
    send_to: str,
    timezone: str = DEFAULT_TRIAL_TIMEZONE,
    timeout_seconds: int = MIN_TRIAL_TIMEOUT_SECONDS,
    lock_timeout_seconds: float | None = LIVE_LOCK_WAIT_SECONDS,
    runner: CommandRunner | None = None,
    now: datetime | None = None,
    before_execute: Callable[[], bool] | None = None,
    on_auth_expired: Callable[[], None] | None = None,
) -> bool:
    """Send one fixed notice via the shared Docker runner."""
    try:
        validate_container_name(container)
        workflow = build_notification_workflow(
            kind=kind,
            workflow_id=live_workflow_id(),
            send_to=send_to,
            gmail_credential_id=gmail_credential_id,
            timezone=timezone,
            now=now,
        )
        validate_notification_workflow(
            workflow,
            kind=kind,
            expected_gmail_credential_id=gmail_credential_id,
            expected_send_to=send_to,
        )
        clamped_timeout = min(
            max(timeout_seconds, MIN_TRIAL_TIMEOUT_SECONDS),
            MAX_NOTIFICATION_EMAIL_TIMEOUT_SECONDS,
        )
        result = execute_workflow_in_container(
            workflow,
            container=container,
            workflow_id=str(workflow["id"]),
            timeout_seconds=clamped_timeout,
            runner=runner,
            lock_timeout_seconds=lock_timeout_seconds,
            temp_prefix="teachonce-notify",
            before_execute=before_execute,
        )
    except Exception:
        return False

    send_name, _, _ = _NOTICE_TEMPLATE[kind]
    if result.stage != "execute" or result.status != "ok" or result.returncode != 0:
        _notify_if_auth_expired(result, send_name, on_auth_expired)
        return False
    if result.returncode in _TIMEOUT_EXIT_CODES:
        return False
    combined = f"{result.stdout}\n{result.stderr}"
    if _has_execute_failure_marker(result.stdout, result.stderr):
        _notify_if_auth_expired(result, send_name, on_auth_expired)
        return False
    if _BROKER_PORT_IN_USE_MARKER in combined and _BROKER_PORT_IN_USE_SUFFIX in combined:
        return False

    payload = _extract_json_payload(result.stdout)
    if not isinstance(payload, Mapping):
        return False
    if payload.get("finished") is not True or payload.get("status") != "success":
        _notify_if_auth_expired(result, send_name, on_auth_expired)
        return False
    if payload.get("error"):
        _notify_if_auth_expired(result, send_name, on_auth_expired)
        return False
    raw_data = payload.get("data")
    result_data = raw_data.get("resultData") if isinstance(raw_data, Mapping) else None
    if not isinstance(result_data, Mapping) or result_data.get("error"):
        _notify_if_auth_expired(result, send_name, on_auth_expired)
        return False
    run_data = result_data.get("runData")
    if not isinstance(run_data, Mapping):
        return False
    for runs in run_data.values():
        if not isinstance(runs, list):
            return False
        for run in runs:
            if not isinstance(run, Mapping) or run.get("executionStatus") != "success":
                _notify_if_auth_expired(result, send_name, on_auth_expired)
                return False
            if run.get("error"):
                _notify_if_auth_expired(result, send_name, on_auth_expired)
                return False
    if kind == "no_new_invoices":
        return (
            set(run_data) == {"Start", send_name}
            and _single_run_output_count(run_data, "Start") == 1
            and _single_run_output_count(run_data, send_name) == 1
        )
    send_runs = run_data.get(send_name)
    return isinstance(send_runs, list) and len(send_runs) == 1


build_failure_email_workflow = partial(build_notification_workflow, kind="failure")
validate_failure_email_workflow = partial(validate_notification_workflow, kind="failure")
send_failure_email = partial(send_notification_email, kind="failure")
send_no_new_invoices_email = partial(send_notification_email, kind="no_new_invoices")
