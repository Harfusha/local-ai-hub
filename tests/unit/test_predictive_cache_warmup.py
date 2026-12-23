"""Deferred bundle regressions; background operations are event-controlled fakes."""
import threading
from types import SimpleNamespace

from local_ai_hub.context_warmup import ContextWarmup
from local_ai_hub.services import LocalAIServices
from local_ai_hub.project_identity import project_scope_id, repository_snapshot_id, worktree_scope_id
from agent_fixture_support import bootstrap_project


def _scope(root):
    bootstrap_project(root)
    return {
        "version": 4,
        "repo_root": str(root.resolve()),
        "project_id": project_scope_id(root),
        "worktree_id": worktree_scope_id(root),
        "snapshot_id": repository_snapshot_id(root),
    }


def test_queue_is_bounded_and_never_duplicates_active_prediction():
    warmup = ContextWarmup()
    entered, release = threading.Event(), threading.Event()
    calls = []

    def blocked():
        entered.set()
        assert release.wait(3)
        calls.append("active")

    try:
        assert warmup.submit("active", blocked)
        assert entered.wait(1)
        assert not warmup.submit("active", lambda: calls.append("duplicate"))
        for index in range(4):
            assert warmup.submit(str(index), lambda: calls.append("queued"))
        assert not warmup.submit("overflow", lambda: calls.append("overflow"))
    finally:
        # Closing drops queued predictions; the active fake cooperatively finishes.
        warmup._stop.set()
        release.set()
        warmup.close()
    assert calls == ["active"]
    assert not warmup.submit("after-close", lambda: None)


def test_task_prediction_uses_existing_adaptive_request_identity(tmp_path, monkeypatch):
    task = SimpleNamespace(task_id="task-one", updated_at=10,
                           contract=SimpleNamespace(goal="Find bounded context", acceptance_criteria=("criterion",),
                                                    slo_profile={"verified_execution": {}}),
                           context=SimpleNamespace(session_id="session-one"), status="active",
                           checkpoint=SimpleNamespace(state_data={"_agent_task_scope": _scope(tmp_path)}))
    service = object.__new__(LocalAIServices)
    service.config = {"server": {"state_dir": str(tmp_path / "state")},
                      "security": {"allowed_roots": [str(tmp_path)]}}
    service.task_store = SimpleNamespace(get=lambda _task_id: task)
    predictions = []
    service._context_warmup = SimpleNamespace(submit=lambda key, operation: predictions.append((key, operation)) or True)
    packs = []
    service.adaptive_context_pack = lambda request, **kwargs: packs.append((request, kwargs)) or {"success": True}
    monkeypatch.setattr(
        "local_ai_hub.operational_mode.load_operational_mode",
        lambda _root: SimpleNamespace(mode="active", degraded=False),
    )
    assert not service.schedule_task_context_warmup(task, root=str(tmp_path), changed_paths=["src/a.py"])
    assert not predictions
    service.config["preprocessing"] = {"task_context_warmup": True}
    assert service.schedule_task_context_warmup(task, root=str(tmp_path), changed_paths=["src/a.py"])
    predictions[0][1]()
    request, options = packs[0]
    assert request.root == str(tmp_path.resolve())
    assert request.task_id == "task-one"
    assert request.session_id == "session-one"
    assert request.changed_paths == ("src/a.py",)
    assert request.token_budget == 4000
    assert options == {"mode": "adaptive"}
    task.updated_at = 11
    predictions[0][1]()
    assert len(packs) == 1, "changed task state must invalidate queued prediction"


def test_gaming_mode_never_queues_prediction(tmp_path, monkeypatch):
    service = object.__new__(LocalAIServices)
    service.config = {"server": {"state_dir": str(tmp_path / "state")},
                      "security": {"allowed_roots": [str(tmp_path)]}}
    task = SimpleNamespace(
        task_id="task-gaming", updated_at=10, status="active",
        contract=SimpleNamespace(acceptance_criteria=("criterion",), slo_profile={"verified_execution": {}}),
        context=SimpleNamespace(session_id="session-gaming"),
        checkpoint=SimpleNamespace(state_data={"_agent_task_scope": _scope(tmp_path)}),
    )
    monkeypatch.setattr(
        "local_ai_hub.operational_mode.load_operational_mode",
        lambda _root: SimpleNamespace(mode="gaming", degraded=False),
    )
    assert not service.schedule_task_context_warmup(task, root=str(tmp_path))
