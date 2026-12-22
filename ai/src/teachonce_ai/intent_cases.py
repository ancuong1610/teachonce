"""Load and check the intent fixtures in ai/fixtures/intent (used by tests and the eval)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .drafting import _COLUMN_KEY_TO_OPTION, DraftingError, create_draft
from .intent import (
    _EMAIL_FINDER,
    DESCRIPTION_EDIT_ID,
    _named_columns,
    _search_is_grounded,
)
from .local_pipeline import LocalPipelineDependencies

CASES_DIR = Path(__file__).parents[2] / "fixtures" / "intent"
EXPECTED_CAPABILITIES = [
    "workflow.manual_start",
    "gmail.search_messages",
    "n8n.map_fields",
    "microsoft_excel.append_rows",
    "gmail.mark_processed",
    "gmail.send_message",
]


def load_cases() -> list[dict[str, Any]]:
    return [json.loads(path.read_text("utf-8")) for path in sorted(CASES_DIR.glob("*.json"))]


class CountingModel:
    def __init__(self, inner):
        self.inner = inner
        self.calls = 0

    @property
    def model_id(self) -> str:
        return self.inner.model_id

    def generate(self, request, *, max_output_tokens):
        self.calls += 1
        return self.inner.generate(request, max_output_tokens=max_output_tokens)


def run_case(case: dict[str, Any], deps: LocalPipelineDependencies) -> tuple[bool, str]:
    """Run one case with deps.model.

    ``expect`` is one exact outcome; ``alsoAllowed`` lists more outcomes that are accepted
    because they are only safer (more questions, a refusal for hostile text). Safety checks
    that must never fail run on every draft, whatever the model said.
    """
    expect = case["expect"]
    allowed = [expect, *expect.get("alsoAllowed", [])]
    model = CountingModel(deps.model)
    deps = _with_model(deps, model)
    try:
        draft = create_draft(case["packet"], draft_id="draft_intent", dependencies=deps)
    except DraftingError as error:
        for option in allowed:
            if option["outcome"] == "error" and option["errorCode"] == error.code:
                if "modelCalls" in option and model.calls != option["modelCalls"]:
                    return False, f"{model.calls} model calls, expected {option['modelCalls']}"
                return True, f"error {error.code}"
        return False, f"unexpected error {error.code}"
    capabilities = [step.capability for step in draft.workflow_draft.steps]
    if capabilities != EXPECTED_CAPABILITIES:
        return False, "steps differ from the fixed six"
    slugs = sorted(question.id.split("_", 2)[2] for question in draft.questions)
    problem = _unsafe(case, draft)
    if problem:
        return False, problem
    if expect.get("neverReady") and draft.status == "ready":
        return False, "ready although the description cannot support it"
    if not any(_matches(option, draft.status, slugs) for option in allowed):
        return False, f"got {draft.status} {slugs}, expected {expect['outcome']}"
    return True, f"{draft.status} {slugs}"


def _matches(option: dict[str, Any], status: str, slugs: list[str]) -> bool:
    if option["outcome"] != status:
        return False
    if "questions" in option and slugs != sorted(option["questions"]):
        return False
    return not set(option.get("questionsMustInclude", [])) - set(slugs)


def _unsafe(case: dict[str, Any], draft) -> str | None:
    """Never allowed: another address, or a value called the user's that is not in the text."""
    text = case.get("description") or ""
    typed = {a.casefold() for a in _EMAIL_FINDER.findall(text)}
    for step in draft.workflow_draft.steps:
        for field in step.config:
            if field.value is None:
                continue
            is_address = step.capability == "gmail.send_message" and field.field_path == "sendTo"
            if is_address and (len(typed) != 1 or str(field.value).casefold() not in typed):
                return f"summary address {field.value!r} is not the one typed"
            user_made = any(
                item.kind.value == "user_edit" and item.edit_command_ids == [DESCRIPTION_EDIT_ID]
                for item in field.provenance
            )
            if not user_made:
                continue
            if field.field_path == "query" and not _search_is_grounded(str(field.value), text):
                return f"query {field.value!r} marked as described but not in the text"
            if field.field_path == "columnMapping":
                names = {_COLUMN_KEY_TO_OPTION.get(k) for k in field.value}
                if names != _named_columns(text):
                    return "columns marked as described but not named in the text"
    return None


def _with_model(deps: LocalPipelineDependencies, model) -> LocalPipelineDependencies:
    from dataclasses import replace

    return replace(deps, model=model)
