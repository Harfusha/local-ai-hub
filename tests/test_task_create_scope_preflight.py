import pytest

from local_ai_hub.operation_contracts import validate_operation_call


@pytest.mark.parametrize("scope", ["", False, None, 0])
def test_task_create_rejects_explicit_falsey_scope(scope):
    result = validate_operation_call("local_ai_coord", {
        "action": "task_create", "root": "C:/fixture", "title": "test", "scope": scope,
    })
    assert result is not None
    assert result[0] == 400


def test_task_create_accepts_canonical_contract_without_legacy_scope():
    assert validate_operation_call("local_ai_coord", {
        "action": "task_create", "root": "C:/fixture",
        "contract": {"goal": "test", "acceptance_criteria": ["finish"]},
    }) is None


@pytest.mark.parametrize("scope", ["task", "repository"])
def test_task_create_rejects_legacy_scope_field(scope):
    result = validate_operation_call("local_ai_coord", {
        "action": "task_create", "root": "C:/fixture",
        "contract": {"goal": "test", "acceptance_criteria": ["finish"]},
        "scope": scope,
    })
    assert result is not None and result[0] == 400
