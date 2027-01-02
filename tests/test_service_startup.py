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


@pytest.mark.parametrize("action", ["start", "restart"])
@pytest.mark.parametrize("start_state", ["preexisting", "scheduler_race"])
def test_start_timeout_skips_cleanup_without_attempt_identity(
    tmp_path, monkeypatch, capsys, action, start_state
):
    from local_ai_hub import config

    monkeypatch.setattr(
        config,
        "load_config",
        lambda *_args, **_kwargs: {
            "server": {"state_dir": str(tmp_path / "state"), "port": 29865},
        },
    )
    spec = importlib.util.spec_from_file_location(
        "service_start_timeout_owner_contract",
        Path(__file__).parents[1] / "tools" / "service.py",
    )
    service = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(service)

    monkeypatch.setattr(service, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(service, "mark_managed", lambda: None)
    monkeypatch.setattr(service, "mark_disabled", lambda _disabled: None)
    monkeypatch.setattr(
        service, "_windows_service_manager", lambda: ("schtasks", 0)
    )

    if start_state == "preexisting":
        pids = [101]
        commands = []
    else:
        pids = [0, 202]
        commands = [
            subprocess.CompletedProcess([], 0),
            subprocess.CompletedProcess([], 1),
        ]

    monkeypatch.setattr(service, "supervisor_pid", MagicMock(side_effect=pids))
    monkeypatch.setattr(service, "run", MagicMock(side_effect=commands))
    spawn = MagicMock()
    monkeypatch.setattr(service, "spawn_detached", spawn)
    monkeypatch.setattr(service, "wait_for_hub", lambda: False)

    kill_hub = MagicMock()
    kill_supervisor = MagicMock()
    monkeypatch.setattr(service, "kill_hub", kill_hub)
    monkeypatch.setattr(service, "kill_supervisor", kill_supervisor)

    if action == "restart":
        monkeypatch.setattr(
            service, "native_stop", MagicMock(return_value={"success": True})
        )
        monkeypatch.setattr(service.time, "sleep", lambda _seconds: None)

    monkeypatch.setattr(service.sys, "argv", ["service.py", action])

    assert service.main() == 1

    output = json.loads(capsys.readouterr().out)
    assert output["success"] is False
    assert output["cleanup"] == {
        "status": "skipped",
        "reason": "start_attempt_ownership_unavailable",
    }
    kill_hub.assert_not_called()
    kill_supervisor.assert_not_called()
    spawn.assert_not_called()


def test_denied_scheduler_keeps_user_logon_startup(tmp_path, monkeypatch):
    from local_ai_hub import config
    monkeypatch.setattr(config, 'load_config', lambda *args, **_kwargs: {'server': {'state_dir': str(tmp_path)}})
    spec = importlib.util.spec_from_file_location('test_hub_service', Path(__file__).parents[1] / 'tools' / 'service.py')
    service = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(service)
    runtime_root = tmp_path / "Selected Runtime Root"
    active_config = runtime_root / "Hub Config.toml"
    active_config.parent.mkdir(parents=True)
    active_config.touch()
    monkeypatch.setattr(service, "ROOT", runtime_root)
    monkeypatch.setattr(service, "PYWIN", runtime_root / ".venv/Scripts/pythonw.exe")
    monkeypatch.setattr(service, "ROOT_CONFIG", active_config)
    monkeypatch.setattr(service, "_ACTIVE_CONFIG_ARG", str(active_config))
    monkeypatch.setattr(service, "_windows_service_command_line", lambda: 'C:\\h\\pythonw.exe C:\\h\\service_entry.py --config C:\\h\\config.toml')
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
    args = service._windows_service_entry_args()
    assert args[:3] == ["-X", "utf8", str(runtime_root / "tools" / "service_entry.py")]
    assert args[-1] == "--config-from-root"
    assert registry.SetValueEx.call_args.args[4] == service._windows_service_command_line()
    start.assert_called_once()
    assert service.set_windows_user_startup(False)
    registry.DeleteValue.assert_called_once()


def test_install_root_migration_refuses_second_startup_route_when_task_replace_fails(tmp_path, monkeypatch):
    from local_ai_hub import config

    monkeypatch.setattr(config, "load_config", lambda *args, **kwargs: {"server": {"state_dir": str(tmp_path)}})
    spec = importlib.util.spec_from_file_location(
        "service_install_root_migration", Path(__file__).parents[1] / "tools" / "service.py",
    )
    service = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(service)
    monkeypatch.setattr(service, "os", SimpleNamespace(name="nt", environ={
        "LOCAL_AI_HUB_INSTALL_ROOT_MIGRATION": "1",
    }))
    monkeypatch.setattr(service.shutil, "which", lambda _name: None)
    monkeypatch.setattr(service, "run", lambda command, **kwargs: subprocess.CompletedProcess(command, 1))
    startup = MagicMock(side_effect=lambda _enabled: pytest.fail("migration must not add another startup route"))
    monkeypatch.setattr(service, "set_windows_user_startup", startup)

    with pytest.raises(RuntimeError, match="migration refused a second startup entry"):
        service.install_windows()

    startup.assert_not_called()


def test_windows_registration_quotes_entrypoint_in_install_path_with_spaces(tmp_path, monkeypatch):
    from local_ai_hub import config
    monkeypatch.setattr(config, "load_config", lambda *args, **kwargs: {"server": {"state_dir": str(tmp_path)}})
    spec = importlib.util.spec_from_file_location("service_quoted_registration", Path(__file__).parents[1] / "tools/service.py")
    service = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(service)
    install = tmp_path / "Local AI Hub"
    install.mkdir(parents=True)
    monkeypatch.setattr(service, "ROOT", install)
    monkeypatch.setattr(service, "PYWIN", install / ".venv/Scripts/pythonw.exe")
    active_config = install / "Hub Config.toml"
    active_config.touch()
    monkeypatch.setattr(service, "ROOT_CONFIG", active_config)
    monkeypatch.setattr(service, "_ACTIVE_CONFIG_ARG", str(active_config))
    monkeypatch.setattr(service.shutil, "which", lambda _name: "powershell")
    monkeypatch.setattr(service, "set_windows_user_startup", lambda _enabled: True)
    commands = []
    monkeypatch.setattr(service, "run", lambda cmd, **kwargs: commands.append(cmd) or subprocess.CompletedProcess(cmd, 0))

    assert service.install_windows() == "windows-logon-task"
    # Scheduler invokes the selected entrypoint directly and preserves config.
    args = service._windows_service_entry_args()
    assert args[:3] == ["-X", "utf8", str(install / "tools" / "service_entry.py")]
    assert args[-1] == "--config-from-root"
    expected_arguments = subprocess.list2cmdline(args).replace("'", "''")
    assert f"-Argument '{expected_arguments}'" in commands[0][-1]
    assert commands[1] == ["schtasks", "/Run", "/TN", "LocalAIHubSupervisor"]


@pytest.mark.parametrize(
    ("command", "fits"),
    [("x" * 260, True), ("x" * 261, False), ("😀" * 130, True), ("😀" * 131, False)],
)
def test_windows_run_command_limit_counts_utf16_units(tmp_path, monkeypatch, command, fits):
    from local_ai_hub import config

    monkeypatch.setattr(config, "load_config", lambda *args, **kwargs: {"server": {"state_dir": str(tmp_path)}})
    spec = importlib.util.spec_from_file_location("service_run_command_limit", Path(__file__).parents[1] / "tools/service.py")
    service = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(service)

    assert (service._utf16_units(command) <= service.WINDOWS_RUN_COMMAND_MAX_UTF16_UNITS) is fits


def test_windows_entrypoint_sets_its_resolved_root_and_explicit_config_before_supervisor(
    tmp_path, monkeypatch
):
    spec = importlib.util.spec_from_file_location(
        "service_entry_root_binding", Path(__file__).parents[1] / "tools" / "service_entry.py"
    )
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)
    root = tmp_path / "Selected Install With Spaces"
    root.mkdir()
    active_config = tmp_path / "Config With Spaces.toml"
    active_config.touch()
    entry.ROOT = root.resolve()

    observed = {}
    supervisor = SimpleNamespace(main=lambda: observed.update(os.environ) or 0)
    monkeypatch.setitem(sys.modules, "local_ai_hub.supervisor", supervisor)
    monkeypatch.setenv(entry.INSTALL_ROOT_ENV, str(tmp_path / "Stale Install"))
    monkeypatch.setenv("LOCAL_AI_CONFIG", str(tmp_path / "Stale Config.toml"))
    monkeypatch.setattr(entry.os, "chdir", lambda _path: None)
    monkeypatch.setattr(entry.sys, "path", list(entry.sys.path))

    assert entry.main(["service_entry.py", "--config", str(active_config)]) == 0
    assert observed[entry.INSTALL_ROOT_ENV] == str(root.resolve())
    assert observed["LOCAL_AI_CONFIG"] == str(active_config.resolve())


def test_windows_direct_logon_command_preserves_alternate_config_with_spaces_under_limit(
    tmp_path, monkeypatch
):
    from local_ai_hub import config

    monkeypatch.setattr(
        config, "load_config", lambda *_args, **_kwargs: {"server": {"state_dir": str(tmp_path)}}
    )
    spec = importlib.util.spec_from_file_location(
        "service_alternate_config_command", Path(__file__).parents[1] / "tools" / "service.py"
    )
    service = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(service)

    install = Path("C:/Selected Install With Spaces")
    active_config = Path("C:/Alternate Hub Config.toml")
    monkeypatch.setattr(service, "ROOT", install)
    monkeypatch.setattr(service, "PYWIN", install / ".venv" / "Scripts" / "pythonw.exe")
    monkeypatch.setattr(service, "ROOT_CONFIG", install / "config.toml")
    monkeypatch.setattr(service, "_ACTIVE_CONFIG_ARG", str(active_config))

    arguments = service._windows_service_entry_args()
    command = service._windows_service_command_line()

    assert arguments[-2:] == ["--config", str(active_config)]
    assert command == subprocess.list2cmdline([str(service.PYWIN), *arguments])
    assert service._utf16_units(command) <= service.WINDOWS_RUN_COMMAND_MAX_UTF16_UNITS


def test_windows_entrypoint_uses_install_config_instead_of_stale_inherited_config(
    tmp_path, monkeypatch
):
    spec = importlib.util.spec_from_file_location(
        "service_entry_root_config", Path(__file__).parents[1] / "tools" / "service_entry.py"
    )
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)
    root = tmp_path / "Selected Install With Spaces"
    root.mkdir()
    root_config = root / "config.toml"
    root_config.touch()
    entry.ROOT = root.resolve()

    observed = {}
    supervisor = SimpleNamespace(main=lambda: observed.update(os.environ) or 0)
    monkeypatch.setitem(sys.modules, "local_ai_hub.supervisor", supervisor)
    monkeypatch.setenv(entry.INSTALL_ROOT_ENV, str(tmp_path / "Stale Install"))
    monkeypatch.setenv("LOCAL_AI_CONFIG", str(tmp_path / "Stale Config.toml"))
    monkeypatch.setattr(entry.os, "chdir", lambda _path: None)
    monkeypatch.setattr(entry.sys, "path", list(entry.sys.path))

    assert entry.main(["service_entry.py", "--config-from-root"]) == 0
    assert observed[entry.INSTALL_ROOT_ENV] == str(root.resolve())
    assert observed["LOCAL_AI_CONFIG"] == str(root_config.resolve())


def test_windows_entrypoint_fails_closed_when_install_config_is_missing(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "service_entry_missing_root_config", Path(__file__).parents[1] / "tools" / "service_entry.py"
    )
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)
    root = tmp_path / "Selected Install"
    root.mkdir()
    entry.ROOT = root.resolve()

    supervisor = MagicMock(main=MagicMock(return_value=0))
    monkeypatch.setitem(sys.modules, "local_ai_hub.supervisor", supervisor)
    monkeypatch.setenv("LOCAL_AI_CONFIG", str(tmp_path / "Stale Config.toml"))

    assert entry.main(["service_entry.py", "--config-from-root"]) == 2
    supervisor.main.assert_not_called()


def test_windows_logon_fallback_refuses_overlong_command_after_scheduler_denial(
    tmp_path, monkeypatch
):
    from local_ai_hub import config

    monkeypatch.setattr(config, "load_config", lambda *args, **kwargs: {"server": {"state_dir": str(tmp_path)}})
    spec = importlib.util.spec_from_file_location("service_long_logon_command", Path(__file__).parents[1] / "tools/service.py")
    service = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(service)
    runtime_root = tmp_path / ("Long Install Root " + "x" * 360)
    monkeypatch.setattr(service, "ROOT", runtime_root)
    monkeypatch.setattr(service, "PYWIN", runtime_root / ".venv/Scripts/pythonw.exe")
    monkeypatch.setattr(service, "ROOT_CONFIG", runtime_root / "config.toml")
    monkeypatch.setattr(service, "_ACTIVE_CONFIG_ARG", None)
    monkeypatch.setattr(service.shutil, "which", lambda _name: None)
    commands = []
    monkeypatch.setattr(
        service, "run", lambda cmd, **kwargs: commands.append(cmd) or subprocess.CompletedProcess(cmd, 1)
    )
    monkeypatch.setattr(service, "managed_service_running", lambda: False)
    start = MagicMock()
    monkeypatch.setattr(service, "spawn_detached", start)
    registry = MagicMock()
    monkeypatch.setitem(sys.modules, "winreg", registry)

    assert service._utf16_units(service._windows_service_command_line()) > 260
    assert service.install_windows() == "detached-fallback"
    assert commands and commands[0][0] == "schtasks"
    registry.SetValueEx.assert_not_called()
    start.assert_called_once()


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
@pytest.mark.parametrize(("returncode", "stdout", "outcome", "fallback"), [
    (0, b'{"ReturnValue":0,"ProcessId":4321}', "created", False),
    (0, b'', "unknown", False),
    (0, b'{"ReturnValue":null,"ProcessId":null}', "unknown", False),
    (0, b'{"ReturnValue":0,"ProcessId":0}', "unknown", False),
    (0, b'{"ReturnValue":0,"ProcessId":true}', "unknown", False),
    (0, b'{"ReturnValue":"0","ProcessId":4321}', "unknown", False),
    (0, b'{"ReturnValue":0}', "unknown", False),
    (0, b'{"ReturnValue":2,"ProcessId":null}', "denied", False),
    (0, b'{"ReturnValue":3,"ProcessId":0}', "denied", False),
    (0, b'{"ReturnValue":8,"ProcessId":0}', "unknown", False),
    (0, b'{"ReturnValue":9,"ProcessId":0}', "not_started", True),
    (0, b'{"ReturnValue":21,"ProcessId":null}', "not_started", True),
    (0, b'{"ReturnValue":9,"ProcessId":4321}', "unknown", False),
    (1, b'{"ReturnValue":0,"ProcessId":4321}', "unknown", False),
    (None, b'', "unknown", False),
])
def test_wmi_spawn_detached_passes_active_config(tmp_path, monkeypatch, capsys,
                                                 returncode, stdout, outcome, fallback):
    spec = importlib.util.spec_from_file_location('test_hub_service_wmi', Path(__file__).parents[1] / 'tools' / 'service.py')
    service = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(service)

    runtime_root = tmp_path / "Selected Runtime Root"
    entrypoint = runtime_root / "tools" / "service_entry.py"
    entrypoint.parent.mkdir(parents=True)
    entrypoint.touch()
    active_config = tmp_path / "Hub Config" / "config.toml"
    active_config.parent.mkdir()
    active_config.touch()
    monkeypatch.setattr(service, "ROOT", runtime_root)
    monkeypatch.setattr(service, "PYWIN", runtime_root / ".venv/Scripts/pythonw.exe")
    called = []
    monkeypatch.setattr(service, "all_supervisor_pids", lambda: [])
    monkeypatch.setattr(service, "supervisor_pid", lambda: 0)
    monkeypatch.setattr(service, "_ACTIVE_CONFIG_ARG", str(active_config))
    monkeypatch.setenv(service.INSTALL_ROOT_ENV, str(tmp_path / "Stale Runtime Root"))
    monkeypatch.setattr(service.shutil, "which", lambda name: "powershell.exe")
    def completed(cmd, **kwargs):
        called.append(cmd)
        assert kwargs["stdout"] == subprocess.PIPE and kwargs["stderr"] == subprocess.DEVNULL
        if returncode is None:
            raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
        result = subprocess.CompletedProcess(cmd, returncode, stdout)
        assert service._wmi_creation_outcome(result) == outcome
        return result

    monkeypatch.setattr(service.subprocess, "run", completed)
    spawn = MagicMock()
    monkeypatch.setattr(service.subprocess, "Popen", spawn)

    service.spawn_detached()

    assert len(called) == 1
    assert spawn.call_count == int(fallback)
    diagnostic = capsys.readouterr().err
    if outcome in {"unknown", "denied"}:
        assert f"WMI supervisor creation {outcome}; detached fallback skipped." in diagnostic
    else:
        assert "detached fallback skipped" not in diagnostic
    script = called[0][-1]
    assert "$ErrorActionPreference = 'Stop'" in script
    assert "ReturnValue = $proc.ReturnValue; ProcessId = $proc.ProcessId" in script
    assert "ConvertTo-Json -Compress" in script
    assert service._windows_service_entry_args()[:3] == [
        "-X", "utf8", str(entrypoint)
    ]
    assert service._ps_quote(service._windows_service_command_line()) in script
    assert service._windows_service_entry_args()[-2:] == ["--config", str(active_config)]


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_posix_service_registration_passes_selected_root_and_config(
    tmp_path, monkeypatch, platform
):
    from local_ai_hub import config

    runtime_root = tmp_path / "Selected Runtime Root"
    active_config = tmp_path / "Hub Config" / "config.toml"
    active_config.parent.mkdir()
    active_config.touch()
    monkeypatch.setattr(
        config,
        "load_config",
        lambda *args, **kwargs: {
            "_config_path": str(active_config),
            "server": {"state_dir": str(tmp_path / "state")},
        },
    )
    spec = importlib.util.spec_from_file_location(
        f"service_{platform}_root_env", Path(__file__).parents[1] / "tools/service.py"
    )
    service = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(service)
    monkeypatch.setattr(service, "ROOT", runtime_root)
    monkeypatch.setattr(service, "PY", runtime_root / ".venv/bin/python")
    monkeypatch.setattr(service, "sys", SimpleNamespace(platform=platform))
    monkeypatch.setattr(service, "os", SimpleNamespace(name="posix", getuid=lambda: 501))
    home = tmp_path / "User Home"
    monkeypatch.setattr(service.Path, "home", lambda: home)
    commands = []
    monkeypatch.setattr(
        service.shutil,
        "which",
        lambda name: "/usr/bin/systemctl" if name == "systemctl" else None,
    )
    monkeypatch.setattr(
        service,
        "run",
        lambda cmd, **kwargs: commands.append(cmd) or subprocess.CompletedProcess(cmd, 0),
    )

    if platform == "darwin":
        assert service.install_macos() == "launchd"
        plist_path = home / "Library/LaunchAgents/com.localai.hub.plist"
        with plist_path.open("rb") as stream:
            payload = service.plistlib.load(stream)
        environment = payload["EnvironmentVariables"]
        assert environment[service.INSTALL_ROOT_ENV] == str(runtime_root)
        assert environment["LOCAL_AI_CONFIG"] == str(active_config)
    else:
        assert service.install_linux() == "systemd-user"
        unit = (home / ".config/systemd/user/local-ai-hub.service").read_text(
            encoding="utf-8"
        )

        def read_environment_value(name: str) -> str:
            prefix = f'Environment="{name}='
            entries = [line for line in unit.splitlines() if line.startswith(prefix)]
            assert len(entries) == 1
            encoded = entries[0][len(prefix):]
            assert encoded.endswith('"')
            decoded: list[str] = []
            escaped = False
            for character in encoded[:-1]:
                if escaped:
                    decoded.append(character)
                    escaped = False
                elif character == "\\":
                    escaped = True
                else:
                    decoded.append(character)
            assert not escaped
            return "".join(decoded)

        assert read_environment_value(service.INSTALL_ROOT_ENV) == str(runtime_root)
        assert read_environment_value("LOCAL_AI_CONFIG") == str(active_config)

    assert commands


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


def test_wait_for_hub_does_not_sleep_after_readiness_probe_exhausts_deadline(
    monkeypatch,
):
    module = importlib.util.spec_from_file_location(
        "test_hub_service_wait_deadline",
        Path(__file__).parents[1] / "tools" / "service.py",
    )
    service = importlib.util.module_from_spec(module)
    module.loader.exec_module(service)

    clock = {"now": 0.0}
    sleeps = []
    probe_timeouts = []

    class FakeHubClient:
        def __init__(self, **_kwargs):
            pass

        def _online(self, *, timeout):
            probe_timeouts.append(timeout)
            clock["now"] += timeout
            return False

    monkeypatch.setattr(service, "HubClient", FakeHubClient)
    monkeypatch.setattr(service.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(service.time, "sleep", sleeps.append)

    assert service.wait_for_hub(timeout=1.0) is False
    assert probe_timeouts == [1.0]
    assert sleeps == []


def test_wait_for_hub_rejects_readiness_after_deadline(monkeypatch):
    module = importlib.util.spec_from_file_location(
        "test_hub_service_late_readiness",
        Path(__file__).parents[1] / "tools" / "service.py",
    )
    service = importlib.util.module_from_spec(module)
    module.loader.exec_module(service)

    clock = {"now": 0.0}

    class FakeHubClient:
        def __init__(self, **_kwargs):
            pass

        def _online(self, *, timeout):
            clock["now"] += timeout + 0.01
            return True

    monkeypatch.setattr(service, "HubClient", FakeHubClient)
    monkeypatch.setattr(service.time, "monotonic", lambda: clock["now"])

    assert service.wait_for_hub(timeout=1.0) is False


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
