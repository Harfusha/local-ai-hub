"""Native desktop window smoke and resource measurements (X11, Win32, macOS).

Offline mode uses an empty installation. Online mode runs a real isolated Hub
with inference, preprocessing and observability disabled; no production state.
The measured process is the Rust desktop, including its normal health probes.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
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
from urllib.request import urlopen


@contextmanager
def isolated_hub(temp: Path):
    from local_ai_hub import http_server
    from local_ai_hub.app import LocalAIApp

    observed_ready = threading.Event()
    observed_refresh = threading.Event()

    class SmokeHandler(http_server.Handler):
        def do_GET(self):
            super().do_GET()
            if self.path == "/ready":
                observed_ready.set()
            elif self.path.startswith("/api/live/status?"):
                observed_refresh.set()

    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), SmokeHandler)
    app = None
    thread = None
    original_app = http_server.APP
    config = temp / "isolated.toml"
    port = server.server_address[1]
    ready_url = f"http://127.0.0.1:{port}/ready"
    try:
        config.write_text(
            "[local_ai_hub]\nconfig_schema_version = 1\n[server]\n"
            + "port = " + str(port) + "\n"
            + "state_dir = " + json.dumps(str(temp / "state"))
            + "\nauto_start_ollama = false\n[ollama]\nenabled = false\n[smart_ollama]\nenabled = false"
            + "\n[observability]\nenabled = false\n[background_gpu]\nenabled = false"
            + "\n[preprocessing]\nenabled = false\n",
            encoding="utf-8",
        )
        app = LocalAIApp(str(config))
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
    from ctypes import wintypes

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


def wait_for_window(process, errors, started):
    tree = ""
    while time.monotonic() - started < 30:
        if process.poll() is not None:
            errors.seek(0)
            raise RuntimeError(f"Desktop exited before first window: {process.returncode}; "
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
        if process.poll() is not None:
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
                focused = subprocess.run(["xdotool", "windowfocus", "--sync", window_id],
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


def measure(binary: Path, temp: Path, env: dict[str, str], idle_seconds: float,
            *, online=None) -> dict:
    import psutil

    started = time.monotonic()
    with (temp / "desktop-stderr.log").open("w+b") as errors:
        process = subprocess.Popen([str(binary)], env=env, cwd=temp,
                                   stdout=subprocess.DEVNULL, stderr=errors)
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
                _send_refresh_key(process)
                if not observed_refresh.wait(timeout=20):
                    raise RuntimeError("Native F5 refresh did not reach the isolated Hub")
                refresh_verified = True
            monitored = psutil.Process(process.pid)
            time.sleep(2)
            t0 = time.monotonic()
            cpu0 = monitored.cpu_times()
            rss = []
            adapter_cpu = 0.0
            adapter_rss_peak = 0
            child_cpu: dict[tuple[int, float], float] = {}
            while time.monotonic() - t0 < idle_seconds:
                if process.poll() is not None:
                    raise RuntimeError("Desktop exited during idle measurement")
                rss.append(monitored.memory_info().rss)
                live_child_rss = 0
                # Sample transient bridge children separately. This is a lower
                # bound on their CPU because short-lived processes can exit
                # between samples; do not add it to exact desktop CPU.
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
                time.sleep(min(0.1, max(0.01, idle_seconds - (time.monotonic() - t0))))
            elapsed = time.monotonic() - t0
            cpu1 = monitored.cpu_times()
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
                "idle_sample_seconds": elapsed, "idle_rss_mean_bytes": sum(rss) / len(rss),
                "idle_rss_peak_bytes": max(rss),
                "idle_cpu_percent_one_core": 100 * ((cpu1.user + cpu1.system) - (cpu0.user + cpu0.system)) / elapsed,
                "sampled_bridge_children_cpu_seconds_lower_bound": adapter_cpu,
                "sampled_bridge_children_rss_peak_bytes_lower_bound": adapter_rss_peak,
            }
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
        if online is not None:
            with urlopen(online[2], timeout=5) as response:
                if response.status != 200:
                    raise RuntimeError("Hub stopped when desktop process exited")
                response.read()
            report["hub_ready_after_desktop_exit"] = True
        return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--idle-seconds", type=float, default=60.0)
    parser.add_argument("--online-hub-root", type=Path)
    args = parser.parse_args()
    if args.idle_seconds <= 0:
        parser.error("--idle-seconds must be positive")
    binary = args.binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="lah-desktop-smoke-") as directory:
        temp = Path(directory)
        env = os.environ.copy()
        env.pop("LOCAL_AI_CONFIG", None)
        env.pop("WAYLAND_DISPLAY", None)
        env.pop("LOCAL_AI_DESKTOP_PYTHON", None)
        env["LOCAL_AI_HUB_ROOT"] = directory
        if args.online_hub_root is not None:
            root = args.online_hub_root.resolve(strict=True)
            if not (root / "tools" / "desktop.py").is_file():
                parser.error("--online-hub-root must be a trusted Hub checkout")
            with isolated_hub(temp) as online:
                env["LOCAL_AI_HUB_ROOT"] = str(root)
                env["LOCAL_AI_DESKTOP_PYTHON"] = sys.executable
                env["LOCAL_AI_CONFIG"] = str(online[0])
                report = measure(binary, temp, env, args.idle_seconds, online=online)
        else:
            report = measure(binary, temp, env, args.idle_seconds)
        print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
