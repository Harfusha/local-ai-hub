from local_ai_hub.command_broker import CommandBroker


def test_readonly_command_paths_do_not_trigger_rollback_snapshot(tmp_path, monkeypatch):
    broker = CommandBroker({"server": {"state_dir": str(tmp_path / "state")}},
                           artifacts=None, repo_state=None)
    monkeypatch.setattr(broker, "classify", lambda _: {
        "class": "validation", "allowed": True, "cacheable": False,
    })
    monkeypatch.setattr(broker, "_project_environment", lambda *_: ("", {}, None))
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
    monkeypatch.setattr(broker, "_record_command_verification", lambda *a, **k: None)

    def unexpected(*a, **k):
        raise AssertionError("read-only command must not snapshot files")

    monkeypatch.setattr("local_ai_hub.command_run._snapshot_rollback_scope", unexpected)
    result = broker.run("git status --short", str(tmp_path), paths=["example.py"],
                        record_verification=False)
    assert result["success"], result
