"""Regression tests for native desktop display acceptance."""

import ctypes
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import threading
import pytest
from types import SimpleNamespace
from unittest.mock import Mock

from tools.desktop import HubControl
from tools import desktop_smoke


def test_online_smoke_accepts_a_recent_initial_overview_read():
    now = desktop_smoke.time.monotonic()
    observed = threading.Event()
    observed.last_overview_read_at = now
    observed.set()

    desktop_smoke._wait_for_initial_view_read(observed, now - 1, timeout=0.01)


def test_online_smoke_fails_if_initial_overview_read_is_missing():
    with pytest.raises(RuntimeError, match="Initial native Overview read did not return a live Hub status"):
        desktop_smoke._wait_for_initial_view_read(
            threading.Event(), desktop_smoke.time.monotonic(), timeout=0.01,
        )


def test_initial_overview_read_after_auto_probe_window_is_not_accepted(monkeypatch):
    started = 10.0
    now = started + desktop_smoke.OVERVIEW_AUTO_PROBE_SECONDS - 5
    monkeypatch.setattr(desktop_smoke, "time", SimpleNamespace(monotonic=lambda: now))
    observed = threading.Event()
    observed.set()

    with pytest.raises(RuntimeError, match="Initial Overview read arrived too late"):
        desktop_smoke._wait_for_initial_view_read(observed, started, timeout=0.01)


def test_wait_for_window_does_not_reap_exited_posix_child(monkeypatch):
    monkeypatch.setattr(desktop_smoke.sys, "platform", "linux")
    monkeypatch.setattr(desktop_smoke.os, "name", "posix")
    for name, value in (
        ("P_PID", 1), ("WEXITED", 2), ("WNOHANG", 4), ("WNOWAIT", 8), ("CLD_EXITED", 1),
    ):
        monkeypatch.setattr(desktop_smoke.os, name, value, raising=False)
    waitid = Mock(return_value=SimpleNamespace(si_pid=123, si_code=1, si_status=7))
    monkeypatch.setattr(desktop_smoke.os, "waitid", waitid, raising=False)
    process = SimpleNamespace(
        pid=123, returncode=None, _waitpid_lock=threading.Lock(),
        poll=Mock(side_effect=AssertionError("reaped child")),
    )
    errors = SimpleNamespace(seek=Mock(), read=Mock(return_value=b"startup failure"))

    with pytest.raises(RuntimeError, match="Desktop exited before first window: 7; startup failure"):
        desktop_smoke.wait_for_window(process, errors, desktop_smoke.time.monotonic())

    waitid.assert_called_once_with(1, 123, 14)
    process.poll.assert_not_called()


def test_peek_returncode_uses_poll_for_unowned_process_fixture():
    process = SimpleNamespace(pid=123, poll=Mock(return_value=4))

    assert desktop_smoke._peek_returncode(process) == 4
    process.poll.assert_called_once_with()


def test_linux_window_id_matches_xwininfo_tree_entry():
    tree = '0x50d (the root window) (has no name)\n  0x200003 "Local AI Hub": ("local-ai-hub-desktop" "local-ai-hub-desktop") 1200x760+0+0  +0+0\n'

    parser = getattr(desktop_smoke, "_linux_window_id", None)

    assert callable(parser)
    assert parser(tree) == "0x200003"


def test_windows_handle_comparison_uses_numeric_handle_values():
    matcher = getattr(desktop_smoke, "_same_windows_handle", None)

    assert callable(matcher)
    assert matcher(ctypes.c_void_p(0x1234), ctypes.c_void_p(0x1234))
    assert not matcher(ctypes.c_void_p(0x1234), ctypes.c_void_p(0x5678))


def test_windows_f5_input_releases_the_same_key_it_presses():
    events = desktop_smoke._windows_f5_inputs()

    assert len(events) == 2
    assert [event.ki.wVk for event in events] == [0x74, 0x74]
    assert [event.ki.dwFlags for event in events] == [0, 0x0002]
    assert ctypes.sizeof(events[0]) == (40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28)


def test_windows_smoke_sends_f5_through_win32_input(monkeypatch):
    user32 = SimpleNamespace(SendInput=Mock(return_value=2))
    monkeypatch.setattr(desktop_smoke.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", lambda *_args, **_kwargs: user32, raising=False)
    monkeypatch.setattr(ctypes, "set_last_error", lambda _value: None, raising=False)

    desktop_smoke._send_refresh_key(SimpleNamespace(pid=123))

    count, events, size = user32.SendInput.call_args.args
    assert count == 2
    assert [event.ki.dwFlags for event in events] == [0, 0x0002]
    assert size == ctypes.sizeof(events[0])


def test_macos_smoke_targets_f5_at_the_desktop_process(monkeypatch):
    quartz = SimpleNamespace(
        CGEventCreateKeyboardEvent=Mock(side_effect=("down", "up")),
        CGEventPostToPid=Mock(),
    )
    monkeypatch.setitem(__import__("sys").modules, "Quartz", quartz)
    monkeypatch.setattr(desktop_smoke.sys, "platform", "darwin")

    desktop_smoke._send_refresh_key(SimpleNamespace(pid=123))

    assert quartz.CGEventCreateKeyboardEvent.call_args_list[0].args == (None, 0x60, True)
    assert quartz.CGEventCreateKeyboardEvent.call_args_list[1].args == (None, 0x60, False)
    assert quartz.CGEventPostToPid.call_args_list[0].args == (123, "down")
    assert quartz.CGEventPostToPid.call_args_list[1].args == (123, "up")


def test_active_refresh_requires_observed_hub_request(monkeypatch):
    calls = []
    observed = threading.Event()
    monkeypatch.setattr(
        desktop_smoke, "focus_window",
        lambda _process, window_id: calls.append(("focus", window_id)),
    )

    def send_key(_process):
        calls.append(("key", None))
        observed.last_overview_read_at = desktop_smoke.time.monotonic()
        observed.set()

    monkeypatch.setattr(desktop_smoke, "_send_refresh_key", send_key)

    desktop_smoke._verified_refresh(
        object(), "0x200003", observed, desktop_smoke.time.monotonic(), timeout=0.01,
    )

    assert observed.is_set()
    assert calls == [("focus", "0x200003"), ("key", None)]


def test_active_refresh_fails_when_hub_does_not_observe_refresh(monkeypatch):
    observed = threading.Event()
    observed.set()  # A previous read must never satisfy the next F5 check.
    monkeypatch.setattr(desktop_smoke, "focus_window", lambda _process, _window_id: None)
    monkeypatch.setattr(desktop_smoke, "_send_refresh_key", lambda _process: None)

    with pytest.raises(RuntimeError, match="Native F5 did not trigger a successful isolated Hub Overview read"):
        desktop_smoke._verified_refresh(
            object(), "0x200003", observed, desktop_smoke.time.monotonic(), timeout=0.01,
        )


def _run_isolated_adapter(config, request):
    root = Path(__file__).resolve().parents[1]
    completed = subprocess.run(
        [sys.executable, str(root / "tools" / "desktop.py"), "--bridge", "--config", str(config)],
        input=json.dumps(request), capture_output=True, text=True, timeout=30, cwd=root,
    )
    assert completed.returncode == 0, (completed.stdout, completed.stderr)
    return json.loads(completed.stdout)


def test_isolated_hub_observes_actual_overview_adapter_f5_refresh(tmp_path, monkeypatch):
    request = {"op": "read", "args": {"view": "Overview", "root": "", "period": "process"}}
    monkeypatch.setattr(desktop_smoke, "focus_window", lambda _process, _window_id: None)
    with desktop_smoke.isolated_hub(tmp_path) as (config, ready, _url, observed):
        window_started_at = desktop_smoke.time.monotonic()
        initial = _run_isolated_adapter(config, request)
        assert initial["ok"] is True
        assert initial["result"]["hub_online"] is True
        assert ready.wait(timeout=5)
        assert observed.wait(timeout=5)
        desktop_smoke._wait_for_initial_view_read(observed, window_started_at)
        refreshes = []

        def send_refresh(_process):
            assert not observed.is_set(), "the initial Overview read was not cleared before F5"
            refreshes.append(_run_isolated_adapter(config, request))

        monkeypatch.setattr(desktop_smoke, "_send_refresh_key", send_refresh)
        desktop_smoke._verified_refresh(
            object(), "0x200003", observed, window_started_at, timeout=5,
        )

        assert len(refreshes) == 1
        assert refreshes[0]["ok"] is True
        assert refreshes[0]["result"]["success"] is True
        assert observed.is_set()


@pytest.mark.parametrize("operation", [
    {"op": "probe", "args": {}},
    {"op": "read", "args": {"view": "Projects", "root": "", "period": "process"}},
])
def test_readiness_and_non_overview_views_do_not_count_as_refresh(tmp_path, operation):
    with desktop_smoke.isolated_hub(tmp_path) as (config, ready, _url, observed):
        receipt = _run_isolated_adapter(config, operation)

        assert receipt["ok"] is True
        assert ready.wait(timeout=5)
        assert not observed.is_set()


@pytest.mark.parametrize(("status", "payload"), [
    (503, {"success": False, "hub_online": True, "error": "status unavailable"}),
    (200, {"success": False, "hub_online": False}),
    (200, {"success": True, "hub_online": False}),
    (200, {"success": False, "hub_online": True, "outcome_unknown": True}),
    (200, {"success": False, "hub_online": True, "degraded": True}),
])
def test_failed_overview_http_receipt_cannot_verify_native_refresh(tmp_path, monkeypatch, status, payload):
    from local_ai_hub import http_server

    original_get = http_server.Handler.do_GET

    def reject_overview(handler):
        if handler.path == "/api/live/status?light=1&scope=process":
            handler._send(status, payload)
        else:
            original_get(handler)

    monkeypatch.setattr(http_server.Handler, "do_GET", reject_overview)
    with desktop_smoke.isolated_hub(tmp_path) as (config, ready, _url, observed):
        receipt = _run_isolated_adapter(config, {
            "op": "read", "args": {"view": "Overview", "root": "", "period": "process"},
        })

        # Adapter `ok` requires a successful HTTP response and status payload;
        # the observer additionally requires live Hub identity.
        assert receipt["ok"] is (status == 200 and payload.get("success") is True)
        assert ready.wait(timeout=5)
        assert not observed.is_set()


def test_active_refresh_cannot_reuse_startup_request(monkeypatch):
    observed = threading.Event()
    observed.set()
    monkeypatch.setattr(desktop_smoke, "focus_window", lambda _process, _window_id: None)
    monkeypatch.setattr(desktop_smoke, "_send_refresh_key", lambda _process: None)

    with pytest.raises(RuntimeError, match="Native F5 did not trigger a successful isolated Hub Overview read"):
        desktop_smoke._verified_refresh(
            object(), "0x200003", observed, desktop_smoke.time.monotonic(), timeout=0.01,
        )


def test_f5_refresh_after_auto_probe_window_is_not_attributed(monkeypatch):
    started = 10.0
    now = started + desktop_smoke.OVERVIEW_AUTO_PROBE_SECONDS - 5
    monkeypatch.setattr(desktop_smoke, "time", SimpleNamespace(monotonic=lambda: now))
    sent = Mock()
    monkeypatch.setattr(desktop_smoke, "_send_refresh_key", sent)

    with pytest.raises(RuntimeError, match="Cannot attribute Overview read to F5"):
        desktop_smoke._verified_refresh(
            object(), "0x200003", threading.Event(), started, timeout=0.01,
        )
    sent.assert_not_called()


def test_online_smoke_requires_initial_overview_read_before_f5(tmp_path, monkeypatch):
    process = SimpleNamespace(pid=123, poll=lambda: 0, wait=Mock())
    monkeypatch.setattr(desktop_smoke, "popen_managed", lambda *_args, **_kwargs: process)
    cleanup = Mock(return_value=False)
    monkeypatch.setattr(desktop_smoke, "terminate_tree", cleanup)
    monkeypatch.setattr(desktop_smoke, "wait_for_window", lambda *_args: 456)
    monkeypatch.setattr(desktop_smoke, "focus_window", lambda *_args: None)
    verify = Mock()
    monkeypatch.setattr(desktop_smoke, "_verified_refresh", verify)
    ready = threading.Event()
    ready.set()
    observed = Mock()
    observed.wait.return_value = False

    with pytest.raises(
        RuntimeError, match="Initial native Overview read did not return a live Hub status",
    ) as raised:
        desktop_smoke.measure(tmp_path / "desktop", tmp_path, {}, 1, online=(None, ready, "", observed))
    assert any("Unable to confirm native desktop process-tree cleanup" in note
               for note in raised.value.__notes__)
    verify.assert_not_called()
    cleanup.assert_called_once_with(123, process_handle=process, grace_seconds=5)
    process.wait.assert_called_once_with(timeout=5)


def test_overview_adapter_read_is_observed_but_projects_read_is_not(tmp_path):
    with desktop_smoke.isolated_hub(tmp_path) as (config, _, _, observed):
        control = HubControl(str(config))

        assert control.read("Overview")["hub_online"] is True
        assert observed.wait(timeout=2)
        observed.clear()

        assert control.read("Projects")["success"] is True
        assert not observed.is_set()


def test_projects_bridge_reads_registered_roots_from_isolated_hub(tmp_path):
    evidence = {}
    with desktop_smoke.isolated_hub(tmp_path, projects=True, evidence=evidence) as (config, *_):
        result = HubControl(str(config)).read("Projects")
        expected = {project["root"] for project in evidence["projects"]["projects"]}
        assert {project["root"] for project in result["projects"]} == expected
        assert result["total_projects"] == len(expected) == 10
        assert result["queue_summary"]["scope"] == "all_registered"
        assert result["paused"] is True


def test_smoke_uses_fixture_owned_desktop_storage_path(tmp_path, monkeypatch, capsys):
    binary = tmp_path / "desktop.exe"
    binary.touch()
    observed = {}

    class TemporaryDirectory:
        def __enter__(self):
            return str(tmp_path)

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr(desktop_smoke.tempfile, "TemporaryDirectory", lambda **_kwargs: TemporaryDirectory())
    monkeypatch.setattr(desktop_smoke.sys, "argv", ["desktop_smoke", str(binary)])
    monkeypatch.setattr(
        desktop_smoke, "measure",
        lambda _binary, _temp, env, *_args, **_kwargs: observed.update(env=env.copy()) or {},
    )

    assert desktop_smoke.main() == 0
    assert observed["env"]["LOCAL_AI_DESKTOP_STORAGE_PATH"] == str((tmp_path / "app.ron").resolve())
    assert Path(observed["env"]["LOCAL_AI_DESKTOP_STORAGE_PATH"]).is_absolute()
    report = json.loads(capsys.readouterr().out)
    assert report["desktop_binary_layout"] == "other"
    assert report["desktop_binary_sha256"] == hashlib.sha256(b"").hexdigest()
    assert report["expected_binary_sha256_verified"] is False


@pytest.mark.parametrize(("directory", "layout"), [
    ("bin/desktop/8.2.1", "versioned_install_path"),
    ("desktop/target/release", "release_build_path"),
    ("bin/desktop/unversioned", "other"),
])
def test_smoke_binds_report_to_binary_bytes_independent_of_location(
    tmp_path, monkeypatch, capsys, directory, layout,
):
    binary = tmp_path / directory / "local-ai-hub-desktop.exe"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"fixture")
    digest = hashlib.sha256(b"fixture").hexdigest()
    monkeypatch.setattr(desktop_smoke.sys, "argv", [
        "desktop_smoke", str(binary), "--expected-binary-sha256", digest.upper(),
    ])
    measure = Mock(return_value={"foreground_focus_verified": True})
    monkeypatch.setattr(desktop_smoke, "measure", measure)

    assert desktop_smoke.main() == 0
    assert measure.call_args.args[0] == binary.resolve()
    report = json.loads(capsys.readouterr().out)
    assert report["desktop_binary_layout"] == layout
    assert report["desktop_binary_sha256"] == digest
    assert report["expected_binary_sha256_verified"] is True
    assert report["foreground_focus_verified"] is True


@pytest.mark.parametrize("expected", ["", "z" * 64, "0" * 64])
def test_smoke_rejects_bad_binary_digest_before_launch(tmp_path, monkeypatch, expected):
    binary = tmp_path / "desktop"
    binary.write_bytes(b"fixture")
    monkeypatch.setattr(desktop_smoke.sys, "argv", [
        "desktop_smoke", str(binary), "--expected-binary-sha256", expected,
    ])
    measure = Mock()
    monkeypatch.setattr(desktop_smoke, "measure", measure)
    with pytest.raises(SystemExit) as exc:
        desktop_smoke.main()
    assert exc.value.code == 2
    measure.assert_not_called()


def test_smoke_withholds_report_if_executable_changes(tmp_path, monkeypatch, capsys):
    binary = tmp_path / "desktop"
    binary.write_bytes(b"before")
    monkeypatch.setattr(desktop_smoke.sys, "argv", ["desktop_smoke", str(binary)])

    def replace_binary(path, *_args):
        path.write_bytes(b"after!")
        return {}

    monkeypatch.setattr(desktop_smoke, "measure", replace_binary)
    with pytest.raises(RuntimeError, match="binary changed"):
        desktop_smoke.main()
    assert capsys.readouterr().out == ""


def test_resource_sample_reports_usage_and_verified_activity(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(desktop_smoke, "time", SimpleNamespace(
        monotonic=lambda: clock[0],
        sleep=lambda seconds: clock.__setitem__(0, clock[0] + seconds),
    ))
    monkeypatch.setitem(__import__("sys").modules, "psutil", SimpleNamespace(
        NoSuchProcess=type("NoSuchProcess", (Exception,), {}),
        AccessDenied=type("AccessDenied", (Exception,), {}),
    ))

    class Process:
        def poll(self):
            return None

    class Monitored:
        def cpu_times(self):
            return SimpleNamespace(user=1.0, system=0.5)

        def memory_info(self):
            return SimpleNamespace(rss=4096)

        def children(self, recursive):
            return []

    activities = []
    sample = desktop_smoke._sample_resources(
        Process(), Monitored(), 0.21, activity=lambda: activities.append("refresh")
    )

    assert sample["sample_seconds"] >= 0.21
    assert sample["rss_mean_bytes"] == 4096
    assert sample["rss_peak_bytes"] == 4096
    assert sample["activity_actions"] == 1
    assert activities == ["refresh"]


def test_windows_smoke_minimizes_and_verifies_owned_window(monkeypatch):
    user32 = SimpleNamespace(ShowWindow=Mock(), IsIconic=Mock(return_value=1))
    monkeypatch.setattr(desktop_smoke.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", lambda *_args, **_kwargs: user32, raising=False)

    method = desktop_smoke._minimize_window(SimpleNamespace(pid=123, poll=lambda: None), 456)

    assert method == "Win32 SW_MINIMIZE"
    user32.ShowWindow.assert_called_once_with(456, 6)
    user32.IsIconic.assert_called_once_with(456)


def test_macos_smoke_minimizes_with_targeted_command_m(monkeypatch):
    quartz = SimpleNamespace(
        CGEventCreateKeyboardEvent=Mock(side_effect=("down", "up")),
        CGEventSetFlags=Mock(),
        CGEventPostToPid=Mock(),
        kCGEventFlagMaskCommand=1 << 20,
    )
    monkeypatch.setitem(__import__("sys").modules, "Quartz", quartz)
    monkeypatch.setattr(desktop_smoke.sys, "platform", "darwin")
    monkeypatch.setattr(desktop_smoke, "_mac_window", lambda _pid: None)

    method = desktop_smoke._minimize_window(SimpleNamespace(pid=123, poll=lambda: None), 456)

    assert method == "macOS Command+M; window left on-screen list"
    assert quartz.CGEventCreateKeyboardEvent.call_args_list[0].args == (None, 46, True)
    assert quartz.CGEventCreateKeyboardEvent.call_args_list[1].args == (None, 46, False)
    assert quartz.CGEventSetFlags.call_args_list[0].args == ("down", 1 << 20)
    assert quartz.CGEventSetFlags.call_args_list[1].args == ("up", 1 << 20)
    assert quartz.CGEventPostToPid.call_args_list[0].args == (123, "down")
    assert quartz.CGEventPostToPid.call_args_list[1].args == (123, "up")


def test_linux_smoke_minimizes_and_checks_unmapped_state(monkeypatch):
    monkeypatch.setattr(desktop_smoke.sys, "platform", "linux")
    monkeypatch.setattr(desktop_smoke.subprocess, "run", Mock(side_effect=(
        SimpleNamespace(returncode=0, stdout="", stderr=""),
        SimpleNamespace(returncode=0, stdout="Map State: IsUnMapped", stderr=""),
    )))

    method = desktop_smoke._minimize_window(SimpleNamespace(pid=123, poll=lambda: None), "0x200003")

    assert method == "X11 windowminimize; Map State: IsUnMapped"


def test_windows_focus_failure_reports_missing_foreground(monkeypatch):
    user32 = SimpleNamespace(
        GetForegroundWindow=Mock(return_value=0),
        SetForegroundWindow=Mock(return_value=0),
    )
    clock = iter((0.0, 0.0, 11.0))
    monkeypatch.setattr(desktop_smoke.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", lambda *_args, **_kwargs: user32, raising=False)
    monkeypatch.setattr(desktop_smoke, "time", SimpleNamespace(
        monotonic=lambda: next(clock), sleep=Mock(),
    ))

    with pytest.raises(RuntimeError, match=r"foreground=0x0"):
        desktop_smoke.focus_window(SimpleNamespace(poll=lambda: None), 123)


def test_linux_focus_activates_window_through_window_manager(monkeypatch):
    run = Mock(return_value=SimpleNamespace(returncode=0, stdout="", stderr=""))
    monkeypatch.setattr(desktop_smoke.sys, "platform", "linux")
    monkeypatch.setattr(desktop_smoke.subprocess, "run", run)

    desktop_smoke.focus_window(SimpleNamespace(poll=lambda: None), "0x200003")

    assert run.call_args.args[0] == ["xdotool", "windowactivate", "--sync", "0x200003"]


def test_isolated_smoke_disables_external_native_provider_discovery(tmp_path, monkeypatch):
    from local_ai_hub.config import load_config
    from local_ai_hub.llama_cpp import LlamaCppRouter
    from local_ai_hub.basalt_routes import configured_basalt_model_ids

    path = tmp_path / "isolated.toml"
    path.write_text(desktop_smoke._isolated_config_text(tmp_path, 19000), encoding="utf-8")
    config = load_config(path, probe_hardware=False)
    assert config["llama_cpp"]["mode"] == "off"
    assert config["basalt"]["enabled"] is False
    assert config["ollama"]["enabled"] is config["smart_ollama"]["enabled"] is False
    assert configured_basalt_model_ids(config) == frozenset()
    router = LlamaCppRouter(config)
    def unexpected_probe(*_args, **_kwargs):
        pytest.fail("isolated smoke must not probe existing native models")
    monkeypatch.setattr(router, "_healthy", unexpected_probe)
    assert router.available_models() == []
    assert router.loaded_model_details() == []
