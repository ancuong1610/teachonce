import pytest
from pydantic import ValidationError

from teachonce_ai.contracts.clarification import ClarificationQuestion
from teachonce_ai.contracts.process_draft import ProcessDraft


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
