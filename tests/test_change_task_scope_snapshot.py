from dataclasses import replace
from pathlib import Path
import subprocess

import pytest

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import TaskStore
from local_ai_hub.agent_task_models import _task_matches_scope
from local_ai_hub.change_task_context import scoped_tasks
from tests.agent_fixture_support import bootstrap_project, task_contract


def _task(tmp_path: Path):
    root = tmp_path / "repo"
    project_id = bootstrap_project(root)
    (root / "source.py").write_text("value = 1\n", encoding="utf-8")
    for args in (("init", "-q"), ("add", "."),
                 ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                  "commit", "-qm", "initial")):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)
    store = TaskStore(AgentStateStore(tmp_path / "state" / "agent_state.sqlite"))
    task = store.create(task_contract("inspect source changes"), ScopeContext(repository_id=project_id),
                        task_id="task-change-snapshot", repo_root=str(root))
    return root, store, task


@pytest.mark.parametrize("explicit", [False, True])
def test_change_candidates_keep_stale_source_snapshot_without_mutation_authority(tmp_path, explicit):
    root, store, task = _task(tmp_path)
    before = task.checkpoint.state_data["_agent_task_scope"].copy()
    (root / "source.py").write_text("value = 2\n", encoding="utf-8")

    tasks, truncated = scoped_tasks(store, str(root), task.task_id if explicit else "")

    assert [item.task_id for item in tasks] == [task.task_id]
    assert truncated is False
    assert _task_matches_scope(task, str(root)) is False
    assert task.checkpoint.state_data["_agent_task_scope"] == before


def test_change_candidates_reject_foreign_project_and_worktree(tmp_path, monkeypatch):
    root, store, task = _task(tmp_path)
    for field in ("project_id", "worktree_id", "repo_root"):
        scope = {**task.checkpoint.state_data["_agent_task_scope"], field: "foreign"}
        changed = replace(task, checkpoint=replace(task.checkpoint, state_data={
            **task.checkpoint.state_data, "_agent_task_scope": scope,
        }))
        monkeypatch.setattr(store, "get", lambda _task_id, candidate=changed: candidate)
        with pytest.raises(ValueError, match="Scoped task not found"):
            scoped_tasks(store, str(root), task.task_id)
