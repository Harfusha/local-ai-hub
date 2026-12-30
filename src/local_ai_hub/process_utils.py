from __future__ import annotations

import ctypes
import errno
import hashlib
import locale
import math
import ntpath
import os
import posixpath
import re
import sys
import threading
from pathlib import Path, PureWindowsPath
import signal
import select
import shutil
import subprocess
import time
import uuid
import weakref
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Iterator, Mapping, Sequence


_LOW_PRIORITY_VALUES = {"idle", "below_normal", "normal"}
_POST_TERMINATION_DRAIN_SECONDS = 0.5
_WORKTREE_OWNERSHIP_FILE = "local-ai-hub-worktree-ownership.json"
_CANCEL_POLL_SECONDS = 0.1
_CANCEL_GRACE_SECONDS = 1.0


_SAFE_UNLINK_RETRY_BUDGET_SECONDS = 5.0


def ensure_extended_path(p: Path | str, threshold: int = 240) -> Path:
    """Prepend Windows extended-length path prefix (\\\\?\\) if path length exceeds threshold."""
    if os.name != "nt":
        return Path(os.fspath(p).replace("\x00", ""))
    raw = str(p or "").replace("\x00", "")
    if raw.startswith(("\\\\?\\", "\\\\.\\")):
        return Path(raw)
    thresh = threshold if isinstance(threshold, int) and not isinstance(threshold, bool) and threshold >= 0 else 240
    try:
        resolved = os.path.abspath(raw)
    except Exception:
        resolved = raw
    if len(resolved) > thresh:
        if resolved.startswith("\\\\"):
            return Path("\\\\?\\UNC\\" + resolved.lstrip("\\"))
        return Path("\\\\?\\" + resolved)
    return Path(raw)


def safe_unlink(path: Path, max_attempts: int = 5, delay: float = 0.05) -> None:
    """Retry transient Windows locks with at most five seconds of backoff."""
    if (
        isinstance(max_attempts, bool)
        or not isinstance(max_attempts, int)
        or not 1 <= max_attempts <= 10
    ):
        raise ValueError("max_attempts must be an integer from 1 to 10")
    if (
        isinstance(delay, bool)
        or not isinstance(delay, (int, float))
        or not 0 <= delay <= 60
        or not math.isfinite(delay)
    ):
        raise ValueError("delay must be finite and between 0 and 60 seconds")

    path = Path(path)
    initial = path.stat(follow_symlinks=False)
    identity = (initial.st_dev, initial.st_ino, initial.st_mode)
    last_error: PermissionError | None = None
    retry_deadline = time.monotonic() + _SAFE_UNLINK_RETRY_BUDGET_SECONDS
    for attempt in range(max_attempts):
        if attempt and last_error is not None and time.monotonic() >= retry_deadline:
            raise last_error
        if attempt:
            current = path.stat(follow_symlinks=False)
            if (current.st_dev, current.st_ino, current.st_mode) != identity:
                assert last_error is not None
                raise last_error
            if last_error is not None and time.monotonic() >= retry_deadline:
                raise last_error
        try:
            path.unlink()
            return
        except PermissionError as error:
            if getattr(error, "winerror", None) not in {5, 32} or attempt + 1 == max_attempts:
                raise
            last_error = error
            current = path.stat(follow_symlinks=False)
            if (current.st_dev, current.st_ino, current.st_mode) != identity:
                raise
            remaining = retry_deadline - time.monotonic()
            if remaining <= 0:
                raise error
            time.sleep(min(delay * (2**attempt), remaining))


class ProcessCancelledError(subprocess.SubprocessError):
    """Raised after a cancelled child process tree is terminated and drained."""

    def __init__(self, cmd: Sequence[str], output: Any = None, stderr: Any = None):
        super().__init__("process cancelled")
        self.cmd = list(cmd)
        self.output = output
        self.stderr = stderr
        self.output_capture_unconfirmed = False


class ProcessCleanupUnverifiedError(subprocess.SubprocessError):
    """Raised when cancellation cannot prove child-tree termination."""

    def __init__(
        self,
        cmd: Sequence[str],
        *,
        process: subprocess.Popen[Any],
        tree_termination_confirmed: bool,
        output: Any = None,
        stderr: Any = None,
    ):
        super().__init__("process cleanup could not be verified")
        self.cmd = list(cmd)
        self.process = process
        self.tree_termination_confirmed = bool(tree_termination_confirmed)
        self.output = output
        self.stderr = stderr
        self.output_capture_unconfirmed = False


@dataclass(frozen=True)
class _CleanupOutcome:
    stdout: Any
    stderr: Any
    cleanup_confirmed: bool
    process: subprocess.Popen[Any]
    process_group: int | None


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]


class _DARWIN_BSDINFO(ctypes.Structure):
    _fields_ = [
        ("pbi_flags", ctypes.c_uint32),
        ("pbi_status", ctypes.c_uint32),
        ("pbi_xstatus", ctypes.c_uint32),
        ("pbi_pid", ctypes.c_uint32),
        ("pbi_ppid", ctypes.c_uint32),
        ("pbi_uid", ctypes.c_uint32),
        ("pbi_gid", ctypes.c_uint32),
        ("pbi_ruid", ctypes.c_uint32),
        ("pbi_rgid", ctypes.c_uint32),
        ("pbi_svuid", ctypes.c_uint32),
        ("pbi_svgid", ctypes.c_uint32),
        ("rfu_1", ctypes.c_uint32),
        ("pbi_comm", ctypes.c_char * 16),
        ("pbi_name", ctypes.c_char * 32),
        ("pbi_nfiles", ctypes.c_uint32),
        ("pbi_pgid", ctypes.c_uint32),
        ("pbi_pjobc", ctypes.c_uint32),
        ("e_tdev", ctypes.c_uint32),
        ("e_tpgid", ctypes.c_uint32),
        ("pbi_nice", ctypes.c_int32),
        ("pbi_start_tvsec", ctypes.c_uint64),
        ("pbi_start_tvusec", ctypes.c_uint64),
    ]


def _linux_process_starttime(pid: int) -> int:
    stat = Path(f"/proc/{pid}/stat").read_text(encoding="ascii")
    # comm is parenthesized but may itself contain spaces or closing parens.
    end_comm = stat.rfind(")")
    if end_comm < 0 or int(stat[: stat.find(" ")]) != pid:
        raise ValueError("invalid proc stat")
    fields = stat[end_comm + 1 :].split()  # starts at field 3 (state)
    if len(fields) <= 19:
        raise ValueError("incomplete proc stat")
    return int(fields[19])  # field 22: starttime, in clock ticks after boot


def _windows_process_identity_from_handle(pid: int, handle: Any, kernel32: Any) -> dict[str, Any] | None:
    from ctypes import wintypes

    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.GetProcessTimes.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_FILETIME),
        ctypes.POINTER(_FILETIME),
        ctypes.POINTER(_FILETIME),
        ctypes.POINTER(_FILETIME),
    ]
    kernel32.GetProcessTimes.restype = wintypes.BOOL
    creation = _FILETIME()
    exit_time = _FILETIME()
    kernel = _FILETIME()
    user = _FILETIME()
    if not kernel32.GetProcessTimes(
        handle,
        ctypes.byref(creation),
        ctypes.byref(exit_time),
        ctypes.byref(kernel),
        ctypes.byref(user),
    ):
        return None
    buffer = ctypes.create_unicode_buffer(32768)
    size = wintypes.DWORD(len(buffer))
    if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
        return None
    executable = ntpath.normcase(ntpath.normpath(buffer.value))
    if not executable:
        return None
    creation_identity = (int(creation.dwHighDateTime) << 32) | int(creation.dwLowDateTime)
    return {
        "pid": pid,
        "executable": executable,
        "creation_identity": creation_identity,
        "creation_identity_type": "windows_creation_filetime_100ns",
    }


def _windows_process_identity(pid: int) -> dict[str, Any] | None:
    from ctypes import wintypes

    kernel32 = getattr(ctypes, "WinDLL")("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        return _windows_process_identity_from_handle(pid, handle, kernel32)
    finally:
        kernel32.CloseHandle(handle)


def _darwin_process_identity(pid: int) -> dict[str, Any] | None:
    """Read Darwin start time and executable through bounded libproc calls."""
    try:
        libproc = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
        proc_pidinfo = libproc.proc_pidinfo
        proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int]
        proc_pidinfo.restype = ctypes.c_int
        proc_pidpath = libproc.proc_pidpath
        proc_pidpath.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
        proc_pidpath.restype = ctypes.c_int

        def snapshot() -> dict[str, Any] | None:
            info = _DARWIN_BSDINFO()
            size = ctypes.sizeof(info)
            read = proc_pidinfo(pid, 3, 0, ctypes.byref(info), size)  # PROC_PIDTBSDINFO
            if read != size or int(info.pbi_pid) != pid:
                return None
            path_buffer = ctypes.create_string_buffer(4096)  # PROC_PIDPATHINFO_MAXSIZE
            path_length = proc_pidpath(pid, path_buffer, len(path_buffer))
            if path_length <= 0 or path_length >= len(path_buffer):
                return None
            executable = os.fsdecode(path_buffer.value)
            command = bytes(info.pbi_comm).split(b"\0", 1)[0].decode("utf-8", "replace")
            if not executable.startswith("/") or not command:
                return None
            return {
                "pid": pid,
                "executable": posixpath.normpath(executable),
                "command": command,
                "creation_identity": int(info.pbi_start_tvsec) * 1_000_000 + int(info.pbi_start_tvusec),
                "creation_identity_type": "darwin_proc_bsdinfo_start_time_usec",
            }

        before = snapshot()
        after = snapshot()
        return before if before is not None and before == after else None
    except Exception:
        return None


def process_identity(pid: int) -> dict[str, Any] | None:
    """Return metadata-only PID identity, or None when it cannot be proven."""
    if isinstance(pid, bool) or not isinstance(pid, int) or not 0 < pid <= 0xFFFFFFFF:
        return None
    try:
        if os.name == "nt":
            return _windows_process_identity(pid)
        if sys.platform == "darwin":
            return _darwin_process_identity(pid)
        if sys.platform != "linux":
            return None

        starttime_before = _linux_process_starttime(pid)
        executable = os.readlink(f"/proc/{pid}/exe")
        starttime_after = _linux_process_starttime(pid)
        if starttime_before != starttime_after or not executable.startswith("/"):
            return None
        return {
            "pid": pid,
            "executable": posixpath.normpath(executable),
            "creation_identity": starttime_before,
            "creation_identity_type": "linux_proc_starttime_ticks",
        }
    except (OSError, ValueError, TypeError, OverflowError, AttributeError):
        return None


def process_is_alive(pid: int) -> bool | None:
    """Return whether a PID is alive; None means its state cannot be proven."""
    if isinstance(pid, bool) or not isinstance(pid, int) or not 0 < pid <= 0xFFFFFFFF:
        return None
    if os.name == "nt":
        from ctypes import wintypes

        kernel32 = getattr(ctypes, "WinDLL")("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(0x00100000 | 0x1000, False, pid)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION
        if not handle:
            return False if getattr(ctypes, "get_last_error")() == 87 else None  # ERROR_INVALID_PARAMETER means no such PID.
        try:
            exit_code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return None
            return exit_code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError as exc:
        if exc.errno == errno.ESRCH:
            return False
        if exc.errno == errno.EPERM:
            return True
        return None


def process_parent_pid(pid: int | None = None) -> int | None:
    """Return the direct parent PID from the OS process table when available.

    CPython's os.getppid() can report the console ancestor for a hidden
    process launched in a new process group, rather than its direct creator.
    """
    target_pid = os.getpid() if pid is None else pid
    if isinstance(target_pid, bool) or not isinstance(target_pid, int) or target_pid <= 0:
        return None
    if os.name != "nt":
        if target_pid == os.getpid():
            return os.getppid()
        if sys.platform.startswith("linux"):
            try:
                stat = Path(f"/proc/{target_pid}/stat").read_text(encoding="ascii")
                end_comm = stat.rfind(")")
                if end_comm < 0 or int(stat[:stat.find(" ")]) != target_pid:
                    return None
                fields = stat[end_comm + 1:].split()
                parent = int(fields[1])
                return parent if parent > 0 else None
            except (OSError, ValueError, IndexError, UnicodeError):
                return None
        return None

    try:
        from ctypes import wintypes

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", wintypes.LONG),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260),
            ]

        kernel32 = getattr(ctypes, "WinDLL")("kernel32", use_last_error=True)
        kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        kernel32.Process32FirstW.restype = wintypes.BOOL
        kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        kernel32.Process32NextW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
        snapshot_value = snapshot if isinstance(snapshot, int) else snapshot.value
        if not snapshot_value or snapshot_value == ctypes.c_void_p(-1).value:
            return None
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(entry)
            found = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
            while found:
                if int(entry.th32ProcessID) == target_pid:
                    parent_pid = int(entry.th32ParentProcessID)
                    return parent_pid if parent_pid > 0 else None
                entry.dwSize = ctypes.sizeof(entry)
                found = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
            return None
        finally:
            kernel32.CloseHandle(snapshot)
    except Exception:
        return None


def process_owner_record(pid: int, state_dir: str | Path, role: str) -> dict[str, Any] | None:
    """Bind process identity to one Local AI Hub state directory and role."""
    identity = process_identity(pid)
    if not isinstance(identity, dict):
        return None
    try:
        resolved_state = str(Path(state_dir).expanduser().resolve())
        owner_role = str(role).strip().lower()
        executable = str(identity.get("executable", ""))
        command = identity.get("command")
        creation_identity = identity.get("creation_identity")
        identity_type = str(identity.get("creation_identity_type", ""))
        if (
            int(identity.get("pid", 0)) != int(pid)
            or not executable
            or creation_identity is None
            or not identity_type
            or not owner_role
            or (command is not None and not str(command))
        ):
            return None
        record = {
            "pid": int(pid),
            "executable": executable,
            "creation_identity": creation_identity,
            "creation_identity_type": identity_type,
            "state_dir": resolved_state,
            "role": owner_role,
        }
        if command is not None:
            record["command"] = str(command)
        return record
    except (OSError, TypeError, ValueError, OverflowError):
        return None


def process_owner_state(
    owner: Any, state_dir: str | Path, role: str
) -> str:
    """Return owned, stale, or unknown; only owned identity may be terminated."""
    if not isinstance(owner, dict):
        return "unknown"
    try:
        pid = int(owner.get("pid", 0))
        expected_state = os.path.normcase(
            os.path.normpath(str(Path(state_dir).expanduser().resolve()))
        )
        recorded_state = os.path.normcase(
            os.path.normpath(str(owner.get("state_dir", "")))
        )
        if (
            pid <= 0
            or expected_state != recorded_state
            or str(owner.get("role", "")).strip().lower() != str(role).strip().lower()
        ):
            return "unknown"
        current = process_identity(pid)
        if current is None:
            return "stale" if not pid_alive(pid) else "unknown"
        if int(current.get("pid", 0)) != pid:
            return "unknown"
        if str(current.get("creation_identity_type", "")) != str(
            owner.get("creation_identity_type", "")
        ):
            return "unknown"
        if str(current.get("creation_identity")) != str(owner.get("creation_identity")):
            return "stale"
        actual_executable = os.path.normcase(
            os.path.normpath(str(current.get("executable", "")))
        )
        recorded_executable = os.path.normcase(
            os.path.normpath(str(owner.get("executable", "")))
        )
        if not actual_executable or actual_executable != recorded_executable:
            return "unknown"
        if "command" in owner and str(current.get("command", "")) != str(owner["command"]):
            return "unknown"
        return "owned"
    except (OSError, TypeError, ValueError, OverflowError):
        return "unknown"


def open_pidfd(pid: int) -> int | None:
    """Open Linux process handle; return None when kernel support is unavailable."""
    if sys.platform != "linux":
        return None
    try:
        pid = int(pid)
        if not 0 < pid <= 0x7FFFFFFF:
            return None
        open_process = getattr(os, "pidfd_open", None)
        if callable(open_process):
            return int(open_process(pid, 0))
        # Some standalone Python builds omit wrappers even on pidfd-capable hosts.
        open_process = ctypes.CDLL(None, use_errno=True).pidfd_open
        open_process.argtypes = [ctypes.c_int, ctypes.c_uint]
        open_process.restype = ctypes.c_int
        fd = open_process(pid, 0)
        return fd if fd >= 0 else None
    except (AttributeError, OSError, TypeError, ValueError):
        return None


def _send_pidfd_signal(pidfd: int, signum: int) -> None:
    send_signal = getattr(signal, "pidfd_send_signal", None)
    if callable(send_signal):
        send_signal(pidfd, signum)
        return
    try:
        send_signal = ctypes.CDLL(None, use_errno=True).pidfd_send_signal
    except (AttributeError, OSError) as exc:
        raise OSError(errno.ENOSYS, "pidfd_send_signal unavailable") from exc
    send_signal.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint]
    send_signal.restype = ctypes.c_int
    if send_signal(pidfd, signum, None, 0) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def close_pidfd(pidfd: int | None) -> None:
    if pidfd is None:
        return
    try:
        os.close(pidfd)
    except OSError:
        pass


def _owner_identity_matches(owner: dict[str, Any], identity: dict[str, Any]) -> bool:
    try:
        actual_path = str(identity.get("executable", ""))
        recorded_path = str(owner.get("executable", ""))
        path_module = ntpath if os.name == "nt" else posixpath
        if (
            int(identity.get("pid", 0)) != int(owner.get("pid", 0))
            or str(identity.get("creation_identity_type", "")) != str(owner.get("creation_identity_type", ""))
            or str(identity.get("creation_identity")) != str(owner.get("creation_identity"))
            or path_module.normcase(path_module.normpath(actual_path))
            != path_module.normcase(path_module.normpath(recorded_path))
        ):
            return False
        return "command" not in owner or str(identity.get("command", "")) == str(owner["command"])
    except (TypeError, ValueError, OverflowError):
        return False


def _wait_pidfd(pidfd: int, timeout: float) -> bool:
    try:
        poller = getattr(select, "poll")()
        poller.register(pidfd, getattr(select, "POLLIN"))
        return bool(poller.poll(max(0, int(float(timeout) * 1000))))
    except (OSError, ValueError, TypeError):
        return False


def terminate_subprocess_grace_window(
    process: subprocess.Popen[Any],
    *,
    grace_seconds: float = 5.0,
    kill_timeout: float = 1.0,
    time_fn: Callable[[], float] = time.monotonic,
) -> bool:
    """Terminate a subprocess gracefully with SIGTERM/terminate, then escalate to SIGKILL/kill after grace_seconds wall-clock window."""
    if process.poll() is not None:
        return True

    # 1. Initiate graceful termination
    try:
        process.terminate()
    except (ProcessLookupError, OSError):
        return process.poll() is not None

    if process.poll() is not None:
        return True

    # 2. Wait within the wall-clock grace window
    grace = max(0.0, float(grace_seconds))
    if grace > 0:
        deadline = time_fn() + grace
        while True:
            remaining = deadline - time_fn()
            if remaining <= 0:
                break
            try:
                process.wait(timeout=min(0.05, remaining))
                if process.poll() is not None:
                    return True
            except (subprocess.TimeoutExpired, TimeoutError):
                pass
            except (ProcessLookupError, OSError):
                return process.poll() is not None

    if process.poll() is not None:
        return True

    # 3. Escalate to kill (SIGKILL)
    try:
        process.kill()
    except (ProcessLookupError, OSError):
        return process.poll() is not None

    # 4. Wait for post-kill exit within kill_timeout
    kill_wait = max(0.0, float(kill_timeout))
    if kill_wait > 0:
        kill_deadline = time_fn() + kill_wait
        while True:
            remaining = kill_deadline - time_fn()
            if remaining <= 0:
                break
            try:
                process.wait(timeout=min(0.05, remaining))
                if process.poll() is not None:
                    return True
            except (subprocess.TimeoutExpired, TimeoutError):
                pass
            except (ProcessLookupError, OSError):
                return process.poll() is not None
    else:
        try:
            process.wait(timeout=0)
        except (subprocess.TimeoutExpired, TimeoutError, OSError):
            pass

    return process.poll() is not None


def terminate_process_handle(
    process: subprocess.Popen[Any], pidfd: int | None, *, grace_seconds: float = 5.0
) -> bool:
    """Terminate a child only through its retained platform process handle."""
    if process.poll() is not None:
        return True
    if os.name == "nt":
        try:
            process.terminate()  # Popen uses its retained Windows process HANDLE.
            process.wait(timeout=max(0.1, grace_seconds))
            return True
        except subprocess.TimeoutExpired:
            try:
                process.kill()  # Same retained HANDLE; never resolves PID again.
                process.wait(timeout=1.0)
                return True
            except (OSError, subprocess.TimeoutExpired):
                return False
        except OSError:
            return process.poll() is not None
    if sys.platform == "linux" and pidfd is not None:
        try:
            _send_pidfd_signal(pidfd, signal.SIGTERM)
        except ProcessLookupError:
            return True
        except OSError:
            return False
        try:
            process.wait(timeout=max(0.1, grace_seconds))
            return True
        except subprocess.TimeoutExpired:
            try:
                _send_pidfd_signal(pidfd, signal.SIGKILL)
                process.wait(timeout=1.0)
                return True
            except (OSError, subprocess.TimeoutExpired):
                return process.poll() is not None
    # Darwin has no public pidfd-equivalent signal handle; numeric PID kill is unsafe.
    return False


def terminate_owned_process(
    owner: Any,
    state_dir: str | Path,
    role: str,
    *,
    grace_seconds: float = 5.0,
) -> bool:
    """Terminate verified external owner using a retained OS handle, never a PID signal."""
    if not isinstance(owner, dict):
        return False
    state = process_owner_state(owner, state_dir, role)
    if state == "stale":
        return True
    if state != "owned":
        return False
    pid = int(owner["pid"])

    if os.name == "nt":
        from ctypes import wintypes

        kernel32 = getattr(ctypes, "WinDLL")("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.TerminateProcess.restype = wintypes.BOOL
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        rights = 0x0001 | 0x1000 | 0x00100000  # terminate, query limited, synchronize
        handle = kernel32.OpenProcess(rights, False, pid)
        if not handle:
            return False
        try:
            identity = _windows_process_identity_from_handle(pid, handle, kernel32)
            # process_owner_state() above verifies the command line through the
            # process table. The retained Windows handle exposes immutable
            # creation time and executable identity, but not the command line.
            handle_owner = {key: value for key, value in owner.items() if key != "command"}
            if not identity or not _owner_identity_matches(handle_owner, identity):
                return False
            if not kernel32.TerminateProcess(handle, 1):
                return False
            wait_ms = max(100, min(30000, int(grace_seconds * 1000)))
            return bool(kernel32.WaitForSingleObject(handle, wait_ms) == 0)
        finally:
            kernel32.CloseHandle(handle)

    if sys.platform != "linux":
        return False
    pidfd = open_pidfd(pid)
    if pidfd is None:
        return False
    try:
        # Check identity again after opening pidfd. Signals then target this handle,
        # so PID reuse after the check cannot redirect termination.
        current = process_identity(pid)
        if not current or not _owner_identity_matches(owner, current):
            return False
        _send_pidfd_signal(pidfd, signal.SIGTERM)
        if _wait_pidfd(pidfd, grace_seconds):
            return True
        _send_pidfd_signal(pidfd, signal.SIGKILL)
        return _wait_pidfd(pidfd, 1.0)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    finally:
        close_pidfd(pidfd)


def _normalise_priority(priority: str | None) -> str | None:
    value = str(priority or "").strip().lower().replace("-", "_")
    return value if value in _LOW_PRIORITY_VALUES else None


def set_current_thread_priority(priority: str | None) -> bool:
    """Best-effort priority for background worker thread, never raises."""
    value = _normalise_priority(priority)
    if value in {None, "normal"}:
        return True
    try:
        if os.name == "nt":
            import ctypes
            thread = getattr(ctypes, "windll").kernel32.OpenThread(0x0020 | 0x0040, False, threading.get_native_id())
            if not thread:
                return False
            try:
                level = -15 if value == "idle" else -2
                return bool(getattr(ctypes, "windll").kernel32.SetThreadPriority(thread, level))
            finally:
                getattr(ctypes, "windll").kernel32.CloseHandle(thread)
        nice = 19 if value == "idle" else 10
        # On Linux (NPTL), PRIO_PROCESS with a thread ID sets per-thread priority.
        # On other POSIX systems this may silently affect the whole process instead.
        # The broad except below handles any failure gracefully.
        getattr(os, "setpriority")(getattr(os, "PRIO_PROCESS"), threading.get_native_id(), nice)
        return True
    except (AttributeError, OSError, TypeError, ValueError):
        return False


def set_process_priority(pid: int, priority: str | None) -> bool:
    """Best-effort priority for a background child process, never raises."""
    value = _normalise_priority(priority)
    if value is None:
        value = "normal"
    try:
        if os.name == "nt":
            import ctypes
            handle = getattr(ctypes, "windll").kernel32.OpenProcess(0x0200, False, int(pid))
            if not handle:
                return False
            try:
                if value == "idle":
                    process_class = 0x40
                elif value == "below_normal":
                    process_class = 0x4000
                else:
                    process_class = 0x20
                return bool(getattr(ctypes, "windll").kernel32.SetPriorityClass(handle, process_class))
            finally:
                getattr(ctypes, "windll").kernel32.CloseHandle(handle)
        nice = 19 if value == "idle" else (10 if value == "below_normal" else 0)
        getattr(os, "setpriority")(getattr(os, "PRIO_PROCESS"), int(pid), nice)
        return True
    except (AttributeError, OSError, TypeError, ValueError):
        return False


def get_process_priority(pid: int) -> str | None:
    """Query current priority class of a process, returning 'idle', 'below_normal', 'normal', etc."""
    try:
        if os.name == "nt":
            import ctypes
            handle = getattr(ctypes, "windll").kernel32.OpenProcess(0x1000, False, int(pid))
            if not handle:
                handle = getattr(ctypes, "windll").kernel32.OpenProcess(0x0400, False, int(pid))
            if not handle:
                return None
            try:
                cls = int(getattr(ctypes, "windll").kernel32.GetPriorityClass(handle))
                if cls == 0x40:
                    return "idle"
                if cls == 0x4000:
                    return "below_normal"
                if cls == 0x20:
                    return "normal"
                if cls == 0x8000:
                    return "above_normal"
                if cls == 0x80:
                    return "high"
                if cls == 0x100:
                    return "realtime"
                return "normal"
            finally:
                getattr(ctypes, "windll").kernel32.CloseHandle(handle)
        nice = getattr(os, "getpriority")(getattr(os, "PRIO_PROCESS"), int(pid))
        if nice >= 19:
            return "idle"
        if nice >= 10:
            return "below_normal"
        return "normal"
    except (AttributeError, OSError, TypeError, ValueError):
        return None


def windows_creationflags(
    *,
    detached: bool = False,
    new_group: bool = False,
    priority: str | None = None,
    share_console: bool = False,
) -> int:
    if os.name != "nt":
        return 0
    # Keep background children hidden unless their owner explicitly has a
    # console and needs to send a targeted CTRL_BREAK_EVENT for clean shutdown.
    # Note: On Windows 10/11 with Windows Terminal default handler, DETACHED_PROCESS
    # (0x00000008) causes Windows Terminal to spawn a visible window/tab.
    # We use CREATE_NEW_PROCESS_GROUP (0x00000200) instead, which provides clean process
    # isolation and signal detachment without triggering console window creation.
    flags = 0 if share_console else int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    if detached or new_group:
        flags |= int(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200))
    norm_prio = _normalise_priority(priority)
    if norm_prio == "idle":
        flags |= 0x00000040
    elif norm_prio == "below_normal":
        flags |= 0x00004000
    elif norm_prio == "normal":
        flags |= 0x00000020
    return flags


def hidden_run_kwargs(
    *,
    text: bool = False,
    detached: bool = False,
    new_group: bool = False,
    priority: str | None = None,
    share_console: bool = False,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = windows_creationflags(
            detached=detached, new_group=new_group, priority=priority,
            share_console=share_console,
        )
        startupinfo = getattr(subprocess, "STARTUPINFO")()
        startupinfo.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW")
        startupinfo.wShowWindow = 0  # SW_HIDE
        kwargs["startupinfo"] = startupinfo
    if text:
        # Never inherit the Windows ANSI code page for captured tool output. A single
        # invalid byte used to crash subprocess reader threads and strand callers.
        kwargs.update({"text": True, "encoding": "utf-8", "errors": "replace"})
    return kwargs


def windows_console_attached() -> bool:
    """Whether this process has a console that a child can safely share."""
    if os.name != "nt":
        return False
    try:
        return bool(getattr(ctypes, "windll").kernel32.GetConsoleWindow())
    except (AttributeError, OSError, TypeError, ValueError):
        return False


GIT_METADATA_TIMEOUT_SECONDS = 5.0


def clean_git_env(
    base_env: Mapping[str, str] | None = None,
    extra_env: Mapping[str, str] | None = None,
    *,
    preserve: Iterable[str] | None = None,
) -> dict[str, str]:
    """Return environment dictionary cleansed of GIT_* metadata to avoid subshell contamination."""
    source = os.environ if base_env is None else base_env
    preserve_set = {str(k).upper() for k in (preserve or ()) if isinstance(k, str) and "\x00" not in k}
    cleaned: dict[str, str] = {}
    for key, value in source.items():
        if not isinstance(key, str) or not isinstance(value, str) or "\x00" in key or "\x00" in value:
            continue
        if not key.upper().startswith("GIT_") or key.upper() in preserve_set:
            cleaned[key] = value
    if extra_env:
        for key, value in extra_env.items():
            if isinstance(key, str) and isinstance(value, str) and "\x00" not in key and "\x00" not in value:
                cleaned[key] = value
    return cleaned


def pid_alive(pid: int) -> bool:
    if not is_valid_pid(pid):
        return False
    if os.name == "nt":
        try:
            # SYNCHRONIZE is sufficient for a non-blocking wait on the process object.
            # Merely opening a handle is not enough: exited processes can remain
            # handleable until their final handle is closed.
            synchronize = 0x00100000
            wait_timeout = 0x00000102
            handle = getattr(ctypes, "windll").kernel32.OpenProcess(synchronize, False, int(pid))
            if not handle:
                return False
            try:
                return int(getattr(ctypes, "windll").kernel32.WaitForSingleObject(handle, 0)) == wait_timeout
            finally:
                getattr(ctypes, "windll").kernel32.CloseHandle(handle)
        except Exception:
            return False

    # On Linux, kill(pid, 0) succeeds for zombies even though they can no longer
    # execute work. Treat Z/X states as dead so shutdown loops do not burn their
    # entire grace interval waiting for a process that only needs to be reaped.
    if sys_platform_linux():
        try:
            stat_text = Path(f"/proc/{int(pid)}/stat").read_text(encoding="utf-8", errors="replace")
            close_paren = stat_text.rfind(")")
            if close_paren >= 0:
                rest = stat_text[close_paren + 1 :].strip().split()
                if rest and rest[0] in {"Z", "X"}:
                    return False
        except OSError:
            pass
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        # EPERM means the process exists but belongs to another user/session.
        return True
    except OSError:
        return False


def process_exited_without_reaping(process: Any, *, fallback_to_poll: bool = True) -> bool:
    """Observe exit without reaping on POSIX; Windows has no POSIX group-ID fence."""
    if os.name != "posix":
        # On Windows, polling cannot reap a POSIX group leader and is required
        # to notice a child that exited before its endpoint became healthy.
        return process.poll() is not None
    lock = getattr(process, "_waitpid_lock", None)
    if (os.name == "posix" and lock is not None and
            all(hasattr(os, name) for name in ("waitid", "P_PID", "WEXITED", "WNOHANG", "WNOWAIT"))):
        try:
            with lock:
                if process.returncode is not None:
                    return True
                info = getattr(os, "waitid")(getattr(os, "P_PID"), process.pid, getattr(os, "WEXITED") | getattr(os, "WNOHANG") | getattr(os, "WNOWAIT"))
                return bool(info is not None and info.si_pid == process.pid)
        except (OSError, ValueError, AttributeError):
            pass
    return process.poll() is not None if fallback_to_poll else False


def sys_platform_linux() -> bool:
    # Kept tiny and dependency-free so process liveness remains safe during
    # interpreter shutdown and in minimal bootstrap environments.
    import sys
    return sys.platform.startswith("linux")


def process_executable(pid: int) -> str | None:
    if pid <= 0:
        return None
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = getattr(ctypes, "windll").kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not handle:
                return None
            try:
                size = wintypes.DWORD(32768)
                buf = ctypes.create_unicode_buffer(size.value)
                if getattr(ctypes, "windll").kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                    return buf.value
            finally:
                getattr(ctypes, "windll").kernel32.CloseHandle(handle)
        except Exception:
            return None
        return None
    try:
        return os.readlink(f"/proc/{int(pid)}/exe")
    except OSError:
        return None


def _terminate_tree_unlocked(
    pid: int,
    *,
    process_group: int | None = None,
    expected_identity: Mapping[str, Any] | None = None,
    grace_seconds: float = 5.0,
    process_handle: subprocess.Popen[Any] | None = None,
) -> bool:
    if pid <= 0:
        return True
    if os.name == "nt":
        if process_handle is None or getattr(process_handle, "pid", None) != pid:
            return False
        job_handle = getattr(process_handle, "_local_ai_job_handle", None)
        if job_handle:
            if (getattr(process_handle, "_local_ai_share_console", False)
                    and process_handle.poll() is None):
                try:
                    process_handle.send_signal(getattr(signal, "CTRL_BREAK_EVENT"))
                    process_handle.wait(timeout=max(0.1, min(grace_seconds, 5.0)))
                except (AttributeError, OSError, subprocess.TimeoutExpired, ValueError):
                    # The group may have lost its console or ignored the event.
                    # The owned Job Object remains the bounded hard-stop fallback.
                    pass
            return _release_process_job(process_handle)
        # A Popen handle safely targets its owned process, but does not prove
        # ownership of descendants. Never replace it with CTRL_BREAK/taskkill
        # against a numeric PID that may already have been recycled.
        try:
            if process_handle.poll() is None:
                process_handle.kill()
                process_handle.wait(timeout=max(0.1, min(grace_seconds, 5.0)))
        except (OSError, subprocess.TimeoutExpired):
            return False
        except Exception:
            return False
        return False
    # A process group is the caller's explicit tree-ownership capability. Never
    # fall back to the leader PID: it may have exited and been reused while the
    # group still contains descendants.
    if process_group is None or isinstance(process_group, bool):
        return False
    try:
        group_id = int(process_group)
    except (TypeError, ValueError, OverflowError):
        return False
    if group_id <= 0:
        return False

    if (
        not isinstance(expected_identity, Mapping)
        or isinstance(expected_identity.get("pid"), bool)
        or expected_identity.get("pid") != pid
        or expected_identity.get("creation_identity") is None
    ):
        return False

    def leader_still_owned() -> bool:
        try:
            current = process_identity(pid)
            if current == expected_identity:
                return bool(getattr(os, "getpgid")(pid) == group_id)
            # Linux removes /proc/<pid>/exe as soon as a child becomes a
            # zombie. A retained, unreaped Popen under its wait lock still
            # pins the PID; WNOWAIT and the original start time prove that
            # this is that exited child without consuming its wait status.
            lock = getattr(process_handle, "_waitpid_lock", None)
            if (sys.platform != "linux" or current is not None or
                    getattr(process_handle, "pid", None) != pid or
                    getattr(process_handle, "returncode", None) is not None or
                    lock is None or not lock.locked() or
                    expected_identity.get("creation_identity_type") != "linux_proc_starttime_ticks"):
                return False
            info = getattr(os, "waitid")(getattr(os, "P_PID"), pid, getattr(os, "WEXITED") | getattr(os, "WNOHANG") | getattr(os, "WNOWAIT"))
            return bool(info is not None and info.si_pid == pid and
                        _linux_process_starttime(pid) == expected_identity["creation_identity"] and
                        getattr(os, "getpgid")(pid) == group_id)
        except (AttributeError, OSError, TypeError, ValueError):
            return False

    if not leader_still_owned():
        return False

    try:
        getattr(os, "killpg")(group_id, signal.SIGTERM)
    except ProcessLookupError:
        return True
    except OSError:
        return False

    deadline = time.monotonic() + max(0.5, min(grace_seconds, 5.0))
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(0.05, remaining))

    # Presence alone does not prove this is still the original group: a PGID
    # can be reused while waiting. Escalate only while its original leader
    # still has the identity captured immediately after spawn.
    if not leader_still_owned():
        return False

    try:
        getattr(os, "killpg")(group_id, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False

    if not leader_still_owned():
        return False

    # The unreaped leader still pins the group identity. Escalate before
    # reaping it, so descendants that ignored SIGTERM cannot survive merely
    # because the leader has already exited.
    try:
        getattr(os, "killpg")(group_id, getattr(signal, "SIGKILL"))
    except ProcessLookupError:
        return True
    except OSError:
        return False

    # The caller holds Popen's wait lock. Reap the still-owned leader only
    # after proving its identity, then allow bounded time for SIGKILL delivery
    # and observe the group until it is actually absent. This is confirmation
    # only: never signal again, and never treat an unverifiable group as gone.
    finish = getattr(process_handle, "_handle_exitstatus", None)
    can_reap_leader = (
        process_handle is not None
        and getattr(process_handle, "pid", None) == pid
        and callable(finish)
    )
    leader_reaped = False
    confirmation_deadline = time.monotonic() + 0.25
    while True:
        if can_reap_leader and callable(finish) and not leader_reaped:
            try:
                waited_pid, wait_status = os.waitpid(pid, getattr(os, "WNOHANG"))
                if waited_pid == pid:
                    finish(wait_status)
                    leader_reaped = True
                elif waited_pid != 0:
                    return False
            except (ChildProcessError, OSError):
                try:
                    getattr(os, "killpg")(group_id, 0)
                except ProcessLookupError:
                    return True
                except OSError:
                    return False
                return False

        try:
            # Reaping may remove an empty group; probe it before honoring the deadline.
            getattr(os, "killpg")(group_id, 0)
        except ProcessLookupError:
            return True
        except OSError:
            return False

        remaining = confirmation_deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(0.01, remaining))


def terminate_tree(
    pid: int,
    *,
    process_group: int | None = None,
    expected_identity: Mapping[str, Any] | None = None,
    grace_seconds: float = 5.0,
    process_handle: subprocess.Popen[Any] | None = None,
) -> bool:
    if process_handle is not None:
        if expected_identity is None:
            expected_identity = getattr(process_handle, "_local_ai_process_identity", None)
        if process_group is None:
            process_group = getattr(process_handle, "_local_ai_process_group", None)
    if os.name == "nt" or process_group is None or pid <= 0:
        return _terminate_tree_unlocked(
            pid,
            process_group=process_group,
            expected_identity=expected_identity,
            grace_seconds=grace_seconds,
            process_handle=process_handle,
        )

    # Keep the Popen child unreaped while killpg uses its numeric PGID. If a
    # concurrent poll/wait reaps the leader, the PGID can be recycled between
    # the identity check and the group signal. Missing guard means fail closed.
    if process_handle is None or getattr(process_handle, "pid", None) != pid:
        return False
    wait_lock = getattr(process_handle, "_waitpid_lock", None)
    if wait_lock is None:
        return False
    with wait_lock:
        if getattr(process_handle, "returncode", None) is not None:
            return False
        return _terminate_tree_unlocked(
            pid,
            process_group=process_group,
            expected_identity=expected_identity,
            grace_seconds=grace_seconds,
            process_handle=process_handle,
        )


_default_terminate_tree = terminate_tree


def _resume_suspended_process(process: subprocess.Popen[Any]) -> bool:
    """Resume suspended Windows process thread after Job Object assignment."""
    if os.name != "nt":
        return True
    try:
        import ctypes
        from ctypes import wintypes

        class THREADENTRY32(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ThreadID", wintypes.DWORD),
                ("th32OwnerProcessID", wintypes.DWORD),
                ("tpBasePri", wintypes.LONG),
                ("tpDeltaPri", wintypes.LONG),
                ("dwFlags", wintypes.DWORD),
            ]

        kernel32 = getattr(ctypes, "WinDLL")("kernel32", use_last_error=True)
        kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        kernel32.Thread32First.argtypes = [wintypes.HANDLE, ctypes.POINTER(THREADENTRY32)]
        kernel32.Thread32First.restype = wintypes.BOOL
        kernel32.Thread32Next.argtypes = [wintypes.HANDLE, ctypes.POINTER(THREADENTRY32)]
        kernel32.Thread32Next.restype = wintypes.BOOL
        kernel32.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenThread.restype = wintypes.HANDLE
        kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
        kernel32.ResumeThread.restype = wintypes.DWORD
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        snapshot = kernel32.CreateToolhelp32Snapshot(0x00000004, 0)
        snapshot_value = snapshot if isinstance(snapshot, int) else snapshot.value
        if not snapshot_value or snapshot_value == ctypes.c_void_p(-1).value:
            return False
        try:
            entry = THREADENTRY32()
            entry.dwSize = ctypes.sizeof(entry)
            found = kernel32.Thread32First(snapshot, ctypes.byref(entry))
            while found:
                if int(entry.th32OwnerProcessID) == int(process.pid):
                    thread_handle = kernel32.OpenThread(
                        0x0002, False, int(entry.th32ThreadID)
                    )  # THREAD_SUSPEND_RESUME
                    if not thread_handle:
                        return False
                    try:
                        return int(kernel32.ResumeThread(thread_handle)) == 1
                    finally:
                        kernel32.CloseHandle(thread_handle)
                entry.dwSize = ctypes.sizeof(entry)
                found = kernel32.Thread32Next(snapshot, ctypes.byref(entry))
            return False
        finally:
            kernel32.CloseHandle(snapshot)
    except Exception:
        return False


def _release_process_job(process: subprocess.Popen[Any]) -> bool:
    """Close the owned kill-on-close Job Object, killing any remaining children."""
    job_handle = getattr(process, "_local_ai_job_handle", None)
    if not job_handle:
        return True
    if getattr(process, "_local_ai_job_keeper_remote_handle", None) is not None:
        # A child-side keeper prevents closing our local handle from triggering
        # KILL_ON_JOB_CLOSE. Explicit tree cleanup must therefore terminate and
        # drain the whole job before releasing the local handle.
        if not terminate_job_object(job_handle) or not wait_job_object_empty(
            job_handle, timeout_ms=2500,
        ):
            return False
    for _ in range(2):
        if close_job_object(job_handle):
            setattr(process, "_local_ai_job_handle", None)
            finalizer = getattr(process, "_local_ai_job_finalizer", None)
            if finalizer is not None and finalizer.alive:
                finalizer.detach()
            return True
        terminate_job_object(job_handle)
        if close_job_object(job_handle):
            setattr(process, "_local_ai_job_handle", None)
            finalizer = getattr(process, "_local_ai_job_finalizer", None)
            if finalizer is not None and finalizer.alive:
                finalizer.detach()
            return True
    return False


_OWNED_REAP_LOCK = threading.Lock()
_OWNED_REAP_PENDING: dict[int, subprocess.Popen[Any]] = {}
_OWNED_REAP_ACTIVE: set[int] = set()


def _start_owned_reaper(key: int) -> None:
    with _OWNED_REAP_LOCK:
        process = _OWNED_REAP_PENDING.get(key)
        if process is None or key in _OWNED_REAP_ACTIVE:
            return
        _OWNED_REAP_ACTIVE.add(key)

    def wait_for_exit() -> None:
        try:
            # A retained Windows job can outlive its leader. Retry its release
            # off the caller's thread before dropping ownership.
            if getattr(process, "_local_ai_job_handle", None) and not _release_process_job(process):
                return
            process.wait()
            with _OWNED_REAP_LOCK:
                _OWNED_REAP_PENDING.pop(key, None)
        except (OSError, subprocess.SubprocessError):
            pass  # Keep ownership for a later attempt.
        finally:
            with _OWNED_REAP_LOCK:
                _OWNED_REAP_ACTIVE.discard(key)

    try:
        threading.Thread(target=wait_for_exit, name="run-hidden-reaper", daemon=True).start()
    except Exception:
        with _OWNED_REAP_LOCK:
            _OWNED_REAP_ACTIVE.discard(key)
        # Keep ownership in the registry. Preserve the original cleanup error.


def _collect_finished_owned_processes() -> None:
    """Poll without blocking; retry retained job cleanup on a background worker."""
    retry = []
    with _OWNED_REAP_LOCK:
        for key, process in list(_OWNED_REAP_PENDING.items()):
            if key in _OWNED_REAP_ACTIVE:
                continue
            try:
                finished = process.poll() is not None
            except OSError:
                continue
            if finished and not getattr(process, "_local_ai_job_handle", None):
                _OWNED_REAP_PENDING.pop(key, None)
            else:
                retry.append(key)
    for key in retry:
        _start_owned_reaper(key)


def _reap_owned_process_when_exited(process: subprocess.Popen[Any]) -> None:
    """Retain ownership even if resource exhaustion prevents starting a waiter."""
    _collect_finished_owned_processes()
    key = id(process)
    with _OWNED_REAP_LOCK:
        _OWNED_REAP_PENDING[key] = process
    _start_owned_reaper(key)


def popen_managed(
    argv: Sequence[str], *, job_name: str | None = None,
    share_console: bool = False, job_memory_limit_mb: int | None = None, **kwargs: Any,
) -> subprocess.Popen[Any]:
    """Start a hidden child with owned process-tree cleanup on Windows."""
    if job_memory_limit_mb is not None and (os.name != "nt" or type(job_memory_limit_mb) is not int
            or not 1 <= job_memory_limit_mb <= 1024 * 1024):
        raise ValueError("Windows Job memory limit must be a positive bounded integer")
    _collect_finished_owned_processes()
    opts = dict(kwargs)
    text = bool(opts.get("text", False))
    for key, value in hidden_run_kwargs(
        text=text, new_group=True, share_console=share_console,
    ).items():
        opts.setdefault(key, value)

    job_handle = None
    if os.name == "nt":
        required_flags = windows_creationflags(new_group=True, share_console=share_console)
        job_handle = (
            create_sandboxed_job_object(memory_limit_mb=job_memory_limit_mb, job_name=job_name)
            if job_memory_limit_mb is not None else
            (create_sandboxed_job_object(job_name=job_name) if job_name else create_job_object_kill_on_close())
        )
        if not job_handle:
            raise OSError("Unable to create a kill-on-close Windows Job Object")
        # Keep the child suspended until Job Object ownership is established.
        opts["creationflags"] = int(opts.get("creationflags", 0)) | required_flags | 0x00000004
    else:
        if "start_new_session" not in opts and "process_group" not in opts:
            opts["start_new_session"] = True
        elif opts.get("start_new_session") is False and "process_group" not in opts:
            opts["process_group"] = 0

    process: subprocess.Popen[Any] | None = None
    try:
        process = subprocess.Popen([str(value) for value in argv], **opts)
        if os.name == "nt":
            setattr(process, "_local_ai_job_handle", job_handle)
            setattr(process, "_local_ai_share_console", bool(share_console))
            setattr(process, "_local_ai_job_finalizer", weakref.finalize(
                process, close_job_object, job_handle
            ))
            if not assign_process_to_job(job_handle, process.pid):
                raise OSError("Unable to assign suspended process to Windows Job Object")
            if not _resume_suspended_process(process):
                raise OSError("Unable to resume suspended Windows process")
        else:
            setattr(process, "_local_ai_process_identity", process_identity(process.pid))
            requested_group = opts.get("process_group")
            if requested_group is not None:
                setattr(process, "_local_ai_process_group", (
                    process.pid if int(requested_group) == 0 else int(requested_group)
                ))
            elif opts.get("start_new_session"):
                setattr(process, "_local_ai_process_group", process.pid)
        return process
    except BaseException as error:
        if process is not None:
            try:
                process.kill()
            except OSError:
                pass
            needs_reap = False
            try:
                process.wait(timeout=_POST_TERMINATION_DRAIN_SECONDS)
            except (OSError, subprocess.TimeoutExpired):
                needs_reap = True
            finally:
                if not _release_process_job(process):
                    needs_reap = True
                if needs_reap:
                    setattr(error, "cleanup_unconfirmed", True)
                    setattr(error, "cleanup_process", process)
                    _reap_owned_process_when_exited(process)
        elif job_handle:
            close_job_object(job_handle)
        raise


def retain_process_job_in_child(process: subprocess.Popen[Any]) -> bool:
    """Duplicate this process's owned Job Object into its retained child process.

    The remote duplicate carries SYNCHRONIZE access only. It keeps the Job Object
    alive if the parent's local handle is closed, and Windows closes that duplicate
    automatically when the child exits. This helper never terminates a process.
    """
    if os.name != "nt" or process is None:
        return False
    job_handle = getattr(process, "_local_ai_job_handle", None)
    process_handle = getattr(process, "_handle", None)
    if not job_handle or process_handle is None:
        return False
    try:
        if getattr(job_handle, "closed", False) or getattr(process_handle, "closed", False):
            return False
        job_value = int(getattr(job_handle, "value", job_handle) or 0)
        process_value = int(getattr(process_handle, "value", process_handle) or 0)
        if job_value <= 0 or process_value <= 0:
            return False

        from ctypes import wintypes

        kernel32 = _job_kernel32()
        # A retained process handle is the authority here; never reopen process.pid.
        if kernel32.WaitForSingleObject(process_value, 0) != 0x00000102:  # WAIT_TIMEOUT
            return False
        in_job = wintypes.BOOL()
        if not kernel32.IsProcessInJob(
            process_value, job_value, ctypes.byref(in_job),
        ) or not in_job.value:
            return False
        if getattr(process, "_local_ai_job_keeper_remote_handle", None) is not None:
            return True

        current_process = kernel32.GetCurrentProcess()
        if not current_process:
            return False
        keeper = wintypes.HANDLE()
        # SYNCHRONIZE-only, non-inheritable, with no SAME_ACCESS escalation.
        if not kernel32.DuplicateHandle(
            current_process,
            job_value,
            process_value,
            ctypes.byref(keeper),
            0x00100000,
            False,
            0,
        ):
            return False
        remote_value = int(keeper.value or 0)
        if remote_value <= 0:
            return False
        setattr(process, "_local_ai_job_keeper_remote_handle", remote_value)
        return True
    except Exception:
        return False


class _BoundedPipeCapture:
    """Thread-safe rolling capture that keeps returned output within a byte cap."""

    def __init__(self, max_bytes: int, text_mode: bool, encoding: str, errors: str):
        self.max_bytes = max(1024, int(max_bytes))
        self.text_mode = text_mode
        self.encoding = encoding
        self.errors = errors
        self._data: bytearray | list[str] = [] if text_mode else bytearray()
        self._size = 0
        self.discarded_bytes = 0
        self.lock = threading.Lock()

    def _encode(self, value: str) -> bytes:
        return value.encode(self.encoding, errors=self.errors)

    def append(self, chunk: Any) -> None:
        if self.text_mode:
            text = chunk if isinstance(chunk, str) else chunk.decode(self.encoding, errors=self.errors)
            encoded = self._encode(text)
            if len(encoded) > self.max_bytes:
                low, high = 0, len(text)
                while low < high:
                    middle = (low + high) // 2
                    if len(self._encode(text[middle:])) <= self.max_bytes:
                        high = middle
                    else:
                        low = middle + 1
                removed = self._encode(text[:low])
                text = text[low:]
                encoded = self._encode(text)
            else:
                removed = b""
            with self.lock:
                data = self._data
                assert isinstance(data, list)
                data.append(text)
                self._size += len(encoded)
                self.discarded_bytes += len(removed)
                while data and self._size > self.max_bytes:
                    first = data[0]
                    first_bytes = len(self._encode(first))
                    excess = self._size - self.max_bytes
                    if first_bytes <= excess:
                        data.pop(0)
                        self._size -= first_bytes
                        self.discarded_bytes += first_bytes
                    else:
                        low, high = 0, len(first)
                        target = first_bytes - excess
                        while low < high:
                            middle = (low + high) // 2
                            if len(self._encode(first[middle:])) <= target:
                                high = middle
                            else:
                                low = middle + 1
                        removed_text = first[:low]
                        data[0] = first[low:]
                        removed_bytes = len(self._encode(removed_text))
                        self._size -= removed_bytes
                        self.discarded_bytes += removed_bytes
            return

        raw = chunk if isinstance(chunk, bytes) else str(chunk).encode(self.encoding, errors=self.errors)
        with self.lock:
            data = self._data
            assert isinstance(data, bytearray)
            if len(raw) >= self.max_bytes:
                self.discarded_bytes += self._size + len(raw) - self.max_bytes
                data[:] = raw[-self.max_bytes:]
                self._size = len(data)
            else:
                data.extend(raw)
                self._size += len(raw)
                excess = self._size - self.max_bytes
                if excess > 0:
                    del data[:excess]
                    self._size -= excess
                    self.discarded_bytes += excess

    def getvalue(self) -> Any:
        with self.lock:
            if self.text_mode:
                data = self._data
                assert isinstance(data, list)
                return "".join(data)
            data = self._data
            assert isinstance(data, bytearray)
            return bytes(data)


def _attach_capture_limits(target: Any, stdout: _BoundedPipeCapture, stderr: _BoundedPipeCapture) -> None:
    target.stdout_truncated = bool(stdout.discarded_bytes)
    target.stderr_truncated = bool(stderr.discarded_bytes)
    target.discarded_output_bytes = stdout.discarded_bytes + stderr.discarded_bytes


def run_hidden(argv: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[Any]:
    opts = dict(kwargs)
    timeout = opts.pop("timeout", 60.0)
    cancel_event = opts.pop("cancel_event", None)
    cancel_grace_seconds = float(opts.pop("cancel_grace_seconds", _CANCEL_GRACE_SECONDS))
    max_output_bytes = max(1024, int(opts.pop("max_output_bytes", 8_000_000)))
    stdout_consumer = opts.pop("stdout_consumer", None)
    if stdout_consumer is not None and not callable(stdout_consumer):
        raise TypeError("stdout_consumer must be callable")
    check = bool(opts.pop("check", False))
    input_data = opts.pop("input", None)
    capture_output = bool(opts.pop("capture_output", False))
    if input_data is not None:
        if opts.get("stdin") is not None:
            raise ValueError("stdin and input arguments may not both be used.")
        opts["stdin"] = subprocess.PIPE
    if capture_output:
        if opts.get("stdout") is not None or opts.get("stderr") is not None:
            raise ValueError("stdout and stderr arguments may not be used with capture_output.")
        opts["stdout"] = subprocess.PIPE
        opts["stderr"] = subprocess.PIPE

    if os.name != "nt":
        # Keep group ownership visible to timeout/cancellation cleanup below.
        if "start_new_session" not in opts and "process_group" not in opts:
            opts["start_new_session"] = True
        elif opts.get("start_new_session") is False and "process_group" not in opts:
            opts["process_group"] = 0

    command = [str(x) for x in argv]
    if cancel_event is not None and cancel_event.is_set():
        raise ProcessCancelledError(command)
    process = popen_managed(command, **opts)
    text_mode = bool(opts.get("text") or opts.get("universal_newlines") or opts.get("encoding") or opts.get("errors"))
    output_encoding = opts.get("encoding") or locale.getpreferredencoding(False)
    output_errors = opts.get("errors") or "strict"
    stdout_pipe = getattr(process, "stdout", None)
    stderr_pipe = getattr(process, "stderr", None)
    stdin_pipe = getattr(process, "stdin", None)
    stdout_capture = _BoundedPipeCapture(max_output_bytes, text_mode, output_encoding, output_errors)
    stderr_capture = _BoundedPipeCapture(max_output_bytes, text_mode, output_encoding, output_errors)
    reader_errors: list[BaseException] = []
    writer_errors: list[BaseException] = []
    capture_unconfirmed = False

    def drain(stream: Any, capture: _BoundedPipeCapture, consumer: Any = None) -> None:
        consumer_failed = False
        try:
            read_chunk = getattr(stream, "read1", None) or stream.read
            while True:
                chunk = read_chunk(65536)
                if not chunk:
                    break
                capture.append(chunk)
                if consumer is not None and not consumer_failed:
                    try:
                        consumer(chunk)
                    except BaseException as exc:
                        reader_errors.append(exc)
                        consumer_failed = True
        except BaseException as exc:
            reader_errors.append(exc)
        finally:
            try:
                stream.close()
            except Exception:
                pass

    readers: list[threading.Thread] = []
    reader_streams: list[tuple[Any, threading.Thread]] = []

    def write_input() -> None:
        try:
            if input_data is not None and stdin_pipe is not None:
                stdin_pipe.write(input_data)
                stdin_pipe.flush()
        except BrokenPipeError:
            pass
        except BaseException as exc:
            writer_errors.append(exc)
        finally:
            if stdin_pipe is not None:
                try:
                    stdin_pipe.close()
                except BrokenPipeError:
                    pass
                except Exception as exc:
                    writer_errors.append(exc)

    writer: threading.Thread | None = None

    def captured() -> tuple[Any, Any]:
        return stdout_capture.getvalue(), stderr_capture.getvalue()

    def terminate_and_join(*, require_tree_termination: bool) -> _CleanupOutcome:
        nonlocal capture_unconfirmed
        process_group = None
        cleanup_kwargs: dict[str, Any] = {}
        if os.name != "nt":
            requested_group = opts.get("process_group")
            if requested_group is not None:
                process_group = process.pid if int(requested_group) == 0 else int(requested_group)
            elif opts.get("start_new_session"):
                process_group = process.pid
        if process_group is not None:
            cleanup_kwargs["process_group"] = process_group
            expected_identity = getattr(process, "_local_ai_process_identity", None)
            if expected_identity is not None:
                cleanup_kwargs["expected_identity"] = expected_identity
        if require_tree_termination:
            cleanup_kwargs["grace_seconds"] = cancel_grace_seconds
        confirmed = _request_tree_cleanup(process, cleanup_kwargs)
        if not confirmed:
            _reap_owned_process_when_exited(process)
            stdout, stderr = captured()
            return _CleanupOutcome(stdout, stderr, False, process, process_group)
        try:
            process.wait(timeout=max(0.1, cancel_grace_seconds if require_tree_termination else _POST_TERMINATION_DRAIN_SECONDS))
        except (OSError, subprocess.TimeoutExpired):
            pass
        join_deadline = time.monotonic() + _POST_TERMINATION_DRAIN_SECONDS
        for thread in readers + ([writer] if writer is not None else []):
            thread.join(timeout=max(0.0, join_deadline - time.monotonic()))
        if any(thread.is_alive() for thread in readers):
            # Reader threads own their buffered streams until read completion.
            # Closing them here can block on a read1/close lock held by a thread.
            capture_unconfirmed = True
        confirmed = confirmed and process.poll() is not None
        if not confirmed:
            _reap_owned_process_when_exited(process)
        stdout, stderr = captured()
        cleanup = _CleanupOutcome(stdout, stderr, confirmed, process, process_group)
        if require_tree_termination and (
            not confirmed or any(thread.is_alive() for thread in readers + ([writer] if writer is not None else []))
        ):
            error = ProcessCleanupUnverifiedError(
                command, process=process, tree_termination_confirmed=confirmed,
                output=stdout, stderr=stderr,
            )
            _attach_cleanup_outcome(error, cleanup)
            _attach_capture_limits(error, stdout_capture, stderr_capture)
            error.output_capture_unconfirmed = (
                not cleanup.cleanup_confirmed
                or capture_unconfirmed
                or any(thread.is_alive() for thread in readers)
            )
            raise error
        return cleanup

    deadline = None if timeout is None else time.monotonic() + float(timeout)
    try:
        for stream, capture, consumer, name in (
            (stdout_pipe, stdout_capture, stdout_consumer, "run-hidden-stdout"),
            (stderr_pipe, stderr_capture, None, "run-hidden-stderr"),
        ):
            if stream is not None:
                thread = threading.Thread(target=drain, args=(stream, capture, consumer), name=name, daemon=True)
                thread.start()
                reader_streams.append((stream, thread))
                readers.append(thread)
        if stdin_pipe is not None:
            if input_data is not None:
                candidate = threading.Thread(target=write_input, name="run-hidden-stdin", daemon=True)
                candidate.start()
                writer = candidate
            else:
                stdin_pipe.close()
        while True:
            if cancel_event is not None and cancel_event.is_set():
                cleanup = terminate_and_join(require_tree_termination=True)
                error = ProcessCancelledError(command, cleanup.stdout, cleanup.stderr)
                _attach_cleanup_outcome(error, cleanup)
                _attach_capture_limits(error, stdout_capture, stderr_capture)
                error.output_capture_unconfirmed = (
                    not cleanup.cleanup_confirmed
                    or capture_unconfirmed
                    or any(thread.is_alive() for thread in readers)
                )
                raise error
            process_done = process.poll() is not None
            streams_done = all(not thread.is_alive() for thread in readers)
            writer_done = writer is None or not writer.is_alive()
            if streams_done and reader_errors:
                raise reader_errors[0]
            if writer_done and writer_errors:
                raise writer_errors[0]
            if process_done and streams_done and writer_done:
                break
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                cleanup = terminate_and_join(require_tree_termination=False)
                timeout_error = subprocess.TimeoutExpired(command, timeout, output=cleanup.stdout, stderr=cleanup.stderr)
                _attach_cleanup_outcome(timeout_error, cleanup)
                _attach_capture_limits(timeout_error, stdout_capture, stderr_capture)
                setattr(timeout_error, "output_capture_unconfirmed", (
                    not cleanup.cleanup_confirmed
                    or capture_unconfirmed
                    or any(thread.is_alive() for thread in readers)
                ))
                raise timeout_error
            interval = _CANCEL_POLL_SECONDS if remaining is None else min(_CANCEL_POLL_SECONDS, remaining)
            if os.name != "nt" or not getattr(process, "_local_ai_job_handle", None):
                time.sleep(interval)
            elif not process_done:
                # Windows waits on the process handle and wakes immediately on exit.
                try:
                    process.wait(timeout=interval)
                except subprocess.TimeoutExpired:
                    pass  # Recheck cancellation and the shared deadline above.
            else:
                # Spend at most one interval before checking cancellation again.
                pending = next((thread for thread in readers if thread.is_alive()), writer)
                if pending is not None:
                    pending.join(timeout=interval)
        if reader_errors:
            raise reader_errors[0]
        if writer_errors:
            raise writer_errors[0]
    except (ProcessCancelledError, ProcessCleanupUnverifiedError, subprocess.TimeoutExpired):
        raise
    except BaseException as error:
        cleanup = terminate_and_join(require_tree_termination=False)
        # A thread may fail to start after the child has been launched. Close
        # only pipes without a live owner after the bounded process cleanup.
        for stream in (stdout_pipe, stderr_pipe, stdin_pipe):
            if stream is None or any(stream is owned and thread.is_alive() for owned, thread in reader_streams):
                continue
            if stream is stdin_pipe and writer is not None and writer.is_alive():
                continue
            try:
                stream.close()
            except (OSError, ValueError):
                pass
        _attach_cleanup_outcome(error, cleanup)
        _attach_capture_limits(error, stdout_capture, stderr_capture)
        raise

    stdout, stderr = captured()
    if stdout_pipe is None:
        stdout = None
    if stderr_pipe is None:
        stderr = None
    returncode = process.wait()
    if getattr(process, "_local_ai_job_handle", None) and not _release_process_job(process):
        cleanup = terminate_and_join(require_tree_termination=False)
        if getattr(process, "_local_ai_job_handle", None):
            close_error = OSError("Unable to close Windows Job Object after process completion")
            _attach_cleanup_outcome(close_error, cleanup)
            raise close_error
    completed = subprocess.CompletedProcess(command, returncode, stdout, stderr)
    _attach_capture_limits(completed, stdout_capture, stderr_capture)
    if check and returncode:
        exit_error = subprocess.CalledProcessError(returncode, command, stdout, stderr)
        _attach_capture_limits(exit_error, stdout_capture, stderr_capture)
        raise exit_error
    return completed


def _terminate_and_drain(
    process: subprocess.Popen[Any], *, process_group: int | None = None,
    grace_seconds: float | None = None,
    require_tree_termination: bool = False,
) -> _CleanupOutcome:
    def outcome(stdout: Any, stderr: Any) -> _CleanupOutcome:
        result = _CleanupOutcome(stdout, stderr, cleanup_confirmed, process, process_group)
        if require_tree_termination:
            try:
                leader_exited = process.poll() is not None
            except Exception:
                leader_exited = False
            if not cleanup_confirmed or not leader_exited:
                error = ProcessCleanupUnverifiedError(
                    getattr(process, "args", ()),
                    process=process,
                    tree_termination_confirmed=cleanup_confirmed,
                    output=stdout,
                    stderr=stderr,
                )
                _attach_cleanup_outcome(error, result)
                raise error
        return result

    cleanup_kwargs: dict[str, Any] = {"process_group": process_group} if process_group is not None else {}
    expected_identity = getattr(process, "_local_ai_process_identity", None)
    if process_group is not None and expected_identity is not None:
        cleanup_kwargs["expected_identity"] = expected_identity
    if grace_seconds is not None:
        cleanup_kwargs["grace_seconds"] = grace_seconds
    job_handle = getattr(process, "_local_ai_job_handle", None)
    cleanup_confirmed = False
    if job_handle:
        cleanup_confirmed = _release_process_job(process)
        if not cleanup_confirmed:
            cleanup_confirmed = _request_tree_cleanup(process, cleanup_kwargs)
    else:
        cleanup_confirmed = _request_tree_cleanup(process, cleanup_kwargs)

    # Popen.kill uses a stable process HANDLE on Windows. On POSIX it signals the
    # numeric PID after a liveness check, so never use it when tree ownership was
    # not continuously held by a safe signal target.
    if os.name == "nt" and not cleanup_confirmed:
        try:
            if process.poll() is None:
                process.kill()
        except OSError:
            pass

    try:
        stdout, stderr = process.communicate(timeout=_POST_TERMINATION_DRAIN_SECONDS)
        return outcome(stdout, stderr)
    except subprocess.TimeoutExpired as drain_error:
        retry_confirmed = _request_tree_cleanup(process, cleanup_kwargs)
        cleanup_confirmed = cleanup_confirmed or retry_confirmed
        final_output = drain_error.output
        final_stderr = drain_error.stderr
        try:
            stdout, stderr = process.communicate(timeout=_POST_TERMINATION_DRAIN_SECONDS)
            return outcome(stdout, stderr)
        except subprocess.TimeoutExpired as final_drain_error:
            if final_drain_error.output is not None:
                final_output = final_drain_error.output
            if final_drain_error.stderr is not None:
                final_stderr = final_drain_error.stderr
        except Exception:
            pass
        if cleanup_confirmed:
            for stream in (process.stdout, process.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
            if os.name == "nt":
                try:
                    process.kill()
                except OSError:
                    pass
            try:
                process.wait(timeout=_POST_TERMINATION_DRAIN_SECONDS)
            except (OSError, subprocess.TimeoutExpired):
                pass
        return outcome(final_output, final_stderr)
    except ProcessCleanupUnverifiedError:
        raise
    except Exception:
        if cleanup_confirmed:
            if os.name == "nt":
                try:
                    process.kill()
                except OSError:
                    pass
            try:
                process.wait(timeout=_POST_TERMINATION_DRAIN_SECONDS)
            except (OSError, subprocess.TimeoutExpired):
                pass
        return outcome(None, None)


def _request_tree_cleanup(
    process: subprocess.Popen[Any], cleanup_kwargs: dict[str, Any]
) -> bool:
    if os.name == "nt":
        # Keep cleanup on the continuously owned Job Object. Closing it never
        # authorizes a later taskkill against a potentially recycled numeric PID.
        if getattr(process, "_local_ai_job_handle", None):
            return _release_process_job(process)
        if cleanup_kwargs.get("process_group") is None and terminate_tree is _default_terminate_tree:
            return False
    try:
        return bool(terminate_tree(process.pid, process_handle=process, **cleanup_kwargs))
    except Exception:
        return False


def _attach_cleanup_outcome(error: BaseException, outcome: _CleanupOutcome) -> None:
    setattr(error, "cleanup_confirmed", outcome.cleanup_confirmed)
    setattr(error, "cleanup_unconfirmed", not outcome.cleanup_confirmed)
    setattr(error, "output_capture_unconfirmed", not outcome.cleanup_confirmed)
    if not outcome.cleanup_confirmed:
        setattr(error, "cleanup_process", outcome.process)
        setattr(error, "cleanup_process_group", outcome.process_group)


def _find_listening_pid_win32(port: int) -> int | None:
    if port <= 0:
        return None
    try:
        import ctypes
        import socket
        from ctypes import wintypes

        class MIB_TCPROW_OWNER_PID(ctypes.Structure):
            _fields_ = [
                ("dwState", wintypes.DWORD),
                ("dwLocalAddr", wintypes.DWORD),
                ("dwLocalPort", wintypes.DWORD),
                ("dwRemoteAddr", wintypes.DWORD),
                ("dwRemotePort", wintypes.DWORD),
                ("dwOwningPid", wintypes.DWORD),
            ]

        iphlpapi = getattr(ctypes, "windll").iphlpapi
        # IPv4 (AF_INET = 2, TCP_TABLE_OWNER_PID_LISTENER = 3)
        size = wintypes.DWORD(0)
        iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size), False, 2, 3, 0)
        if size.value > 0:
            buf = ctypes.create_string_buffer(size.value)
            if iphlpapi.GetExtendedTcpTable(buf, ctypes.byref(size), False, 2, 3, 0) == 0:
                num_entries = wintypes.DWORD.from_buffer_copy(buf.raw[:4]).value
                row_size = ctypes.sizeof(MIB_TCPROW_OWNER_PID)
                offset = 4
                for _ in range(num_entries):
                    row = MIB_TCPROW_OWNER_PID.from_buffer_copy(buf.raw[offset : offset + row_size])
                    offset += row_size
                    if socket.ntohs(row.dwLocalPort & 0xFFFF) == port:
                        return int(row.dwOwningPid)

        # IPv6 (AF_INET6 = 23, TCP_TABLE_OWNER_PID_LISTENER = 3)
        class MIB_TCP6ROW_OWNER_PID(ctypes.Structure):
            _fields_ = [
                ("ucLocalAddr", wintypes.BYTE * 16),
                ("dwLocalScopeId", wintypes.DWORD),
                ("dwLocalPort", wintypes.DWORD),
                ("ucRemoteAddr", wintypes.BYTE * 16),
                ("dwRemoteScopeId", wintypes.DWORD),
                ("dwRemotePort", wintypes.DWORD),
                ("dwState", wintypes.DWORD),
                ("dwOwningPid", wintypes.DWORD),
            ]

        size6 = wintypes.DWORD(0)
        iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size6), False, 23, 3, 0)
        if size6.value > 0:
            buf6 = ctypes.create_string_buffer(size6.value)
            if iphlpapi.GetExtendedTcpTable(buf6, ctypes.byref(size6), False, 23, 3, 0) == 0:
                num_entries = wintypes.DWORD.from_buffer_copy(buf6.raw[:4]).value
                row_size = ctypes.sizeof(MIB_TCP6ROW_OWNER_PID)
                offset = 4
                for _ in range(num_entries):
                    row6 = MIB_TCP6ROW_OWNER_PID.from_buffer_copy(buf6.raw[offset : offset + row_size])
                    offset += row_size
                    if socket.ntohs(row6.dwLocalPort & 0xFFFF) == port:
                        return int(row6.dwOwningPid)
    except Exception:
        pass
    return None


def find_listening_pid(port: int) -> int | None:
    if port <= 0:
        return None

    def scan(argv: Sequence[str], timeout: float, parse_line: Any) -> int | None:
        # Parse the full stream without retaining a host-wide netstat/lsof dump.
        # run_hidden bounds its returned stdout/stderr while delivering every
        # drained stdout chunk to the consumer.
        max_line_chars = 8192
        pending = ""
        discarding_line = False
        found: int | None = None

        def consume_line(line: str) -> None:
            nonlocal found
            if found is not None:
                return
            try:
                candidate = parse_line(line)
            except (TypeError, ValueError, OverflowError):
                return
            if type(candidate) is int and candidate >= 0:
                found = candidate

        def consume(chunk: Any) -> None:
            nonlocal pending, discarding_line
            text = chunk.decode("utf-8", errors="replace") if isinstance(chunk, bytes) else str(chunk)
            remaining = text
            while remaining:
                if discarding_line:
                    newline = remaining.find("\n")
                    if newline < 0:
                        return
                    remaining = remaining[newline + 1:]
                    discarding_line = False
                    continue
                newline = remaining.find("\n")
                if newline < 0:
                    if len(pending) + len(remaining) <= max_line_chars:
                        pending += remaining
                    else:
                        pending = ""
                        discarding_line = True
                    return
                line_part = remaining[:newline]
                if len(pending) + len(line_part) <= max_line_chars:
                    consume_line(pending + line_part)
                pending = ""
                remaining = remaining[newline + 1:]

        run_hidden(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            stdout_consumer=consume,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            max_output_bytes=64_000,
            **hidden_run_kwargs(),
        )
        if pending and not discarding_line:
            consume_line(pending)
        return found

    if os.name == "nt":
        pid = _find_listening_pid_win32(port)
        # Windows can retain ownerless PID 0 rows after a listener exits.
        # Confirm that ambiguous result with netstat before reporting a listener.
        if pid is not None and pid > 0:
            return pid

        def parse_netstat_line(line: str) -> int | None:
            parts = line.strip().split()
            if len(parts) < 5 or parts[0].upper() != "TCP" or parts[3].upper() != "LISTENING":
                return None
            port_str = parts[1].rsplit(":", 1)[-1]
            return int(parts[4]) if port_str.isdigit() and int(port_str) == int(port) else None

        try:
            return scan(["netstat", "-ano", "-p", "tcp"], 3.0, parse_netstat_line)
        except Exception:
            return None
    else:
        # Prefer lsof because its terse PID output is stable on macOS and common
        # Linux distributions. Fall back to ss on Linux. Output retention and
        # line storage are bounded; failure means the caller cannot adopt/clean an orphan.
        lsof = shutil.which("lsof")
        if lsof:
            try:
                pid = scan(
                    [lsof, "-nP", f"-iTCP:{int(port)}", "-sTCP:LISTEN", "-t"],
                    2.0,
                    lambda line: int(line.strip()) if line.strip().isdigit() else None,
                )
                if pid is not None:
                    return pid
            except Exception:
                pass
        ss = shutil.which("ss")
        if ss:
            try:
                pid_re = re.compile(r"pid=(\d+)")
                pid = scan(
                    [ss, "-ltnp", f"sport = :{int(port)}"],
                    2.0,
                    lambda line: int(match.group(1)) if (match := pid_re.search(line)) else None,
                )
                if pid is not None:
                    return pid
            except Exception:
                pass
    return None


def canonical_root(path: str | Path) -> str:
    """Return a fully resolved, canonical repository root path string.

    Resolves symlinks, relative segments, and user home directory.
    On Windows, Path.resolve() normalizes drive letter casing to the disk filesystem.
    """
    if not isinstance(path, (str, Path)):
        raise TypeError("root must be a path string or Path")
    raw = str(path)
    if not raw.strip() or "\x00" in raw:
        raise ValueError("root must be nonempty and contain no NUL")
    resolved = Path(raw).expanduser().resolve()
    return str(resolved)


def canonical_path(path: str | Path) -> str:
    """Normalize path spelling lexically without resolving filesystem links.

    Windows drive and UNC spellings are recognized independently of the host OS.
    Other paths use POSIX lexical rules so backslashes remain ordinary filename
    characters instead of being rewritten as separators.
    """
    raw = os.fspath(path)
    if re.match(r"^[A-Za-z]:", raw) or raw.startswith(("\\\\", "//")):
        normalized = ntpath.normpath(raw)
        drive, tail = ntpath.splitdrive(normalized)
        if re.fullmatch(r"[A-Za-z]:", drive):
            drive = f"{drive[0].upper()}:"
        return f"{drive}{tail}".replace("\\", "/")
    return posixpath.normpath(raw)


def canonical_workspace_id(root: str | Path) -> str:
    """Return the stable RAG workspace ID for a canonical project root."""
    resolved = canonical_root(root)
    digest = hashlib.sha1(resolved.encode("utf-8"), usedforsecurity=False).hexdigest()[:12]
    return f"{Path(resolved).name}-{digest}"


def is_rooted_path(path: str | Path) -> bool:
    """Recognize absolute/rooted paths independent of the host platform.

    ``pathlib.Path`` intentionally follows host semantics, which means a Windows
    drive path looks relative on Linux/macOS. Protocol-facing validation needs to
    recognize both forms so cross-platform client payloads are never joined onto
    the current workspace by accident.
    """
    raw = str(path or "").replace("\x00", "").strip()
    if not raw:
        return False
    if raw.startswith(("/", "\\")):
        return True
    try:
        if Path(raw).is_absolute():
            return True
    except Exception:
        pass
    try:
        win = PureWindowsPath(raw)
        return bool(win.drive) or win.is_absolute()
    except Exception:
        return False


def is_valid_pid(pid: Any) -> bool:
    """Return True if pid is a valid positive non-boolean integer."""
    return pid is not None and not isinstance(pid, bool) and isinstance(pid, int) and pid > 0


def is_safe_path(path: Any) -> bool:
    """Return True if path is a non-empty string or Path without null bytes."""
    if path is None or isinstance(path, bool):
        return False
    try:
        s = str(path)
        return bool(s.strip()) and "\x00" not in s
    except Exception:
        return False


def _job_kernel32() -> Any:
    """Use pointer-sized handles for the Windows Job Object APIs."""
    import ctypes
    from ctypes import wintypes
    kernel32 = getattr(ctypes, "windll").kernel32
    for name, args, result in (
        ("CreateJobObjectW", [ctypes.c_void_p, wintypes.LPCWSTR], wintypes.HANDLE),
        ("SetInformationJobObject", [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD], wintypes.BOOL),
        ("OpenProcess", [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE),
        ("AssignProcessToJobObject", [wintypes.HANDLE, wintypes.HANDLE], wintypes.BOOL),
        ("TerminateJobObject", [wintypes.HANDLE, wintypes.UINT], wintypes.BOOL),
        ("GetCurrentProcess", [], wintypes.HANDLE),
        ("WaitForSingleObject", [wintypes.HANDLE, wintypes.DWORD], wintypes.DWORD),
        ("IsProcessInJob", [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)], wintypes.BOOL),
        ("DuplicateHandle", [
            wintypes.HANDLE, wintypes.HANDLE, wintypes.HANDLE,
            ctypes.POINTER(wintypes.HANDLE), wintypes.DWORD, wintypes.BOOL, wintypes.DWORD,
        ], wintypes.BOOL),
        ("ResumeThread", [wintypes.HANDLE], wintypes.DWORD),
        ("CloseHandle", [wintypes.HANDLE], wintypes.BOOL),
    ):
        fn = getattr(kernel32, name)
        fn.argtypes = args
        fn.restype = result
    return kernel32


def create_sandboxed_job_object(
    memory_limit_mb: int | None = None,
    kill_on_close: bool = True,
    cpu_rate_percent: int | None = None,
    *,
    job_name: str | None = None,
) -> Any | None:
    """Create a Windows Job Object with kill-on-close and optional memory limits.

    Returns the Job Object handle (or None if not Windows / unsupported).
    """
    if os.name != "nt":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = _job_kernel32()
        if job_name:
            kernel32.SetLastError(0)
        job = kernel32.CreateJobObjectW(None, job_name)
        if not job:
            return None
        if job_name and kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(job)
            return None

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_uint64),
                ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64),
                ("ReadTransferCount", ctypes.c_uint64),
                ("WriteTransferCount", ctypes.c_uint64),
                ("OtherTransferCount", ctypes.c_uint64),
            ]

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryLimit", ctypes.c_size_t),
                ("PeakJobMemoryLimit", ctypes.c_size_t),
            ]

        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        limit_flags = 0
        if kill_on_close:
            limit_flags |= 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        limit_flags |= 0x0400      # JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION

        if memory_limit_mb and memory_limit_mb > 0:
            limit_flags |= 0x0200  # JOB_OBJECT_LIMIT_JOB_MEMORY
            info.JobMemoryLimit = ctypes.c_size_t(int(memory_limit_mb) * 1024 * 1024)

        info.BasicLimitInformation.LimitFlags = limit_flags
        success = kernel32.SetInformationJobObject(
            job,
            9,  # JobObjectExtendedLimitInformation
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        if not success:
            kernel32.CloseHandle(job)
            return None
        if cpu_rate_percent is not None:
            class CPU_RATE_INFORMATION(ctypes.Structure):
                _fields_ = [("ControlFlags", wintypes.DWORD), ("CpuRate", wintypes.DWORD)]
            rate = CPU_RATE_INFORMATION(0x1 | 0x4, max(1, min(100, int(cpu_rate_percent))) * 100)
            if not kernel32.SetInformationJobObject(job, 15, ctypes.byref(rate), ctypes.sizeof(rate)):
                kernel32.CloseHandle(job)
                return None
        return job
    except Exception:
        return None






def _deadline_timeout(timeout: float, deadline_monotonic: float | None) -> float | None:
    bounded = max(0.5, min(float(timeout), 30.0))
    if deadline_monotonic is None:
        return bounded
    remaining = deadline_monotonic - time.monotonic()
    return min(bounded, remaining) if remaining > 0 else None


def _run_hidden_with_deadline(*args: Any, deadline_monotonic: float | None = None, **kwargs: Any) -> Any:
    timeout = _deadline_timeout(float(kwargs.get("timeout", 15.0)), deadline_monotonic)
    if timeout is None:
        return subprocess.CompletedProcess(args[0] if args else [], 124, "", "idle cleanup deadline expired")
    kwargs["timeout"] = timeout
    return run_hidden(*args, **kwargs)


def atomic_write_file(
    target_path: Path | str,
    content: str | bytes,
    encoding: str = "utf-8",
) -> Path:
    """Atomically write content to target_path using a sibling temporary file and os.replace."""
    target = Path(target_path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_name = f".tmp_{uuid.uuid4().hex[:10]}_{target.name}"
    temp_path = target.parent / temp_name
    try:
        if isinstance(content, bytes):
            with open(temp_path, "wb") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
        else:
            with open(temp_path, "w", encoding=encoding, errors="replace") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())
        os.replace(temp_path, target)
        return target
    except Exception:
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass
        raise


@contextmanager
def managed_process_lock(path: Path) -> Iterator[bool]:
    """Try one kernel lock; never steal a lock based on a timestamp or PID."""
    handle = path.open("a+b")
    acquired = False
    try:
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0, os.SEEK_END)
                if handle.tell() == 0:
                    handle.write(b"\0")
                    handle.flush()
                handle.seek(0)
                getattr(msvcrt, "locking")(handle.fileno(), getattr(msvcrt, "LK_NBLCK"), 1)
            else:
                import fcntl

                getattr(fcntl, "flock")(handle.fileno(), getattr(fcntl, "LOCK_EX") | getattr(fcntl, "LOCK_NB"))
            acquired = True
        except OSError as exc:
            import errno

            if exc.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                raise
        yield acquired
    finally:
        handle.close()


def open_named_job_object(name: str) -> Any | None:
    """Open an existing job; distinguish absence from denied/unknown ownership."""
    if os.name != "nt":
        raise OSError("Named Windows jobs are unavailable")
    from ctypes import wintypes

    kernel32 = getattr(ctypes, "WinDLL")("kernel32", use_last_error=True)
    kernel32.OpenJobObjectW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.OpenJobObjectW.restype = wintypes.HANDLE
    handle = kernel32.OpenJobObjectW(0x0008 | 0x0004 | 0x00100000, False, name)
    if handle:
        return int(handle)
    error = getattr(ctypes, "get_last_error")()
    if error == 2:  # ERROR_FILE_NOT_FOUND
        return None
    raise OSError(error, "Cannot establish named Job Object ownership")


def windows_job_contains_process(job_handle: Any, pid: int, owner: dict[str, Any]) -> bool:
    """Verify image, creation identity and job membership on one retained handle."""
    if os.name != "nt" or not job_handle:
        return False
    from ctypes import wintypes

    kernel32 = getattr(ctypes, "WinDLL")("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    kernel32.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
    kernel32.IsProcessInJob.restype = wintypes.BOOL
    handle = kernel32.OpenProcess(0x1000 | 0x00100000, False, pid)
    if not handle:
        return False
    try:
        identity = _windows_process_identity_from_handle(pid, handle, kernel32)
        if not isinstance(identity, dict) or not _owner_identity_matches(owner, identity):
            return False
        in_job = wintypes.BOOL()
        return bool(kernel32.IsProcessInJob(handle, job_handle, ctypes.byref(in_job)) and in_job.value)
    finally:
        kernel32.CloseHandle(handle)


def wait_job_object_empty(job_handle: Any, timeout_ms: int = 2500) -> bool:
    """Boundedly verify zero active processes, including runner descendants."""
    if os.name != "nt" or not job_handle:
        return False
    from ctypes import wintypes

    class Accounting(ctypes.Structure):
        _fields_ = [
            ("total_user", ctypes.c_int64), ("total_kernel", ctypes.c_int64),
            ("period_user", ctypes.c_int64), ("period_kernel", ctypes.c_int64),
            ("page_faults", wintypes.DWORD), ("total", wintypes.DWORD),
            ("active", wintypes.DWORD), ("terminated", wintypes.DWORD),
        ]

    kernel32 = getattr(ctypes, "WinDLL")("kernel32", use_last_error=True)
    kernel32.QueryInformationJobObject.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
    ]
    kernel32.QueryInformationJobObject.restype = wintypes.BOOL
    deadline = time.monotonic() + max(0, int(timeout_ms)) / 1000
    while True:
        accounting = Accounting()
        if not kernel32.QueryInformationJobObject(job_handle, 1, ctypes.byref(accounting), ctypes.sizeof(accounting), None):
            return False
        if accounting.active == 0:
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(0.05, remaining))


def create_job_object_kill_on_close() -> Any:
    """Create a Windows Job Object that terminates children on close."""
    return create_sandboxed_job_object(kill_on_close=True)


def assign_process_to_job(job_handle: Any, process_handle_or_pid: Any) -> bool:
    """Assign a Windows process to a Job Object. Accepts either process handle or PID."""
    if os.name != "nt" or not job_handle:
        return False
    try:
        kernel32 = _job_kernel32()
        if isinstance(process_handle_or_pid, int):
            h_proc = kernel32.OpenProcess(0x0100 | 0x0001, False, process_handle_or_pid)
            if not h_proc:
                return False
            try:
                return bool(kernel32.AssignProcessToJobObject(job_handle, h_proc))
            finally:
                kernel32.CloseHandle(h_proc)
        else:
            return bool(kernel32.AssignProcessToJobObject(job_handle, int(process_handle_or_pid)))
    except Exception:
        return False


def close_job_object(job_handle: Any) -> bool:
    """Close a Windows Job Object handle."""
    if os.name != "nt" or not job_handle:
        return False
    try:
        return bool(_job_kernel32().CloseHandle(job_handle))
    except Exception:
        return False


def terminate_job_object(job_handle: Any) -> bool:
    """Force-terminate all processes currently owned by a Windows Job Object."""
    if os.name != "nt" or not job_handle:
        return False
    try:
        return bool(_job_kernel32().TerminateJobObject(job_handle, 1))
    except Exception:
        return False


__all__ = [
    'ensure_extended_path',
    'safe_unlink',
    'ProcessCancelledError',
    'ProcessCleanupUnverifiedError',
    '_CleanupOutcome',
    '_FILETIME',
    '_DARWIN_BSDINFO',
    '_linux_process_starttime',
    '_windows_process_identity_from_handle',
    '_windows_process_identity',
    '_darwin_process_identity',
    'process_identity',
    'process_is_alive',
    'process_parent_pid',
    'process_owner_record',
    'process_owner_state',
    'open_pidfd',
    'close_pidfd',
    '_owner_identity_matches',
    '_wait_pidfd',
    'terminate_subprocess_grace_window',
    'terminate_process_handle',
    'terminate_owned_process',
    '_normalise_priority',
    'set_current_thread_priority',
    'set_process_priority',
    'get_process_priority',
    'windows_creationflags',
    'hidden_run_kwargs',
    'clean_git_env',
    'pid_alive',
    'sys_platform_linux',
    'process_executable',
    '_terminate_tree_unlocked',
    'terminate_tree',
    '_resume_suspended_process',
    '_release_process_job',
    'popen_managed',
    'retain_process_job_in_child',
    '_BoundedPipeCapture',
    '_attach_capture_limits',
    'run_hidden',
    '_terminate_and_drain',
    '_request_tree_cleanup',
    '_attach_cleanup_outcome',
    '_find_listening_pid_win32',
    'find_listening_pid',
    'canonical_root',
    'canonical_path',
    'canonical_workspace_id',
    'is_rooted_path',
    'is_valid_pid',
    'is_safe_path',
    '_job_kernel32',
    'create_sandboxed_job_object',
    '_deadline_timeout',
    '_run_hidden_with_deadline',
    'atomic_write_file',
    'managed_process_lock',
    'open_named_job_object',
    'windows_job_contains_process',
    'wait_job_object_empty',
    'create_job_object_kill_on_close',
    'assign_process_to_job',
    'close_job_object',
    'terminate_job_object',
]
