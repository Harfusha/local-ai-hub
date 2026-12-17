import pytest

from local_ai_hub.agent_policy import PolicyEngine
from local_ai_hub.command_broker import CommandBroker


def test_cached_command_does_not_spend_another_external_call(tmp_path, monkeypatch):
    broker = CommandBroker({"server": {"state_dir": str(tmp_path / "state")}},
                           artifacts=None, repo_state=None)
    monkeypatch.setattr(broker, "classify", lambda _command: {
        "class": "validation", "allowed": True, "cacheable": True,
    })
    monkeypatch.setattr(broker, "_project_environment", lambda *_args: ("", {}, None))
    monkeypatch.setattr(broker, "_tool_identity", lambda *_args, **_kwargs: "tool")
    monkeypatch.setattr(broker, "_attempt_key", lambda *_args, **_kwargs: "attempt")
    monkeypatch.setattr(broker, "_key", lambda *_args, **_kwargs: (
        "result-key", {"fingerprint": "revision-1", "root": str(tmp_path)},
    ))
    monkeypatch.setattr(broker, "_unavailable_executable", lambda *_args, **_kwargs: None)
    calls = []

    def execute(*_args, **_kwargs):
        calls.append(True)
        return {"success": True, "stdout": "ok", "stderr": "", "duration_ms": 10}

    monkeypatch.setattr(broker, "_execute", execute)
    monkeypatch.setattr(broker, "_extract_diagnostics", lambda _result: [])
    monkeypatch.setattr(broker, "_record_command_verification", lambda *_args, **_kwargs: None)
    engine = PolicyEngine()
    engine.set_budget("task", max_external_calls=1)
    broker.set_policy_engine(engine)

    first = broker.run("git status --short", str(tmp_path), task_id="task", record_verification=False)
    assert first["success"], first
    second = broker.run("git status --short", str(tmp_path), task_id="task", record_verification=False)
    assert second["success"] and second["cache_hit"], second
    assert len(calls) == 1
    assert engine.get_budget("task").used_external_calls == 1

    forced = broker.run("git status --short", str(tmp_path), task_id="task",
                        record_verification=False, force=True)
    assert forced["budget_exhausted"]
    assert len(calls) == 1

    monkeypatch.setattr(broker, "_key", lambda *_args, **_kwargs: (
        "different-key", {"fingerprint": "revision-2", "root": str(tmp_path)},
    ))

    def unavailable(_task_id):
        raise RuntimeError("budget store unavailable")

    monkeypatch.setattr(engine, "get_budget", unavailable)
    with pytest.raises(RuntimeError, match="budget store unavailable"):
        broker.run("git status --short", str(tmp_path), task_id="task", record_verification=False)
    assert not broker._inflight

    def unexpected_snapshot(*_args, **_kwargs):
        raise AssertionError("read-only commands do not need rollback snapshots")

    monkeypatch.setattr("local_ai_hub.command_run._snapshot_rollback_scope", unexpected_snapshot)
    for _ in range(2):
        result = broker.run("git status --short", str(tmp_path), record_verification=False,
                            paths=["example.py"])
        assert result["success"]
        assert not broker._inflight
