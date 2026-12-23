from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


@pytest.fixture
def service(tmp_path, monkeypatch):
    from local_ai_hub import config

    monkeypatch.setattr(config, "load_config", lambda *_args, **_kwargs: {
        "server": {"state_dir": str(tmp_path / "state"), "port": 29865},
    })
    spec = importlib.util.spec_from_file_location(
        "service_uninstall_contract", Path(__file__).parents[1] / "tools/service.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module._unmocked_windows_service_manager = module._windows_service_manager
    monkeypatch.setattr(module, "os", SimpleNamespace(name="nt", getuid=lambda: 1000))
    monkeypatch.setattr(module, "sys", SimpleNamespace(platform="win32", stderr=sys.stderr))
    monkeypatch.setattr(module.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(module, "_windows_service_manager", Mock(return_value=("detached", 0)))
    monkeypatch.setattr(module, "run", Mock(side_effect=lambda cmd, **_kwargs: subprocess.CompletedProcess(cmd, 0)))
    monkeypatch.setattr(module, "set_windows_user_startup", Mock(return_value=True))
    monkeypatch.setattr(module, "kill_supervisor", Mock(wraps=module.kill_supervisor))
    monkeypatch.setattr(module, "kill_hub", Mock(wraps=module.kill_hub))
    monkeypatch.setattr(module, "find_listening_pid", Mock(return_value=None))
    runtime = Mock()
    runtime.stop_managed_server.return_value = True
    monkeypatch.setattr(module, "OllamaRuntime", Mock(return_value=runtime))
    module.mark_managed()
    return module


def test_uninstall_verifies_all_owned_processes_before_reporting_success(service):
    result = service.uninstall()

    assert result["success"] is True
    assert result["uninstalled"] is True
    assert result["stopped"] is True
    service.kill_supervisor.assert_called_once()
    service.kill_hub.assert_called_once()
    service.OllamaRuntime.return_value.stop_managed_server.assert_called_once()
    assert service.DISABLED.exists()
    assert not service.MANAGED.exists()
    # No owned registration exists; a foreign task/startup entry must survive.
    service.run.assert_not_called()
    service.set_windows_user_startup.assert_not_called()


@pytest.mark.parametrize(("role", "error"), [
    ("supervisor", "supervisor_stop_unverified"),
    ("hub", "hub_stop_unverified"),
    ("ollama", "managed_ollama_stop_unverified"),
])
def test_uninstall_preserves_registration_and_markers_when_cleanup_is_unverified(
    service, monkeypatch, role, error,
):
    if role == "ollama":
        service.OllamaRuntime.return_value.stop_managed_server.return_value = False
    else:
        getattr(service, f"kill_{role}").return_value = False
        monkeypatch.setattr(service, "_role_stopped", lambda _role: False)

    result = service.uninstall()

    assert result["success"] is False
    assert result["uninstalled"] is False
    assert error in result["errors"]
    assert service.MANAGED.exists()
    assert service.DISABLED.exists()
    service.run.assert_not_called()
    service.set_windows_user_startup.assert_not_called()
    # One failed role must not prevent cleanup of the other owned roles.
    service.kill_supervisor.assert_called_once()
    service.kill_hub.assert_called_once()
    service.OllamaRuntime.return_value.stop_managed_server.assert_called_once()


def test_uninstall_cleans_owned_runtime_even_when_ordinary_stop_keeps_it_running(service):
    service.CFG["headless"] = {"stop_managed_ollama_on_stop": False}
    assert service.native_stop()["success"] is True
    service.OllamaRuntime.assert_not_called()

    result = service.uninstall()

    assert result["success"] is True
    assert result["managed_ollama_stopped"] is True
    service.OllamaRuntime.return_value.stop_managed_server.assert_called_once()


@pytest.mark.parametrize("verified_child", [True, False])
def test_uninstall_retains_hub_child_ownership_checks_after_stopping_supervisor(
    service, monkeypatch, verified_child,
):
    supervisor, launcher, listener = 101, 202, 303
    for role, pid, marker_pid in (("supervisor", supervisor, supervisor), ("hub", launcher, listener)):
        (service.STATE / f"{role}.owner.json").write_text(json.dumps({
            "pid": pid, "role": role, "state_dir": str(service.STATE),
        }), encoding="utf-8")
        (service.STATE / f"{role}.pid").write_text(str(marker_pid), encoding="utf-8")
    stopped = []
    tick = [0.0]
    monkeypatch.setattr(service, "time", SimpleNamespace(
        time=time.time, monotonic=lambda: tick[0],
        sleep=lambda seconds: tick.__setitem__(0, tick[0] + seconds),
    ))
    monkeypatch.setattr(service, "pid_alive", lambda pid: pid not in stopped)
    monkeypatch.setattr(service, "process_owner_state", lambda owner, *_args:
                        "stale" if owner["pid"] in stopped else "owned")
    monkeypatch.setattr(service, "process_parent_pid", lambda _pid: launcher if verified_child else 999)
    monkeypatch.setattr(service, "process_owner_record", lambda pid, _state, role: {"pid": pid, "role": role})
    monkeypatch.setattr(service, "terminate_owned_process", lambda owner, *_args, **_kwargs:
                        stopped.append(owner["pid"]) or True)
    service.find_listening_pid.side_effect = lambda _port: None if listener in stopped else listener

    result = service.uninstall()

    assert result["success"] is verified_child
    assert result["uninstalled"] is verified_child
    assert stopped == ([supervisor, listener, launcher] if verified_child else [supervisor])
    assert service.MANAGED.exists() is (not verified_child)
    if not verified_child:
        assert "hub_port_listener_remains" in result["errors"]
        assert "hub_stop_unverified" in result["errors"]


def test_windows_uninstall_removes_both_owned_registration_types_and_verifies_absence(service):
    service._windows_service_manager.side_effect = [
        ("schtasks", 0),  # native stop
        ("schtasks", 0), ("windows-user-startup", 0), ("detached", 0),
    ]

    result = service.uninstall()

    assert result["success"] is True
    assert [call.args[0] for call in service.run.call_args_list] == [
        ["schtasks", "/Change", "/TN", "LocalAIHubSupervisor", "/DISABLE"],
        ["schtasks", "/Delete", "/TN", "LocalAIHubSupervisor", "/F"],
    ]
    service.set_windows_user_startup.assert_called_once_with(False)
    assert service._windows_service_manager.call_count == 4
    assert not service.MANAGED.exists()


def test_windows_uninstall_accepts_verified_absence_after_task_deletion(service):
    service._windows_service_manager.side_effect = [
        ("schtasks", 0),  # native stop
        ("schtasks", 0), ("detached", 0),  # post-delete probe confirms absence
    ]

    result = service.uninstall()

    assert result["success"] is True
    assert result["uninstalled"] is True
    commands = [call.args[0] for call in service.run.call_args_list]
    assert commands.count(["schtasks", "/Delete", "/TN", "LocalAIHubSupervisor", "/F"]) == 1
    assert service._windows_service_manager.call_count == 3
    assert not service.MANAGED.exists()


@pytest.mark.parametrize("returncode", [1, 124])
def test_windows_uninstall_reports_failed_task_removal(service, returncode):
    service._windows_service_manager.return_value = ("schtasks", 0)
    service.run.side_effect = lambda command, **_kwargs: subprocess.CompletedProcess(
        command, returncode if "/Delete" in command else 0,
    )

    result = service.uninstall()

    assert result["success"] is False
    assert result["uninstalled"] is False
    assert result["stopped"] is True
    assert "schtasks_uninstall_" + ("timeout" if returncode == 124 else "failed") in result["errors"]
    assert service.MANAGED.exists()
    service.set_windows_user_startup.assert_not_called()


def test_windows_uninstall_does_not_confirm_registration_that_remains_after_delete(service):
    service._windows_service_manager.return_value = ("schtasks", 0)

    result = service.uninstall()

    assert result["success"] is False
    assert "service_registration_remains" in result["errors"]
    assert sum("/Delete" in call.args[0] for call in service.run.call_args_list) == 1
    assert service.MANAGED.exists()


def test_windows_uninstall_preserves_task_when_ownership_probe_fails(service):
    service._windows_service_manager.return_value = ("schtasks", 124)

    result = service.uninstall()

    assert result["success"] is False
    assert "schtasks_stop_timeout" in result["errors"]
    service.run.assert_not_called()
    service.set_windows_user_startup.assert_not_called()
    assert service.MANAGED.exists()


@pytest.mark.parametrize(
    ("exit_status", "expected"),
    [
        (0, None), (1, None), (2, None), (3, None), (124, None),
        (2147942402, "0x80070002"),
        (2147942405, "0x80070005"),
        (-2147024891, "0x80070005"),
        (2147483647, None), (4294967296, None),
    ],
)
def test_windows_probe_hresult_uses_only_nonreserved_failure_status(service, exit_status, expected):
    assert service._windows_probe_hresult(exit_status) == expected


def test_windows_service_probe_encodes_hresult_without_changing_reserved_statuses(service, monkeypatch, capsys):
    monkeypatch.setattr(service.shutil, "which", lambda name: "powershell.exe" if name == "powershell" else None)
    monkeypatch.setattr(service, "_ACTIVE_CONFIG_ARG", None)
    monkeypatch.setattr(service.sys, "stderr", sys.stderr)
    service._run_windows_service_probe = Mock(return_value=subprocess.CompletedProcess(
        ["powershell.exe"], 2147942405, stdout=b"LOCAL_AI_SERVICE_PROBE_FAILURE:get_tasks:0x80070005\r\n",
    ))

    assert service._unmocked_windows_service_manager() == ("schtasks", 2147942405)
    assert capsys.readouterr().err == 'LOCAL_AI_SERVICE_PROBE_DIAGNOSTIC {"hresult":"0x80070005","stage":"get_tasks"}\n'
    powershell, script = service._run_windows_service_probe.call_args.args
    assert powershell == "powershell.exe"
    assert "exit $probeHresult" in script
    assert "LOCAL_AI_SERVICE_PROBE_FAILURE" in script
    assert "exit 1" in script
    assert "Get-ProbeFailureHresult" in script


@pytest.mark.parametrize(("output", "expected"), [
    (b"LOCAL_AI_SERVICE_PROBE_FAILURE:get_tasks:0x80070057\r\n", {"stage": "get_tasks", "hresult": "0x80070057"}),
    (b"LOCAL_AI_SERVICE_PROBE_FAILURE:connect:unknown\r\n", {"stage": "connect", "hresult": None}),
    (b"LOCAL_AI_SERVICE_PROBE_FAILURE:unknown:0x80070057\r\n", None),
    (b"LOCAL_AI_SERVICE_PROBE_FAILURE:get_tasks:0x80070057\r\nextra", None),
    (b"LOCAL_AI_SERVICE_PROBE_FAILURE:get_tasks:0x80070057\r\n" + b"x" * 256, None),
    (b"C:\\Users\\private\\config.toml 0x80070057", None),
])
def test_windows_probe_stage_marker_accepts_only_bounded_codes(service, output, expected):
    assert service._parse_windows_probe_marker(output) == expected


def test_windows_service_probe_enumerates_exact_task_including_hidden_tasks(service, monkeypatch):
    monkeypatch.setattr(service.shutil, "which", lambda name: "powershell.exe" if name == "powershell" else None)
    monkeypatch.setattr(service, "_ACTIVE_CONFIG_ARG", None)
    service._run_windows_service_probe = Mock(return_value=subprocess.CompletedProcess(
        ["powershell.exe"], 3, stdout=b"",
    ))

    service._unmocked_windows_service_manager()

    script = service._run_windows_service_probe.call_args.args[1]
    assert "GetTasks(1)" in script  # TASK_ENUM_HIDDEN
    assert "-ieq 'LocalAIHubSupervisor'" in script
    assert ".GetTask(" not in script
    assert ".OpenSubKey('Software\\Microsoft\\Windows\\CurrentVersion\\Run', $false)" in script
    assert ".GetValue('LocalAIHubSupervisor', $null)" in script
    assert "Get-ItemPropertyValue" not in script


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell task probe exit codes are Windows DWORDs")
@pytest.mark.parametrize(("tasks", "failure", "startup", "startup_failure", "expected", "expected_marker"), [
    ("@()", "", None, "", 3, None),
    ("$null", "", None, "", "failure", "failure"),
    ("@([pscustomobject]@{Name='localaihubSupervisor'; Hidden=$true; Definition=[pscustomobject]@{Actions=$script:FixtureActions}})", "", None, "", 0, None),
    ("@()", "$script:FixtureFailure = [System.Runtime.InteropServices.COMException]::new('mock probe failure', -2147024809)", None, "", 2147942487, {"stage": "get_tasks", "hresult": "0x80070057"}),
    ("@()", "", "owned", "", 2, None),
    ("@()", "", "missing-key", "", 3, None),
    ("@()", "", None, "$script:FixtureRegistry.Failure = [System.Runtime.InteropServices.COMException]::new('mock registry access denied', -2147024891)", 2147942405, {"stage": "inspect_startup_entry", "hresult": "0x80070005"}),
    ("@()", "", None, "$script:FixtureRegistry.Failure = [System.Runtime.InteropServices.COMException]::new('mock registry invalid argument', -2147024809)", 2147942487, {"stage": "inspect_startup_entry", "hresult": "0x80070057"}),
])
def test_windows_service_probe_handles_missing_hidden_and_failed_enumeration(
    service, monkeypatch, tasks, failure, startup, startup_failure, expected, expected_marker,
):
    monkeypatch.setattr(service, "_ACTIVE_CONFIG_ARG", None)
    entrypoint = service.ROOT / "tools" / "service_entry.py"
    startup_command = "$null"
    if startup == "owned":
        startup_command = service._ps_quote(service._windows_service_command_line())
    script = service._windows_service_probe_script(
        "New-SchedulerFixture", "Get-LocalAIHubStartupCommand -registryRoot $script:FixtureRegistry",
    )
    fixture = "\n".join([
        "$script:FixtureActions = New-Object PSObject",
        "$script:FixtureActions | Add-Member NoteProperty Count 1",
        "$script:FixtureAction = [pscustomobject]@{Type=0; Path=" + service._ps_quote(service.PYWIN) + "; Arguments=" + service._ps_quote(subprocess.list2cmdline(service._windows_service_entry_args())) + "}",
        "$script:FixtureActions | Add-Member ScriptMethod Item { param($index) if ($index -ne 1) { throw 'invalid item' }; return $script:FixtureAction }",
        "$script:FixtureFailure = $null",
        f"$script:FixtureStartupCommand = {startup_command}",
        "$script:FixtureRunKey = [pscustomobject]@{Value=$script:FixtureStartupCommand}",
        "$script:FixtureRunKey | Add-Member ScriptMethod GetValue { param($name, $default) if ($name -cne 'LocalAIHubSupervisor') { throw 'wrong registry value' }; if ($null -eq $this.Value) { return $default }; return $this.Value }",
        "$script:FixtureRunKey | Add-Member ScriptMethod Dispose {}",
        failure,
        f"$script:FixtureTasks = {tasks}",
        "$script:FixtureRegistry = [pscustomobject]@{RunKey=$script:FixtureRunKey; Missing=$false; Failure=$null}",
        "$script:FixtureRegistry | Add-Member ScriptMethod OpenSubKey { param($path, $writable) if ($path -cne 'Software\\Microsoft\\Windows\\CurrentVersion\\Run' -or $writable) { throw 'invalid registry open arguments' }; if ($null -ne $this.Failure) { throw $this.Failure }; if ($this.Missing) { return $null }; return $this.RunKey }",
        startup_failure,
        "$script:FixtureRegistry.Missing = $true" if startup == "missing-key" else "",
        "function New-SchedulerFixture {",
        "  $folder = [pscustomobject]@{Tasks=$script:FixtureTasks}",
        "  $folder | Add-Member ScriptMethod GetTasks { param($flags) if ($flags -ne 1) { throw 'hidden tasks were excluded' }; if ($null -ne $script:FixtureFailure) { throw $script:FixtureFailure }; return ,$this.Tasks }",
        "  $scheduler = [pscustomobject]@{Folder=$folder}",
        "  $scheduler | Add-Member ScriptMethod Connect {}",
        "  $scheduler | Add-Member ScriptMethod GetFolder { param($path) if ($path -cne '\\') { throw 'wrong task folder' }; return $this.Folder }",
        "  return $scheduler",
        "}",
        script,
    ])
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", fixture],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, timeout=15,
    )
    if expected == "failure":
        assert result.returncode not in {0, 1, 2, 3, 124}
        assert service._windows_probe_hresult(result.returncode) is not None
    else:
        assert result.returncode == expected, result.stderr.decode("utf-8", "replace")[-1000:]
    marker = service._parse_windows_probe_marker(result.stdout)
    if expected_marker == "failure":
        assert marker is not None and marker["stage"] == "get_tasks"
        assert marker["hresult"] == service._windows_probe_hresult(result.returncode)
    else:
        assert marker == expected_marker


@pytest.mark.skipif(sys.platform != "win32", reason="Windows process exit codes are unsigned DWORDs")
@pytest.mark.parametrize(("powershell_exit", "expected"), [
    ("0", 0), ("2", 2), ("3", 3), ("-2147024891", 2147942405),
])
def test_powershell_exit_code_round_trips_hresult_as_unsigned_dword(powershell_exit, expected):
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", f"exit {powershell_exit}"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=10,
    )
    assert result.returncode == expected


def test_windows_uninstall_returns_bounded_registration_probe_diagnostic(service):
    service._windows_service_manager.side_effect = [
        ("schtasks", 0), ("schtasks", 2147942405),
    ]
    result = service.uninstall()

    assert result["success"] is False
    assert result["uninstalled"] is False
    assert "service_registration_probe_failed" in result["errors"]
    assert result["service_registration_probe"] == {
        "exit_status": 2147942405, "hresult": "0x80070005",
    }
    assert not any("/Delete" in call.args[0] for call in service.run.call_args_list)


def test_windows_uninstall_reports_registry_removal_failure(service):
    service._windows_service_manager.return_value = ("windows-user-startup", 0)
    service.set_windows_user_startup.return_value = False

    result = service.uninstall()

    assert result["success"] is False
    assert "windows_startup_uninstall_failed" in result["errors"]
    service.run.assert_not_called()
    assert service.MANAGED.exists()


@pytest.mark.parametrize("failure", [None, "disable", "daemon-reload"])
def test_linux_uninstall_reloads_only_after_successful_disable_and_unit_removal(service, monkeypatch, failure):
    monkeypatch.setattr(service, "os", SimpleNamespace(name="posix"))
    monkeypatch.setattr(service, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(service.shutil, "which", lambda _name: "systemctl")
    unit = Path.home() / ".config/systemd/user/local-ai-hub.service"
    unit.parent.mkdir(parents=True)
    unit.write_text("[Service]\nRestart=always\n", encoding="utf-8")

    def run(command, **_kwargs):
        if "daemon-reload" in command:
            assert not unit.exists(), "reload must observe the unit removal"
        return subprocess.CompletedProcess(command, 1 if failure in command else 0)

    service.run.side_effect = run
    result = service.uninstall()

    assert result["success"] is (failure is None)
    assert unit.exists() is (failure == "disable")
    assert service.MANAGED.exists() is (failure is not None)


@pytest.mark.parametrize("returncode", [0, 124])
def test_macos_uninstall_removes_plist_only_after_verified_bootout(service, monkeypatch, returncode):
    monkeypatch.setattr(service, "os", SimpleNamespace(name="posix", getuid=lambda: 1000))
    monkeypatch.setattr(service, "sys", SimpleNamespace(platform="darwin"))
    plist = Path.home() / "Library/LaunchAgents/com.localai.hub.plist"
    plist.parent.mkdir(parents=True)
    plist.write_text("owned launch agent", encoding="utf-8")
    service.run.side_effect = lambda command, **_kwargs: subprocess.CompletedProcess(command, returncode)

    result = service.uninstall()

    assert result["success"] is (returncode == 0)
    assert plist.exists() is (returncode != 0)
    service.run.assert_called_once_with(["launchctl", "bootout", "gui/1000", str(plist)])
    assert service.MANAGED.exists() is (returncode != 0)


@pytest.mark.parametrize("stopped", [False, True])
def test_uninstall_cli_reports_process_cleanup_result(service, monkeypatch, capsys, stopped):
    service.kill_supervisor.return_value = stopped
    monkeypatch.setattr(sys, "argv", ["service.py", "uninstall"])

    assert service.main() == (0 if stopped else 1)

    output = capsys.readouterr().out
    if stopped:
        assert output == "uninstalled\n"
    else:
        result = json.loads(output)
        assert result["success"] is False
        assert result["uninstalled"] is False
        assert "supervisor_stop_unverified" in result["errors"]
