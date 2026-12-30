"""Backend entry module for creating drafts, answering questions, and compiling trial workflows."""

from __future__ import annotations

import copy
import re
import unicodedata
from collections.abc import Mapping
from contextlib import nullcontext
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic.alias_generators import to_camel

from .adapters.local_n8n_mcp import LocalN8nMcpClient
from .backend_packet import adapt_backend_packet
from .build import (
    _PROCESSED_LABEL,
    _validate_gmail_query,
    compile_review_workflow,
)
from .change import (
    CHANGE_NOT_SUPPORTED_MESSAGE,
    ChangeFailed,
    ChangeInvalid,
    ChangeNotSupported,
    propose_gmail_to_excel_change,
)
from .contracts.clarification import AnswerType
from .contracts.workflow_draft import (
    ConfiguredField,
    DraftReadiness,
    DraftReadinessStatus,
    DraftStep,
    ProvenanceKind,
    ReadinessIssue,
    StepProvenance,
    WorkflowConfirmation,
    WorkflowDraft,
    interaction_packet_hash,
    workflow_draft_hash,
)
from .field_references import find_expressions
from .intent import (
    COLUMN_OPTIONS,
    IntentFailed,
    IntentNotSupported,
    plan_gmail_to_excel,
    query_is_well_formed,
)
from .local_pipeline import (
    LocalPipelineConfigurationError,
    LocalPipelineDependencies,
    load_local_dependencies,
)
from .minimal_checker import check_workflow
from .plan import (
    ACCEPTABLE_REVIEW_ISSUE_CODES,
    PlanContextLimitError,
    PlanModelError,
    PlanService,
    finalize_workflow,
)
from .ports import StructuredModelPort
from .review_profile import (
    BindingResolutionError,
    create_review_profile,
    resolve_n8n_bindings,
)

_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_MAX_QUESTIONS = 5
_CONNECTION_SETUP_FIELDS = frozenset({
    ("microsoft_excel.append_rows", "resourceRef"),
    ("microsoft_excel.append_rows", "tabName"),
    ("microsoft_excel.append_rows", "idempotencyKey"),
    ("google_sheets.read_rows", "resourceRef"),
    ("google_sheets.read_rows", "tabName"),
    ("google_sheets.append_rows", "resourceRef"),
    ("google_sheets.append_rows", "tabName"),
})

_SETUP_KEYS = frozenset({
    "gmailCredentialId",
    "excelCredentialId",
    "workbookId",
    "worksheetId",
    "labelId",
})
_SHEETS_SETUP_KEYS = frozenset({
    "gmailCredentialId",
    "sheetsCredentialId",
    "spreadsheetId",
    "sheetName",
    "labelId",
})
_GMAIL_CREDENTIAL_TYPE = "gmailOAuth2"
_GMAIL_CREDENTIAL_NAME = "Gmail account"
_EXCEL_CREDENTIAL_TYPE = "microsoftExcelOAuth2Api"
_EXCEL_CREDENTIAL_NAME = "Microsoft Excel account"
_SHEETS_CREDENTIAL_TYPE = "googleSheetsOAuth2Api"
_SHEETS_CREDENTIAL_NAME = "Google Sheets account"

_GMAIL_TO_EXCEL_CAPABILITIES = (
    "workflow.manual_start",
    "gmail.search_messages",
    "n8n.map_fields",
    "microsoft_excel.append_rows",
    "gmail.mark_processed",
    "gmail.send_message",
)
_GMAIL_INVOICES_TO_SHEETS_CAPABILITIES = (
    "workflow.manual_start",
    "gmail.search_messages",
    "n8n.map_fields",
    "google_sheets.append_rows",
    "gmail.mark_processed",
    "gmail.send_message",
)
_INVOICE_TASK_CAPABILITIES: dict[str, tuple[str, ...]] = {
    "gmail-to-excel": _GMAIL_TO_EXCEL_CAPABILITIES,
    "gmail-invoices-to-sheets": _GMAIL_INVOICES_TO_SHEETS_CAPABILITIES,
}

_CHANGE_KEY_TO_TARGET: dict[str, tuple[str, str]] = {
    "query": ("gmail.search_messages", "query"),
    "columns": ("n8n.map_fields", "columnMapping"),
    "sendTo": ("gmail.send_message", "sendTo"),
}

_FIXED_FIELD_VALUES: dict[tuple[str, str], Any] = {
    ("gmail.search_messages", "limit"): 50,
    ("gmail.send_message", "subject"): "Invoice log summary",
    ("gmail.send_message", "message"): "Your invoice emails have been added to Excel.",
}
_FIXED_FIELD_VALUES_SHEETS: dict[tuple[str, str], Any] = {
    ("gmail.search_messages", "limit"): 50,
    ("gmail.send_message", "subject"): "Invoice log summary",
    ("gmail.send_message", "message"): "Your invoice emails have been added to Google Sheets.",
}


class DraftingError(ValueError):
    """Error raised by drafting operations with a fixed safe message."""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class _StepSpec:
    label: str
    effect: Literal["read", "write", "send"]
    app: Literal["gmail", "excel", "sheets"] | None


@dataclass(frozen=True)
class _QuestionSpec:
    slug: str
    text: str
    reason: str
    answer_type: AnswerType
    options: tuple[str, ...] = ()
    required: bool = True


_COLUMN_OPTIONS = COLUMN_OPTIONS
_COLUMN_KEY_TO_OPTION: dict[str, str] = {
    source_key: option for option, (source_key, _) in _COLUMN_OPTIONS.items()
}

_STEP_SPECS: dict[str, _StepSpec] = {
    "workflow.manual_start": _StepSpec("Start when you press Run", "read", None),
    "gmail.search_messages": _StepSpec("Search Gmail for invoice emails", "read", "gmail"),
    "n8n.map_fields": _StepSpec("Pick the details for each row", "read", None),
    "microsoft_excel.append_rows": _StepSpec("Add one row per email in Excel", "write", "excel"),
    "gmail.mark_processed": _StepSpec("Mark the emails as handled", "write", "gmail"),
    "gmail.send_message": _StepSpec("Send you one summary email", "send", "gmail"),
    "gmail.email_received": _StepSpec("Watch for new emails in Gmail", "read", "gmail"),
    "gmail.get_attachment": _StepSpec("Get the attachment from Gmail", "read", "gmail"),
    "n8n.extract_csv": _StepSpec("Read the rows from the file", "read", None),
    "google_sheets.read_rows": _StepSpec("Read rows from Google Sheets", "read", "sheets"),
    "google_sheets.append_rows": _StepSpec(
        "Add one row per item in Google Sheets", "write", "sheets"
    ),
    "n8n.manualTrigger": _StepSpec("Start when you press Run", "read", None),
    "n8n.noOp": _StepSpec("Finish without making changes", "read", None),
}

_QUESTION_SPECS: dict[tuple[str, str], _QuestionSpec] = {
    ("gmail.search_messages", "query"): _QuestionSpec(
        slug="query",
        text="Which emails count as invoices?",
        reason="This Gmail search decides which emails are handled.",
        answer_type=AnswerType.TEXT,
    ),
    ("n8n.map_fields", "columnMapping"): _QuestionSpec(
        slug="columns",
        text="Which details should be added as columns?",
        reason=(
            "These columns are written for each matching email. Amount is filled only when "
            "the email text shows one clear total, and attached files are not read. A sheet "
            "that already has a header row needs an Amount header."
        ),
        answer_type=AnswerType.MULTI_SELECT,
        options=tuple(_COLUMN_OPTIONS),
    ),
    ("gmail.send_message", "sendTo"): _QuestionSpec(
        slug="summary_email",
        text="Which email address should receive the summary?",
        reason="This address gets one summary email after the run finishes.",
        answer_type=AnswerType.TEXT,
    ),
}


class _DraftModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        extra="forbid",
        populate_by_name=True,
    )


class DraftStepSummary(_DraftModel):
    id: str
    label: str
    effect: Literal["read", "write", "send"]
    app: Literal["gmail", "excel", "sheets"] | None = None
    origin: Literal["recorded", "added"] | None = None


class DraftQuestion(_DraftModel):
    id: str
    text: str
    reason: str
    answer_type: AnswerType
    options: list[str] = Field(default_factory=list)
    required: bool = True
    suggested_answer: Any = None
    current_answer: Any = None


class DraftResult(_DraftModel):
    revision: int = Field(ge=1)
    goal: str
    steps: list[DraftStepSummary]
    questions: list[DraftQuestion]
    status: Literal["needs_answers", "ready"]
    workflow_draft: WorkflowDraft


def load_drafting_dependencies(
    task: str = "gmail-to-excel",
    model: StructuredModelPort | None = None,
) -> LocalPipelineDependencies:
    """Load review catalog, policy, retrieval, and model settings for drafting."""
    try:
        deps = load_local_dependencies(
            model_fixture=model is not None,
            review_only=True,
            review_task=task,
        )
    except LocalPipelineConfigurationError as error:
        message = str(error)
        if message.startswith("Unknown review task"):
            raise DraftingError("UNKNOWN_TASK", "Unknown drafting task") from None
        if "OPENROUTER_API_KEY" in message:
            raise DraftingError(
                "MODEL_NOT_CONFIGURED", "OPENROUTER_API_KEY is required"
            ) from None
        if "TEACHONCE_PLAN_MODEL" in message:
            raise DraftingError(
                "MODEL_NOT_CONFIGURED", "TEACHONCE_PLAN_MODEL is required"
            ) from None
        raise DraftingError(
            "MODEL_NOT_CONFIGURED", "Model settings are missing or invalid"
        ) from None
    except (OSError, ValueError):
        raise DraftingError(
            "DEPENDENCIES_INVALID", "Drafting configuration could not be loaded"
        ) from None
    if model is not None:
        return replace(deps, model=model)
    return deps


def _unsupported_message(reason: str, task: str) -> str:
    sheet = "Google Sheets" if task == "gmail-invoices-to-sheets" else "Excel online"
    if reason == "other_task":
        return (
            "TeachOnce can only do one task so far: copy invoice emails from Gmail "
            f"into {sheet}. This recording looks like a different task."
        )
    if reason == "nothing_recorded":
        return (
            "TeachOnce recorded no clicks or typing on any website, only screenshots at most, "
            "so there is nothing to build a workflow from. Record again: click inside an "
            f"invoice email in Gmail, then click a cell in your sheet in {sheet}. Buttons "
            "on the TeachOnce recording bar do not count."
        )
    seen, missing = {
        "missing_sheet": ("you working in Gmail", f"your sheet in {sheet}"),
        "missing_gmail": (f"your sheet in {sheet}", "the invoice email in Gmail"),
        "missing_both": ("your clicks", "Gmail or your sheet"),
    }[reason]
    return (
        f"Almost there. TeachOnce saw {seen}, but it did not see {missing}, so it cannot tell "
        f"what to do yet. Next: record again, open an invoice email in Gmail, then open your sheet and click "
        "the cell where it belongs."
    )


def outdated_reason(
    draft: DraftResult, dependencies: LocalPipelineDependencies
) -> str | None:
    """Why this draft can no longer be answered, tried or changed, or None."""
    workflow_draft = draft.workflow_draft
    if (
        workflow_draft.catalog_version == dependencies.catalog.catalog_version
        and workflow_draft.policy_version == dependencies.policy.policy_version
    ):
        return None
    wrote_excel = any(
        step.capability == "microsoft_excel.append_rows" for step in workflow_draft.steps
    )
    if wrote_excel and dependencies.task == "gmail-invoices-to-sheets":
        cause = "was made to write to Excel, and TeachOnce now writes to Google Sheets"
    else:
        cause = "was made with a different version of TeachOnce"
    return f"This workflow {cause}. Record the task again to make a new one."


def create_draft(
    packet: dict,
    *,
    draft_id: str,
    dependencies: LocalPipelineDependencies,
) -> DraftResult:
    """Adapt a backend packet, plan once with the model, and return a DraftResult."""
    if not isinstance(draft_id, str) or not draft_id.strip():
        raise DraftingError("INVALID_DRAFT_ID", "Draft ID must be a non-empty string")
    adapted = _adapt_packet(packet)
    approved_action_ids = [action.action_id for action in adapted.actions]
    approved_evidence_refs = list(
        dict.fromkeys(
            ref for action in adapted.actions for ref in action.evidence_refs
        )
    )
    try:
        if dependencies.task in _INVOICE_TASK_CAPABILITIES:
            spreadsheet = "sheets" if dependencies.task == "gmail-invoices-to-sheets" else "excel"
            workflow_draft = plan_gmail_to_excel(
                adapted,
                draft_id=draft_id,
                model=dependencies.model,
                catalog=dependencies.catalog,
                policy=dependencies.policy,
                spreadsheet=spreadsheet,
            )
        else:
            workflow_draft = PlanService(
                model=dependencies.model,
                retrieval=dependencies.retrieval,
            ).plan(
                adapted,
                draft_id=draft_id,
                approved_action_ids=approved_action_ids,
                approved_evidence_refs=approved_evidence_refs,
                catalog=dependencies.catalog,
                policy=dependencies.policy,
                corpus_version=dependencies.corpus_version,
            )
    except IntentNotSupported as error:
        raise DraftingError(
            "UNSUPPORTED_OPERATIONS",
            _unsupported_message(error.reason, dependencies.task),
        ) from None
    except IntentFailed:
        raise DraftingError(
            "PLAN_FAILED", "Could not generate a valid workflow draft"
        ) from None
    except PlanContextLimitError:
        raise DraftingError(
            "PLAN_CONTEXT_LIMIT", "Planning request exceeded the allowed limit"
        ) from None
    except PlanModelError:
        raise DraftingError(
            "PLAN_FAILED", "Could not generate a valid workflow draft"
        ) from None
    except (ValidationError, ValueError):
        raise DraftingError(
            "PLAN_FAILED", "Could not generate a valid workflow draft"
        ) from None
    normalized = _apply_fixed_field_values(workflow_draft, task=dependencies.task)
    return _to_draft_result(normalized)


def _validate_draft_context(
    draft: DraftResult,
    packet: dict,
    dependencies: LocalPipelineDependencies,
) -> None:
    if not isinstance(draft, DraftResult):
        raise DraftingError("INVALID_DRAFT", "Draft must be a valid DraftResult")
    adapted = _adapt_packet(packet)
    workflow_draft = draft.workflow_draft
    if draft.revision != workflow_draft.revision:
        raise DraftingError("REVISION_MISMATCH", "Draft revision does not match")
    if (
        workflow_draft.source_packet_id != adapted.packet_id
        or workflow_draft.source_packet_hash != interaction_packet_hash(adapted)
    ):
        raise DraftingError("STALE_PACKET", "Packet does not match this draft")
    if (
        workflow_draft.catalog_version != dependencies.catalog.catalog_version
        or workflow_draft.policy_version != dependencies.policy.policy_version
    ):
        raise DraftingError(
            "VERSION_MISMATCH", "Draft does not match the current configuration"
        )


def _extract_current_values(workflow_draft: WorkflowDraft) -> dict[str, Any]:
    values: dict[str, Any] = {
        "emailSearch": None,
        "columns": [],
        "summaryEmailTo": None,
    }
    for step in workflow_draft.steps:
        config_by_path = {field.field_path: field for field in step.config}
        if step.capability == "gmail.search_messages":
            field = config_by_path.get("query")
            if field is not None and isinstance(field.value, str):
                values["emailSearch"] = field.value
        elif step.capability == "n8n.map_fields":
            field = config_by_path.get("columnMapping")
            if field is not None and isinstance(field.value, Mapping):
                values["columns"] = [
                    _COLUMN_KEY_TO_OPTION[key]
                    for key in field.value
                    if key in _COLUMN_KEY_TO_OPTION
                ]
        elif step.capability == "gmail.send_message":
            field = config_by_path.get("sendTo")
            if field is not None and isinstance(field.value, str):
                values["summaryEmailTo"] = field.value
    return values


def propose_change(
    draft: DraftResult,
    message: str,
    *,
    packet: dict,
    draft_id: str,
    dependencies: LocalPipelineDependencies,
) -> DraftResult:
    """Propose changes to a ready gmail-to-excel draft as a new draft at revision 1."""
    if not isinstance(draft, DraftResult):
        raise DraftingError("INVALID_DRAFT", "Draft must be a valid DraftResult")
    if not isinstance(draft_id, str) or not draft_id.strip():
        raise DraftingError("INVALID_DRAFT_ID", "Draft ID must be a non-empty string")
    capabilities = tuple(step.capability for step in draft.workflow_draft.steps)
    expected_capabilities = _INVOICE_TASK_CAPABILITIES.get(dependencies.task)
    if (
        expected_capabilities is None
        or capabilities != expected_capabilities
        or draft.status != "ready"
        or draft.questions
    ):
        raise DraftingError(
            "DRAFT_NOT_READY",
            "Only a ready invoice draft with no open questions can be changed",
        )
    _assert_ready_to_finalize(draft.workflow_draft)
    _validate_draft_context(draft, packet, dependencies)

    workflow_draft = draft.workflow_draft
    current_values = _extract_current_values(workflow_draft)
    spreadsheet = "sheets" if dependencies.task == "gmail-invoices-to-sheets" else "excel"
    try:
        proposed = propose_gmail_to_excel_change(
            current_values, message, model=dependencies.model, spreadsheet=spreadsheet
        )
    except ChangeInvalid as error:
        raise DraftingError("INVALID_CHANGE", str(error)) from None
    except ChangeNotSupported:
        raise DraftingError(
            "CHANGE_NOT_SUPPORTED", CHANGE_NOT_SUPPORTED_MESSAGE
        ) from None
    except ChangeFailed:
        raise DraftingError(
            "PLAN_FAILED", "Could not generate a valid workflow draft"
        ) from None

    current_key_for_change = {
        "query": "emailSearch",
        "columns": "columns",
        "sendTo": "summaryEmailTo",
    }
    updates_by_target: dict[tuple[str, str], tuple[Any, Any]] = {}
    for change_key, proposed_value in proposed.items():
        capability, field_path = _CHANGE_KEY_TO_TARGET[change_key]
        stored_value = _to_stored_value(capability, field_path, proposed_value)
        old_display_value = current_values[current_key_for_change[change_key]]
        updates_by_target[(capability, field_path)] = (stored_value, old_display_value)

    new_steps: list[DraftStep] = []
    new_issues: list[ReadinessIssue] = [
        issue
        for issue in workflow_draft.readiness.issues
        if issue.issue_id in ACCEPTABLE_REVIEW_ISSUE_CODES
    ]
    current_answers: dict[tuple[str, str], Any] = {}

    for step in workflow_draft.steps:
        new_config: list[ConfiguredField] = []
        updated_fields: set[str] = set()
        for field in step.config:
            update = updates_by_target.get((step.capability, field.field_path))
            if update is not None:
                stored_value, old_display_value = update
                new_config.append(
                    ConfiguredField(
                        field_path=field.field_path,
                        value=stored_value,
                        required=field.required,
                        provenance=[StepProvenance(kind=ProvenanceKind.INFERRED)],
                    )
                )
                updated_fields.add(field.field_path)
                current_answers[(step.step_id, field.field_path)] = old_display_value
                new_issues.append(
                    ReadinessIssue(
                        issue_id="CHANGE_CONFIRMATION_REQUIRED",
                        severity="blocking",
                        message="This change needs confirmation.",
                        step_id=step.step_id,
                        field_path=field.field_path,
                    )
                )
            else:
                new_config.append(field)
        new_steps.append(step.model_copy(update={"config": new_config}))

    updated_payload = {
        **workflow_draft.model_dump(mode="json", by_alias=True, exclude_none=False),
        "draftId": draft_id,
        "revision": 1,
        "parentRevision": None,
        "steps": [step.model_dump(mode="json", by_alias=True) for step in new_steps],
        "readiness": {
            "status": DraftReadinessStatus.DRAFT_VALID.value,
            "issues": [issue.model_dump(mode="json", by_alias=True) for issue in new_issues],
        },
    }
    try:
        new_workflow_draft = WorkflowDraft.model_validate(updated_payload)
    except ValidationError:
        raise DraftingError(
            "INVALID_DRAFT", "Updated workflow draft is not valid"
        ) from None
    return _to_draft_result(new_workflow_draft, current_answers=current_answers)


def answer_questions(
    draft: DraftResult,
    answers: list[dict],
    *,
    packet: dict,
    dependencies: LocalPipelineDependencies,
) -> DraftResult:
    """Validate answers, update config with user_edit provenance, and recompute readiness."""
    _validate_draft_context(draft, packet, dependencies)
    workflow_draft = draft.workflow_draft
    if not isinstance(answers, list):
        raise DraftingError("INVALID_ANSWER", "Answers must be a list")

    current_questions = _collect_questions(workflow_draft)
    questions_by_id = {question.id: question for question in current_questions}
    question_targets = _question_targets(workflow_draft)
    seen_ids: set[str] = set()
    validated_updates: dict[tuple[str, str], tuple[str, Any]] = {}

    for entry in answers:
        if not isinstance(entry, Mapping):
            raise DraftingError("INVALID_ANSWER", "Each answer must be an object")
        if set(entry) != {"id", "value"}:
            raise DraftingError(
                "INVALID_ANSWER", "Each answer must include only id and value"
            )
        question_id = entry["id"]
        if not isinstance(question_id, str) or question_id not in questions_by_id:
            raise DraftingError("UNKNOWN_QUESTION", "Answer references an unknown question")
        if question_id in seen_ids:
            raise DraftingError("DUPLICATE_ANSWER", "Duplicate answer for the same question")
        target = question_targets.get(question_id)
        if target is None:
            raise DraftingError("UNKNOWN_QUESTION", "Answer references an unknown question")
        seen_ids.add(question_id)
        step_id, field_path, capability, spec = target
        validated_value = _validate_answer_value(spec, entry["value"])
        stored_value = _to_stored_value(capability, field_path, validated_value)
        validated_updates[(step_id, field_path)] = (question_id, stored_value)

    next_revision = workflow_draft.revision + 1
    new_steps: list[DraftStep] = []
    for step in workflow_draft.steps:
        new_config: list[ConfiguredField] = []
        updated_fields: set[str] = set()
        for field in step.config:
            update = validated_updates.get((step.step_id, field.field_path))
            if update is not None:
                question_id, stored_value = update
                new_config.append(
                    ConfiguredField(
                        field_path=field.field_path,
                        value=stored_value,
                        required=field.required,
                        provenance=[
                            StepProvenance(
                                kind=ProvenanceKind.USER_EDIT,
                                edit_command_ids=[f"answer_{next_revision}_{question_id}"],
                            )
                        ],
                    )
                )
                updated_fields.add(field.field_path)
            else:
                new_config.append(field)
        for (target_step_id, target_field_path), (
            question_id,
            stored_value,
        ) in validated_updates.items():
            if target_step_id == step.step_id and target_field_path not in updated_fields:
                new_config.append(
                    ConfiguredField(
                        field_path=target_field_path,
                        value=stored_value,
                        required=True,
                        provenance=[
                            StepProvenance(
                                kind=ProvenanceKind.USER_EDIT,
                                edit_command_ids=[f"answer_{next_revision}_{question_id}"],
                            )
                        ],
                    )
                )
        new_steps.append(step.model_copy(update={"config": new_config}))

    remaining_issues = [
        issue
        for issue in workflow_draft.readiness.issues
        if (issue.step_id, issue.field_path) not in validated_updates
    ]
    unresolved_required = {
        (step.step_id, field.field_path)
        for step in new_steps
        for field in step.config
        if field.required and field.value is None
    }
    covered_blocking = {
        (issue.step_id, issue.field_path)
        for issue in remaining_issues
        if issue.severity == "blocking"
    }
    for step_id, field_path in sorted(unresolved_required - covered_blocking):
        remaining_issues.append(
            ReadinessIssue(
                issue_id="REQUIRED_FIELD_MISSING",
                severity="blocking",
                message="Required setting needs an answer.",
                step_id=step_id,
                field_path=field_path,
            )
        )

    temp_draft = workflow_draft.model_copy(
        update={
            "revision": next_revision,
            "parent_revision": workflow_draft.revision,
            "steps": new_steps,
            "readiness": DraftReadiness(
                status=(
                    DraftReadinessStatus.DRAFT_VALID
                    if unresolved_required
                    else DraftReadinessStatus.NEEDS_REVIEW
                ),
                issues=remaining_issues,
            ),
        }
    )
    remaining_questions = _collect_questions(temp_draft)
    issue_codes = {issue.issue_id for issue in remaining_issues}
    has_non_review_blocker = any(
        issue.severity == "blocking"
        and issue.issue_id not in ACCEPTABLE_REVIEW_ISSUE_CODES
        for issue in remaining_issues
    )
    has_review_issue = bool(issue_codes) and issue_codes <= ACCEPTABLE_REVIEW_ISSUE_CODES
    if remaining_questions or has_non_review_blocker:
        readiness_status = (
            DraftReadinessStatus.NEEDS_REVIEW
            if has_review_issue and not unresolved_required
            else DraftReadinessStatus.DRAFT_VALID
        )
    elif has_review_issue:
        readiness_status = DraftReadinessStatus.NEEDS_REVIEW
    elif not remaining_issues:
        readiness_status = DraftReadinessStatus.CONFIRMABLE
    else:
        readiness_status = DraftReadinessStatus.NEEDS_REVIEW

    updated_payload = {
        **temp_draft.model_dump(mode="json", by_alias=True, exclude_none=False),
        "readiness": {
            "status": readiness_status.value,
            "issues": [
                issue.model_dump(mode="json", by_alias=True)
                for issue in remaining_issues
            ],
        },
    }
    try:
        updated_draft = WorkflowDraft.model_validate(updated_payload)
    except ValidationError:
        raise DraftingError(
            "INVALID_DRAFT", "Updated workflow draft is not valid"
        ) from None
    prior_current_by_location: dict[tuple[str, str], Any] = {}
    existing_current_by_id = {
        question.id: question.current_answer
        for question in draft.questions
        if question.current_answer is not None
    }
    for question_id, current_value in existing_current_by_id.items():
        target = question_targets.get(question_id)
        if target is not None:
            prior_current_by_location[(target[0], target[1])] = current_value
    return _to_draft_result(updated_draft, current_answers=prior_current_by_location)


def build_trial_workflow(
    draft: DraftResult,
    *,
    confirmation: dict,
    dependencies: LocalPipelineDependencies,
    container: str | None = None,
) -> dict:
    """Finalize and compile a ready DraftResult into inactive n8n workflow JSON."""
    if not isinstance(draft, DraftResult):
        raise DraftingError("INVALID_DRAFT", "Draft must be a valid DraftResult")
    if draft.status != "ready":
        raise DraftingError(
            "DRAFT_NOT_READY", "All required questions must be answered first"
        )
    actor_id, confirmed_at = _parse_confirmation(confirmation)
    workflow_draft = draft.workflow_draft
    if (
        workflow_draft.catalog_version != dependencies.catalog.catalog_version
        or workflow_draft.policy_version != dependencies.policy.policy_version
    ):
        raise DraftingError(
            "VERSION_MISMATCH", "Draft does not match the current configuration"
        )
    accepted_issue_codes = sorted(
        {
            issue.issue_id
            for issue in workflow_draft.readiness.issues
            if issue.issue_id in ACCEPTABLE_REVIEW_ISSUE_CODES
        }
    )
    workflow_confirmation = WorkflowConfirmation(
        schemaVersion="2.0.0",
        confirmationId=f"confirm_{workflow_draft.draft_id}_r{workflow_draft.revision}",
        draftId=workflow_draft.draft_id,
        draftRevision=workflow_draft.revision,
        draftContentHash=workflow_draft_hash(workflow_draft),
        actorId=actor_id,
        confirmedAt=confirmed_at,
        catalogVersion=workflow_draft.catalog_version,
        policyVersion=workflow_draft.policy_version,
        acceptedIssueCodes=accepted_issue_codes,
    )
    try:
        finalization = finalize_workflow(workflow_draft, workflow_confirmation)
    except (ValidationError, ValueError):
        raise DraftingError(
            "DRAFT_NOT_READY", "Draft cannot be confirmed in its current state"
        ) from None

    capability_pairs = {
        (step.capability, step.capability_version) for step in finalization.ir.steps
    }
    if dependencies.mcp is None:
        cleaned_container = container.strip() if isinstance(container, str) else ""
        if not cleaned_container:
            raise DraftingError(
                "TRIAL_CONTAINER_REQUIRED",
                "Trial container name is required",
            )
    else:
        cleaned_container = None

    try:
        with (
            nullcontext(dependencies.mcp)
            if dependencies.mcp is not None
            else LocalN8nMcpClient(container=cleaned_container)
        ) as mcp:
            resolved_bindings = resolve_n8n_bindings(
                dependencies.catalog, mcp, capability_pairs
            )
            profile = create_review_profile(dependencies.catalog, mcp)
            compiled = compile_review_workflow(finalization.ir, resolved_bindings)
    except BindingResolutionError:
        raise DraftingError(
            "BINDING_FAILED", "Required workflow integration could not be resolved"
        ) from None
    except Exception:
        raise DraftingError(
            "COMPILE_FAILED", "Workflow could not be compiled"
        ) from None

    has_error = any(
        diagnostic.severity == "error" for diagnostic in compiled.diagnostics
    )
    if (
        has_error
        or compiled.report.incomplete_steps > 0
        or compiled.report.unsupported_steps > 0
    ):
        raise DraftingError(
            "WORKFLOW_INCOMPLETE", "Workflow has incomplete steps"
        )

    workflow = compiled.workflow.model_dump(mode="json", by_alias=True)
    diagnostics = check_workflow(workflow, profile)
    if any(diagnostic.severity == "error" for diagnostic in diagnostics):
        raise DraftingError(
            "WORKFLOW_INCOMPLETE", "Workflow failed runtime safety checks"
        )
    return workflow


def trial_requirements(
    draft: DraftResult, dependencies: LocalPipelineDependencies
) -> list[dict[str, str]]:
    """Return unresolved account and resource slots needed for trial setup."""
    if not isinstance(draft, DraftResult):
        raise DraftingError("INVALID_DRAFT", "Draft must be a valid DraftResult")
    capabilities = {
        (cap.capability_id, cap.version): cap for cap in dependencies.catalog.capabilities
    }
    requirements: list[dict[str, str]] = []
    seen_keys: set[str] = set()

    def add(key: str, app: str, kind: str, text: str) -> None:
        if key not in seen_keys:
            seen_keys.add(key)
            requirements.append({"key": key, "app": app, "kind": kind, "text": text})

    for step in draft.workflow_draft.steps:
        spec = _STEP_SPECS.get(step.capability)
        if spec is None:
            raise DraftingError(
                "UNKNOWN_CAPABILITY", "Workflow contains an unsupported step"
            )
        if step.connection_ref:
            if spec.app == "gmail":
                add(
                    "gmailCredentialId",
                    "gmail",
                    "account",
                    "Choose the Gmail account to search, mark emails, and send the summary.",
                )
            elif spec.app == "excel":
                add(
                    "excelCredentialId",
                    "excel",
                    "account",
                    "Choose the Excel account where rows will be added.",
                )
            elif spec.app == "sheets":
                add(
                    "sheetsCredentialId",
                    "sheets",
                    "account",
                    "Choose the Google Sheets account where rows will be added.",
                )
        capability = capabilities.get((step.capability, step.capability_version))
        if capability is None:
            continue
        for binding in capability.runtime_bindings:
            if binding.runtime != "n8n":
                continue
            for param in binding.parameter_bindings:
                if param.parameter_path == "workbook.value":
                    add(
                        "workbookId",
                        "excel",
                        "workbook",
                        "Choose the Excel workbook to update.",
                    )
                elif param.parameter_path == "worksheet.value":
                    add(
                        "worksheetId",
                        "excel",
                        "worksheet",
                        "Choose the Excel worksheet tab to add rows to.",
                    )
                elif param.parameter_path == "documentId.value":
                    add(
                        "spreadsheetId",
                        "sheets",
                        "spreadsheet",
                        "Choose the Google Sheets spreadsheet to update.",
                    )
                elif param.parameter_path == "sheetName.value":
                    add(
                        "sheetName",
                        "sheets",
                        "sheet",
                        "Choose the Google Sheets tab to add rows to.",
                    )
                elif (
                    step.capability == "gmail.mark_processed"
                    and param.parameter_path == "labelIds"
                ):
                    add(
                        "labelId",
                        "gmail",
                        "label",
                        f"Choose the Gmail label to mark handled emails ({_PROCESSED_LABEL}).",
                    )

    return requirements


def apply_trial_setup(workflow: Mapping[str, Any], setup: Mapping[str, Any]) -> dict[str, Any]:
    """Return a new workflow dict with trial credential and resource IDs applied."""
    if not isinstance(workflow, Mapping) or not isinstance(workflow.get("nodes"), list):
        raise DraftingError("INVALID_WORKFLOW", "Workflow must be a valid object")
    if workflow.get("active") is not False:
        raise DraftingError("INVALID_WORKFLOW", "Workflow must remain inactive")
    if not isinstance(setup, Mapping):
        raise DraftingError(
            "INVALID_SETUP", "Setup must include exactly the required keys"
        )
    setup_keys = set(setup)
    if setup_keys == _SETUP_KEYS:
        is_sheets = False
        expected_keys = _SETUP_KEYS
    elif setup_keys == _SHEETS_SETUP_KEYS:
        is_sheets = True
        expected_keys = _SHEETS_SETUP_KEYS
    else:
        raise DraftingError(
            "INVALID_SETUP", "Setup must include exactly the required keys"
        )

    cleaned: dict[str, str] = {}
    for key in expected_keys:
        value = setup[key]
        if not isinstance(value, str) or not value.strip():
            raise DraftingError("INVALID_SETUP", "Setup values must be non-empty strings")
        stripped = value.strip()
        if stripped.startswith("=") or find_expressions(stripped):
            raise DraftingError(
                "INVALID_SETUP", "Expressions are not allowed in setup values"
            )
        cleaned[key] = stripped

    result = copy.deepcopy(dict(workflow))
    matched_gmail = False
    matched_target = False
    matched_label = False

    for node in result["nodes"]:
        if not isinstance(node, dict):
            raise DraftingError("INVALID_WORKFLOW", "Workflow node must be an object")
        node_type = node.get("type")
        params = node.get("parameters")
        if not isinstance(params, dict):
            params = {}
            node["parameters"] = params

        if node_type == "n8n-nodes-base.gmail":
            matched_gmail = True
            _ensure_no_existing_credentials(node)
            node["credentials"] = {
                _GMAIL_CREDENTIAL_TYPE: {
                    "id": cleaned["gmailCredentialId"],
                    "name": _GMAIL_CREDENTIAL_NAME,
                }
            }
            if (
                params.get("resource") == "message"
                and params.get("operation") == "addLabels"
            ):
                matched_label = True
                existing_labels = params.get("labelIds")
                if existing_labels not in (None, []):
                    raise DraftingError(
                        "SETUP_ALREADY_APPLIED",
                        "Workflow already has a Gmail label configured",
                    )
                params["labelIds"] = [cleaned["labelId"]]

        elif not is_sheets and node_type == "n8n-nodes-base.microsoftExcel":
            matched_target = True
            _ensure_no_existing_credentials(node)
            node["credentials"] = {
                _EXCEL_CREDENTIAL_TYPE: {
                    "id": cleaned["excelCredentialId"],
                    "name": _EXCEL_CREDENTIAL_NAME,
                }
            }
            if (
                params.get("resource") == "worksheet"
                and params.get("operation") == "append"
            ):
                _ensure_empty_resource_locator(params.get("workbook"))
                _ensure_empty_resource_locator(params.get("worksheet"))
                params["workbook"] = {
                    "__rl": True,
                    "mode": "id",
                    "value": cleaned["workbookId"],
                }
                params["worksheet"] = {
                    "__rl": True,
                    "mode": "id",
                    "value": cleaned["worksheetId"],
                }

        elif is_sheets and node_type == "n8n-nodes-base.googleSheets":
            matched_target = True
            _ensure_no_existing_credentials(node)
            node["credentials"] = {
                _SHEETS_CREDENTIAL_TYPE: {
                    "id": cleaned["sheetsCredentialId"],
                    "name": _SHEETS_CREDENTIAL_NAME,
                }
            }
            if (
                params.get("resource") == "sheet"
                and params.get("operation") == "append"
            ):
                _ensure_empty_resource_locator(params.get("documentId"))
                _ensure_empty_resource_locator(params.get("sheetName"))
                params["documentId"] = {
                    "__rl": True,
                    "mode": "id",
                    "value": cleaned["spreadsheetId"],
                }
                params["sheetName"] = {
                    "__rl": True,
                    "mode": "name",
                    "value": cleaned["sheetName"],
                }
                # n8n's defaults would add columns to the header and evaluate email text as formulas.
                params["options"] = {"handlingExtraData": "error", "cellFormat": "RAW"}

    if not (matched_gmail and matched_target and matched_label):
        target_name = "Google Sheets" if is_sheets else "Excel"
        raise DraftingError(
            "SETUP_TARGET_MISSING",
            f"Workflow is missing required Gmail or {target_name} nodes",
        )

    result["active"] = False
    return result


def build_run_workflow(
    draft: DraftResult,
    *,
    confirmation: dict,
    setup: Mapping[str, Any],
    dependencies: LocalPipelineDependencies,
    container: str | None = None,
) -> dict[str, Any]:
    """Compile and configure a ready invoice draft as an inactive runnable workflow."""
    if not isinstance(draft, DraftResult):
        raise DraftingError("INVALID_DRAFT", "Draft must be a valid DraftResult")
    expected_capabilities = _INVOICE_TASK_CAPABILITIES.get(dependencies.task)
    if expected_capabilities is None or tuple(
        step.capability for step in draft.workflow_draft.steps
    ) != expected_capabilities:
        raise DraftingError(
            "UNSUPPORTED_TASK", "Only invoice drafts matching the current mode can be built to run"
        )
    workflow = build_trial_workflow(
        draft,
        confirmation=confirmation,
        dependencies=dependencies,
        container=container,
    )
    return apply_trial_setup(workflow, setup)


def _ensure_no_existing_credentials(node: dict[str, Any]) -> None:
    if "credentials" in node and node["credentials"] not in (None, {}):
        raise DraftingError(
            "SETUP_ALREADY_APPLIED",
            "Workflow already has credentials configured",
        )


def _ensure_empty_resource_locator(value: Any) -> None:
    if value in (None, ""):
        return
    if isinstance(value, Mapping):
        inner = value.get("value")
        allowed_keys = {"__rl", "mode", "value"}
        if set(value) <= allowed_keys and inner in (None, ""):
            return
    raise DraftingError(
        "SETUP_ALREADY_APPLIED",
        "Workflow already has a workbook or worksheet configured",
    )


def _apply_fixed_field_values(
    workflow_draft: WorkflowDraft, *, task: str = "gmail-to-excel"
) -> WorkflowDraft:
    fixed_values = (
        _FIXED_FIELD_VALUES_SHEETS
        if task == "gmail-invoices-to-sheets"
        else _FIXED_FIELD_VALUES
    )
    changed = False
    new_steps: list[DraftStep] = []
    for step in workflow_draft.steps:
        new_config: list[ConfiguredField] = []
        for field in step.config:
            fixed = fixed_values.get((step.capability, field.field_path))
            if fixed is not None:
                changed = True
                new_config.append(
                    ConfiguredField(
                        field_path=field.field_path,
                        value=fixed,
                        required=field.required,
                        provenance=[
                            StepProvenance(
                                kind=ProvenanceKind.POLICY,
                                policy_refs=["policy_fixed_field_value"],
                            )
                        ],
                    )
                )
            else:
                new_config.append(field)
        new_steps.append(step.model_copy(update={"config": new_config}))
    if not changed:
        return workflow_draft
    return workflow_draft.model_copy(update={"steps": new_steps})


def _adapt_packet(packet: dict):
    if isinstance(packet, Mapping):
        privacy = packet.get("privacy")
        if isinstance(privacy, Mapping) and privacy.get("allowedForAI") is False:
            raise DraftingError(
                "AI_PERMISSION_DENIED", "Packet is not allowed for AI processing"
            )
    try:
        return adapt_backend_packet(packet)
    except ValueError:
        raise DraftingError("INVALID_PACKET", "Backend packet is invalid") from None


def _parse_confirmation(confirmation: dict) -> tuple[str, datetime]:
    if not isinstance(confirmation, Mapping):
        raise DraftingError("INVALID_CONFIRMATION", "Confirmation must be an object")
    if confirmation.get("confirmed") is not True:
        raise DraftingError(
            "INVALID_CONFIRMATION", "Explicit confirmation is required"
        )
    actor_id = confirmation.get("actorId")
    if not isinstance(actor_id, str) or not actor_id.strip():
        raise DraftingError(
            "INVALID_CONFIRMATION", "Confirmation actorId is required"
        )
    confirmed_at_raw = confirmation.get("confirmedAt")
    if not isinstance(confirmed_at_raw, str) or not confirmed_at_raw.strip():
        raise DraftingError(
            "INVALID_CONFIRMATION", "Confirmation timestamp is required"
        )
    try:
        confirmed_at = datetime.fromisoformat(confirmed_at_raw.replace("Z", "+00:00"))
    except ValueError:
        raise DraftingError(
            "INVALID_CONFIRMATION", "Confirmation timestamp is invalid"
        ) from None
    return actor_id.strip(), confirmed_at


_LABEL_QUERY_MAX = 300
_LABEL_ADDRESS = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")


def _plain_line(text: str) -> str:
    cleaned = "".join(
        " " if c.isspace() else ("" if unicodedata.category(c) in ("Cc", "Cf", "Co", "Cs") else c)
        for c in text
    )
    return re.sub(r" +", " ", cleaned).strip()


def _step_label(step: DraftStep, spec: _StepSpec) -> str:
    """The generic label, or one showing the value once it is known (not a guess)."""
    fields = {f.field_path: f for f in step.config}

    def known(path: str):
        field = fields.get(path)
        if field is None or field.value is None or _is_guessed(field.provenance):
            return None
        return None if find_expressions(field.value) else field.value

    if step.capability == "gmail.search_messages":
        value = known("query")
        text = _plain_line(value) if isinstance(value, str) else ""
        if text:
            if len(text) > _LABEL_QUERY_MAX:
                text = text[: _LABEL_QUERY_MAX - 1].rstrip() + "…"
            return f"Search Gmail for: {text}"
    elif step.capability == "n8n.map_fields":
        value = known("columnMapping")
        if isinstance(value, Mapping) and value:
            names = [_COLUMN_KEY_TO_OPTION.get(key) for key in value]
            if all(names):
                return f"Take from each email: {', '.join(names)}"
    elif step.capability == "gmail.send_message":
        value = known("sendTo")
        if isinstance(value, str) and len(value) <= 254 and _LABEL_ADDRESS.fullmatch(value):
            return f"Send the summary to {value}"
    return spec.label


def _step_origin(step: DraftStep) -> Literal["recorded", "added"] | None:
    if any(
        p.kind in (ProvenanceKind.OBSERVED, ProvenanceKind.USER_EDIT)
        for p in step.provenance
    ):
        return "recorded"
    # ponytail: a workbook can be recorded on a host the catalog does not list,
    # so an unobserved append is unknown (unmarked), never "added".
    if step.capability in ("microsoft_excel.append_rows", "google_sheets.append_rows"):
        return None
    return "added"


def _step_summaries(workflow_draft: WorkflowDraft) -> list[DraftStepSummary]:
    summaries: list[DraftStepSummary] = []
    for step in workflow_draft.steps:
        spec = _STEP_SPECS.get(step.capability)
        if spec is None:
            raise DraftingError(
                "UNKNOWN_CAPABILITY", "Workflow contains an unsupported step"
            )
        origin = _step_origin(step)
        summaries.append(
            DraftStepSummary(
                id=f"step_{step.sequence}",
                label=_step_label(step, spec),
                effect=spec.effect,
                app=spec.app,
                origin=origin,
            )
        )
    return summaries


def _build_goal(workflow_draft: WorkflowDraft) -> str:
    capabilities = {step.capability for step in workflow_draft.steps}
    if (
        "gmail.search_messages" in capabilities
        and "microsoft_excel.append_rows" in capabilities
    ):
        parts = ["Find invoice emails in Gmail", "add each one to Excel"]
        if "gmail.mark_processed" in capabilities:
            parts.append("mark them as handled")
        if "gmail.send_message" in capabilities:
            parts.append("email you a summary")
        if len(parts) == 2:
            return f"{parts[0]} and {parts[1]}."
        return f"{', '.join(parts[:-1])}, and {parts[-1]}."
    if "google_sheets.append_rows" in capabilities:
        if "gmail.search_messages" in capabilities:
            parts = ["Find invoice emails in Gmail", "add each one to Google Sheets"]
            if "gmail.mark_processed" in capabilities:
                parts.append("mark them as handled")
            if "gmail.send_message" in capabilities:
                parts.append("email you a summary")
            if len(parts) == 2:
                return f"{parts[0]} and {parts[1]}."
            return f"{', '.join(parts[:-1])}, and {parts[-1]}."
        return "Find emails in Gmail and add their details to Google Sheets."
    return "Run the prepared steps when you press Run."


def _is_guessed(provenance: list[StepProvenance]) -> bool:
    kinds = {item.kind for item in provenance}
    return (
        ProvenanceKind.INFERRED in kinds
        and ProvenanceKind.OBSERVED not in kinds
        and ProvenanceKind.USER_EDIT not in kinds
    )


def _has_authoritative_provenance(provenance: list[StepProvenance]) -> bool:
    return any(item.kind is not ProvenanceKind.INFERRED for item in provenance)


def _question_id(step: DraftStep, spec: _QuestionSpec) -> str:
    return f"q_{step.sequence}_{spec.slug}"


def _question_targets(
    workflow_draft: WorkflowDraft,
) -> dict[str, tuple[str, str, str, _QuestionSpec]]:
    targets: dict[str, tuple[str, str, str, _QuestionSpec]] = {}
    for step in workflow_draft.steps:
        for (capability, field_path), spec in _QUESTION_SPECS.items():
            if capability == step.capability:
                targets[_question_id(step, spec)] = (
                    step.step_id,
                    field_path,
                    step.capability,
                    spec,
                )
    return targets


def _collect_questions(
    workflow_draft: WorkflowDraft,
    *,
    current_answers: Mapping[tuple[str, str], Any] | None = None,
) -> list[DraftQuestion]:
    questions: list[DraftQuestion] = []
    covered_locations: set[tuple[str, str]] = set()

    for step in workflow_draft.steps:
        if step.capability not in _STEP_SPECS:
            raise DraftingError(
                "UNKNOWN_CAPABILITY", "Workflow contains an unsupported step"
            )
        config_by_path = {field.field_path: field for field in step.config}
        for (capability, field_path), spec in _QUESTION_SPECS.items():
            if capability != step.capability:
                continue
            field = config_by_path.get(field_path)
            if field is None:
                if not spec.required:
                    continue
                is_missing = True
                is_guessed = False
            else:
                is_missing = field.value is None
                is_guessed = _is_guessed(field.provenance)
            if not (is_missing or is_guessed):
                continue
            suggested = (
                _safe_suggested_answer(spec, capability, field_path, field.value)
                if field is not None and is_guessed and field.value is not None
                else None
            )
            questions.append(
                DraftQuestion(
                    id=_question_id(step, spec),
                    text=spec.text,
                    reason=spec.reason,
                    answer_type=spec.answer_type,
                    options=list(spec.options),
                    required=spec.required,
                    suggested_answer=suggested,
                    current_answer=(
                        current_answers.get((step.step_id, field_path))
                        if current_answers is not None
                        else None
                    ),
                )
            )
            covered_locations.add((step.step_id, field_path))

    for issue in workflow_draft.readiness.issues:
        if issue.severity != "blocking":
            continue
        if issue.issue_id in ACCEPTABLE_REVIEW_ISSUE_CODES:
            continue
        if issue.step_id is not None and issue.field_path is not None:
            if (issue.step_id, issue.field_path) in covered_locations:
                continue
            step = next(
                (s for s in workflow_draft.steps if s.step_id == issue.step_id), None
            )
            if (
                step is not None
                and (step.capability, issue.field_path) in _CONNECTION_SETUP_FIELDS
            ):
                continue
        raise DraftingError(
            "UNMAPPED_BLOCKING_ISSUE",
            "Workflow has a blocking issue that cannot be asked safely",
        )

    if len(questions) > _MAX_QUESTIONS:
        raise DraftingError(
            "TOO_MANY_QUESTIONS", "Workflow requires more than 5 questions"
        )
    return questions


def _assert_ready_to_finalize(workflow_draft: WorkflowDraft) -> None:
    if workflow_draft.unsupported_operations:
        raise DraftingError(
            "UNSUPPORTED_OPERATIONS",
            "Workflow contains unsupported operations",
        )
    for step in workflow_draft.steps:
        if not _has_authoritative_provenance(step.provenance):
            raise DraftingError(
                "UNVERIFIED_STEP",
                "Workflow contains a step without verified provenance",
            )
        for field in step.config:
            if field.required and field.value is None:
                raise DraftingError(
                    "MISSING_REQUIRED_CONFIG",
                    "Workflow is missing a required setup value",
                )
    issue_codes = {issue.issue_id for issue in workflow_draft.readiness.issues}
    review_is_accepted = (
        workflow_draft.readiness.status is DraftReadinessStatus.NEEDS_REVIEW
        and bool(issue_codes)
        and issue_codes <= ACCEPTABLE_REVIEW_ISSUE_CODES
    )
    normally_confirmable = (
        workflow_draft.readiness.status is DraftReadinessStatus.CONFIRMABLE
        and not any(
            issue.severity == "blocking"
            for issue in workflow_draft.readiness.issues
        )
    )
    if not (normally_confirmable or review_is_accepted):
        raise DraftingError(
            "DRAFT_NOT_READY",
            "Workflow draft cannot be finalized in its current state",
        )


def _to_draft_result(
    workflow_draft: WorkflowDraft,
    *,
    current_answers: Mapping[tuple[str, str], Any] | None = None,
) -> DraftResult:
    steps = _step_summaries(workflow_draft)
    goal = _build_goal(workflow_draft)
    questions = _collect_questions(workflow_draft, current_answers=current_answers)
    if questions:
        status: Literal["needs_answers", "ready"] = "needs_answers"
    else:
        _assert_ready_to_finalize(workflow_draft)
        status = "ready"
    return DraftResult(
        revision=workflow_draft.revision,
        goal=goal,
        steps=steps,
        questions=questions,
        status=status,
        workflow_draft=workflow_draft,
    )


def _safe_suggested_answer(
    spec: _QuestionSpec, capability: str, field_path: str, value: Any
) -> Any:
    if find_expressions(value):
        return None
    if capability == "n8n.map_fields" and field_path == "columnMapping":
        if not isinstance(value, Mapping) or not value:
            return None
        mapped = []
        for source_key in value:
            option = _COLUMN_KEY_TO_OPTION.get(source_key)
            if option is None:
                return None
            mapped.append(option)
        value = mapped
    try:
        return _validate_answer_value(spec, value)
    except DraftingError:
        return None


def _validate_answer_value(spec: _QuestionSpec, value: Any) -> Any:
    if find_expressions(value):
        raise DraftingError(
            "INVALID_ANSWER", "Expressions are not allowed in answers"
        )
    if value is None:
        if spec.required:
            raise DraftingError("INVALID_ANSWER", "A required answer is missing")
        return None
    if spec.answer_type is AnswerType.TEXT:
        if not isinstance(value, str):
            raise DraftingError("INVALID_ANSWER", "Answer must be text")
        cleaned = value.strip()
        if not cleaned:
            raise DraftingError("INVALID_ANSWER", "Answer must not be empty")
        if spec.slug == "summary_email":
            if not _EMAIL_PATTERN.fullmatch(cleaned):
                raise DraftingError(
                    "INVALID_ANSWER", "Answer must be a valid email address"
                )
        elif spec.slug == "query":
            try:
                _validate_gmail_query(cleaned)
            except ValueError:
                raise DraftingError(
                    "INVALID_ANSWER", "Search text has unbalanced quotes or parentheses"
                ) from None
            if not query_is_well_formed(cleaned):
                raise DraftingError(
                    "INVALID_ANSWER", "Search text has a backslash, control character, "
                    "or unbalanced quote or brace"
                )
        return cleaned
    if spec.answer_type is AnswerType.NUMBER:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise DraftingError("INVALID_ANSWER", "Answer must be a number")
        return value
    if spec.answer_type is AnswerType.BOOLEAN:
        if not isinstance(value, bool):
            raise DraftingError("INVALID_ANSWER", "Answer must be true or false")
        return value
    if spec.answer_type is AnswerType.SINGLE_SELECT:
        if not isinstance(value, str) or value not in spec.options:
            raise DraftingError(
                "INVALID_ANSWER", "Answer must match one of the available options"
            )
        return value
    if spec.answer_type is AnswerType.MULTI_SELECT:
        if not isinstance(value, list) or not value:
            raise DraftingError(
                "INVALID_ANSWER", "Choose at least one available option"
            )
        seen: set[str] = set()
        result: list[str] = []
        for item in value:
            if not isinstance(item, str) or item not in spec.options:
                raise DraftingError(
                    "INVALID_ANSWER", "Answer must match the available options"
                )
            if item not in seen:
                seen.add(item)
                result.append(item)
        return result
    if spec.answer_type is AnswerType.CONNECTION:
        if not isinstance(value, str) or not value.strip():
            raise DraftingError("INVALID_ANSWER", "Choose a valid connection")
        return value.strip()
    raise DraftingError("INVALID_ANSWER", "Unsupported answer type")


def _to_stored_value(capability: str, field_path: str, value: Any) -> Any:
    if capability == "n8n.map_fields" and field_path == "columnMapping":
        return {
            _COLUMN_OPTIONS[option][0]: _COLUMN_OPTIONS[option][1]
            for option in value
        }
    return value
