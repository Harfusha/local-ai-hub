from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest


def test_denied_scheduler_keeps_user_logon_startup(tmp_path, monkeypatch):
    from local_ai_hub import config
    monkeypatch.setattr(config, 'load_config', lambda *args, **_kwargs: {'server': {'state_dir': str(tmp_path)}})
    spec = importlib.util.spec_from_file_location('test_hub_service', Path(__file__).parents[1] / 'tools' / 'service.py')
    service = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(service)
    registry = MagicMock()
    monkeypatch.setitem(sys.modules, 'winreg', registry)
    monkeypatch.setattr(service.shutil, 'which', lambda name: None)
    monkeypatch.setattr(service, 'run', lambda *args, **kwargs: subprocess.CompletedProcess([], 1))
    monkeypatch.setattr(service, 'managed_service_running', lambda: False)
    start = MagicMock()
    monkeypatch.setattr(service, 'spawn_detached', start)

    assert service.install_windows() == 'windows-user-startup'
    assert registry.CreateKey.call_args.args[0] == registry.HKEY_CURRENT_USER
    assert registry.SetValueEx.call_args.args[1] == 'LocalAIHubSupervisor'
    assert 'service_entry.py' in registry.SetValueEx.call_args.args[4]
    start.assert_called_once()
    assert service.set_windows_user_startup(False)
    registry.DeleteValue.assert_called_once()


def test_windows_registration_quotes_entrypoint_in_install_path_with_spaces(tmp_path, monkeypatch):
    from local_ai_hub import config
    monkeypatch.setattr(config, "load_config", lambda *args, **kwargs: {"server": {"state_dir": str(tmp_path)}})
    spec = importlib.util.spec_from_file_location("service_quoted_registration", Path(__file__).parents[1] / "tools/service.py")
    service = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(service)
    install = tmp_path / "Local AI Hub"
    monkeypatch.setattr(service, "ROOT", install)
    monkeypatch.setattr(service, "PYWIN", install / ".venv/Scripts/pythonw.exe")
    monkeypatch.setattr(service.shutil, "which", lambda _name: "powershell")
    monkeypatch.setattr(service, "set_windows_user_startup", lambda _enabled: True)
    commands = []
    monkeypatch.setattr(service, "run", lambda cmd, **kwargs: commands.append(cmd) or subprocess.CompletedProcess(cmd, 0))

    assert service.install_windows() == "windows-logon-task"
    # PowerShell preserves single-quoted string bytes as the native argument
    # string; it must include the double quotes needed by Python on Windows.
    entrypoint = str(install / "tools/service_entry.py").replace("'", "''")
    assert f"-Argument '\"{entrypoint}\"'" in commands[0][-1]
    assert commands[1] == ["schtasks", "/Run", "/TN", "LocalAIHubSupervisor"]


@pytest.mark.parametrize("already_running", [False, True])
def test_windows_install_keeps_alternate_config_detached(tmp_path, monkeypatch, already_running):
    from local_ai_hub import config

    alternate = tmp_path / "alternate.toml"
    alternate.touch()
    default = tmp_path / "config.toml"
    default.touch()
    monkeypatch.setattr(config, "load_config", lambda *a, **k: {
        "_config_path": str(alternate), "server": {"state_dir": str(tmp_path / "state")},
    })
    spec = importlib.util.spec_from_file_location(
        "service_alternate_install", Path(__file__).parents[1] / "tools/service.py",
    )
    service = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(service)
    monkeypatch.setattr(service, "ROOT_CONFIG", default)
    monkeypatch.setattr(service, "managed_service_running", lambda: already_running)
    monkeypatch.setattr(service, "run", lambda *a, **k: pytest.fail("canonical task was touched"))
    monkeypatch.setattr(service, "set_windows_user_startup", lambda _: pytest.fail("user startup was touched"))
    spawn = MagicMock()
    monkeypatch.setattr(service, "spawn_detached", spawn)

    assert service.install_windows() == "detached-fallback"
    assert spawn.call_count == int(not already_running)


@pytest.mark.parametrize("platform", ["linux", "darwin"])
@pytest.mark.parametrize("runtime_stopped", [True, False])
def test_detached_posix_stop_depends_on_verified_process_shutdown(tmp_path, monkeypatch, platform, runtime_stopped):
    from local_ai_hub import config
    monkeypatch.setattr(config, "load_config", lambda *args, **kwargs: {"server": {"state_dir": str(tmp_path)}})
    spec = importlib.util.spec_from_file_location("service_detached_stop", Path(__file__).parents[1] / "tools/service.py")
    service = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(service)
    monkeypatch.setattr(service, "os", SimpleNamespace(name="posix"))
    monkeypatch.setattr(service, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(service.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(service.shutil, "which", lambda _name: None)
    monkeypatch.setattr(service, "run", lambda *args, **kwargs: pytest.fail("no registered service to control"))
    monkeypatch.setattr(service, "kill_supervisor", lambda: runtime_stopped)
    monkeypatch.setattr(service, "kill_hub", lambda: True)
    monkeypatch.setattr(service, "stop_managed_ollama", lambda: True)
    monkeypatch.setattr(service, "find_listening_pid", lambda _port: None)

    result = service.native_stop()

    assert result["success"] is runtime_stopped
    assert result["stopped"] is runtime_stopped
    assert result["service_manager"]["supported"] is False
    assert result["errors"] == ([] if runtime_stopped else ["supervisor_stop_unverified"])
    assert service.DISABLED.is_file()


def test_registered_linux_service_without_systemctl_does_not_confirm_stop(tmp_path, monkeypatch):
    from local_ai_hub import config
    monkeypatch.setattr(config, "load_config", lambda *args, **kwargs: {"server": {"state_dir": str(tmp_path)}})
    spec = importlib.util.spec_from_file_location("service_missing_manager", Path(__file__).parents[1] / "tools/service.py")
    service = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(service)
    unit = tmp_path / ".config/systemd/user/local-ai-hub.service"
    unit.parent.mkdir(parents=True)
    unit.write_text("[Service]\nRestart=always\n", encoding="utf-8")
    monkeypatch.setattr(service, "os", SimpleNamespace(name="posix"))
    monkeypatch.setattr(service, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(service.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(service.shutil, "which", lambda _name: None)
    monkeypatch.setattr(service, "kill_supervisor", lambda: True)
    monkeypatch.setattr(service, "kill_hub", lambda: True)
    monkeypatch.setattr(service, "stop_managed_ollama", lambda: True)
    monkeypatch.setattr(service, "find_listening_pid", lambda _port: None)

    result = service.native_stop()

    assert result["success"] is False
    assert result["service_manager"]["supported"] is True
    assert result["errors"] == ["systemctl_stop_failed"]


@pytest.mark.skipif(os.name != "nt", reason="Windows service launcher only")
def test_wmi_spawn_detached_passes_active_config(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location('test_hub_service_wmi', Path(__file__).parents[1] / 'tools' / 'service.py')
    service = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(service)

    called = []
    monkeypatch.setattr(service, "all_supervisor_pids", lambda: [])
    monkeypatch.setattr(service, "supervisor_pid", lambda: 0)
    monkeypatch.setattr(service, "_ACTIVE_CONFIG_ARG", "C:\\custom\\config.toml")
    monkeypatch.setattr(service.shutil, "which", lambda name: "powershell.exe")
    monkeypatch.setattr(service, "run", lambda cmd, **kwargs: called.append(cmd) or subprocess.CompletedProcess([], 0))

    service.spawn_detached()

    assert len(called) == 1
    script = " ".join(str(x) for x in called[0])
    assert "--config" in script
    assert "C:\\custom\\config.toml" in script


def test_native_start_does_not_spawn_duplicate_after_scheduler_race(monkeypatch):
    module = importlib.util.spec_from_file_location(
        "test_hub_service_native_start", Path(__file__).parents[1] / "tools" / "service.py"
    )
    service = importlib.util.module_from_spec(module)
    module.loader.exec_module(service)

    monkeypatch.setattr(service, "mark_managed", lambda: None)
    monkeypatch.setattr(service, "mark_disabled", lambda _disabled: None)
    monkeypatch.setattr(service, "run", lambda *args, **kwargs: subprocess.CompletedProcess([], 1))
    monkeypatch.setattr(service, "supervisor_pid", iter([0, 4321]).__next__)
    spawn = MagicMock()
    monkeypatch.setattr(service, "spawn_detached", spawn)

    service.native_start()

    spawn.assert_not_called()


def test_startup_wait_uses_configured_cold_start_grace(monkeypatch):
    module = importlib.util.spec_from_file_location(
        "test_hub_service_startup_grace", Path(__file__).parents[1] / "tools" / "service.py"
    )
    service = importlib.util.module_from_spec(module)
    module.loader.exec_module(service)

    monkeypatch.setattr(service, "CFG", {"headless": {"startup_grace_seconds": 75}})
    assert service._startup_wait_seconds() == 105.0

    monkeypatch.setattr(service, "CFG", {"headless": {"startup_grace_seconds": 999}})
    assert service._startup_wait_seconds() == 330.0

    monkeypatch.setattr(service, "CFG", {"headless": {"startup_grace_seconds": "invalid"}})
    assert service._startup_wait_seconds() == 150.0


@pytest.mark.skipif(os.name != "nt", reason="Windows service launcher only")
def test_all_supervisor_pids_does_not_match_its_own_powershell_query(monkeypatch):
    module = importlib.util.spec_from_file_location(
        "test_hub_service_process_query", Path(__file__).parents[1] / "tools" / "service.py"
    )
    service = importlib.util.module_from_spec(module)
    module.loader.exec_module(service)

    commands = []
    monkeypatch.setattr(service, "supervisor_pid", lambda: 0)
    monkeypatch.setattr(
        service.subprocess,
        "run",
        lambda cmd, **kwargs: commands.append(cmd) or subprocess.CompletedProcess(cmd, 0, stdout="", stderr=""),
    )

    assert service.all_supervisor_pids() == []
    script = commands[0][-1]
    assert "-Filter" in script
    assert "python.exe" in script


def test_kill_hub_terminates_verified_listener_child_before_launcher(tmp_path, monkeypatch):
    module = importlib.util.spec_from_file_location(
        "test_hub_service_child_cleanup", Path(__file__).parents[1] / "tools" / "service.py"
    )
    service = importlib.util.module_from_spec(module)
    module.loader.exec_module(service)
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    launcher_pid = 101
    listener_pid = 202
    launcher_owner = {
        "pid": launcher_pid,
        "role": "hub",
        "state_dir": str(state_dir),
        "executable": "launcher.exe",
    }
    listener_owner = {
        "pid": listener_pid,
        "role": "hub",
        "state_dir": str(state_dir),
        "executable": "pythonw.exe",
    }
    (state_dir / "hub.owner.json").write_text(json.dumps(launcher_owner), encoding="utf-8")
    (state_dir / "hub.pid").write_text(str(listener_pid), encoding="utf-8")
    monkeypatch.setattr(service, "STATE", state_dir)
    monkeypatch.setattr(service, "find_listening_pid", lambda _port: listener_pid)
    monkeypatch.setattr(service, "process_owner_state", lambda *_args: "owned")
    monkeypatch.setattr(service, "pid_alive", lambda _pid: True)
    monkeypatch.setattr(
        service,
        "process_parent_pid",
        lambda pid: launcher_pid if pid == listener_pid else None,
        raising=False,
    )
    monkeypatch.setattr(
        service,
        "process_owner_record",
        lambda pid, *_args: listener_owner if pid == listener_pid else None,
        raising=False,
    )
    stopped = []

    def terminate(owner, *_args, **_kwargs):
        stopped.append(owner["pid"])
        return True

    monkeypatch.setattr(service, "terminate_owned_process", terminate)
    monkeypatch.setattr(service, "_role_stopped", lambda _role: True)

    assert service.kill_hub() is True
    assert stopped == [listener_pid, launcher_pid]


def test_kill_hub_ignores_dead_stale_listener_pid(tmp_path, monkeypatch):
    module = importlib.util.spec_from_file_location(
        "test_hub_service_stale_listener", Path(__file__).parents[1] / "tools" / "service.py"
    )
    service = importlib.util.module_from_spec(module)
    module.loader.exec_module(service)
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    launcher_pid, stale_listener_pid = 101, 202
    owner = {
        "pid": launcher_pid,
        "role": "hub",
        "state_dir": str(state_dir),
        "executable": "launcher.exe",
    }
    (state_dir / "hub.owner.json").write_text(json.dumps(owner), encoding="utf-8")
    (state_dir / "hub.pid").write_text(str(stale_listener_pid), encoding="utf-8")
    monkeypatch.setattr(service, "STATE", state_dir)
    monkeypatch.setattr(service, "find_listening_pid", lambda _port: None)
    monkeypatch.setattr(service, "process_owner_state", lambda *_args: "owned")
    monkeypatch.setattr(service, "pid_alive", lambda pid: pid != stale_listener_pid)
    monkeypatch.setattr(
        service,
        "process_parent_pid",
        lambda _pid: pytest.fail("dead stale listener PID must not be inspected"),
    )
    stopped = []
    monkeypatch.setattr(
        service,
        "terminate_owned_process",
        lambda process_owner, *_args, **_kwargs: stopped.append(process_owner["pid"]) or True,
    )
    monkeypatch.setattr(service, "_role_stopped", lambda _role: True)

    assert service.kill_hub() is True
    assert stopped == [launcher_pid]


def test_kill_hub_accepts_process_exiting_after_terminate_failure(tmp_path, monkeypatch):
    module = importlib.util.spec_from_file_location(
        "test_hub_service_terminate_race", Path(__file__).parents[1] / "tools" / "service.py"
    )
    service = importlib.util.module_from_spec(module)
    module.loader.exec_module(service)
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    pid = 101
    owner = {
        "pid": pid,
        "role": "hub",
        "state_dir": str(state_dir),
        "executable": "launcher.exe",
    }
    (state_dir / "hub.owner.json").write_text(json.dumps(owner), encoding="utf-8")
    (state_dir / "hub.pid").write_text(str(pid), encoding="utf-8")
    monkeypatch.setattr(service, "STATE", state_dir)
    monkeypatch.setattr(service, "find_listening_pid", lambda _port: None)
    monkeypatch.setattr(service, "process_owner_state", lambda *_args: "owned")
    monkeypatch.setattr(service, "pid_alive", lambda _pid: False)
    monkeypatch.setattr(service, "terminate_owned_process", lambda *_args, **_kwargs: False)

    assert service.kill_hub() is True


@pytest.mark.parametrize(
    ("alternate_config", "probe_code", "disable_code", "backend", "reason", "expected_calls"),
    [
        pytest.param(True, 1, 1, "detached", "", [], id="alternate-config"),
        pytest.param(False, 3, 0, "detached", "", ["probe", "probe"], id="foreign-task"),
        pytest.param(False, 2, 0, "windows-user-startup", "", ["probe", "probe"], id="user-startup"),
        pytest.param(
            False, 0, 0, "schtasks", "", ["probe", "disable", "probe", "enable", "run"],
            id="owned-task",
        ),
        pytest.param(
            False, 0, 1, "schtasks", "schtasks_stop_failed",
            ["probe", "disable", "probe", "enable", "run"], id="owned-task-stop-failure",
        ),
        pytest.param(
            False, 124, 0, "schtasks", "schtasks_stop_timeout", ["probe", "probe"],
            id="unknown-ownership",
        ),
    ],
)
def test_windows_lifecycle_only_controls_owned_scheduler_task(
    tmp_path, monkeypatch, alternate_config, probe_code, disable_code, backend, reason, expected_calls,
):
    module = importlib.util.spec_from_file_location(
        "test_hub_service_manager_scope", Path(__file__).parents[1] / "tools" / "service.py"
    )
    service = importlib.util.module_from_spec(module)
    module.loader.exec_module(service)
    config_path = tmp_path / "config.toml"
    config_path.touch()
    alternate_path = tmp_path / "isolated.toml"
    alternate_path.touch()
    monkeypatch.setattr(service, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(service, "ROOT_CONFIG", config_path)
    monkeypatch.setattr(service, "_ACTIVE_CONFIG_ARG", str(alternate_path if alternate_config else config_path))
    monkeypatch.setattr(service, "DISABLED", tmp_path / "service.disabled")
    monkeypatch.setattr(service, "MANAGED", tmp_path / "service.managed")
    monkeypatch.setattr(service, "CFG", {"server": {"port": 29865}})
    monkeypatch.setattr(service.shutil, "which", lambda _name: "powershell")
    monkeypatch.setattr(service, "kill_supervisor", lambda: True)
    monkeypatch.setattr(service, "kill_hub", lambda: True)
    monkeypatch.setattr(service, "find_listening_pid", lambda _port: None)
    monkeypatch.setattr(service, "stop_managed_ollama", lambda: True)
    monkeypatch.setattr(service, "supervisor_pid", lambda: 0)
    spawn = MagicMock()
    monkeypatch.setattr(service, "spawn_detached", spawn)
    calls = []

    def fake_probe(powershell, _script):
        calls.append("probe")
        return subprocess.CompletedProcess([powershell], probe_code, stdout=b"")

    def fake_run(command, **_kwargs):
        assert command[:4] in (
            ["schtasks", "/Change", "/TN", "LocalAIHubSupervisor"],
            ["schtasks", "/Run", "/TN", "LocalAIHubSupervisor"],
        )
        action = command[-1].lstrip("/").lower() if command[1] == "/Change" else "run"
        calls.append(action)
        code = disable_code if action == "disable" else 0
        return subprocess.CompletedProcess(command, code)

    monkeypatch.setattr(service, "_run_windows_service_probe", fake_probe)
    monkeypatch.setattr(service, "run", fake_run)
    stopped = service.native_stop()
    assert service.DISABLED.exists()
    service.native_start()
    assert not service.DISABLED.exists()
    assert service.MANAGED.exists()

    assert stopped["stopped"] is True
    assert stopped["success"] is (not reason)
    assert stopped["service_manager"]["backend"] == backend
    assert stopped["service_manager"]["reason"] == reason
    assert calls == expected_calls
    assert spawn.call_count == (0 if "run" in expected_calls else 1)


def test_native_stop_rechecks_hub_after_listener_closes(tmp_path, monkeypatch):
    module = importlib.util.spec_from_file_location(
        "test_hub_service_stop_final_check", Path(__file__).parents[1] / "tools" / "service.py"
    )
    service = importlib.util.module_from_spec(module)
    module.loader.exec_module(service)
    monkeypatch.setattr(service, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(service, "CFG", {"server": {"port": 11435}})
    monkeypatch.setattr(service, "mark_disabled", lambda _disabled: None)
    monkeypatch.setattr(
        service,
        "run",
        lambda command, **_kwargs: subprocess.CompletedProcess(command, 0, stdout="", stderr=""),
    )
    monkeypatch.setattr(service, "kill_supervisor", lambda: True)
    monkeypatch.setattr(service, "kill_hub", lambda: False)
    monkeypatch.setattr(service, "find_listening_pid", lambda _port: None)
    monkeypatch.setattr(service, "_role_stopped", lambda role: role == "hub")
    monkeypatch.setattr(service, "stop_managed_ollama", lambda: True)

    result = service.native_stop()

    assert result["success"] is True
    assert result["hub_stopped"] is True


def test_kill_hub_does_not_signal_unverified_listener_child(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "test_hub_service_unverified_child",
        Path(__file__).parents[1] / "tools" / "service.py",
    )
    service = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(service)
    launcher_pid, listener_pid = 101, 202
    owner = {
        "pid": launcher_pid,
        "role": "hub",
        "state_dir": str(tmp_path),
        "executable": "launcher.exe",
    }
    (tmp_path / "hub.owner.json").write_text(json.dumps(owner), encoding="utf-8")
    (tmp_path / "hub.pid").write_text(str(listener_pid), encoding="utf-8")
    monkeypatch.setattr(service, "STATE", tmp_path)
    monkeypatch.setattr(service, "find_listening_pid", lambda _port: listener_pid)
    monkeypatch.setattr(service, "process_owner_state", lambda *_args: "owned")
    monkeypatch.setattr(service, "pid_alive", lambda _pid: True)
    monkeypatch.setattr(service, "process_parent_pid", lambda _pid: 303)
    stopped = []
    monkeypatch.setattr(
        service,
        "terminate_owned_process",
        lambda process_owner, *_args, **_kwargs: stopped.append(process_owner["pid"]) or True,
    )

    assert service.kill_hub() is False
    assert stopped == []


@pytest.mark.parametrize(
    ("snapshot", "supervisor_alive", "expected"),
    [
        ("degraded", False, {"state": "stopped", "pid": 0, "hub_pid": 0}),
        ("starting", True, {"state": "unavailable", "pid": 101, "hub_pid": 0}),
        ("cooldown", True, {"state": "cooldown", "pid": 101, "hub_pid": 0}),
        (None, False, {"state": "unknown"}),
    ],
)
def test_offline_service_status_reports_only_verified_pids(
    snapshot, supervisor_alive, expected, tmp_path, monkeypatch, capsys,
):
    from local_ai_hub import config

    monkeypatch.setattr(config, "load_config", lambda *args, **kwargs: {"server": {"state_dir": str(tmp_path)}})
    spec = importlib.util.spec_from_file_location(
        "test_hub_service_offline_status", Path(__file__).parents[1] / "tools" / "service.py",
    )
    service = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(service)
    status = {"state": snapshot, "pid": 101, "hub_pid": 202} if snapshot else []
    (tmp_path / "supervisor.status.json").write_text(json.dumps(status), encoding="utf-8")
    for role, pid in (("supervisor", 101), ("hub", 202)):
        (tmp_path / f"{role}.pid").write_text(str(pid), encoding="utf-8")
        (tmp_path / f"{role}.owner.json").write_text(json.dumps({"pid": pid}), encoding="utf-8")
    monkeypatch.setattr(service, "pid_alive", lambda pid: pid == 101 and supervisor_alive)
    monkeypatch.setattr(
        service, "process_owner_state",
        lambda owner, *_args: "owned" if service.pid_alive(owner["pid"]) else "stale",
    )
    client = MagicMock(return_value=SimpleNamespace(_online=lambda: False))
    monkeypatch.setattr(service, "HubClient", client)
    monkeypatch.setattr(sys, "argv", ["service.py", "status"])

    assert service.main() == 1
    result = json.loads(capsys.readouterr().out)
    for key, value in expected.items():
        assert result[key] == value
    assert result["hub_online"] is False
    assert client.call_args.kwargs["auto_start"] is False
