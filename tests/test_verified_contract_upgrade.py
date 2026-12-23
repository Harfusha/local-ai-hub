from dataclasses import replace

from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import GoalContract, TaskStore
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.project_identity import repository_snapshot_id


def test_verified_revision_can_reopen_task_store(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    state = AgentStateStore(tmp_path / "agent_state.sqlite", enabled=True)
    tasks = TaskStore(state)
    plain = GoalContract(goal="Check a change", acceptance_criteria=("check",))
    task = tasks.create(plain, ScopeContext(), actor="agent", root=str(root))
    verified = replace(plain, slo_profile={"verified_execution": {
        "version": 1, "units": {"check": {"evidence_type": "test"}},
    }})
    tasks.revise_contract(task.task_id, verified, actor="agent", expected_revision=1,
                          reason="Require broker test evidence")
    reopened = TaskStore(state).get(task.task_id)
    scope = reopened.checkpoint.state_data["_agent_task_scope"]
    assert scope["snapshot_id"] == repository_snapshot_id(root)
    assert not reopened.verification_receipts
