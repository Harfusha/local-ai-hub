"""Verify an explicitly owned Magnitude listener before an admitted dispatch."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable

import psutil


def _same_path(actual: str, expected: Path) -> bool:
    return os.path.normcase(os.path.abspath(actual)) == os.path.normcase(str(expected))


def _flag(arguments: list[str], flag: str) -> str | None:
    if arguments.count(flag) != 1:
        return None
    index = arguments.index(flag) + 1
    return arguments[index] if index < len(arguments) else None


class MagnitudeOwnerGuard:
    """Bind the retained child handle, executable, invocation and listener PID.

    The caller owns process lifecycle and must supply a live scheduler admission
    check. No process is adopted from a port or name, and no process is stopped.
    """

    def __init__(self, process: Any, *, executable: Path, installation: Path,
                 instance_id: str, port: int, admission_valid: Callable[[], bool]):
        if (not executable.is_absolute() or not installation.is_absolute()
                or not instance_id or type(port) is not int or not 1 <= port <= 65535
                or not callable(admission_valid) or process.poll() is not None):
            raise ValueError("Invalid owned Magnitude process")
        self.process = process
        self.executable = executable.resolve(strict=True)
        self.installation = installation.resolve(strict=True)
        self.instance_id = instance_id
        self.port = port
        self.admission_valid = admission_valid
        native = psutil.Process(process.pid)
        self.created = native.create_time()
        if not self._matches(native):
            raise ValueError("Magnitude process invocation does not match")

    def _matches(self, native: psutil.Process) -> bool:
        if (self.process.poll() is not None or native.pid != self.process.pid
                or native.create_time() != self.created or not native.is_running()
                or not _same_path(native.exe(), self.executable)):
            return False
        args = native.cmdline()
        installation = _flag(args, "--installation")
        return ("serve" in args and installation is not None
                and _same_path(installation, self.installation)
                and _flag(args, "--instance-id") == self.instance_id
                and _flag(args, "--bind") == f"127.0.0.1:{self.port}"
                and "--exit-on-stdin-eof" in args)

    def __call__(self, peer: tuple[Any, ...]) -> bool:
        try:
            if (len(peer) < 2 or tuple(peer[:2]) != ("127.0.0.1", self.port)
                    or self.admission_valid() is not True or not self._matches(psutil.Process(self.process.pid))):
                return False
            listeners = [connection for connection in psutil.net_connections(kind="tcp")
                         if connection.status == psutil.CONN_LISTEN and connection.laddr
                         and getattr(connection.laddr, "port", None) == self.port]
            return (bool(listeners) and all(connection.laddr and getattr(connection.laddr, "ip", None) == "127.0.0.1"
                                           and connection.pid == self.process.pid for connection in listeners)
                    and self._matches(psutil.Process(self.process.pid)) and self.admission_valid() is True)
        except (psutil.Error, OSError, ValueError, TypeError, AttributeError):
            return False

    def stream_opener(self, *, token: str) -> Callable[..., Any]:
        """Bind the HTTP transport to this retained process and admission guard."""
        from .magnitude_transport import admitted_stream_opener

        return admitted_stream_opener(f"http://127.0.0.1:{self.port}", token=token,
                                      verify_owner_and_admission=self)
