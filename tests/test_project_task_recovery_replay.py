from types import SimpleNamespace

import pytest

from local_ai_hub import agent_task_core, agent_task_plan, project_identity
from local_ai_hub.agent_task_models import ConcurrentTaskUpdateError


def test_published_task_recovery_acknowledges_after_source_changes(monkeypatch):
    before = {"task_id": "task", "status": "active", "contract": {}, "checkpoint": {}}
    after = {**before, "status": "completed"}
    intent = {
        "version": 1, "task_id": "task", "before_payload": before,
        "after_payload": after, "expected_before_revision": "old",
        "project_id": "project", "worktree_id": "tree", "source_snapshot_id": "old-source",
    }

    def unexpected(*args, **kwargs):
        pytest.fail("An already published update must not inspect source or write again")

    store = SimpleNamespace(
        get=lambda *a, **k: {"record": {"payload": after}, "revision": "new"},
        save=unexpected,
    )
    monkeypatch.setattr(agent_task_plan, "_project_task_write_scope_current", lambda *a: True)
    monkeypatch.setattr(agent_task_core, "_shared_project_task_store", lambda *a: store)
    monkeypatch.setattr(project_identity, "repository_snapshot_id", unexpected)
    agent_task_plan.TaskPlanSyncMixin()._apply_project_task_update("root", intent)

    store.get = lambda *a, **k: {"record": {"payload": before}, "revision": "old"}
    monkeypatch.setattr(project_identity, "repository_snapshot_id", lambda root: "changed")
    with pytest.raises(ConcurrentTaskUpdateError, match="repository scope changed"):
        agent_task_plan.TaskPlanSyncMixin()._apply_project_task_update("root", intent)

    store.get = lambda *a, **k: {"record": {"payload": after}, "revision": "new"}
    monkeypatch.setattr(agent_task_plan, "_project_task_write_scope_current", lambda *a: False)
    with pytest.raises(ConcurrentTaskUpdateError, match="repository identity changed"):
        agent_task_plan.TaskPlanSyncMixin()._apply_project_task_update("root", intent)
