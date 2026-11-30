import pytest

from local_ai_hub.agent_task_models import GoalContract
from local_ai_hub.operation_contracts import validate_operation_call


<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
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
=======
@pytest.mark.parametrize("scope", ["", False, None, 0])
def test_goal_contract_rejects_noncanonical_scope(scope):
    with pytest.raises(ValueError, match="scope"):
        GoalContract.from_dict({"goal": "test", "scope": scope})


@pytest.mark.parametrize("legacy", [{"title": "test"}, {"scope": "task"}, {"scope": "repository"}])
def test_task_create_rejects_retired_top_level_fields(legacy):
    result = validate_operation_call("local_ai_coord", {
        "action": "task_create", "root": "C:/fixture",
        "contract": {"goal": "test", "acceptance_criteria": ["verify"], "scope": "task"},
        **legacy,
>>>>>>> origin/feat/verified-execution-engine
=======
@pytest.mark.parametrize("field,value", [("goal", "test"), ("title", "test"), ("scope", "task")])
def test_task_create_rejects_flat_contract_fields(field, value):
    result = validate_operation_call("local_ai_coord", {
        "action": "task_create", "root": "C:/fixture", "contract": {"goal": "test", "acceptance_criteria": ["criterion"]}, field: value,
>>>>>>> codex/pr9-v4-snapshot
=======
@pytest.mark.parametrize("field,value", [("goal", "test"), ("title", "test"), ("scope", "task")])
def test_task_create_rejects_flat_contract_fields(field, value):
    result = validate_operation_call("local_ai_coord", {
        "action": "task_create", "root": "C:/fixture", "contract": {"goal": "test", "acceptance_criteria": ["criterion"]}, field: value,
>>>>>>> codex/pr9-v4-clean-publish
=======
@pytest.mark.parametrize("field,value", [("goal", "test"), ("title", "test"), ("scope", "task")])
def test_task_create_rejects_flat_contract_fields(field, value):
    result = validate_operation_call("local_ai_coord", {
        "action": "task_create", "root": "C:/fixture", "contract": {"goal": "test", "acceptance_criteria": ["criterion"]}, field: value,
>>>>>>> codex/pr9-v4-completion
=======
@pytest.mark.parametrize("field,value", [("goal", "test"), ("title", "test"), ("scope", "task")])
def test_task_create_rejects_flat_contract_fields(field, value):
    result = validate_operation_call("local_ai_coord", {
        "action": "task_create", "root": "C:/fixture", "contract": {"goal": "test", "acceptance_criteria": ["criterion"]}, field: value,
>>>>>>> codex/pr9-v4-master-publish
    })
    assert result is not None
    assert result[0] == 400


<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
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
=======
def test_task_create_accepts_contract_with_canonical_scope():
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
        "action": "task_create", "root": "C:/fixture", "contract": contract,
>>>>>>> origin/feat/verified-execution-engine
=======
def test_task_create_accepts_canonical_contract():
    assert validate_operation_call("local_ai_coord", {
        "action": "task_create", "root": "C:/fixture",
        "contract": {"goal": "test", "scope": "task", "acceptance_criteria": ["criterion"]},
>>>>>>> codex/pr9-v4-snapshot
=======
def test_task_create_accepts_canonical_contract():
    assert validate_operation_call("local_ai_coord", {
        "action": "task_create", "root": "C:/fixture",
        "contract": {"goal": "test", "scope": "task", "acceptance_criteria": ["criterion"]},
>>>>>>> codex/pr9-v4-clean-publish
=======
def test_task_create_accepts_canonical_contract():
    assert validate_operation_call("local_ai_coord", {
        "action": "task_create", "root": "C:/fixture",
        "contract": {"goal": "test", "scope": "task", "acceptance_criteria": ["criterion"]},
>>>>>>> codex/pr9-v4-completion
=======
def test_task_create_accepts_canonical_contract():
    assert validate_operation_call("local_ai_coord", {
        "action": "task_create", "root": "C:/fixture",
        "contract": {"goal": "test", "scope": "task", "acceptance_criteria": ["criterion"]},
>>>>>>> codex/pr9-v4-master-publish
    }) is None


@pytest.mark.parametrize("scope", ["task", "repository"])
def test_task_create_rejects_legacy_scope_field(scope):
    result = validate_operation_call("local_ai_coord", {
        "action": "task_create", "root": "C:/fixture",
        "contract": {"goal": "test", "acceptance_criteria": ["finish"]},
        "scope": scope,
    })
    assert result is not None and result[0] == 400
