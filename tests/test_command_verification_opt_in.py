from local_ai_hub.command_broker import CommandBroker


def test_task_bound_command_only_records_requested_verification(tmp_path, monkeypatch):
    broker = CommandBroker({"server": {"state_dir": str(tmp_path / "state")}},
                           artifacts=None, repo_state=None)
    monkeypatch.setattr(broker, "classify", lambda _: {
        "class": "validation", "allowed": True, "cacheable": True,
    })
    monkeypatch.setattr(broker, "_project_environment", lambda *a: ("", {}, None))
    monkeypatch.setattr(broker, "_tool_identity", lambda *a, **k: "tool")
    monkeypatch.setattr(broker, "_attempt_key", lambda *a, **k: "attempt")
    monkeypatch.setattr(broker, "_key", lambda *a, **k: (
        "key", {"fingerprint": "revision", "root": str(tmp_path)},
    ))
    monkeypatch.setattr(broker, "_unavailable_executable", lambda *a, **k: None)
    monkeypatch.setattr(broker, "_execute", lambda *a, **k: {
        "success": True, "stdout": "ok", "stderr": "", "duration_ms": 1,
    })
    monkeypatch.setattr(broker, "_extract_diagnostics", lambda _: [])
    recorded = []
    monkeypatch.setattr(broker, "_record_command_verification", lambda *a, **k: recorded.append(k))
    assert broker.run("git status --short", str(tmp_path), task_id="task")["success"]
    assert broker.run("git status --short", str(tmp_path), task_id="task")["cache_hit"]
    assert recorded == []
    assert broker.run("git status --short", str(tmp_path), task_id="task",
                      record_verification=True)["success"]
    assert len(recorded) == 1
