import pytest
from pydantic import ValidationError

from teachonce_ai.contracts.clarification import ClarificationAnswer, ClarificationQuestion
from teachonce_ai.contracts.process_draft import ProcessDraft


def valid_process_draft() -> dict:
    return {
        "schemaVersion": "1.0.0",
        "draftId": "draft_001",
        "revision": 1,
        "sourcePacket": {"packetId": "pkt_001", "schemaVersion": "1.0.0"},
        "goal": {
            "statement": "Append report rows",
            "confidence": 0.8,
            "evidenceActionIds": ["act_001"],
        },
        "businessPhases": [
            {
                "businessPhaseId": "bp_001",
                "name": "Append rows",
                "sequence": 1,
                "sourcePhaseRefs": [{"phaseId": "phase_001", "revision": 1}],
                "evidenceActionIds": ["act_001"],
                "confidence": 0.8,
            }
        ],
        "observedEntities": [{"email": "reports@example.com"}],
        "assumptions": [{"connectionRef": "conn_sheets_test"}],
        "unknowns": [],
        "unsupportedActions": [],
        "riskFlags": [],
    }


def valid_question() -> dict:
    return {
        "schemaVersion": "1.0.0",
        "questionId": "q_001",
        "key": "gmail_trigger_filter",
        "prompt": "Which emails start the workflow?",
        "reason": "The future trigger was not observed.",
        "affects": ["trigger.config.filter"],
        "answerType": "text",
        "required": True,
        "suggestedAnswer": None,
        "evidenceActionIds": [],
    }


def valid_answer() -> dict:
    return {
        "schemaVersion": "1.0.0",
        "questionId": "q_001",
        "value": {"filter": "from:reports@example.com", "connectionRef": "conn_gmail_test"},
        "answeredBy": "user_001",
        "answeredAt": "2026-09-07T01:00:00Z",
    }


def test_constructs_process_draft():
    draft = ProcessDraft.model_validate(valid_process_draft())
    assert draft.model_dump(by_alias=True)["sourcePacket"]["packetId"] == "pkt_001"


def test_constructs_unobserved_question_without_evidence():
    question = ClarificationQuestion.model_validate(valid_question())
    assert question.evidence_action_ids == []


def test_constructs_versioned_answer():
    answer = ClarificationAnswer.model_validate(valid_answer())
    assert answer.schema_version == "1.0.0"


def test_behavior_inference_requires_evidence():
    with pytest.raises(ValidationError):
        ProcessDraft.model_validate({
            "schemaVersion": "1.0.0",
            "draftId": "draft_001",
            "revision": 1,
            "sourcePacket": {"packetId": "pkt_001", "schemaVersion": "1.0.0"},
            "goal": {
                "statement": "Append report rows",
                "confidence": 0.8,
                "evidenceActionIds": [],
            },
            "businessPhases": [],
            "observedEntities": [],
            "assumptions": [],
            "unknowns": [],
            "unsupportedActions": [],
            "riskFlags": [],
        })


def test_rejects_non_contiguous_business_phase_order():
    payload = valid_process_draft()
    payload["businessPhases"][0]["sequence"] = 2
    with pytest.raises(ValidationError, match="contiguous logical sequence"):
        ProcessDraft.model_validate(payload)


def test_required_question_must_affect_behavior():
    with pytest.raises(ValidationError):
        ClarificationQuestion.model_validate({
            "schemaVersion": "1.0.0",
            "questionId": "q_001",
            "key": "gmail_trigger_filter",
            "prompt": "Which emails start the workflow?",
            "reason": "The recording shows one search only.",
            "affects": [],
            "answerType": "text",
            "required": True,
            "suggestedAnswer": "from:reports@example.com",
            "evidenceActionIds": ["act_001"],
        })


def test_select_question_requires_options():
    payload = valid_question()
    payload["answerType"] = "single_select"
    with pytest.raises(ValidationError, match="select question requires options"):
        ClarificationQuestion.model_validate(payload)


@pytest.mark.parametrize(
    "field",
    ["observedEntities", "assumptions", "unsupportedActions", "riskFlags"],
)
def test_process_draft_rejects_secret_shaped_nested_content(field):
    payload = valid_process_draft()
    payload[field] = [{"nested": {"password": "correct horse battery staple"}}]
    with pytest.raises(ValidationError, match="secret-shaped payload content"):
        ProcessDraft.model_validate(payload)


@pytest.mark.parametrize(
    "secret_key",
    ["secret", "credential", "credentials", "password", "token", "apiKey", "privateKey"],
)
def test_rejects_explicit_secret_keys(secret_key):
    payload = valid_question()
    payload["options"] = [{"nested": {secret_key: "value"}}]
    with pytest.raises(ValidationError, match="secret-shaped payload content"):
        ClarificationQuestion.model_validate(payload)


@pytest.mark.parametrize("secret_key", ["accessToken", "refreshToken", "clientSecret"])
def test_rejects_compound_secret_keys(secret_key):
    payload = valid_question()
    payload["options"] = [{"nested": {secret_key: "value"}}]
    with pytest.raises(ValidationError, match="secret-shaped payload content"):
        ClarificationQuestion.model_validate(payload)


@pytest.mark.parametrize(
    "classification",
    ["secret", "credential", "password", "token", "private-key"],
)
def test_rejects_explicit_secret_classifications(classification):
    payload = valid_question()
    payload["options"] = [{"classification": classification}]
    with pytest.raises(ValidationError, match="secret-shaped payload content"):
        ClarificationQuestion.model_validate(payload)


@pytest.mark.parametrize(
    "credential_like_value",
    [
        "Bearer abcdefghijklmnop",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.signature123",
        "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----",
        "ghp_abcdefghijklmnopqrstuvwxyz123456",
        "password=correct-horse-battery-staple",
    ],
)
def test_answer_rejects_credential_like_values(credential_like_value):
    payload = valid_answer()
    payload["value"] = {"nested": [credential_like_value]}
    with pytest.raises(ValidationError, match="secret-shaped payload content"):
        ClarificationAnswer.model_validate(payload)


def test_rejects_malformed_connection_reference_with_secret():
    payload = valid_answer()
    payload["value"] = "conn_password=secret"
    with pytest.raises(ValidationError, match="secret-shaped payload content"):
        ClarificationAnswer.model_validate(payload)


def test_accepts_well_formed_connection_reference():
    payload = valid_answer()
    payload["value"] = "conn_gmail-test_01"
    assert ClarificationAnswer.model_validate(payload).value == "conn_gmail-test_01"


def test_question_rejects_secret_suggested_answer():
    payload = valid_question()
    payload["suggestedAnswer"] = {"nested": {"token": "oauth-token-value"}}
    payload["evidenceActionIds"] = ["act_001"]
    with pytest.raises(ValidationError, match="secret-shaped payload content"):
        ClarificationQuestion.model_validate(payload)


def test_answer_rejects_unsupported_schema_version():
    payload = valid_answer()
    payload["schemaVersion"] = "2.0.0"
    with pytest.raises(ValidationError, match="String should match pattern"):
        ClarificationAnswer.model_validate(payload)


def test_suggested_answer_requires_evidence():
    payload = valid_question()
    payload["suggestedAnswer"] = "from:reports@example.com"
    with pytest.raises(ValidationError, match="suggested answer requires evidence"):
        ClarificationQuestion.model_validate(payload)


def test_process_draft_rejects_secret_in_free_text():
    payload = valid_process_draft()
    payload["goal"]["statement"] = "Bearer abcdefghijklmnop"
    with pytest.raises(ValidationError, match="secret-shaped payload content"):
        ProcessDraft.model_validate(payload)


def test_clarification_question_rejects_secret_in_free_text():
    payload = valid_question()
    payload["prompt"] = "Bearer abcdefghijklmnop"
    with pytest.raises(ValidationError, match="secret-shaped payload content"):
        ClarificationQuestion.model_validate(payload)


def test_clarification_answer_rejects_secret_in_free_text():
    payload = valid_answer()
    payload["answeredBy"] = "Bearer abcdefghijklmnop"
    with pytest.raises(ValidationError, match="secret-shaped payload content"):
        ClarificationAnswer.model_validate(payload)
