import pytest

from local_ai_hub.agent_task_models import GoalContract
from local_ai_hub.operation_contracts import validate_operation_call


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("goal", "test"),
        ("title", "test"),
        ("scope", ""),
        ("scope", "task"),
        ("scope", "repository"),
    ],
)
def test_task_create_rejects_removed_top_level_fields(field, value):
    result = validate_operation_call("local_ai_coord", {
        "action": "task_create",
        "root": "C:/fixture",
        "contract": {"goal": "test", "acceptance_criteria": ["criterion"]},
        field: value,
    })

    assert result is not None
    assert result[0] == 400


@pytest.mark.parametrize("scope", ["", False, None, 0])
def test_goal_contract_rejects_noncanonical_scope(scope):
    with pytest.raises(ValueError, match="scope"):
        GoalContract.from_dict({"goal": "test", "scope": scope})


def test_task_create_accepts_canonical_contract_without_explicit_scope():
    assert validate_operation_call("local_ai_coord", {
        "action": "task_create",
        "root": "C:/fixture",
        "contract": {"goal": "test", "acceptance_criteria": ["finish"]},
    }) is None


def test_task_create_accepts_canonical_scoped_verified_contract():
    contract = GoalContract.from_dict({
        "goal": "test",
        "acceptance_criteria": ["verify"],
        "scope": "task",
        "slo_profile": {
            "verified_execution": {
                "version": 1,
                "units": {"verify": {"evidence_type": "test"}},
            },
        },
    }).to_dict()

    assert validate_operation_call("local_ai_coord", {
        "action": "task_create",
        "root": "C:/fixture",
        "contract": contract,
    }) is None
