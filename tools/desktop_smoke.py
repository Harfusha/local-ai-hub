"""Native desktop window smoke and resource measurements (X11, Win32, macOS).

Offline mode uses an empty installation. Online mode runs a real isolated Hub
with inference, preprocessing, managed tools and observability disabled; no
production state.
Both modes measure idle, active F5 input and minimized use. Online mode confirms
the native Overview read and one keyboard refresh through the live status bridge.
Samples include Rust desktop and separately bounded child data.
The report identifies the executable by SHA-256 and path layout. Supply
--expected-binary-sha256 from a trusted build to check byte identity.
Neither the path nor the Hub checkout establishes source freshness.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

from local_ai_hub.process_utils import popen_managed, safe_unlink, terminate_tree


OVERVIEW_READ_PATH = "/api/live/status"
OVERVIEW_AUTO_PROBE_SECONDS = 30.0


def _peek_returncode(process):
    if os.name == "nt" or getattr(process, "_waitpid_lock", None) is None:
        return process.poll()
    status = os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    if status is None or status.si_pid == 0:
        return None
    return status.si_status if status.si_code == os.CLD_EXITED else -status.si_status


def _isolated_config_text(temp: Path, port: int) -> str:
    """Explicitly isolate every text provider from existing loopback runtimes."""
    return (
        "[local_ai_hub]\nconfig_schema_version = 1\n[server]\n"
        + "port = " + str(port) + "\n"
        + "state_dir = " + json.dumps(str(temp / "state"))
        + "\nauto_start_ollama = false\n[ollama]\nenabled = false\n[smart_ollama]\nenabled = false"
        + "\n[llama_cpp]\nmode = \"off\"\n[basalt]\nenabled = false"
        + "\n[observability]\nenabled = false\n[background_gpu]\nenabled = false"
        + "\n[preprocessing]\nenabled = false"
        + "\n[code_intelligence]\nenabled = false\nserena_enabled = false\npreprocess_serena = false"
        + "\n[setup]\ninstall_optional_tools = false\ninstall_dir = " + json.dumps(str(temp / "installation"))
        + "\n[prewarm]\nenabled = false\n[models]\nallow_hf_downloads = false\n"
    )


@contextmanager
def isolated_hub(
    temp: Path,
    health: bool = False,
    requests: bool = False,
    projects: bool = False,
    evidence: dict[str, object] | None = None,
    inventory_fixture: bool = False,
    activity_fixture: bool = False,
):
    if inventory_fixture and not projects:
        raise ValueError("inventory_fixture=True requires projects=True for isolated index identities")
    if inventory_fixture and evidence is None:
        raise ValueError("inventory_fixture=True requires an evidence dictionary")
    if activity_fixture and evidence is None:
        raise ValueError("activity_fixture=True requires an evidence dictionary")

    from local_ai_hub import http_server
    from local_ai_hub.app import LocalAIApp

    if health or requests or projects or activity_fixture:
        if __package__:
            from .desktop_smoke_health import (
                enable_detailed_telemetry, enable_isolated_project_registration,
                seed_activity_fixture, seed_health_diagnostics, seed_projects, seed_request_journey,
            )
        else:
            from desktop_smoke_health import (
                enable_detailed_telemetry, enable_isolated_project_registration,
                seed_activity_fixture, seed_health_diagnostics, seed_projects, seed_request_journey,
            )

    if inventory_fixture:
        if __package__:
            from .desktop_smoke_inventory import build_inventory_fixture, response_for_get
        else:
            from desktop_smoke_inventory import build_inventory_fixture, response_for_get

    inventory_responses: dict[str, dict] = {}
    inventory_evidence: dict[str, object] = {"served_paths": []}
    activity_evidence: dict[str, object] = {"page_requests": []}

    observed_ready = threading.Event()
    observed_refresh = threading.Event()

    class SmokeHandler(http_server.Handler):
        def send_response(self, code, message=None):
            self._smoke_status = code
            return super().send_response(code, message)

        def _send(self, status, data, **kwargs):
            super()._send(status, data, **kwargs)
            self._smoke_payload = data

        def do_GET(self):
            self._smoke_status = None
            self._smoke_payload = None
            if inventory_fixture:
                fixture_response = response_for_get(self.path, inventory_responses)
                if fixture_response is not None:
                    _, payload = fixture_response
                    self._send(200 if payload.get("success") is not False else 400, payload)
                    inventory_evidence["served_paths"].append(self.path)
                    return
            super().do_GET()
            payload = self._smoke_payload
            if activity_fixture and urlsplit(self.path).path == "/api/live":
                query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                events = payload.get("events", []) if isinstance(payload, dict) else []
                sequences = [
                    int(item["seq"]) for item in events
                    if isinstance(item, dict) and isinstance(item.get("seq"), int)
                ]
                activity_evidence["page_requests"].append({
                    "path": self.path,
                    "after": (query.get("after") or [None])[0],
                    "before": (query.get("before") or [None])[0],
                    "limit": (query.get("limit") or [None])[0],
                    "status_code": self._smoke_status,
                    "success": isinstance(payload, dict) and payload.get("success") is True,
                    "returned_count": len(events) if isinstance(events, list) else 0,
                    "first_seq": min(sequences) if sequences else None,
                    "last_seq": max(sequences) if sequences else None,
                })
            if self._smoke_status != 200 or not isinstance(payload, dict):
                return
            if (self.path == "/ready" and payload.get("ready") is True
                    and payload.get("success") is True):
                observed_ready.set()
            else:
                _observe_successful_overview_read(
                    self.path, self._smoke_status, observed_refresh, payload,
                )

    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), SmokeHandler)
    app = None
    thread = None
    original_app = http_server.APP
    config = temp / "isolated.toml"
    port = server.server_address[1]
    ready_url = f"http://127.0.0.1:{port}/ready"
    try:
        config_text = _isolated_config_text(temp, port)
        if health or requests or activity_fixture:
            config_text = enable_detailed_telemetry(config_text)
        if projects:
            config_text = enable_isolated_project_registration(config_text)
        config.write_text(config_text, encoding="utf-8")
        app = LocalAIApp(str(config))
        seeded_evidence: dict[str, object] = {}
        if health:
            seeded_evidence["health"] = seed_health_diagnostics(app, temp)
        if requests:
            seeded_evidence["requests"] = seed_request_journey(app, temp)
        if projects:
            seeded_evidence["projects"] = seed_projects(app, temp)
        if inventory_fixture:
            responses, inventory_evidence = build_inventory_fixture(seeded_evidence["projects"])
            inventory_responses.update(responses)
            seeded_evidence["inventory_fixture"] = inventory_evidence
        if activity_fixture:
            seeded_evidence["activity"] = seed_activity_fixture(app, temp)
            activity_evidence = seeded_evidence["activity"]
        if evidence is not None:
            evidence.update(seeded_evidence)
        http_server.APP = app
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        with urlopen(ready_url, timeout=5) as response:
            if response.status != 200:
                raise RuntimeError("Isolated Hub is not ready")
            response.read()
        # Wait for the handler to finish the initial request before clearing it;
        # the next observed request must come from the actual desktop adapter.
        if not observed_ready.wait(timeout=5):
            raise RuntimeError("Initial readiness request was not observed")
        observed_ready.clear()
        yield config, observed_ready, ready_url, observed_refresh
    finally:
        if thread is not None:
            server.shutdown()
            thread.join(timeout=5)
        server.server_close()
        if app is not None:
            app.close()
        http_server.APP = original_app


def _same_windows_handle(first, second):
    return getattr(first, "value", first) == getattr(second, "value", second)


def _windows_window(pid: int):
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = (callback_type, wintypes.LPARAM)
    user32.EnumWindows.restype = wintypes.BOOL
    user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user32.IsWindowVisible.argtypes = (wintypes.HWND,)
    user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    matches = []

    @callback_type
    def visit(handle, _param):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(handle):
            title = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(handle, title, len(title))
            if title.value == "Local AI Hub":
                matches.append(handle)
        return True

    user32.EnumWindows(visit, 0)
    return matches[0] if matches else None


def _mac_window(pid: int):
    # CoreGraphics window lists do not require screen capture or the
    # accessibility permission; ownership and layer are sufficient evidence.
    import Quartz

    windows = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements,
        Quartz.kCGNullWindowID,
    ) or []
    for info in windows:
        bounds = info.get("kCGWindowBounds", {})
        if (info.get("kCGWindowOwnerPID") == pid and info.get("kCGWindowLayer") == 0
                and bounds.get("Width", 0) >= 100 and bounds.get("Height", 0) >= 100):
            return info["kCGWindowNumber"]
    return None


def _linux_window_id(window_tree: str):
    match = re.search(r'(0x[0-9a-fA-F]+)\s+"Local AI Hub"', window_tree)
    return match.group(1) if match else None


def _windows_f5_inputs():
    import ctypes

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", ctypes.c_uint16),
            ("wScan", ctypes.c_uint16),
            ("dwFlags", ctypes.c_uint32),
            ("time", ctypes.c_uint32),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", ctypes.c_int32),
            ("dy", ctypes.c_int32),
            ("mouseData", ctypes.c_uint32),
            ("dwFlags", ctypes.c_uint32),
            ("time", ctypes.c_uint32),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", ctypes.c_uint32), ("wParamL", ctypes.c_uint16), ("wParamH", ctypes.c_uint16)]

    class INPUTUNION(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [("type", ctypes.c_uint32), ("u", INPUTUNION)]

    events = (INPUT * 2)()
    for event in events:
        event.type = 1
        event.ki.wVk = 0x74
    events[1].ki.dwFlags = 0x0002
    return events


def _send_refresh_key(process):
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        events = _windows_f5_inputs()
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(type(events[0])), ctypes.c_int)
        user32.SendInput.restype = wintypes.UINT
        ctypes.set_last_error(0)
        if user32.SendInput(len(events), events, ctypes.sizeof(events[0])) != len(events):
            raise RuntimeError(f"Win32 F5 input failed: {ctypes.get_last_error()}")
    elif sys.platform == "darwin":
        import Quartz

        for pressed in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(None, 0x60, pressed)
            if event is None:
                raise RuntimeError("macOS could not create F5 input")
            Quartz.CGEventPostToPid(process.pid, event)
    else:
        subprocess.run(["xdotool", "key", "F5"], check=True, timeout=3)


def _verified_refresh(process, window_id, observed_refresh, window_started_at, timeout=5):
    # The periodic Overview probe uses the same bridge read. Verify keyboard
    # refresh only before the UI's first 30-second auto-probe can occur.
    if time.monotonic() - window_started_at >= OVERVIEW_AUTO_PROBE_SECONDS - 5:
        raise RuntimeError("Cannot attribute Overview read to F5 after periodic probing may begin")
    focus_window(process, window_id)
    observed_refresh.clear()
    key_sent_at = time.monotonic()
    _send_refresh_key(process)
    if not observed_refresh.wait(timeout=timeout):
        raise RuntimeError("Native F5 did not trigger a successful isolated Hub Overview read")
    read_at = getattr(observed_refresh, "last_overview_read_at", 0.0)
    if not key_sent_at <= read_at <= key_sent_at + timeout:
        raise RuntimeError("Observed Overview read did not follow the injected F5 key")
    if time.monotonic() - window_started_at >= OVERVIEW_AUTO_PROBE_SECONDS - 5:
        raise RuntimeError("Cannot attribute Overview read to F5 after periodic probing may begin")


def _is_successful_overview_read(path: str, status: int | None, payload=None) -> bool:
    parsed = urlsplit(path)
    if parsed.path != OVERVIEW_READ_PATH or status != 200:
        return False
    if parsed.query != "light=1&scope=process" or not isinstance(payload, dict):
        return False
    return (
        payload.get("hub_online") is True
        and (
            payload.get("success") is True
            or payload.get("degraded") is True
            and isinstance(payload.get("dependency_status"), dict)
        )
        and not payload.get("outcome_unknown")
    )


def _observe_successful_overview_read(path: str, status: int | None, observed_refresh, payload=None) -> None:
    if _is_successful_overview_read(path, status, payload):
        observed_refresh.last_overview_read_at = time.monotonic()
        observed_refresh.set()


def _wait_for_initial_view_read(observed_refresh, window_started_at, timeout=15):
    if not observed_refresh.wait(timeout=timeout):
        raise RuntimeError("Initial native Overview read did not return a live Hub status")
    if time.monotonic() - window_started_at >= OVERVIEW_AUTO_PROBE_SECONDS - 5:
        raise RuntimeError("Initial Overview read arrived too late to distinguish it from periodic probing")


def _sample_resources(process, monitored, seconds, activity=None):
    import psutil

    started = time.monotonic()
    cpu_start = monitored.cpu_times()
    rss = []
    adapter_cpu = 0.0
    adapter_rss_peak = 0
    child_cpu: dict[tuple[int, float], float] = {}
    activity_count = 0
    next_activity = started
    while time.monotonic() - started < seconds:
        if _peek_returncode(process) is not None:
            raise RuntimeError("Desktop exited during resource measurement")
        now = time.monotonic()
        if activity is not None and now >= next_activity:
            activity()
            activity_count += 1
            next_activity = time.monotonic() + 1.0
        rss.append(monitored.memory_info().rss)
        live_child_rss = 0
        # Sample transient bridge children separately. This is a lower bound
        # on their CPU because short-lived processes can exit between samples.
        for child in monitored.children(recursive=True):
            try:
                identity = (child.pid, child.create_time())
                cpu = child.cpu_times()
                now_cpu = cpu.user + cpu.system
                adapter_cpu += max(0.0, now_cpu - child_cpu.get(identity, 0.0))
                child_cpu[identity] = now_cpu
                live_child_rss += child.memory_info().rss
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        adapter_rss_peak = max(adapter_rss_peak, live_child_rss)
        time.sleep(min(0.1, max(0.01, seconds - (time.monotonic() - started))))
    elapsed = time.monotonic() - started
    cpu_end = monitored.cpu_times()
    result = {
        "sample_seconds": elapsed,
        "rss_mean_bytes": sum(rss) / len(rss),
        "rss_peak_bytes": max(rss),
        "cpu_percent_one_core": 100 * (
            (cpu_end.user + cpu_end.system) - (cpu_start.user + cpu_start.system)
        ) / elapsed,
        "bridge_children_cpu_seconds_lower_bound": adapter_cpu,
        "bridge_children_rss_peak_bytes_lower_bound": adapter_rss_peak,
    }
    if activity is not None:
        result["activity_actions"] = activity_count
    return result


def wait_for_window(process, errors, started):
    tree = ""
    while time.monotonic() - started < 30:
        returncode = _peek_returncode(process)
        if returncode is not None:
            errors.seek(0)
            raise RuntimeError(f"Desktop exited before first window: {returncode}; "
                               + errors.read(4000).decode(errors="replace"))
        if sys.platform == "win32":
            candidate = _windows_window(process.pid)
        elif sys.platform == "darwin":
            candidate = _mac_window(process.pid)
        elif sys.platform.startswith("linux"):
            windows = subprocess.run(["xwininfo", "-root", "-tree"], check=True,
                                     capture_output=True, text=True, timeout=3)
            tree = windows.stdout
            candidate = _linux_window_id(tree)
            if candidate is not None:
                info = subprocess.run(["xwininfo", "-id", candidate],
                                      capture_output=True, text=True, timeout=3)
                if info.returncode != 0 or "Map State: IsViewable" not in info.stdout:
                    candidate = None
        else:
            raise RuntimeError("Unsupported native window verification platform")
        if candidate is not None:
            return candidate
        time.sleep(0.1)
    raise RuntimeError("No visible owned Local AI Hub window within smoke deadline: " + tree[-3000:])


def focus_window(process, window_id):
    deadline = time.monotonic() + 10
    last_state = "foreground not observed"
    while time.monotonic() < deadline:
        if _peek_returncode(process) is not None:
            raise RuntimeError("Desktop exited before focus")
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.GetForegroundWindow.restype = wintypes.HWND
            user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
            activated = user32.SetForegroundWindow(window_id)
            foreground = user32.GetForegroundWindow()
            foreground_value = getattr(foreground, "value", foreground) or 0
            last_state = f"SetForegroundWindow={bool(activated)}, foreground=0x{int(foreground_value):x}"
            if _same_windows_handle(foreground, window_id):
                return
        elif sys.platform == "darwin":
            from AppKit import NSRunningApplication, NSWorkspace, NSApplicationActivateIgnoringOtherApps

            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(process.pid)
            if app is not None:
                app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps)
                front = NSWorkspace.sharedWorkspace().frontmostApplication()
                if front is not None and front.processIdentifier() == process.pid:
                    return
                last_state = f"frontmost_pid={front.processIdentifier() if front is not None else 'none'}"
        else:
            try:
                focused = subprocess.run(["xdotool", "windowactivate", "--sync", window_id],
                                         capture_output=True, text=True, timeout=1)
                if focused.returncode == 0:
                    return
                last_state = f"xdotool_exit={focused.returncode}: {focused.stderr.strip()}"
            except subprocess.TimeoutExpired:
                last_state = "xdotool_focus_timeout"
        time.sleep(0.1)
    raise RuntimeError(
        "Native window could not receive verified foreground focus; "
        f"interactive desktop unavailable ({last_state})"
    )


def _minimize_window(process, window_id, timeout=5):
    deadline = time.monotonic() + timeout
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
        user32.IsIconic.argtypes = (wintypes.HWND,)
        user32.IsIconic.restype = wintypes.BOOL
        user32.ShowWindow(window_id, 6)  # SW_MINIMIZE
        while time.monotonic() < deadline:
            if _peek_returncode(process) is not None:
                break
            if user32.IsIconic(window_id):
                return "Win32 SW_MINIMIZE"
            time.sleep(0.1)
    elif sys.platform == "darwin":
        import Quartz

        for pressed in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(None, 46, pressed)  # ANSI M
            if event is None:
                raise RuntimeError("macOS could not create Command+M input")
            Quartz.CGEventSetFlags(event, Quartz.kCGEventFlagMaskCommand)
            Quartz.CGEventPostToPid(process.pid, event)
        while time.monotonic() < deadline:
            if _peek_returncode(process) is not None:
                break
            if _mac_window(process.pid) is None:
                return "macOS Command+M; window left on-screen list"
            time.sleep(0.1)
    else:
        subprocess.run(["xdotool", "windowminimize", str(window_id)], check=True, timeout=3)
        while time.monotonic() < deadline:
            if _peek_returncode(process) is not None:
                break
            info = subprocess.run(["xwininfo", "-id", str(window_id)],
                                  capture_output=True, text=True, timeout=3)
            if info.returncode == 0 and "Map State: IsUnMapped" in info.stdout:
                return "X11 windowminimize; Map State: IsUnMapped"
            time.sleep(0.1)
    raise RuntimeError("Native window manager did not confirm minimized state")


def measure(binary: Path, temp: Path, env: dict[str, str], sample_seconds: float,
            *, online=None) -> dict:
    import psutil

    started = time.monotonic()
    with (temp / "desktop-stderr.log").open("w+b") as errors:
        process = popen_managed([str(binary)], env=env, cwd=temp,
                                stdout=subprocess.DEVNULL, stderr=errors)
        primary_error = None
        try:
            window_id = wait_for_window(process, errors, started)
            startup = time.monotonic() - started
            focus_window(process, window_id)
            first_ready = None
            refresh_verified = None
            if online is not None:
                _, observed_ready, _, observed_refresh = online
                if not observed_ready.wait(timeout=15):
                    raise RuntimeError("Real desktop adapter did not reach isolated Hub readiness")
                first_ready = time.monotonic() - started
                _wait_for_initial_view_read(observed_refresh, started)
                # The server observes the response before the native event loop
                # applies it. F5 during that first frame can join the pending read.
                # Keep the independent key-to-response deadline and probe guard.
                time.sleep(1)
                _verified_refresh(process, window_id, observed_refresh, started)
                refresh_verified = True
            monitored = psutil.Process(process.pid)
            time.sleep(2)
            idle = _sample_resources(process, monitored, sample_seconds)
            if online is not None:
                active_activity = lambda: _send_refresh_key(process)
                active_verification = "F5 input injected while online; one separate F5-to-Overview read was verified before periodic probing"
            else:
                active_activity = lambda: _send_refresh_key(process)
                active_verification = "foreground F5 input injected; Hub absent"
            active = _sample_resources(process, monitored, sample_seconds, activity=active_activity)
            minimize_method = _minimize_window(process, window_id)
            minimized = _sample_resources(process, monitored, sample_seconds)
            report = {
                "method": ("Win32 owned visible window" if sys.platform == "win32"
                           else "macOS CoreGraphics owned visible window" if sys.platform == "darwin"
                           else "X11 visible window") + ", " + ("isolated real Hub online" if online else "Hub absent"),
                "foreground_focus_verified": True,
                "keyboard_refresh_verified": refresh_verified,
                "window_id": str(window_id),
                "platform": platform.platform(), "machine": platform.machine(),
                "glibc": platform.libc_ver(), "first_window_seconds": startup,
                "first_adapter_ready_request_seconds": first_ready,
                "initial_view": "Overview" if online is not None else None,
                **{f"idle_{name}": value for name, value in idle.items()},
                "active_method": "F5 refresh, at most once per second",
                "active_verification": active_verification,
                **{f"active_{name}": value for name, value in active.items()},
                "minimize_method": minimize_method,
                "minimized_window_verified": True,
                **{f"minimized_{name}": value for name, value in minimized.items()},
            }
        except BaseException as error:
            primary_error = error
            raise
        finally:
            cleanup_error = None
            try:
                if not terminate_tree(process.pid, process_handle=process, grace_seconds=5):
                    cleanup_error = RuntimeError("Unable to confirm native desktop process-tree cleanup")
            except Exception as error:
                cleanup_error = error
            try:
                process.wait(timeout=5)
            except Exception as error:
                if cleanup_error is None:
                    cleanup_error = error
                else:
                    cleanup_error.add_note(f"Waiting for the desktop leader also failed: {error}")
            try:
                errors.close()
                safe_unlink(Path(errors.name))
            except Exception as error:
                if cleanup_error is None:
                    cleanup_error = error
                else:
                    cleanup_error.add_note(f"Removing the desktop stderr log also failed: {error}")
            if cleanup_error is not None:
                if primary_error is None:
                    raise cleanup_error
                primary_error.add_note(f"Native desktop cleanup also failed: {cleanup_error}")
        if online is not None:
            with urlopen(online[2], timeout=5) as response:
                if response.status != 200:
                    raise RuntimeError("Hub stopped when desktop process exited")
                response.read()
            report["hub_ready_after_desktop_exit"] = True
        return report


def _binary_layout(binary: Path) -> str:
    """Describe the resolved path without exposing workstation directories."""
    if binary.name not in {"local-ai-hub-desktop", "local-ai-hub-desktop.exe"}:
        return "other"
    parts = binary.parent.parts
    if parts[-3:] == ("desktop", "target", "release"):
        return "release_build_path"
    if parts[-3:-1] == ("bin", "desktop") and re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", parts[-1]):
        return "versioned_install_path"
    return "other"


def _binary_digest(binary: Path) -> str:
    with binary.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--sample-seconds", type=float, default=60.0)
    parser.add_argument("--online-hub-root", type=Path)
    parser.add_argument("--expected-binary-sha256", help="Require an exact match to this trusted build digest")
    args = parser.parse_args()
    if args.sample_seconds <= 0:
        parser.error("--sample-seconds must be positive")
    binary = args.binary.resolve(strict=True)
    if not binary.is_file():
        parser.error("binary must be a regular file")
    expected = args.expected_binary_sha256
    if expected is not None and not re.fullmatch(r"[a-fA-F0-9]{64}", expected):
        parser.error("--expected-binary-sha256 requires 64 hexadecimal digits")
    digest = _binary_digest(binary)
    if expected is not None and digest != expected.lower():
        parser.error("desktop binary SHA-256 does not match the expected build")
    with tempfile.TemporaryDirectory(prefix="lah-desktop-smoke-") as directory:
        temp = Path(directory)
        env = os.environ.copy()
        env.pop("LOCAL_AI_CONFIG", None)
        env.pop("WAYLAND_DISPLAY", None)
        env.pop("LOCAL_AI_DESKTOP_PYTHON", None)
        env["LOCAL_AI_HUB_ROOT"] = directory
        env["LOCAL_AI_DESKTOP_STORAGE_PATH"] = str((temp / "app.ron").resolve())
        if args.online_hub_root is not None:
            root = args.online_hub_root.resolve(strict=True)
            if not (root / "tools" / "desktop.py").is_file():
                parser.error("--online-hub-root must be a trusted Hub checkout")
            with isolated_hub(temp) as online:
                env["LOCAL_AI_HUB_ROOT"] = str(root)
                env["LOCAL_AI_DESKTOP_PYTHON"] = sys.executable
                env["LOCAL_AI_CONFIG"] = str(online[0])
                report = measure(binary, temp, env, args.sample_seconds, online=online)
        else:
            report = measure(binary, temp, env, args.sample_seconds)
        if _binary_digest(binary) != digest:
            raise RuntimeError("Desktop binary changed during smoke measurement")
        report["desktop_binary_sha256"] = digest
        report["desktop_binary_layout"] = _binary_layout(binary)
        report["expected_binary_sha256_verified"] = expected is not None
        print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
