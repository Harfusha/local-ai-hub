"""OpenCode process detection for shared GPU budgeting and idle prewarm."""

from __future__ import annotations

import threading
import time
from pathlib import PureWindowsPath

import psutil

_lock = threading.Lock()
_checked_at = 0.0
_active = False
_CACHE_SECONDS = 0.5


def _is_opencode_process(name: str, command: list[str]) -> bool:
    def basename(value: str) -> str:
        return PureWindowsPath(value.replace("/", "\\")).name.casefold()

    if basename(name) in {"opencode", "opencode.exe"}:
        return True
    # Some installations run the OpenCode entry point through Node or Bun.
    if basename(name) in {"node", "node.exe", "bun", "bun.exe"}:
        return len(command) > 1 and basename(command[1]) in {"opencode", "opencode.exe", "opencode.js"}
    return False


def opencode_has_priority() -> bool:
    """Treat a running OpenCode process as active, including idle sessions.

    Process enumeration failure is conservative. This does not claim that
    OpenCode is currently performing inference.
    """
    global _checked_at, _active
    with _lock:
        now = time.monotonic()
        if _checked_at and now - _checked_at < _CACHE_SECONDS:
            return _active
        active = False
        try:
            for process in psutil.process_iter(["name"]):
                try:
                    name = process.info.get("name") or ""
                    command = process.cmdline() if name.casefold() in {"node", "node.exe", "bun", "bun.exe"} else []
                    if _is_opencode_process(name, command):
                        active = True
                        break
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                    continue
        except (OSError, psutil.Error):
            active = True
        _checked_at, _active = now, active
        return active


def is_opencode_proxy(source: str) -> bool:
    """Identify actual proxy requests for queue priority."""
    return source == "proxy:opencode" or source.startswith("proxy:opencode:")
