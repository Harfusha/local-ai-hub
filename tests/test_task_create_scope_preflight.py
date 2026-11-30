import pytest

from local_ai_hub.operation_contracts import validate_operation_call


@pytest.mark.parametrize("legacy_field", [
    {"title": "test"},
    {"scope": ""},
    {"scope": "task"},
    {"scope": "repository"},
])
def test_task_create_rejects_removed_top_level_fields(legacy_field):
    result = validate_operation_call("local_ai_coord", {
        "action": "task_create", "root": "C:/fixture", "task_id": "fixture-task",
        "contract": {"goal": "test"}, **legacy_field,
    })
    assert result is not None
    assert result[0] == 400


<<<<<<< HEAD
def test_task_create_accepts_canonical_contract_without_legacy_scope():
    assert validate_operation_call("local_ai_coord", {
        "action": "task_create", "root": "C:/fixture",
        "contract": {"goal": "test", "acceptance_criteria": ["finish"]},
=======
def test_task_create_accepts_canonical_contract():
    assert validate_operation_call("local_ai_coord", {
        "action": "task_create", "root": "C:/fixture", "task_id": "fixture-task",
        "contract": {"goal": "test"},
>>>>>>> origin/feat/git-change-intelligence
    }) is None


@pytest.mark.parametrize("scope", ["task", "repository"])
def test_task_create_rejects_legacy_scope_field(scope):
    result = validate_operation_call("local_ai_coord", {
        "action": "task_create", "root": "C:/fixture",
        "contract": {"goal": "test", "acceptance_criteria": ["finish"]},
        "scope": scope,
    })
    assert result is not None and result[0] == 400
