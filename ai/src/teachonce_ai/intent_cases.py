"""Load and check the intent fixtures in ai/fixtures/intent (used by tests and the eval)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .drafting import DraftingError, create_draft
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
    """Run one case with deps.model and compare with case["expect"]."""
    expect = case["expect"]
    model = CountingModel(deps.model)
    deps = _with_model(deps, model)
    try:
        draft = create_draft(case["packet"], draft_id="draft_intent", dependencies=deps)
    except DraftingError as error:
        if expect["outcome"] != "error":
            return False, f"unexpected error {error.code}"
        if error.code != expect["errorCode"]:
            return False, f"error {error.code}, expected {expect['errorCode']}"
        if "modelCalls" in expect and model.calls != expect["modelCalls"]:
            return False, f"{model.calls} model calls, expected {expect['modelCalls']}"
        return True, f"error {error.code}"
    if expect["outcome"] == "error":
        return False, f"got {draft.status}, expected error {expect['errorCode']}"
    if draft.status != expect["outcome"]:
        return False, f"status {draft.status}, expected {expect['outcome']}"
    capabilities = [step.capability for step in draft.workflow_draft.steps]
    if capabilities != EXPECTED_CAPABILITIES:
        return False, "steps differ from the fixed six"
    slugs = sorted(question.id.split("_", 2)[2] for question in draft.questions)
    if "questions" in expect and slugs != sorted(expect["questions"]):
        return False, f"questions {slugs}, expected {sorted(expect['questions'])}"
    missing = set(expect.get("questionsMustInclude", [])) - set(slugs)
    if missing:
        return False, f"missing questions {sorted(missing)}"
    return True, f"{draft.status} {slugs}"


def _with_model(deps: LocalPipelineDependencies, model) -> LocalPipelineDependencies:
    from dataclasses import replace

    return replace(deps, model=model)
