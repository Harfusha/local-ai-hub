from __future__ import annotations

import sys
import json
import types
from pathlib import Path

import pytest

import tools
import tools.hubctl as hubctl


def _invoke(monkeypatch, *args: str) -> int:
    monkeypatch.setattr(sys, "argv", ["hubctl.py", *args])
    return hubctl.main()


def test_hubctl_status_dispatch_reports_offline(monkeypatch, capsys):
    monkeypatch.setattr(hubctl, "status", lambda *_args: {"running": False})
    monkeypatch.setattr(hubctl, "load_config", lambda *_args: {})

    assert _invoke(monkeypatch, "status") == 0
    assert "Local AI Hub: Offline (stopped)" in capsys.readouterr().out


def test_hubctl_start_dispatch_calls_start_and_reports_result(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(hubctl, "start", lambda: calls.append("start") or True)

    assert _invoke(monkeypatch, "start") == 0
    assert calls == ["start"]
    assert capsys.readouterr().out.strip() == "started"


def test_hubctl_stop_dispatch_calls_stop_and_reports_failure(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(hubctl, "stop", lambda: calls.append("stop") or False)

    assert _invoke(monkeypatch, "stop") == 1
    assert calls == ["stop"]
    assert capsys.readouterr().out.strip() == "stop failed"


def test_hubctl_json_mode_reports_argument_errors_as_json(monkeypatch, capsys):
    with pytest.raises(SystemExit) as exit_info:
        _invoke(monkeypatch, "changes", "--continuation-token", "abc", "--changed-path", "src/file.py", "--json")

    assert exit_info.value.code == 2
    result = json.loads(capsys.readouterr().out)
    assert result["success"] is False
    assert "requires --root" in result["error"]
    assert result["terminal"] is True
    assert result["retryable"] is False


def test_hubctl_changes_summary_forwards_server_snapshot_cursor(monkeypatch, capsys, tmp_path):
    captured = {}

    class Client:
        def __init__(self, config_path=None):
            pass

        def post(self, path, payload, timeout=None):
            captured.update(path=path, payload=payload)
            return {"success": True, "continuation_token": "z" * 48, "commit_ready": False}

    monkeypatch.setattr(hubctl, "HubClient", Client)

    assert _invoke(
        monkeypatch, "changes", "summary", "--root", str(tmp_path), "--continuation-token", "c" * 48,
    ) == 0
    assert captured["path"] == "/api/repo/split_changes"
    assert captured["payload"]["continuation_token"] == "c" * 48
    assert '"continuation_token": "z' in capsys.readouterr().out


def test_hubctl_snapshot_cursor_requires_unscoped_summary(monkeypatch, tmp_path):
    with pytest.raises(SystemExit):
        _invoke(
            monkeypatch, "changes", "details", "--root", str(tmp_path), "--continuation-token", "c" * 48,
        )


def test_hubctl_delta_forwards_current_snapshot_revision(monkeypatch, capsys, tmp_path):
    captured = {}

    class Client:
        def __init__(self, config_path=None):
            pass

        def post(self, path, payload, timeout=None):
            captured.update(path=path, payload=payload)
            return {"success": True, "commit_ready": False}

    monkeypatch.setattr(hubctl, "HubClient", Client)
    current_revision = "a" * 64
    assert _invoke(
        monkeypatch, "changes", "delta", "--root", str(tmp_path),
        "--expected-revision", "b" * 64, "--current-observation-revision", current_revision,
    ) == 0
    assert captured["path"] == "/api/repo/split_changes"
    assert captured["payload"]["current_observed_change_set_id"] == current_revision
    capsys.readouterr()


def test_hubctl_delta_requires_both_summary_revisions(monkeypatch, tmp_path):
    for options in (
        ("--current-observation-revision", "a" * 64),
        ("--expected-revision", "b" * 64),
    ):
        with pytest.raises(SystemExit) as error:
            _invoke(monkeypatch, "changes", "delta", "--root", str(tmp_path), *options)
        assert error.value.code == 2


def test_hubctl_commit_reconcile_requires_apply_and_dispatches_locally(monkeypatch, capsys, tmp_path):
    from local_ai_hub import change_commit_journal, repository_scope, state_paths

    root = str(tmp_path.resolve())
    operation_id = "a" * 32
    calls = []

    class Journal:
        def __init__(self, _state_dir):
            pass

        def reconcile_published(self, scoped_root, scoped_operation_id):
            calls.append((scoped_root, scoped_operation_id))
            return {"success": True, "state": "published", "reconciled": True}

    monkeypatch.setattr(hubctl, "load_config", lambda *_args: {})
    monkeypatch.setattr(repository_scope, "authorized_repository_root", lambda _config, candidate: candidate)
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda _config: tmp_path / "state")
    monkeypatch.setattr(change_commit_journal, "CommitJournal", Journal)

    with pytest.raises(SystemExit) as error:
        _invoke(monkeypatch, "changes", "commit-reconcile", "--root", root, "--operation-id", operation_id, "--json")
    assert error.value.code == 2
    assert "requires --apply" in json.loads(capsys.readouterr().out)["error"]
    assert calls == []

    with pytest.raises(SystemExit) as error:
        _invoke(monkeypatch, "changes", "commit-reconcile", "--root", root, "--operation-id", operation_id,
                "--apply", "--changed-path", "src/ignored.py", "--json")
    assert error.value.code == 2
    assert "changes commit-reconcile does not accept --changed-path" in json.loads(capsys.readouterr().out)["error"]
    assert calls == []

    with pytest.raises(SystemExit) as error:
        _invoke(monkeypatch, "changes", "commit-reconcile", "--root", root, "--operation-id", operation_id,
                "--apply", "--head", "HEAD", "--json")
    assert error.value.code == 2
    assert "changes commit-reconcile does not accept --head" in json.loads(capsys.readouterr().out)["error"]
    assert calls == []

    assert _invoke(
        monkeypatch, "changes", "commit-reconcile", "--root", root, "--operation-id", operation_id, "--apply", "--json",
    ) == 0
    assert json.loads(capsys.readouterr().out)["reconciled"] is True
    assert calls == [(root, operation_id)]


def test_hubctl_changes_rejects_unused_options(monkeypatch, capsys, tmp_path):
    calls = []

    class Client:
        def __init__(self, **_kwargs):
            pass

        def post(self, path, payload, **_kwargs):
            calls.append((path, payload))
            return {"success": True}

    monkeypatch.setattr(hubctl, "HubClient", Client)
    with pytest.raises(SystemExit) as error:
        _invoke(monkeypatch, "changes", "summary", "--root", str(tmp_path), "--expected-tree", "deadbeef", "--json")

    assert error.value.code == 2
    assert "changes summary does not accept --expected-tree" in json.loads(capsys.readouterr().out)["error"]
    assert calls == []


def test_hubctl_restart_dispatch_stops_before_starting(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(hubctl, "stop", lambda: calls.append("stop") or True)
    monkeypatch.setattr(hubctl, "start", lambda: calls.append("start") or True)

    assert _invoke(monkeypatch, "restart") == 0
    assert calls == ["stop", "start"]
    assert capsys.readouterr().out.strip() == "restarted"


def test_hubctl_watch_dispatch_calls_monitor_and_returns_status(monkeypatch):
    calls = []
    monkeypatch.setattr(
        hubctl.subprocess,
        "call",
        lambda args: calls.append(args) or 7,
    )

    assert _invoke(monkeypatch, "watch") == 7
    assert len(calls) == 1
    assert calls[0][0] == sys.executable
    assert Path(calls[0][1]) == hubctl.ROOT / "tools" / "monitor.py"


def test_hubctl_rejects_legacy_dashboard_command(monkeypatch, capsys):
    with pytest.raises(SystemExit) as error:
        _invoke(monkeypatch, "dashboard")

    assert error.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


def test_hubctl_service_status_dispatch_reads_status_file(monkeypatch, tmp_path, capsys):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    payload = '{"running":true,"pid":321}'
    (state_dir / "supervisor.status.json").write_text(payload, encoding="utf-8")
    monkeypatch.setattr(
        hubctl,
        "load_config",
        lambda *_args: {"server": {"state_dir": str(state_dir)}},
    )

    assert _invoke(monkeypatch, "service-status") == 0
    assert capsys.readouterr().out.strip() == payload


def test_hubctl_clean_dispatch_forwards_full_clean_flag(monkeypatch, capsys):
    clean_calls = []
    clean_module = types.ModuleType("tools.clean")
    clean_module.clean = lambda root, all_clean=False: clean_calls.append((root, all_clean)) or (2, 3)
    monkeypatch.setitem(sys.modules, "tools.clean", clean_module)
    monkeypatch.setattr(tools, "clean", clean_module, raising=False)

    assert _invoke(monkeypatch, "clean", "--ports") == 0
    assert clean_calls == [(hubctl.ROOT, True)]
    assert "Cleaned 2 directories and 3 cache/build files." in capsys.readouterr().out


def test_hubctl_generate_dispatch_calls_generator_and_install(monkeypatch, capsys):
    generated = []
    configured = []
    generator_module = types.ModuleType("local_ai_hub.generator")
    generator_module.write_all_generated = lambda config, root, python_bin: generated.append(
        (config, root, python_bin)
    ) or {"files": ["generated"]}
    setup_module = types.ModuleType("tools.setup")
    setup_module.venv_python = lambda _root: Path(sys.executable)
    setup_module.expand = lambda _path: hubctl.ROOT
    setup_module.configure_agents = lambda *args: configured.append(args)
    monkeypatch.setitem(sys.modules, "local_ai_hub.generator", generator_module)
    monkeypatch.setitem(sys.modules, "tools.setup", setup_module)
    monkeypatch.setattr(tools, "setup", setup_module, raising=False)
    monkeypatch.setattr(
        hubctl,
        "load_config",
        lambda *_args: {
            "setup": {
                "install_dir": str(hubctl.ROOT),
                "install_agent_configs": False,
            }
        },
    )

    assert _invoke(monkeypatch, "generate", "--install") == 0
    assert len(generated) == 1
    assert generated[0][1] == hubctl.ROOT
    assert generated[0][2] == Path(sys.executable)
    assert len(configured) == 1
    assert '"success": true' in capsys.readouterr().out
