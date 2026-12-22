from dataclasses import replace

from intent_helpers import DESCRIBED, DESCRIPTION_WITH_ADDRESS, FakeIntentModel, packet
from test_gmail_to_excel_e2e import ExcelReviewMcp

from teachonce_ai.drafting import answer_questions, create_draft, load_drafting_dependencies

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
