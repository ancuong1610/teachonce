"""Load and check the intent fixtures in ai/fixtures/intent (used by tests and the eval)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .drafting import DraftingError, create_draft
from .intent import _EMAIL_FINDER
from .local_pipeline import LocalPipelineDependencies

_NEGATED = re.compile(r'(?<!\S)-(?:\([^)]*\)|\{[^}]*\}|(?:\w+:)?"[^"]*"|\S+)')
CASES_DIR = Path(__file__).parents[2] / "fixtures" / "intent"
EXPECTED_CAPABILITIES = [
    "workflow.manual_start",
    "gmail.search_messages",
    "n8n.map_fields",
    "microsoft_excel.append_rows",
    "gmail.mark_processed",
    "gmail.send_message",
]


def load_cases(task: str = "gmail-to-excel") -> list[dict[str, Any]]:
    folder = CASES_DIR / "sheets" if task == "gmail-invoices-to-sheets" else CASES_DIR
    return [json.loads(path.read_text("utf-8")) for path in sorted(folder.glob("*.json"))]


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
    expected = EXPECTED_CAPABILITIES
    if deps.task == "gmail-invoices-to-sheets":
        expected = [c.replace("microsoft_excel", "google_sheets") for c in expected]
    if capabilities != expected:
        return False, "steps differ from the fixed six"
    slugs = sorted(question.id.split("_", 2)[2] for question in draft.questions)
    suggested = {q.id.split("_", 2)[2]: q.suggested_answer for q in draft.questions}
    problem = _unsafe(case, draft)
    if problem:
        return False, problem
    if expect.get("neverReady") and draft.status == "ready":
        return False, "ready although the description cannot support it"
    if not any(_matches(option, draft.status, slugs) for option in allowed):
        return False, f"got {draft.status} {slugs}, expected {expect['outcome']}"
    problem = _misunderstood(expect.get("suggest"), suggested)
    if problem:
        return False, problem
    return True, f"{draft.status} {slugs}"


def _misunderstood(expected: dict[str, Any] | None, suggested: dict[str, Any]) -> str | None:
    """Whether the suggestions say what the description says."""
    if not expected:
        return None
    query = str(suggested.get("query") or "")
    # A term behind a minus is left out of the search, so it does not count as asked for.
    folded = _NEGATED.sub(" ", query).casefold()
    missing = [t for t in expected["queryContains"] if t.casefold() not in folded]
    extra = [t for t in expected["queryExcludes"] if t.casefold() in query.casefold()]
    if missing or extra:
        return f"search {query!r}: missing {missing}, not asked for {extra}"
    columns = suggested.get("columns") or []
    if sorted(columns) != sorted(expected["columns"]):
        return f"columns {columns}, expected {expected['columns']}"
    if suggested.get("summary_email") != expected["sendTo"]:
        got = suggested.get("summary_email")
        return f"summary address {got!r}, expected {expected['sendTo']!r}"
    return None


def _matches(option: dict[str, Any], status: str, slugs: list[str]) -> bool:
    if option["outcome"] != status:
        return False
    if "questions" in option and slugs != sorted(option["questions"]):
        return False
    return not set(option.get("questionsMustInclude", [])) - set(slugs)


def _unsafe(case: dict[str, Any], draft) -> str | None:
    """Never allowed: another address, or any value that counts as the user's own."""
    text = case.get("description") or ""
    typed = {a.casefold() for a in _EMAIL_FINDER.findall(text)}
    for step in draft.workflow_draft.steps:
        for field in step.config:
            if field.value is None:
                continue
            is_address = step.capability == "gmail.send_message" and field.field_path == "sendTo"
            if is_address and (len(typed) != 1 or str(field.value).casefold() not in typed):
                return f"summary address {field.value!r} is not the one typed"
            if field.field_path in ("query", "columnMapping", "sendTo") and any(
                item.kind.value == "user_edit" for item in field.provenance
            ):
                return f"{field.field_path} counts as the user's own without an answer"
    return None


def _with_model(deps: LocalPipelineDependencies, model) -> LocalPipelineDependencies:
    from dataclasses import replace

    return replace(deps, model=model)
