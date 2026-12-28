"""Stable, privacy-preserving identity for host-bound capability evidence."""

from __future__ import annotations

import hashlib
import platform
import re
import subprocess
import sys
import uuid
from pathlib import Path

from .process_utils import hidden_run_kwargs, run_hidden


_DOMAIN = b"local-ai-hub:host-identity:v1\0"


def _read_machine_id() -> str:
    system = platform.system()
    try:
        if sys.platform == "win32" and system == "Windows":
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Cryptography",
                0,
                winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0),
            ) as key:
                value, _ = winreg.QueryValueEx(key, "MachineGuid")
            return _normalize_uuid(value)
        if system == "Linux":
            with Path("/etc/machine-id").open("r", encoding="ascii") as identity_file:
                value = identity_file.read(129).strip()
            return value.lower() if re.fullmatch(r"[0-9a-fA-F]{32}", value) and value.lower() != "0" * 32 else ""
        if system == "Darwin":
            result = run_hidden(
                ["/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice"],
                capture_output=True, text=True, timeout=2, check=False,
                max_output_bytes=8_000, **hidden_run_kwargs(),
            )
            if (result.returncode == 0 and not getattr(result, "stdout_truncated", False)
                    and not getattr(result, "stderr_truncated", False)):
                match = re.search(r'"IOPlatformUUID"\s*=\s*"([^"]+)"', result.stdout)
                return _normalize_uuid(match.group(1)) if match else ""
    except (OSError, ValueError, TypeError, ImportError, subprocess.SubprocessError):
        return ""
    return ""


def _normalize_uuid(value: object) -> str:
    if not isinstance(value, str):
        return ""
    try:
        parsed = uuid.UUID(value.strip().strip("{}"))
    except (ValueError, AttributeError):
        return ""
    return "" if parsed.int == 0 else parsed.hex


def host_fingerprint() -> str:
    """Return a namespaced host-ID digest, or empty when OS identity is unavailable."""
    machine_id = _read_machine_id()
    if not machine_id:
        return ""
    return hashlib.sha256(_DOMAIN + machine_id.encode("ascii")).hexdigest()
