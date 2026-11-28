import pytest

from local_ai_hub.operation_contracts import validate_operation_call


@pytest.mark.parametrize("field,value", [("goal", "test"), ("title", "test"), ("scope", "task")])
def test_task_create_rejects_flat_contract_fields(field, value):
    result = validate_operation_call("local_ai_coord", {
        "action": "task_create", "root": "C:/fixture", "contract": {"goal": "test", "acceptance_criteria": ["criterion"]}, field: value,
    })
    assert result is not None
    assert result[0] == 400


def test_task_create_accepts_canonical_contract():
    assert validate_operation_call("local_ai_coord", {
        "action": "task_create", "root": "C:/fixture",
        "contract": {"goal": "test", "scope": "task", "acceptance_criteria": ["criterion"]},
    }) is None
