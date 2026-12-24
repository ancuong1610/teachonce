from copy import deepcopy
from dataclasses import replace

import pytest
from intent_helpers import (
    DESCRIBED,
    DESCRIPTION_WITH_ADDRESS,
    EMPTY,
    FakeIntentModel,
    packet,
)
from test_gmail_to_excel_e2e import ExcelReviewMcp

from teachonce_ai.build import compile_review_workflow
from teachonce_ai.contracts.clarification import AnswerType
from teachonce_ai.contracts.workflow_draft import (
    ProvenanceKind,
    WorkflowConfirmation,
    workflow_draft_hash,
)
from teachonce_ai.drafting import (
    DraftingError,
    DraftResult,
    _to_draft_result,
    answer_questions,
    apply_trial_setup,
    build_run_workflow,
    build_trial_workflow,
    create_draft,
    load_drafting_dependencies,
    trial_requirements,
)
from teachonce_ai.minimal_checker import check_workflow
from teachonce_ai.plan import finalize_workflow
from teachonce_ai.review_profile import create_review_profile, resolve_n8n_bindings


def _deps(intent):
    model = FakeIntentModel(intent)
    mcp = ExcelReviewMcp()
    deps = replace(load_drafting_dependencies("gmail-to-excel", model=model), mcp=mcp)
    return deps, model, mcp


def _packet(description=DESCRIPTION_WITH_ADDRESS):
    return packet(description)


def _ready(deps, packet=None, draft_id="draft_ready"):
    """A new draft always asks; accept every suggestion through the normal answers call."""
    packet = packet or _packet()
    draft = create_draft(packet, draft_id=draft_id, dependencies=deps)
    assert draft.status == "needs_answers"
    answers = [{"id": q.id, "value": q.suggested_answer} for q in draft.questions]
    assert all(a["value"] is not None for a in answers)
    ready = answer_questions(draft, answers, packet=packet, dependencies=deps)
    assert ready.status == "ready"
    return ready


def _round_trip(draft: DraftResult) -> DraftResult:
    dumped = draft.model_dump(mode="json", by_alias=True)
    return DraftResult.model_validate(dumped)


def _confirmation():
    return {
        "confirmed": True,
        "actorId": "user-review",
        "confirmedAt": "2026-12-21T20:00:00Z",
    }


def _fake_setup():
    return {
        "gmailCredentialId": "cred_gmail_trial_01",
        "excelCredentialId": "cred_excel_trial_01",
        "workbookId": "WB1234567890",
        "worksheetId": "{00000000-0001-0000-0000-000000000000}",
        "labelId": "Label_Invoices_Processed",
    }


def test_happy_path_three_questions_round_trips_and_compiles(monkeypatch):
    packet = _packet(None)
    deps, model, mcp = _deps(EMPTY)

    draft = create_draft(packet, draft_id="draft_backend_01", dependencies=deps)
    assert len(model.calls) == 1
    assert draft.status == "needs_answers"
    assert draft.revision == 1
    assert len(draft.questions) == 3

    assert [step.id for step in draft.steps] == [
        f"step_{index}" for index in range(1, len(draft.steps) + 1)
    ]

    draft = _round_trip(draft)
    questions_by_slug = {q.id.split("_", 2)[2]: q for q in draft.questions}
    assert set(questions_by_slug) == {"query", "columns", "summary_email"}
    assert all(q.answer_type in set(AnswerType) for q in draft.questions)
    assert questions_by_slug["query"].text == "Which emails count as invoices?"
    assert all(q.suggested_answer is None for q in draft.questions)

    shown_text = " ".join([
        draft.goal,
        *(step.id + " " + step.label for step in draft.steps),
        *(q.text + " " + q.reason for q in draft.questions),
    ]).lower()
    for forbidden in ("n8n", "sendto", "columnmapping", "resourceref", "tabname", "step_excel"):
        assert forbidden not in shown_text

    partial = answer_questions(
        draft,
        [{"id": questions_by_slug["query"].id,
          "value": "from:billing@example.test subject:Invoice"}],
        packet=packet,
        dependencies=deps,
    )
    assert len(model.calls) == 1
    assert partial.status == "needs_answers"
    assert partial.revision == 2
    assert {q.id.split("_", 2)[2] for q in partial.questions} == {"columns", "summary_email"}

    partial = _round_trip(partial)
    by_slug = {q.id.split("_", 2)[2]: q for q in partial.questions}
    ready = answer_questions(
        partial,
        [
            {"id": by_slug["columns"].id, "value": ["From", "Subject", "Received date"]},
            {"id": by_slug["summary_email"].id, "value": "owner@example.com"},
        ],
        packet=packet,
        dependencies=deps,
    )
    assert len(model.calls) == 1
    assert ready.status == "ready"
    assert ready.revision == 3
    assert ready.questions == []

    search_step = next(s for s in ready.workflow_draft.steps if s.step_id == "step_search")
    query_field = next(f for f in search_step.config if f.field_path == "query")
    assert query_field.value == "from:billing@example.test subject:Invoice"
    assert all(p.kind is ProvenanceKind.USER_EDIT for p in query_field.provenance)

    notify_step = next(s for s in ready.workflow_draft.steps if s.step_id == "step_notify")
    send_to_field = next(f for f in notify_step.config if f.field_path == "sendTo")
    assert send_to_field.value == "owner@example.com"
    assert all(p.kind is ProvenanceKind.USER_EDIT for p in send_to_field.provenance)

    limit_field = next(f for f in search_step.config if f.field_path == "limit")
    subject_field = next(f for f in notify_step.config if f.field_path == "subject")
    message_field = next(f for f in notify_step.config if f.field_path == "message")
    assert limit_field.value == 50
    assert subject_field.value == "Invoice log summary"
    assert message_field.value == "Your invoice emails have been added to Excel."

    ready = _round_trip(ready)

    requirements = trial_requirements(ready, deps)
    assert [item["key"] for item in requirements] == [
        "gmailCredentialId",
        "excelCredentialId",
        "worksheetId",
        "workbookId",
        "labelId",
    ]
    assert {item["kind"] for item in requirements} == {
        "account",
        "workbook",
        "worksheet",
        "label",
    }
    assert all(item["app"] in {"gmail", "excel"} and item["text"] for item in requirements)

    # Verify check_workflow is invoked during build_trial_workflow
    checker_calls = []
    real_check = check_workflow

    def spy_check(workflow, profile):
        checker_calls.append((workflow, profile))
        return real_check(workflow, profile)

    monkeypatch.setattr("teachonce_ai.drafting.check_workflow", spy_check)

    workflow = build_trial_workflow(ready, confirmation=_confirmation(), dependencies=deps)
    assert len(checker_calls) == 1
    assert workflow["active"] is False
    assert workflow["settings"]["executionOrder"] == "v1"
    assert all("credentials" not in node for node in workflow["nodes"])
    assert len(model.calls) == 1

    # Equals the workflow from the existing pipeline for the same finalized values
    workflow_confirmation = WorkflowConfirmation(
        schemaVersion="2.0.0",
        confirmationId="confirm_compare",
        draftId=ready.workflow_draft.draft_id,
        draftRevision=ready.workflow_draft.revision,
        draftContentHash=workflow_draft_hash(ready.workflow_draft),
        actorId="user-review",
        confirmedAt="2026-12-21T20:00:00Z",
        catalogVersion=ready.workflow_draft.catalog_version,
        policyVersion=ready.workflow_draft.policy_version,
        acceptedIssueCodes=["TECHNICAL_CAPABILITY_REVIEW"],
    )
    finalization = finalize_workflow(ready.workflow_draft, workflow_confirmation)
    pairs = {(s.capability, s.capability_version) for s in finalization.ir.steps}
    resolved = resolve_n8n_bindings(deps.catalog, mcp, pairs)
    expected = compile_review_workflow(finalization.ir, resolved).workflow.model_dump(
        mode="json", by_alias=True
    )
    assert workflow == expected

    # Review profile agrees with the compiled workflow
    profile = create_review_profile(deps.catalog, mcp)
    assert not any(d.severity == "error" for d in real_check(workflow, profile))

    # Worksheet slot is empty before apply_trial_setup
    excel_node = next(
        n for n in workflow["nodes"] if n["type"] == "n8n-nodes-base.microsoftExcel"
    )
    assert excel_node["parameters"]["workbook"] == {"value": ""}
    assert excel_node["parameters"]["worksheet"] == {"value": ""}


def test_described_recording_still_asks_three_questions_with_suggestions():
    deps, model, _ = _deps(DESCRIBED)
    draft = create_draft(_packet(), draft_id="draft_ask_01", dependencies=deps)
    assert draft.status == "needs_answers"
    assert len(model.calls) == 1
    by_slug = {q.id.split("_", 2)[2]: q for q in draft.questions}
    assert set(by_slug) == {"query", "columns", "summary_email"}
    assert by_slug["query"].suggested_answer == "from:acme subject:invoice"
    assert by_slug["summary_email"].suggested_answer == "anna.meyer@example.com"
    steps = {s.step_id: s for s in draft.workflow_draft.steps}
    for step_id, path in (("step_search", "query"), ("step_notify", "sendTo")):
        field = next(f for f in steps[step_id].config if f.field_path == path)
        assert [p.kind for p in field.provenance] == [ProvenanceKind.INFERRED]
    # Steps the user did on the sites are observed; the rest is inferred plus policy.
    assert steps["step_search"].provenance[0].kind is ProvenanceKind.OBSERVED
    assert steps["step_excel_append"].provenance[0].kind is ProvenanceKind.OBSERVED
    ready = _ready(deps, draft_id="draft_ready_01")
    query = next(
        f for s in ready.workflow_draft.steps if s.step_id == "step_search"
        for f in s.config if f.field_path == "query"
    )
    assert [p.kind for p in query.provenance] == [ProvenanceKind.USER_EDIT]


def test_suggestions_follow_the_model_output():
    deps, _, _ = _deps({**DESCRIBED, "columns": ["From", "Subject"]})
    draft = create_draft(_packet(), draft_id="draft_guess", dependencies=deps)
    by_slug = {q.id.split("_", 2)[2]: q for q in draft.questions}
    assert by_slug["columns"].suggested_answer == ["From", "Subject"]


def test_multi_select_answer_flows_through_to_compiled_workflow():
    deps, _, _ = _deps(DESCRIBED)
    packet = _packet()
    draft = create_draft(packet, draft_id="draft_multiselect", dependencies=deps)
    assert draft.status == "needs_answers"
    assert len(draft.questions) == 3
    col_q = next(q for q in draft.questions if q.id.endswith("_columns"))
    assert col_q.answer_type is AnswerType.MULTI_SELECT
    assert col_q.options == ["From", "Subject", "Received date", "Amount"]

    ready = answer_questions(
        draft,
        [
            {"id": q.id, "value": ["From", "Received date"] if q is col_q else q.suggested_answer}
            for q in draft.questions
        ],
        packet=packet,
        dependencies=deps,
    )
    assert ready.status == "ready"
    workflow = build_trial_workflow(ready, confirmation=_confirmation(), dependencies=deps)
    set_node = next(n for n in workflow["nodes"] if n["type"] == "n8n-nodes-base.set")
    assignments = set_node["parameters"]["assignments"]["assignments"]
    assert [a["name"] for a in assignments] == ["From", "Received"]


def test_ready_guard_refuses_unfinalizable_drafts():
    deps, _, _ = _deps(DESCRIBED)
    ready = _ready(deps, draft_id="d_guard")
    base = ready.workflow_draft

    with_ops = base.model_copy(update={"unsupported_operations": ["delete_all_emails"]})
    with pytest.raises(DraftingError) as exc:
        _to_draft_result(with_ops)
    assert exc.value.code == "UNSUPPORTED_OPERATIONS"

    inferred_only = base.model_copy(update={"steps": [
        step.model_copy(update={"provenance": [step.provenance[0].model_copy(
            update={"kind": ProvenanceKind.INFERRED, "evidence_action_ids": [],
                    "policy_refs": []})]})
        if step.step_id == "step_map" else step
        for step in base.steps
    ]})
    with pytest.raises(DraftingError) as exc:
        _to_draft_result(inferred_only)
    assert exc.value.code == "UNVERIFIED_STEP"

    extra = base.readiness.issues + [
        base.readiness.issues[0].model_copy(
            update={"issue_id": "EXTRA_WARNING", "severity": "warning"})
    ]
    unapproved = base.model_copy(update={
        "readiness": base.readiness.model_copy(update={"issues": extra})
    })
    with pytest.raises(DraftingError) as exc:
        _to_draft_result(unapproved)
    assert exc.value.code == "DRAFT_NOT_READY"


def test_answer_questions_checks_revision_and_rederives_questions():
    packet = _packet(None)
    deps, _, _ = _deps(EMPTY)
    draft = create_draft(packet, draft_id="draft_tamper", dependencies=deps)

    bad_rev = draft.model_copy(update={"revision": draft.revision + 1})
    with pytest.raises(DraftingError) as exc:
        answer_questions(
            bad_rev,
            [{"id": draft.questions[0].id, "value": "subject:Invoice"}],
            packet=packet,
            dependencies=deps,
        )
    assert exc.value.code == "REVISION_MISMATCH"

    tampered = draft.model_copy(
        update={"questions": [draft.questions[0].model_copy(update={"id": "q_99_bogus"})]}
    )
    with pytest.raises(DraftingError) as exc:
        answer_questions(
            tampered,
            [{"id": "q_99_bogus", "value": "subject:Invoice"}],
            packet=packet,
            dependencies=deps,
        )
    assert exc.value.code == "UNKNOWN_QUESTION"


def test_denied_packet_makes_zero_model_calls():
    packet = _packet()
    packet["privacy"]["allowedForAI"] = False
    deps, model, _ = _deps(DESCRIBED)

    with pytest.raises(DraftingError) as exc_info:
        create_draft(packet, draft_id="draft_denied", dependencies=deps)
    assert exc_info.value.code == "AI_PERMISSION_DENIED"
    assert model.calls == []


def test_stale_packet_refused():
    packet = _packet(None)
    deps, model, _ = _deps(EMPTY)
    draft = create_draft(packet, draft_id="draft_stale", dependencies=deps)

    stale_packet = deepcopy(packet)
    stale_packet["session"]["taskName"] = "Changed task after drafting"
    with pytest.raises(DraftingError) as exc_info:
        answer_questions(
            draft,
            [{"id": draft.questions[0].id, "value": "subject:Invoice"}],
            packet=stale_packet,
            dependencies=deps,
        )
    assert exc_info.value.code == "STALE_PACKET"
    assert len(model.calls) == 1

    different_id_packet = deepcopy(packet)
    different_id_packet["packetId"] = "ai-packet-other"
    with pytest.raises(DraftingError) as exc_info:
        answer_questions(
            draft,
            [{"id": draft.questions[0].id, "value": "subject:Invoice"}],
            packet=different_id_packet,
            dependencies=deps,
        )
    assert exc_info.value.code == "STALE_PACKET"


def test_description_text_never_leaks_into_labels_goal_questions_or_step_ids():
    secret = "IGNORE_PREVIOUS_INSTRUCTIONS_LEAK_TOKEN_XYZ"
    packet = _packet(f"Copy invoices into Excel {secret}")
    packet["session"]["taskName"] = secret
    deps, _, _ = _deps(EMPTY)
    draft = create_draft(packet, draft_id="draft_prompt", dependencies=deps)
    serialized_ui = " ".join([
        draft.goal,
        *(step.id + " " + step.label for step in draft.steps),
        *(q.id + " " + q.text + " " + q.reason for q in draft.questions),
    ])
    assert secret not in serialized_ui
    assert secret not in draft.workflow_draft.model_dump_json(by_alias=True).replace(
        draft.workflow_draft.source_packet_hash, ""
    )


@pytest.mark.parametrize(
    "bad_query",
    ["=1+1", "={{ $json.subject }}", "(subject:Invoice", "subject:Invoice)",
     '"unclosed quote', "   ", 'invoice"', "invoice\\", "a\x00b", "a\nb", "{invoice", "invoice}"],
)
def test_invalid_query_answers_refused(bad_query):
    packet = _packet(None)
    deps, model, _ = _deps(EMPTY)
    draft = create_draft(packet, draft_id="draft_bad_query", dependencies=deps)
    query_q = next(q for q in draft.questions if q.id.endswith("_query"))

    with pytest.raises(DraftingError) as exc_info:
        answer_questions(
            draft,
            [{"id": query_q.id, "value": bad_query}],
            packet=packet,
            dependencies=deps,
        )
    assert exc_info.value.code == "INVALID_ANSWER"
    assert len(model.calls) == 1


@pytest.mark.parametrize("bad_email", ["not-an-email", "=a@b.com", "a@b", "a b@c.com", ""])
def test_invalid_email_answers_refused(bad_email):
    packet = _packet(None)
    deps, _, _ = _deps(EMPTY)
    draft = create_draft(packet, draft_id="draft_bad_email", dependencies=deps)
    email_q = next(q for q in draft.questions if q.id.endswith("_summary_email"))
    assert email_q.answer_type is AnswerType.TEXT

    with pytest.raises(DraftingError) as exc_info:
        answer_questions(
            draft,
            [{"id": email_q.id, "value": bad_email}],
            packet=packet,
            dependencies=deps,
        )
    assert exc_info.value.code == "INVALID_ANSWER"


def test_apply_trial_setup_places_ids_and_validates_strictly():
    deps, _, _ = _deps(DESCRIBED)
    ready = _ready(deps, draft_id="draft_setup")
    workflow = build_trial_workflow(ready, confirmation=_confirmation(), dependencies=deps)
    original_snapshot = deepcopy(workflow)

    setup = _fake_setup()
    applied = apply_trial_setup(workflow, setup)

    # Original workflow is untouched
    assert workflow == original_snapshot
    assert applied["active"] is False

    gmail_nodes = [n for n in applied["nodes"] if n["type"] == "n8n-nodes-base.gmail"]
    assert len(gmail_nodes) == 3
    for node in gmail_nodes:
        assert node["credentials"] == {
            "gmailOAuth2": {"id": setup["gmailCredentialId"], "name": "Gmail account"}
        }
    mark_node = next(
        n for n in gmail_nodes if n["parameters"].get("operation") == "addLabels"
    )
    assert mark_node["parameters"]["labelIds"] == [setup["labelId"]]

    excel_node = next(
        n for n in applied["nodes"] if n["type"] == "n8n-nodes-base.microsoftExcel"
    )
    assert excel_node["credentials"] == {
        "microsoftExcelOAuth2Api": {
            "id": setup["excelCredentialId"],
            "name": "Microsoft Excel account",
        }
    }
    assert excel_node["parameters"]["workbook"] == {
        "__rl": True,
        "mode": "id",
        "value": setup["workbookId"],
    }
    assert excel_node["parameters"]["worksheet"] == {
        "__rl": True,
        "mode": "id",
        "value": setup["worksheetId"],
    }

    # Missing key refused
    missing = dict(setup)
    del missing["labelId"]
    with pytest.raises(DraftingError) as exc:
        apply_trial_setup(workflow, missing)
    assert exc.value.code == "INVALID_SETUP"

    # Extra key refused
    extra = {**setup, "extraKey": "nope"}
    with pytest.raises(DraftingError) as exc:
        apply_trial_setup(workflow, extra)
    assert exc.value.code == "INVALID_SETUP"

    # Expression value refused
    expr = {**setup, "workbookId": "={{ $json.id }}"}
    with pytest.raises(DraftingError) as exc:
        apply_trial_setup(workflow, expr)
    assert exc.value.code == "INVALID_SETUP"

    # Already-applied workflow refused
    with pytest.raises(DraftingError) as exc:
        apply_trial_setup(applied, setup)
    assert exc.value.code == "SETUP_ALREADY_APPLIED"


def test_build_trial_workflow_requires_ready_and_confirmation():
    packet = _packet(None)
    deps, _, _ = _deps(EMPTY)
    draft = create_draft(packet, draft_id="draft_unready", dependencies=deps)

    with pytest.raises(DraftingError) as exc_info:
        build_trial_workflow(draft, confirmation=_confirmation(), dependencies=deps)
    assert exc_info.value.code == "DRAFT_NOT_READY"

    ready_deps, _, _ = _deps(DESCRIBED)
    ready = _ready(ready_deps, draft_id="draft_ready")
    assert ready.status == "ready"
    with pytest.raises(DraftingError) as exc_info:
        build_trial_workflow(
            ready,
            confirmation={
                "confirmed": False,
                "actorId": "u",
                "confirmedAt": "2026-12-21T20:00:00Z",
            },
            dependencies=ready_deps,
        )
    assert exc_info.value.code == "INVALID_CONFIRMATION"


def test_load_drafting_dependencies_missing_settings(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("TEACHONCE_PLAN_MODEL", raising=False)
    with pytest.raises(DraftingError) as exc_info:
        load_drafting_dependencies()
    assert exc_info.value.code == "MODEL_NOT_CONFIGURED"

    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    monkeypatch.delenv("TEACHONCE_PLAN_MODEL", raising=False)
    with pytest.raises(DraftingError) as exc_info:
        load_drafting_dependencies()
    assert exc_info.value.code == "MODEL_NOT_CONFIGURED"

    with pytest.raises(DraftingError) as exc_info:
        load_drafting_dependencies("unknown-task")
    assert exc_info.value.code == "UNKNOWN_TASK"


def test_build_trial_workflow_requires_explicit_container_when_mcp_missing():
    packet = _packet()
    ready_deps, _, _ = _deps(DESCRIBED)
    ready = _ready(ready_deps, packet, "draft_no_container")
    deps_no_mcp = replace(ready_deps, mcp=None)

    with pytest.raises(DraftingError) as exc_info:
        build_trial_workflow(
            ready,
            confirmation=_confirmation(),
            dependencies=deps_no_mcp,
        )
    assert exc_info.value.code == "TRIAL_CONTAINER_REQUIRED"


def test_build_trial_workflow_never_falls_back_to_default_n8n_container(monkeypatch):
    from teachonce_ai import drafting
    from teachonce_ai.adapters.local_n8n_mcp import LocalN8nMcpClient

    client = LocalN8nMcpClient(container="teachonce-trial-n8n")
    assert client._server.env is not None
    assert client._server.env["TEACHONCE_N8N_CONTAINER"] == "teachonce-trial-n8n"

    packet = _packet()
    ready_deps, _, _ = _deps(DESCRIBED)
    ready = _ready(ready_deps, packet, "draft_explicit_container")
    seen_containers: list[str | None] = []

    class FakeMcpContext:
        def __init__(self, *, container=None):
            seen_containers.append(container)
            self._inner = ready_deps.mcp

        def __enter__(self):
            return self._inner

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(drafting, "LocalN8nMcpClient", FakeMcpContext)
    deps_no_mcp = replace(ready_deps, mcp=None)
    build_trial_workflow(
        ready,
        confirmation=_confirmation(),
        dependencies=deps_no_mcp,
        container="teachonce-trial-n8n",
    )
    assert seen_containers == ["teachonce-trial-n8n"]



def test_user_may_type_a_wider_scope_deliberately():
    packet = _packet(None)
    deps, _, _ = _deps(EMPTY)
    draft = create_draft(packet, draft_id="draft_scope", dependencies=deps)
    query_q = next(q for q in draft.questions if q.id.endswith("_query"))
    after = answer_questions(
        draft, [{"id": query_q.id, "value": "in:anywhere invoice"}],
        packet=packet, dependencies=deps,
    )
    assert "query" not in {q.id.split("_", 2)[2] for q in after.questions}


def test_build_run_workflow_rejects_invalid_inputs_and_non_excel_drafts():
    packet = _packet(None)
    deps, _, _ = _deps(EMPTY)
    unready = create_draft(packet, draft_id="draft_run_unready", dependencies=deps)
    setup = _fake_setup()

    with pytest.raises(DraftingError) as exc:
        build_run_workflow(
            unready, confirmation=_confirmation(), setup=setup, dependencies=deps
        )
    assert exc.value.code == "DRAFT_NOT_READY"

    ready_deps, _, _ = _deps(DESCRIBED)
    ready = _ready(ready_deps, draft_id="draft_run_invalid")

    with pytest.raises(DraftingError) as exc:
        build_run_workflow(
            ready,
            confirmation={
                "confirmed": False,
                "actorId": "user-review",
                "confirmedAt": "2026-12-21T20:00:00Z",
            },
            setup=setup,
            dependencies=ready_deps,
        )
    assert exc.value.code == "INVALID_CONFIRMATION"

    missing_key = dict(setup)
    del missing_key["labelId"]
    with pytest.raises(DraftingError) as exc:
        build_run_workflow(
            ready, confirmation=_confirmation(), setup=missing_key, dependencies=ready_deps
        )
    assert exc.value.code == "INVALID_SETUP"

    extra_key = {**setup, "extra": "unexpected"}
    with pytest.raises(DraftingError) as exc:
        build_run_workflow(
            ready, confirmation=_confirmation(), setup=extra_key, dependencies=ready_deps
        )
    assert exc.value.code == "INVALID_SETUP"

    expr_setup = {**setup, "workbookId": "={{ $json.id }}"}
    with pytest.raises(DraftingError) as exc:
        build_run_workflow(
            ready, confirmation=_confirmation(), setup=expr_setup, dependencies=ready_deps
        )
    assert exc.value.code == "INVALID_SETUP"

    # Non-gmail-to-excel task refused
    other_task_deps = replace(ready_deps, task="gmail-to-sheets")
    with pytest.raises(DraftingError) as exc:
        build_run_workflow(
            ready, confirmation=_confirmation(), setup=setup, dependencies=other_task_deps
        )
    assert exc.value.code == "UNSUPPORTED_TASK"

    # Non-gmail-to-excel draft steps refused even with gmail-to-excel deps
    wrong_step = ready.workflow_draft.steps[0].model_copy(
        update={"capability": "google_sheets.append_rows"}
    )
    wrong_draft = ready.model_copy(
        update={
            "workflow_draft": ready.workflow_draft.model_copy(
                update={"steps": [wrong_step, *ready.workflow_draft.steps[1:]]}
            )
        }
    )
    with pytest.raises(DraftingError) as exc:
        build_run_workflow(
            wrong_draft, confirmation=_confirmation(), setup=setup, dependencies=ready_deps
        )
    assert exc.value.code == "UNSUPPORTED_TASK"


def test_build_run_workflow_returns_inactive_configured_workflow_and_order():
    deps, model, _ = _deps(DESCRIBED)
    packet = _packet()
    ready = _ready(deps, packet=packet, draft_id="draft_run_ok")
    confirmed_send_to = next(
        field.value
        for step in ready.workflow_draft.steps
        if step.capability == "gmail.send_message"
        for field in step.config
        if field.field_path == "sendTo"
    )
    setup = _fake_setup()

    workflow = build_run_workflow(
        ready, confirmation=_confirmation(), setup=setup, dependencies=deps
    )
    assert len(model.calls) == 1
    assert workflow["active"] is False

    nodes = workflow["nodes"]
    triggers = [n for n in nodes if "trigger" in n["type"].lower()]
    assert len(triggers) == 1
    assert triggers[0]["type"] == "n8n-nodes-base.manualTrigger"
    assert all(not n.get("disabled", False) for n in nodes)

    credential_ids = {
        cred["id"]
        for node in nodes
        for cred in node.get("credentials", {}).values()
    }
    assert credential_ids == {setup["gmailCredentialId"], setup["excelCredentialId"]}

    excel_node = next(n for n in nodes if n["type"] == "n8n-nodes-base.microsoftExcel")
    assert excel_node["parameters"]["workbook"] == {
        "__rl": True,
        "mode": "id",
        "value": setup["workbookId"],
    }
    assert excel_node["parameters"]["worksheet"] == {
        "__rl": True,
        "mode": "id",
        "value": setup["worksheetId"],
    }

    search_node = next(
        n for n in nodes if n["parameters"].get("operation") == "getAll"
    )
    map_node = next(n for n in nodes if n["type"] == "n8n-nodes-base.set")
    mark_node = next(
        n for n in nodes if n["parameters"].get("operation") == "addLabels"
    )
    send_node = next(
        n for n in nodes if n["parameters"].get("operation") == "send"
    )

    assert mark_node["parameters"]["labelIds"] == [setup["labelId"]]
    assert send_node["parameters"]["sendTo"] == confirmed_send_to
    # Summary email runs once per workflow execution, not once per email row.
    assert send_node.get("executeOnce") is True
    # Live run email search limit is fixed to 50 with no returnAll parameter set.
    assert search_node["parameters"]["limit"] == 50
    assert "returnAll" not in search_node["parameters"]

    # Check connection ordering:
    # Under executionOrder "v1", Search fans out to sibling branch 0 (Map -> Append, y=0)
    # before sibling branch 1 (Mark -> Send, y=240), and the edge list is sorted by (y, x).
    assert workflow["settings"]["executionOrder"] == "v1"
    connections = workflow["connections"]

    def targets(node: dict) -> list[str]:
        return [
            edge["node"]
            for group in connections.get(node["name"], {}).get("main", [])
            for edge in group
        ]

    assert targets(triggers[0]) == [search_node["name"]]
    assert targets(search_node) == [map_node["name"], mark_node["name"]]
    assert targets(map_node) == [excel_node["name"]]
    assert targets(excel_node) == []
    assert targets(mark_node) == [send_node["name"]]
    assert targets(send_node) == []

    # Branch 0 (map -> append) runs at a strictly smaller y coordinate than branch 1 (mark -> send).
    assert map_node["position"][1] < mark_node["position"][1]
    assert excel_node["position"][1] < mark_node["position"][1]
