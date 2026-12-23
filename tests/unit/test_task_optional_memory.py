from dataclasses import replace

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import GoalContract, TaskCheckpoint, TaskStore


def test_optional_retired_memory_does_not_block_routine_completion(tmp_path):
    store = TaskStore(AgentStateStore(tmp_path / "state.sqlite3"))
    task = store.create(
        GoalContract(goal="Routine local task"),
        ScopeContext(repository_id=str(tmp_path), task_id="routine"),
    )
    old_checkpoint = TaskCheckpoint(state_data={"memory_context": {"schema_version": 1}})
    candidate = replace(task, checkpoint=old_checkpoint)
    assert store._verify_completion(candidate) is None
