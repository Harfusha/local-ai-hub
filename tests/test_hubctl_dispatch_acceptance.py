from __future__ import annotations

import sys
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


def test_hubctl_rejects_retired_dashboard_alias(monkeypatch, capsys):
    with pytest.raises(SystemExit) as exc_info:
        _invoke(monkeypatch, "dashboard")

    assert exc_info.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


def test_hubctl_execution_can_run_server_critic(monkeypatch, tmp_path, capsys):
    calls = []

    class Client:
        def __init__(self, **_kwargs):
            pass

        def coord(self, action, **kwargs):
            calls.append((action, kwargs))
            return {"success": True, "critic_review": {"status": "unavailable", "reason": "no route"}}

        def verify_completion(self, task_id, *, root):
            calls.append(("verify_completion", {"task_id": task_id, "root": root}))
            return {"success": True, "completion": {"complete": False, "execution": {
                "critic_review_required": True, "critic_review_blocker": "no route",
                "ready_for_completion_attempt": False, "coverage": {"verified": 0, "total": 1},
            }}}

    monkeypatch.setattr(hubctl, "HubClient", Client)
    assert _invoke(monkeypatch, "execution", "--task-id", "task-1", "--root", str(tmp_path), "--critic-review") == 2
    assert calls[0] == ("critic_review", {"root": str(tmp_path), "task_id": "task-1"})
    assert calls[1][0] == "verify_completion"
    output = capsys.readouterr().out
    assert "Critic review: unavailable" in output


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


def test_execution_cli_uses_authoritative_read_only_status(monkeypatch, capsys, tmp_path):
    calls = []

    class Client:
        def verify_completion(self, task_id, *, root):
            calls.append((task_id, root))
            return {"success": True, "completion": {"complete": False, "execution": {
                "coverage": {"verified": 1, "total": 2},
                "dimensions": {"review": {"verified": 1, "total": 2}},
                "next_obligation": {"criterion": "review b"},
                "ready_for_completion_attempt": False,
            }}}

    monkeypatch.setattr(hubctl, "HubClient", lambda **kwargs: Client())
    assert _invoke(monkeypatch, "execution", "--task-id", "task-1", "--root", str(tmp_path)) == 2
    assert calls == [("task-1", str(tmp_path.resolve()))]
    assert "Next obligation: review b" in capsys.readouterr().out
