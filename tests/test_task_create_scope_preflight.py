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


def test_task_create_accepts_canonical_contract():
    assert validate_operation_call("local_ai_coord", {
        "action": "task_create", "root": "C:/fixture", "task_id": "fixture-task",
        "contract": {"goal": "test"},
    }) is None
