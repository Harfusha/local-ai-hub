import pytest

from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError
from local_ai_hub.repo_project_questions import validate_project_question_payload


def _pending_question():
    return {
        "id": "q_123",
        "relations": [],
        "evidence": [],
        "provenance": {"origin_kind": "model"},
        "payload": {
            "question_id": "q_123",
            "task_id": "",
            "question": "Choose a rollout?",
            "answer": "",
            "status": "pending",
            "asked_by": "agent",
            "answered_by": "",
            "created_at": 1.0,
            "answered_at": None,
        },
    }


@pytest.mark.parametrize(
    "field,value",
    [("status", []), ("created_at", 10**10000)],
    ids=["bad-status-type", "overflow-timestamp"],
)
def test_project_question_rejects_malformed_types_without_leaking_parser_errors(field, value):
    record = _pending_question()
    record["payload"][field] = value

    with pytest.raises(RepoPlanValidationError):
        validate_project_question_payload(record)
