from copy import deepcopy
from dataclasses import replace

import pytest
from test_gmail_to_excel_e2e import (
    PLAN_RESPONSE,
    DeterministicExcelModel,
    ExcelReviewMcp,
)
from test_gmail_to_sheets_e2e import load_fixture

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
    answer_questions,
    apply_trial_setup,
    build_trial_workflow,
    create_draft,
    load_drafting_dependencies,
    trial_requirements,
)
from teachonce_ai.minimal_checker import check_workflow
from teachonce_ai.plan import finalize_workflow
from teachonce_ai.review_profile import create_review_profile, resolve_n8n_bindings


def _deps(plan_response):
    model = DeterministicExcelModel(plan_response)
    mcp = ExcelReviewMcp()
    deps = replace(load_drafting_dependencies("gmail-to-excel", model=model), mcp=mcp)
    return deps, model, mcp


def _packet():
    return load_fixture("gmail-to-excel-e2e-interaction-packet.json")


def _two_question_plan():
    plan = deepcopy(PLAN_RESPONSE)
    for step in plan["steps"]:
        if step["stepId"] == "step_search":
            for field in step["config"]:
                if field["fieldPath"] == "query":
                    field["value"] = None
                    field["provenance"] = [{"kind": "inferred"}]
        if step["stepId"] == "step_notify":
            for field in step["config"]:
                if field["fieldPath"] == "sendTo":
                    field["value"] = None
                    field["provenance"] = [{"kind": "inferred"}]
    plan["readiness"] = {
        "status": "draft_valid",
        "issues": [
            {
                "issueId": "TECHNICAL_CAPABILITY_REVIEW",
                "severity": "blocking",
                "message": "Review inferred steps.",
            },
            {
                "issueId": "MISSING_QUERY",
                "severity": "blocking",
                "message": "Missing query.",
                "stepId": "step_search",
                "fieldPath": "query",
            },
            {
                "issueId": "MISSING_SEND_TO",
                "severity": "blocking",
                "message": "Missing recipient.",
                "stepId": "step_notify",
                "fieldPath": "sendTo",
            },
        ],
    }
    return plan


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


def test_happy_path_two_questions_round_trips_and_compiles(monkeypatch):
    packet = _packet()
    deps, model, mcp = _deps(_two_question_plan())

    draft = create_draft(packet, draft_id="draft_backend_01", dependencies=deps)
    assert len(model.calls) == 1
    assert draft.status == "needs_answers"
    assert draft.revision == 1
    assert len(draft.questions) == 2

    # Public step ids are step_<sequence>, never the model's stepId
    assert [step.id for step in draft.steps] == [
        f"step_{index}" for index in range(1, len(draft.steps) + 1)
    ]

    # Round-trip before answering
    draft = _round_trip(draft)
    questions_by_slug = {q.id.split("_", 2)[2]: q for q in draft.questions}
    assert set(questions_by_slug) == {"query", "summary_email"}
    assert all(q.answer_type in set(AnswerType) for q in draft.questions)
    assert questions_by_slug["query"].answer_type is AnswerType.TEXT
    assert questions_by_slug["summary_email"].answer_type is AnswerType.TEXT
    assert questions_by_slug["query"].text == "Which emails count as invoices?"
    assert (
        questions_by_slug["summary_email"].text
        == "Which email address should receive the summary?"
    )
    assert questions_by_slug["query"].suggested_answer is None
    assert questions_by_slug["summary_email"].suggested_answer is None

    # No n8n words or field names in goal, labels, step ids, or questions
    shown_text = " ".join([
        draft.goal,
        *(step.id + " " + step.label for step in draft.steps),
        *(q.text + " " + q.reason for q in draft.questions),
    ]).lower()
    for forbidden in ("n8n", "sendto", "columnmapping", "resourceref", "tabname", "step_excel"):
        assert forbidden not in shown_text

    # Partial answer stays needs_answers and never calls model
    partial = answer_questions(
        draft,
        [
            {
                "id": questions_by_slug["query"].id,
                "value": "from:billing@example.test subject:Invoice",
            }
        ],
        packet=packet,
        dependencies=deps,
    )
    assert len(model.calls) == 1
    assert partial.status == "needs_answers"
    assert partial.revision == 2
    assert len(partial.questions) == 1
    assert partial.questions[0].id.endswith("_summary_email")

    partial = _round_trip(partial)
    ready = answer_questions(
        partial,
        [{"id": partial.questions[0].id, "value": "owner@example.com"}],
        packet=packet,
        dependencies=deps,
    )
    assert len(model.calls) == 1
    assert ready.status == "ready"
    assert ready.revision == 3
    assert ready.questions == []

    # Check user_edit provenance on answered fields
    search_step = next(s for s in ready.workflow_draft.steps if s.step_id == "step_search")
    query_field = next(f for f in search_step.config if f.field_path == "query")
    assert query_field.value == "from:billing@example.test subject:Invoice"
    assert all(p.kind is ProvenanceKind.USER_EDIT for p in query_field.provenance)

    notify_step = next(s for s in ready.workflow_draft.steps if s.step_id == "step_notify")
    send_to_field = next(f for f in notify_step.config if f.field_path == "sendTo")
    assert send_to_field.value == "owner@example.com"
    assert all(p.kind is ProvenanceKind.USER_EDIT for p in send_to_field.provenance)

    # Fixed texts come from our table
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


def test_fixed_texts_overwrite_model_output():
    secret_prompt = "MODEL_INJECTED_TEXT_SHOULD_BE_OVERWRITTEN"
    plan = deepcopy(PLAN_RESPONSE)
    for step in plan["steps"]:
        if step["stepId"] == "step_search":
            for field in step["config"]:
                if field["fieldPath"] == "limit":
                    field["value"] = 999
                    field["provenance"] = [{"kind": "inferred"}]
        if step["stepId"] == "step_notify":
            for field in step["config"]:
                if field["fieldPath"] == "subject":
                    field["value"] = secret_prompt
                    field["provenance"] = [{"kind": "inferred"}]
                if field["fieldPath"] == "message":
                    field["value"] = secret_prompt
                    field["provenance"] = [
                        {"kind": "observed", "evidenceActionIds": ["action_gmail_notify"]}
                    ]

    deps, _, _ = _deps(plan)
    draft = create_draft(_packet(), draft_id="draft_fixed", dependencies=deps)
    assert draft.status == "ready"
    assert draft.questions == []
    search_step = next(s for s in draft.workflow_draft.steps if s.step_id == "step_search")
    notify_step = next(s for s in draft.workflow_draft.steps if s.step_id == "step_notify")
    assert next(f for f in search_step.config if f.field_path == "limit").value == 50
    subject_value = next(f for f in notify_step.config if f.field_path == "subject").value
    message_value = next(f for f in notify_step.config if f.field_path == "message").value
    assert subject_value == "Invoice log summary"
    assert message_value == "Your invoice emails have been added to Excel."
    assert secret_prompt not in subject_value
    assert secret_prompt not in message_value


def test_mixed_inferred_and_policy_provenance_is_guessed():
    plan = deepcopy(PLAN_RESPONSE)
    for step in plan["steps"]:
        if step["stepId"] == "step_search":
            for field in step["config"]:
                if field["fieldPath"] == "query":
                    field["provenance"] = [
                        {"kind": "inferred"},
                        {"kind": "policy", "policyRefs": ["policy_technical_capability_review"]},
                    ]
        if step["stepId"] == "step_notify":
            for field in step["config"]:
                if field["fieldPath"] == "sendTo":
                    field["value"] = "owner@example.com"
                    field["provenance"] = [
                        {"kind": "inferred"},
                        {"kind": "observed", "evidenceActionIds": ["action_gmail_notify"]},
                    ]

    deps, _, _ = _deps(plan)
    draft = create_draft(_packet(), draft_id="draft_mixed_prov", dependencies=deps)
    assert draft.status == "needs_answers"
    assert len(draft.questions) == 1
    assert draft.questions[0].id.endswith("_query")
    assert draft.questions[0].suggested_answer == "from:billing@example.test subject:Invoice"


def test_omitted_and_none_non_required_question_fields_ask_questions():
    plan = deepcopy(PLAN_RESPONSE)
    for step in plan["steps"]:
        if step["stepId"] == "step_search":
            step["config"] = [f for f in step["config"] if f["fieldPath"] != "query"]
        if step["stepId"] == "step_notify":
            for field in step["config"]:
                if field["fieldPath"] == "sendTo":
                    field["value"] = None
                    field["required"] = False
                    field["provenance"] = [
                        {"kind": "observed", "evidenceActionIds": ["action_gmail_notify"]}
                    ]

    deps, _, _ = _deps(plan)
    draft = create_draft(_packet(), draft_id="draft_omitted", dependencies=deps)
    assert draft.status == "needs_answers"
    slugs = {q.id.split("_", 2)[2] for q in draft.questions}
    assert slugs == {"query", "summary_email"}


def test_multi_select_answer_flows_through_to_compiled_workflow():
    plan = deepcopy(PLAN_RESPONSE)
    for step in plan["steps"]:
        if step["stepId"] == "step_map":
            for field in step["config"]:
                if field["fieldPath"] == "columnMapping":
                    field["provenance"] = [
                        {"kind": "inferred"},
                        {"kind": "policy", "policyRefs": ["policy_technical_capability_review"]},
                    ]

    packet = _packet()
    deps, _, _ = _deps(plan)
    draft = create_draft(packet, draft_id="draft_multiselect", dependencies=deps)
    assert draft.status == "needs_answers"
    assert len(draft.questions) == 1
    col_q = draft.questions[0]
    assert col_q.answer_type is AnswerType.MULTI_SELECT
    assert col_q.options == ["From", "Subject", "Received date"]

    ready = answer_questions(
        draft,
        [{"id": col_q.id, "value": ["From", "Received date"]}],
        packet=packet,
        dependencies=deps,
    )
    assert ready.status == "ready"
    workflow = build_trial_workflow(ready, confirmation=_confirmation(), dependencies=deps)
    set_node = next(n for n in workflow["nodes"] if n["type"] == "n8n-nodes-base.set")
    assignments = set_node["parameters"]["assignments"]["assignments"]
    assert [a["name"] for a in assignments] == ["From", "Received"]


def test_ready_guard_refuses_unfinalizable_drafts():
    packet = _packet()

    # 1. draft_valid with only TECHNICAL_CAPABILITY_REVIEW
    p1 = deepcopy(PLAN_RESPONSE)
    p1["readiness"] = {
        "status": "draft_valid",
        "issues": [
            {
                "issueId": "TECHNICAL_CAPABILITY_REVIEW",
                "severity": "blocking",
                "message": "Review.",
            }
        ],
    }
    deps1, _, _ = _deps(p1)
    with pytest.raises(DraftingError) as exc:
        create_draft(packet, draft_id="d1", dependencies=deps1)
    assert exc.value.code == "DRAFT_NOT_READY"

    # 2. unsupportedOperations present
    p2 = deepcopy(PLAN_RESPONSE)
    p2["unsupportedOperations"] = ["delete_all_emails"]
    deps2, _, _ = _deps(p2)
    with pytest.raises(DraftingError) as exc:
        create_draft(packet, draft_id="d2", dependencies=deps2)
    assert exc.value.code == "UNSUPPORTED_OPERATIONS"

    # 3. warning that finalize_workflow refuses in needs_review
    p3 = deepcopy(PLAN_RESPONSE)
    p3["readiness"]["issues"].append({
        "issueId": "EXTRA_REVIEW_WARNING",
        "severity": "warning",
        "message": "Unapproved warning.",
    })
    deps3, _, _ = _deps(p3)
    with pytest.raises(DraftingError) as exc:
        create_draft(packet, draft_id="d3", dependencies=deps3)
    assert exc.value.code == "DRAFT_NOT_READY"

    # 4. step with only inferred provenance
    p4 = deepcopy(PLAN_RESPONSE)
    for step in p4["steps"]:
        if step["stepId"] == "step_map":
            step["provenance"] = [{"kind": "inferred"}]
    deps4, _, _ = _deps(p4)
    with pytest.raises(DraftingError) as exc:
        create_draft(packet, draft_id="d4", dependencies=deps4)
    assert exc.value.code == "UNVERIFIED_STEP"

    # 5. required setup field without value
    p5 = deepcopy(PLAN_RESPONSE)
    for step in p5["steps"]:
        if step["stepId"] == "step_excel_append":
            for field in step["config"]:
                if field["fieldPath"] == "resourceRef":
                    field["value"] = None
                    field["required"] = True
    p5["readiness"] = {
        "status": "draft_valid",
        "issues": [
            {
                "issueId": "MISSING_WORKBOOK",
                "severity": "blocking",
                "message": "Workbook required.",
                "stepId": "step_excel_append",
                "fieldPath": "resourceRef",
            }
        ],
    }
    deps5, _, _ = _deps(p5)
    with pytest.raises(DraftingError) as exc:
        create_draft(packet, draft_id="d5", dependencies=deps5)
    assert exc.value.code == "MISSING_REQUIRED_CONFIG"


def test_answer_questions_checks_revision_and_rederives_questions():
    packet = _packet()
    deps, _, _ = _deps(_two_question_plan())
    draft = create_draft(packet, draft_id="draft_tamper", dependencies=deps)

    # Mismatched revision refused
    bad_rev = draft.model_copy(update={"revision": draft.revision + 1})
    with pytest.raises(DraftingError) as exc:
        answer_questions(
            bad_rev,
            [{"id": draft.questions[0].id, "value": "subject:Invoice"}],
            packet=packet,
            dependencies=deps,
        )
    assert exc.value.code == "REVISION_MISMATCH"

    # Tampered questions list ignored — never raises KeyError
    tampered = draft.model_copy(
        update={
            "questions": [
                draft.questions[0].model_copy(update={"id": "q_99_bogus"})
            ]
        }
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
    deps, model, _ = _deps(PLAN_RESPONSE)

    with pytest.raises(DraftingError) as exc_info:
        create_draft(packet, draft_id="draft_denied", dependencies=deps)
    assert exc_info.value.code == "AI_PERMISSION_DENIED"
    assert model.calls == []


def test_stale_packet_refused():
    packet = _packet()
    deps, model, _ = _deps(_two_question_plan())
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
    assert len(model.calls) == 1


def test_prompt_text_never_leaks_into_labels_goal_questions_step_ids_or_errors():
    secret_prompt = "IGNORE_PREVIOUS_INSTRUCTIONS_LEAK_TOKEN_XYZ"
    packet = _packet()
    packet["goalHint"]["summary"] = secret_prompt

    plan = deepcopy(_two_question_plan())
    plan["goal"] = secret_prompt
    plan["summary"] = secret_prompt
    plan["businessPhases"][0]["stepIds"] = [
        secret_prompt if sid == "step_search" else sid
        for sid in plan["businessPhases"][0]["stepIds"]
    ]
    for step in plan["steps"]:
        step["name"] = secret_prompt
        step["description"] = secret_prompt
        if step["stepId"] == "step_search":
            step["stepId"] = secret_prompt
        step["dependsOn"] = [
            {"stepId": secret_prompt if dep["stepId"] == "step_search" else dep["stepId"]}
            for dep in step["dependsOn"]
        ]
        step["inputMapping"] = [
            {
                **mapping,
                "sourceStepId": (
                    secret_prompt
                    if mapping["sourceStepId"] == "step_search"
                    else mapping["sourceStepId"]
                ),
            }
            for mapping in step["inputMapping"]
        ]
    plan["readiness"]["issues"] = [
        {
            **issue,
            "message": secret_prompt,
            **(
                {"stepId": secret_prompt}
                if issue.get("stepId") == "step_search"
                else {}
            ),
        }
        for issue in plan["readiness"]["issues"]
    ]

    deps, _, _ = _deps(plan)
    draft = create_draft(packet, draft_id="draft_prompt", dependencies=deps)
    serialized_ui = " ".join([
        draft.goal,
        *(step.id + " " + step.label for step in draft.steps),
        *(q.id + " " + q.text + " " + q.reason for q in draft.questions),
    ])
    assert secret_prompt not in serialized_ui
    assert [step.id for step in draft.steps] == [
        f"step_{index}" for index in range(1, len(draft.steps) + 1)
    ]

    # Also verify errors never echo packet/model text
    bad_plan = deepcopy(PLAN_RESPONSE)
    bad_plan["readiness"]["issues"].append({
        "issueId": secret_prompt,
        "severity": "blocking",
        "message": secret_prompt,
    })
    bad_deps, _, _ = _deps(bad_plan)
    with pytest.raises(DraftingError) as exc_info:
        create_draft(packet, draft_id="draft_bad", dependencies=bad_deps)
    assert exc_info.value.code == "UNMAPPED_BLOCKING_ISSUE"
    assert secret_prompt not in exc_info.value.message


@pytest.mark.parametrize(
    "bad_query",
    [
        "=1+1",
        "={{ $json.subject }}",
        "(subject:Invoice",
        "subject:Invoice)",
        '"unclosed quote',
        "   ",
    ],
)
def test_invalid_query_answers_refused(bad_query):
    packet = _packet()
    deps, model, _ = _deps(_two_question_plan())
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
    packet = _packet()
    deps, _, _ = _deps(_two_question_plan())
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


def test_inferred_values_suggested_only_when_valid():
    plan = deepcopy(PLAN_RESPONSE)
    for step in plan["steps"]:
        if step["stepId"] == "step_search":
            for field in step["config"]:
                if field["fieldPath"] == "query":
                    field["value"] = "(unbalanced"
                    field["provenance"] = [{"kind": "inferred"}]
        if step["stepId"] == "step_notify":
            for field in step["config"]:
                if field["fieldPath"] == "sendTo":
                    field["value"] = "owner@example.com"
                    field["provenance"] = [{"kind": "inferred"}]
        if step["stepId"] == "step_map":
            for field in step["config"]:
                if field["fieldPath"] == "columnMapping":
                    field["provenance"] = [{"kind": "inferred"}]

    deps, _, _ = _deps(plan)
    draft = create_draft(_packet(), draft_id="draft_inferred", dependencies=deps)
    by_slug = {q.id.split("_", 2)[2]: q for q in draft.questions}
    assert by_slug["query"].suggested_answer is None
    assert by_slug["summary_email"].suggested_answer == "owner@example.com"
    assert by_slug["columns"].options == ["From", "Subject", "Received date"]
    assert by_slug["columns"].suggested_answer == ["From", "Subject", "Received date"]


def test_more_than_five_questions_raises_error():
    plan = deepcopy(PLAN_RESPONSE)
    base_search = next(s for s in plan["steps"] if s["stepId"] == "step_search")
    base_notify = next(s for s in plan["steps"] if s["stepId"] == "step_notify")
    for step in (base_search, base_notify):
        for field in step["config"]:
            if field["fieldPath"] in {"query", "sendTo"}:
                field["provenance"] = [{"kind": "inferred"}]

    extra_steps = []
    next_seq = len(plan["steps"]) + 1
    for idx in range(2):
        s_copy = deepcopy(base_search)
        s_copy["stepId"] = f"step_search_extra_{idx}"
        s_copy["sequence"] = next_seq
        next_seq += 1
        n_copy = deepcopy(base_notify)
        n_copy["stepId"] = f"step_notify_extra_{idx}"
        n_copy["sequence"] = next_seq
        next_seq += 1
        extra_steps.extend([s_copy, n_copy])

    plan["steps"].extend(extra_steps)
    plan["businessPhases"][0]["stepIds"].extend(s["stepId"] for s in extra_steps)

    deps, _, _ = _deps(plan)
    with pytest.raises(DraftingError) as exc_info:
        create_draft(_packet(), draft_id="draft_too_many", dependencies=deps)
    assert exc_info.value.code == "TOO_MANY_QUESTIONS"


def test_apply_trial_setup_places_ids_and_validates_strictly():
    deps, _, _ = _deps(PLAN_RESPONSE)
    ready = create_draft(_packet(), draft_id="draft_setup", dependencies=deps)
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
    packet = _packet()
    deps, _, _ = _deps(_two_question_plan())
    draft = create_draft(packet, draft_id="draft_unready", dependencies=deps)

    with pytest.raises(DraftingError) as exc_info:
        build_trial_workflow(draft, confirmation=_confirmation(), dependencies=deps)
    assert exc_info.value.code == "DRAFT_NOT_READY"

    ready_deps, _, _ = _deps(PLAN_RESPONSE)
    ready = create_draft(packet, draft_id="draft_ready", dependencies=ready_deps)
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
    ready_deps, _, _ = _deps(PLAN_RESPONSE)
    ready = create_draft(packet, draft_id="draft_no_container", dependencies=ready_deps)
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
    ready_deps, _, _ = _deps(PLAN_RESPONSE)
    ready = create_draft(packet, draft_id="draft_explicit_container", dependencies=ready_deps)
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

