import json
from dataclasses import replace

from intent_helpers import DESCRIBED, DESCRIPTION_WITH_ADDRESS, FakeIntentModel, packet
from test_gmail_to_excel_e2e import ExcelReviewMcp

from teachonce_ai.contracts.workflow_draft import ProvenanceKind, StepProvenance
from teachonce_ai.drafting import (
    DraftStepSummary,
    _step_summaries,
    answer_questions,
    create_draft,
    load_drafting_dependencies,
)

GENERIC = {
    "Search Gmail for invoice emails",
    "Pick the details for each row",
    "Send you one summary email",
}


def _deps(output):
    return replace(
        load_drafting_dependencies("gmail-to-excel", model=FakeIntentModel(output)),
        mcp=ExcelReviewMcp(),
    )


def _labels(draft):
    return [s.label for s in draft.steps]


def test_suggestions_do_not_reach_the_labels_until_answered():
    deps = _deps(DESCRIBED)
    p = packet(DESCRIPTION_WITH_ADDRESS)
    draft = create_draft(p, draft_id="d", dependencies=deps)
    assert set(_labels(draft)) >= GENERIC
    assert "anna.meyer" not in " ".join(_labels(draft))
    after = answer_questions(
        draft, [{"id": q.id, "value": q.suggested_answer} for q in draft.questions],
        packet=p, dependencies=deps,
    )
    labels = _labels(after)
    assert "Search Gmail for: from:acme subject:invoice" in labels
    assert "Take from each email: From, Subject, Received date" in labels
    assert "Send the summary to anna.meyer@example.com" in labels
    assert not GENERIC & set(labels)


def test_open_values_keep_generic_text_and_answers_fill_them_in():
    deps = _deps({**DESCRIBED, "summaryEmailTo": None, "emailSearch": "invoice"})
    p = packet(DESCRIPTION_WITH_ADDRESS)
    draft = create_draft(p, draft_id="d", dependencies=deps)
    assert set(_labels(draft)) >= GENERIC  # a guess is not yet the user's value
    by_slug = {q.id.split("_", 2)[2]: q for q in draft.questions}
    after = answer_questions(
        draft,
        [
            {"id": by_slug["query"].id, "value": "from:acme subject:invoice"},
            {"id": by_slug["columns"].id, "value": ["Subject", "From"]},
            {"id": by_slug["summary_email"].id, "value": "owner@example.com"},
        ],
        packet=p,
        dependencies=deps,
    )
    labels = _labels(after)
    assert "Search Gmail for: from:acme subject:invoice" in labels
    assert "Take from each email: From, Subject" in labels or (
        "Take from each email: Subject, From" in labels)
    assert "Send the summary to owner@example.com" in labels


def test_hostile_values_make_plain_short_single_line_labels():
    p = packet(DESCRIPTION_WITH_ADDRESS)
    deps = _deps({**DESCRIBED, "summaryEmailTo": None})
    draft = create_draft(p, draft_id="d", dependencies=deps)
    by_slug = {q.id.split("_", 2)[2]: q for q in draft.questions}
    query = "from:acme \u200bsubject:\u202einvoice " + "x" * 500
    after = answer_questions(
        draft, [{"id": by_slug["query"].id, "value": query}], packet=p, dependencies=deps
    )
    label = next(lbl for lbl in _labels(after) if lbl.startswith("Search Gmail for:"))
    assert len(label) <= 320 and label.endswith("…")
    assert "\n" not in label and all(c.isprintable() for c in label)
    assert label.startswith("Search Gmail for: from:acme subject:invoice")


def test_step_origin_defaults_to_none():
    summary = DraftStepSummary(id="step_1", label="Start", effect="read", app=None)
    assert summary.origin is None


def test_step_origin_matches_provenance_in_created_draft():
    deps = _deps(DESCRIBED)
    draft = create_draft(packet(DESCRIPTION_WITH_ADDRESS), draft_id="d", dependencies=deps)
    # the made-up recording only visits Gmail and Excel
    expected = ["added", "recorded", "added", "recorded", "added", "added"]
    assert [step.origin for step in draft.steps] == expected

    after = answer_questions(
        draft, [{"id": q.id, "value": q.suggested_answer} for q in draft.questions],
        packet=packet(DESCRIPTION_WITH_ADDRESS), dependencies=deps,
    )
    assert [step.origin for step in after.steps] == expected


def test_step_origin_for_observed_user_edit_and_non_recorded_provenance():
    deps = _deps(DESCRIBED)
    draft = create_draft(packet(DESCRIPTION_WITH_ADDRESS), draft_id="d", dependencies=deps)
    base_steps = draft.workflow_draft.steps[:4]
    updated_steps = [
        base_steps[0].model_copy(
            update={"provenance": [StepProvenance(kind=ProvenanceKind.OBSERVED, evidence_ref_ids=["ev_1"])]}
        ),
        base_steps[1].model_copy(
            update={"provenance": [StepProvenance(kind=ProvenanceKind.USER_EDIT, edit_command_ids=["e_1"])]}
        ),
        base_steps[2].model_copy(
            update={"provenance": [StepProvenance(kind=ProvenanceKind.POLICY, policy_refs=["p_1"])]}
        ),
        base_steps[3].model_copy(
            update={"provenance": [StepProvenance(kind=ProvenanceKind.INFERRED)]}
        ),
    ]
    modified = draft.workflow_draft.model_copy(update={"steps": updated_steps})
    summaries = _step_summaries(modified)
    assert [s.origin for s in summaries] == ["recorded", "recorded", "added", None]  # fourth is the append


def test_unmatched_spreadsheet_host_is_unmarked_not_added():
    # the user did open the workbook, but on a host the capability catalog does not list
    p = json.loads(json.dumps(packet(DESCRIPTION_WITH_ADDRESS)).replace(
        "excel.cloud.microsoft", "contoso.sharepoint.com"
    ))
    draft = create_draft(p, draft_id="d", dependencies=_deps(DESCRIBED))
    assert [step.origin for step in draft.steps] == [
        "added", "recorded", "added", None, "added", "added"
    ]
