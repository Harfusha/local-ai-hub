import io
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import process_utils


@pytest.fixture(autouse=True)
def isolate_process_utils_platform_globals(monkeypatch):
    class ProcessUtilsPath(type(Path("."))):
        pass

    monkeypatch.setattr(process_utils, "os", SimpleNamespace(**vars(os)))
    monkeypatch.setattr(process_utils, "sys", SimpleNamespace(**vars(sys)))
    monkeypatch.setattr(process_utils, "Path", ProcessUtilsPath)


def _install_windows_startupinfo_double(monkeypatch):
    class StartupInfo:
        def __init__(self):
            self.dwFlags = 0
            self.wShowWindow = 0

    monkeypatch.setattr(process_utils.subprocess, "STARTUPINFO", StartupInfo, raising=False)
    monkeypatch.setattr(process_utils.subprocess, "STARTF_USESHOWWINDOW", 1, raising=False)


def test_strict_process_exit_observation_still_polls_on_windows(monkeypatch):
    monkeypatch.setattr(process_utils.os, "name", "nt")

    class Process:
        pid = 123
        returncode = None

        def poll(self):
            return 0

    assert process_utils.process_exited_without_reaping(Process(), fallback_to_poll=False) is True


def test_strict_process_exit_observation_does_not_poll_on_posix(monkeypatch):
    monkeypatch.setattr(process_utils.os, "name", "posix")

    class Process:
        pid = 2_000_000_000
        returncode = None

        def __init__(self):
            self.poll_calls = 0

        def poll(self):
            self.poll_calls += 1
            return 0

    process = Process()
    assert process_utils.process_exited_without_reaping(process, fallback_to_poll=False) is False
    assert process.poll_calls == 0


def test_safe_unlink_retries_windows_sharing_violation(monkeypatch, tmp_path):
    target = tmp_path / "desktop-stderr.log"
    target.write_text("smoke log", encoding="utf-8")
    real_unlink = process_utils.Path.unlink
    calls = 0

    def unlink(path, *args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            error = PermissionError(32, "sharing violation")
            error.winerror = 32
            raise error
        return real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(process_utils.Path, "unlink", unlink)
    process_utils.safe_unlink(target, max_attempts=2, delay=0)

    assert calls == 2
    assert not target.exists()


@pytest.mark.parametrize(
    ("netstat_stdout", "expected"),
    [
        ("", None),
        ("  TCP    127.0.0.1:11435    0.0.0.0:0    LISTENING    4321\n", 4321),
        ("  TCP    127.0.0.1:11435    0.0.0.0:0    LISTENING    0\n", 0),
    ],
)
def test_find_listening_pid_verifies_zero_win32_owner_with_netstat(monkeypatch, netstat_stdout, expected):
    monkeypatch.setattr(process_utils.os, "name", "nt")
    monkeypatch.setattr(process_utils, "_find_listening_pid_win32", lambda _port: 0)
    monkeypatch.setattr(process_utils, "hidden_run_kwargs", lambda: {})

    def fake_run(_argv, **kwargs):
        kwargs["stdout_consumer"](netstat_stdout)
        return subprocess.CompletedProcess([], 0, stdout=netstat_stdout[:kwargs["max_output_bytes"]], stderr="")

    monkeypatch.setattr(
        process_utils,
        "run_hidden",
        fake_run,
    )

    assert process_utils.find_listening_pid(11435) == expected


class _ProcessHandle:
    def __init__(self, pid: int, returncode: int | None = None) -> None:
        self.pid = pid
        self.returncode = returncode
        self._waitpid_lock = threading.Lock()


@pytest.mark.parametrize("value", ["some\x00path", Path("some\x00path")])
def test_extended_path_posix_branch_sanitizes_nul(monkeypatch, value):
    monkeypatch.setattr(process_utils.os, "name", "posix")
    assert str(process_utils.ensure_extended_path(value)) == "somepath"


@pytest.mark.parametrize("pid", [0, -1, True, "123", 2**32])
def test_process_identity_rejects_invalid_pid(pid):
    assert process_utils.process_identity(pid) is None


@pytest.mark.parametrize("stat, expected", [
    ("4321 (worker ) with spaces) S 123 0", 123),
    ("9999 (wrong pid) S 123 0", None),
    ("4321 (worker) S nope 0", None),
    ("4321 (worker) S", None),
    ("4321 (worker) S 0", None),
])
def test_process_parent_pid_linux_reads_other_process(monkeypatch, stat, expected):
    monkeypatch.setattr(process_utils.os, "name", "posix")
    monkeypatch.setattr(process_utils.sys, "platform", "linux")
    monkeypatch.setattr(process_utils.Path, "read_text", lambda *args, **kwargs: stat)
    assert process_utils.process_parent_pid(4321) == expected


@pytest.mark.skipif(sys.platform != "linux", reason="requires Linux procfs")
def test_process_parent_pid_linux_real_child():
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(20)"])
    try:
        assert process_utils.process_parent_pid(child.pid) == os.getpid()
    finally:
        child.terminate()
        child.wait(timeout=5)


def test_process_identity_linux_returns_normalized_path_and_starttime(monkeypatch):
    stat_reads = iter(
        [
            "4321 (worker ) with spaces) S " + " ".join(["0"] * 18 + ["987654"]),
            "4321 (worker ) with spaces) S " + " ".join(["0"] * 18 + ["987654"]),
        ]
    )

    def read_text(_path, *args, **kwargs):
        return next(stat_reads)

    monkeypatch.setattr(process_utils.os, "name", "posix")
    monkeypatch.setattr(process_utils.sys, "platform", "linux")
    monkeypatch.setattr(process_utils.Path, "read_text", read_text)
    monkeypatch.setattr(process_utils.os, "readlink", lambda _path: "/usr/bin/../bin/python")

    assert process_utils.process_identity(4321) == {
        "pid": 4321,
        "executable": "/usr/bin/python",
        "creation_identity": 987654,
        "creation_identity_type": "linux_proc_starttime_ticks",
    }


def test_process_identity_linux_fails_closed_when_pid_changes_during_lookup(monkeypatch):
    stat_reads = iter(
        [
            "4321 (worker) S " + " ".join(["0"] * 18 + ["100"]),
            "4321 (worker) S " + " ".join(["0"] * 18 + ["101"]),
        ]
    )
    monkeypatch.setattr(process_utils.os, "name", "posix")
    monkeypatch.setattr(process_utils.sys, "platform", "linux")
    monkeypatch.setattr(process_utils.Path, "read_text", lambda *_a, **_k: next(stat_reads))
    monkeypatch.setattr(process_utils.os, "readlink", lambda _path: "/usr/bin/python")

    assert process_utils.process_identity(4321) is None


def test_process_identity_linux_fails_closed_on_inaccessible_proc(monkeypatch):
    def inaccessible(*_args, **_kwargs):
        raise PermissionError("denied")

    monkeypatch.setattr(process_utils.os, "name", "posix")
    monkeypatch.setattr(process_utils.sys, "platform", "linux")
    monkeypatch.setattr(process_utils.Path, "read_text", inaccessible)

    assert process_utils.process_identity(4321) is None


def test_process_identity_linux_returns_none_for_dead_pid(monkeypatch):
    def missing(*_args, **_kwargs):
        raise FileNotFoundError("no such process")

    monkeypatch.setattr(process_utils.os, "name", "posix")
    monkeypatch.setattr(process_utils.sys, "platform", "linux")
    monkeypatch.setattr(process_utils.Path, "read_text", missing)

    assert process_utils.process_identity(4321) is None


def test_process_identity_windows_uses_creation_filetime_and_executable(monkeypatch):
    class ApiFunction:
        def __init__(self, callback):
            self.callback = callback

        def __call__(self, *args):
            return self.callback(*args)

    class Kernel32:
        def __init__(self):
            self.closed = []
            self.OpenProcess = ApiFunction(lambda _access, _inherit, pid: 0x1234 if pid == 4321 else 0)
            self.QueryFullProcessImageNameW = ApiFunction(self.query_image)
            self.GetProcessTimes = ApiFunction(self.get_times)
            self.CloseHandle = ApiFunction(lambda handle: self.closed.append(handle) or 1)

        @staticmethod
        def query_image(_handle, _flags, buffer, size):
            buffer.value = r"C:\Windows\System32\python.exe"
            process_utils.ctypes.cast(size, process_utils.ctypes.POINTER(process_utils.ctypes.c_uint32))[0] = len(buffer.value)
            return 1

        @staticmethod
        def get_times(_handle, creation, exit_time, kernel, user):
            filetime = process_utils.ctypes.cast(
                creation, process_utils.ctypes.POINTER(process_utils._FILETIME)
            ).contents
            filetime.dwLowDateTime = 0x89ABCDEF
            filetime.dwHighDateTime = 0x01234567
            for pointer in (exit_time, kernel, user):
                value = process_utils.ctypes.cast(
                    pointer, process_utils.ctypes.POINTER(process_utils._FILETIME)
                ).contents
                value.dwLowDateTime = 0
                value.dwHighDateTime = 0
            return 1

    kernel32 = Kernel32()
    monkeypatch.setattr(process_utils.os, "name", "nt")
    monkeypatch.setattr(process_utils.ctypes, "WinDLL", lambda *_a, **_k: kernel32, raising=False)

    assert process_utils.process_identity(4321) == {
        "pid": 4321,
        "executable": r"c:\windows\system32\python.exe",
        "creation_identity": 0x0123456789ABCDEF,
        "creation_identity_type": "windows_creation_filetime_100ns",
    }
    assert kernel32.closed == [0x1234]


def test_terminate_owned_windows_process_uses_handle_identity_after_command_precheck(monkeypatch, tmp_path):
    class ApiFunction:
        def __init__(self, callback):
            self.callback = callback

        def __call__(self, *args):
            return self.callback(*args)

    class Kernel32:
        def __init__(self):
            self.closed = []
            self.OpenProcess = ApiFunction(lambda *_args: 0x1234)
            self.TerminateProcess = ApiFunction(lambda *_args: 1)
            self.WaitForSingleObject = ApiFunction(lambda *_args: 0)
            self.CloseHandle = ApiFunction(lambda handle: self.closed.append(handle) or 1)

    owner = {
        "pid": 4321,
        "executable": r"c:\windows\system32\python.exe",
        "creation_identity": 123456,
        "creation_identity_type": "windows_creation_filetime_100ns",
        "command": '"C:\\Windows\\System32\\python.exe" -m local_ai_hub.api',
    }
    kernel32 = Kernel32()
    monkeypatch.setattr(process_utils.os, "name", "nt")
    monkeypatch.setattr(process_utils.ctypes, "WinDLL", lambda *_a, **_k: kernel32, raising=False)
    monkeypatch.setattr(
        process_utils,
        "process_owner_state",
        lambda checked_owner, _state_dir, _role: "owned" if checked_owner == owner else "stale",
    )
    monkeypatch.setattr(
        process_utils,
        "_windows_process_identity_from_handle",
        lambda pid, _handle, _kernel: {
            key: value for key, value in owner.items() if key != "command"
        } | {"pid": pid},
    )

    assert process_utils.terminate_owned_process(owner, tmp_path, "hub") is True
    assert owner["command"]
    assert kernel32.closed == [0x1234]


@pytest.mark.skipif(
    not (sys.platform == "linux" or os.name == "nt"),
    reason="live process identity supported on Linux and Windows",
)
def test_process_identity_returns_current_process_identity():
    identity = process_utils.process_identity(os.getpid())

    assert identity is not None
    assert identity["pid"] == os.getpid()
    assert os.path.isabs(identity["executable"])
    assert identity["creation_identity"] > 0


class _FakeProcess:
    pid = 4321

    def __init__(self, communicate_results):
        self.args = ["tool"]
        results = list(communicate_results)
        self.communicate_results = iter(results)
        first = results[0] if results else (None, None)
        if isinstance(first, subprocess.TimeoutExpired):
            stdout, stderr = first.output, first.stderr
            self.returncode = None
        elif isinstance(first, BaseException):
            stdout = stderr = b""
            self.returncode = None
            if isinstance(first, KeyboardInterrupt):
                self.stdout = _RaisingPipe(first)
        else:
            stdout, stderr = first
            self.returncode = 0
        if not hasattr(self, "stdout"):
            self.stdout = io.BytesIO(stdout or b"")
        self.stderr = io.BytesIO(stderr or b"")
        self.stdin = None
        self.wait_timeouts = []

    def communicate(self, input=None, timeout=None):
        result = next(self.communicate_results)
        if isinstance(result, BaseException):
            raise result
        return result

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def kill(self):
        self.returncode = -9

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.wait_timeouts.append(timeout)
        return self.returncode


class _RaisingPipe:
    def __init__(self, error):
        self.error = error
        self.closed = False

    def read1(self, _size):
        raise self.error

    def close(self):
        self.closed = True


def test_run_hidden_timeout_terminates_tree_before_reporting_timeout(monkeypatch):
    process = _FakeProcess(
        [
            subprocess.TimeoutExpired(["tool"], 0.01, output=b"partial", stderr=b"err"),
            (b"partial", b"err"),
        ]
    )
    calls = []
    monkeypatch.setattr(process_utils.os, "name", "posix")
    monkeypatch.setattr(process_utils.subprocess, "Popen", lambda *a, **k: process)
    monkeypatch.setattr(
        process_utils,
        "terminate_tree",
        lambda pid, *, process_group=None, process_handle=None, expected_identity=None: calls.append((pid, process_group)) or True,
    )

    with pytest.raises(subprocess.TimeoutExpired) as raised:
        process_utils.run_hidden(["tool"], capture_output=True, timeout=0.01)

    assert calls == [(4321, 4321)]
    assert raised.value.output == b"partial"
    assert raised.value.stderr == b"err"


def test_run_hidden_cancellation_terminates_tree_and_drains_output(monkeypatch):
    cancel_event = threading.Event()
    process = _FakeProcess(
        [
            subprocess.TimeoutExpired(["tool"], 0.1, output=b"partial", stderr=b"err"),
            (b"partial", b"err"),
        ]
    )
    process.returncode = None
    threading.Timer(0.02, cancel_event.set).start()
    calls = []
    monkeypatch.setattr(process_utils.os, "name", "posix")
    monkeypatch.setattr(process_utils.subprocess, "Popen", lambda *a, **k: process)

    def terminate_tree(pid, *, process_group=None, grace_seconds=5.0, process_handle=None, expected_identity=None):
        calls.append((pid, process_group, grace_seconds))
        process.returncode = -9
        return True

    monkeypatch.setattr(process_utils, "terminate_tree", terminate_tree)

    with pytest.raises(process_utils.ProcessCancelledError) as raised:
        process_utils.run_hidden(
            ["tool"], capture_output=True, timeout=60, cancel_event=cancel_event
        )

    assert calls == [(4321, 4321, 1.0)]
    assert process.returncode == -9
    assert raised.value.output == b"partial"
    assert raised.value.stderr == b"err"


def test_run_hidden_timeout_terminates_explicit_posix_process_group(monkeypatch):
    process = _FakeProcess([subprocess.TimeoutExpired(["tool"], 0.01)])
    process.returncode = None
    process._waitpid_lock = threading.Lock()
    calls = []
    monkeypatch.setattr(process_utils.os, "name", "posix")
    monkeypatch.setattr(process_utils.subprocess, "Popen", lambda *a, **k: process)
    monkeypatch.setattr(
        process_utils,
        "terminate_tree",
        lambda pid, *, process_group=None, process_handle=None, expected_identity=None: calls.append((pid, process_group)) or True,
    )

    with pytest.raises(subprocess.TimeoutExpired):
        process_utils.run_hidden(["tool"], process_group=7777, timeout=0.01)

    assert calls == [(4321, 7777)]


def test_run_hidden_timeout_keeps_explicit_no_session_descendants_owned(monkeypatch):
    process = _FakeProcess([subprocess.TimeoutExpired(["tool"], 0.01)])
    spawned = {}
    terminated = []

    def popen(*args, **kwargs):
        spawned.update(kwargs)
        return process

    monkeypatch.setattr(process_utils.os, "name", "posix")
    monkeypatch.setattr(process_utils.subprocess, "Popen", popen)
    monkeypatch.setattr(
        process_utils,
        "terminate_tree",
        lambda pid, *, process_group=None, process_handle=None, expected_identity=None: terminated.append((pid, process_group)) or True,
    )

    with pytest.raises(subprocess.TimeoutExpired):
        process_utils.run_hidden(["tool"], start_new_session=False, timeout=0.01)

    assert spawned["start_new_session"] is False
    assert spawned["process_group"] == 0
    assert terminated == [(process.pid, process.pid)]


def test_terminate_tree_escalates_explicit_group_when_leader_owned(monkeypatch):
    calls = []
    ticks = iter([0.0, 0.0, 1.0])
    expected = {"pid": 4321, "creation_identity": 1234}
    process_handle = _ProcessHandle(4321)

    def killpg(group_id, sig):
        assert process_handle._waitpid_lock.locked()
        calls.append((group_id, sig))
        if sig == 0 and calls.count((7777, 0)) > 1:
            raise ProcessLookupError

    monkeypatch.setattr(process_utils.os, "name", "posix")
    monkeypatch.setattr(process_utils.os, "killpg", killpg, raising=False)
    monkeypatch.setattr(process_utils.os, "getpgid", lambda pid: 7777, raising=False)
    monkeypatch.setattr(process_utils, "process_identity", lambda pid: expected if pid == 4321 else None)
    monkeypatch.setattr(process_utils.signal, "SIGKILL", 9, raising=False)
    monkeypatch.setattr(process_utils, "pid_alive", lambda pid: True)
    monkeypatch.setattr(process_utils.time, "monotonic", lambda: next(ticks, 10.0))
    monkeypatch.setattr(process_utils.time, "sleep", lambda seconds: None)

    assert process_utils.terminate_tree(
        4321,
        process_group=7777,
        expected_identity=expected,
        grace_seconds=0.1,
        process_handle=process_handle,
    )
    assert calls == [
        (7777, process_utils.signal.SIGTERM),
        (7777, 0),
        (7777, process_utils.signal.SIGKILL),
        (7777, 0),
    ]


def test_terminate_tree_confirms_group_exit_after_delayed_sigkill(monkeypatch):
    process_handle = _ProcessHandle(4321)
    expected = {"pid": 4321, "creation_identity": 1234}
    now = 0.0
    signals = []
    wait_results = iter([(0, 0), (4321, 0)])
    process_handle._handle_exitstatus = lambda status: setattr(process_handle, "returncode", status)

    def sleep(seconds):
        nonlocal now
        now += seconds

    def killpg(group_id, sig):
        assert group_id == 4321
        assert process_handle._waitpid_lock.locked()
        if sig == 0:
            if process_handle.returncode is not None:
                raise ProcessLookupError
        else:
            signals.append(sig)

    def waitpid(pid, options):
        assert pid == process_handle.pid and options == process_utils.os.WNOHANG
        assert process_handle._waitpid_lock.locked()
        return next(wait_results)

    monkeypatch.setattr(process_utils.os, "name", "posix")
    monkeypatch.setattr(process_utils.os, "getpgid", lambda pid: pid, raising=False)
    monkeypatch.setattr(process_utils.os, "killpg", killpg, raising=False)
    monkeypatch.setattr(process_utils.os, "waitpid", waitpid, raising=False)
    monkeypatch.setattr(process_utils.os, "WNOHANG", 1, raising=False)
    monkeypatch.setattr(process_utils.signal, "SIGKILL", 9, raising=False)
    monkeypatch.setattr(process_utils, "process_identity", lambda _pid: expected)
    monkeypatch.setattr(process_utils.time, "monotonic", lambda: now)
    monkeypatch.setattr(process_utils.time, "sleep", sleep)

    assert process_utils.terminate_tree(
        4321, process_group=4321, expected_identity=expected,
        grace_seconds=0.1, process_handle=process_handle,
    )
    assert process_handle.returncode == 0
    assert signals == [process_utils.signal.SIGTERM, process_utils.signal.SIGKILL]


def test_terminate_tree_does_not_signal_reused_pid_after_group_disappears(monkeypatch):
    pid_signals = []
    expected = {"pid": 4321, "creation_identity": 1234}

    def killpg(group_id, sig):
        raise ProcessLookupError

    monkeypatch.setattr(process_utils.os, "name", "posix")
    monkeypatch.setattr(process_utils.os, "killpg", killpg, raising=False)
    monkeypatch.setattr(process_utils.os, "getpgid", lambda pid: 4321, raising=False)
    monkeypatch.setattr(process_utils, "process_identity", lambda pid: expected if pid == 4321 else None)
    monkeypatch.setattr(process_utils.os, "kill", lambda pid, sig: pid_signals.append((pid, sig)))
    monkeypatch.setattr(process_utils, "pid_alive", lambda pid: True)

    assert process_utils.terminate_tree(
        4321,
        process_group=4321,
        expected_identity=expected,
        grace_seconds=0.1,
        process_handle=_ProcessHandle(4321),
    )
    assert pid_signals == []


def test_terminate_tree_does_not_escalate_after_group_disappears(monkeypatch):
    signals = []
    pid_signals = []
    expected = {"pid": 4321, "creation_identity": 1234}

    def killpg(group_id, sig):
        signals.append((group_id, sig))
        if sig == 0:
            raise ProcessLookupError

    monkeypatch.setattr(process_utils.os, "name", "posix")
    monkeypatch.setattr(process_utils.os, "killpg", killpg, raising=False)
    monkeypatch.setattr(process_utils.os, "getpgid", lambda pid: 7777, raising=False)
    monkeypatch.setattr(process_utils, "process_identity", lambda pid: expected if pid == 4321 else None)
    monkeypatch.setattr(process_utils.os, "kill", lambda pid, sig: pid_signals.append((pid, sig)))

    assert process_utils.terminate_tree(
        4321,
        process_group=7777,
        expected_identity=expected,
        grace_seconds=0.1,
        process_handle=_ProcessHandle(4321),
    )
    assert signals == [(7777, process_utils.signal.SIGTERM), (7777, 0)]
    assert pid_signals == []


def test_terminate_tree_requires_unreaped_process_handle_for_posix_group(monkeypatch):
    expected = {"pid": 4321, "creation_identity": 1234}
    calls = []

    monkeypatch.setattr(process_utils.os, "name", "posix")
    monkeypatch.setattr(process_utils.os, "killpg", lambda *args: calls.append(args), raising=False)
    monkeypatch.setattr(process_utils.os, "getpgid", lambda _pid: 7777, raising=False)
    monkeypatch.setattr(process_utils, "process_identity", lambda _pid: expected)

    assert not process_utils.terminate_tree(
        4321, process_group=7777, expected_identity=expected, grace_seconds=0.1
    )
    assert not process_utils.terminate_tree(
        4321,
        process_group=7777,
        expected_identity=expected,
        grace_seconds=0.1,
        process_handle=_ProcessHandle(4321, returncode=0),
    )
    assert calls == []


def test_terminate_tree_does_not_fallback_to_pid_after_group_signal_error(monkeypatch):
    pid_signals = []
    expected = {"pid": 4321, "creation_identity": 1234}

    def killpg(group_id, sig):
        raise PermissionError

    monkeypatch.setattr(process_utils.os, "name", "posix")
    monkeypatch.setattr(process_utils.os, "killpg", killpg, raising=False)
    monkeypatch.setattr(process_utils.os, "getpgid", lambda pid: 7777, raising=False)
    monkeypatch.setattr(process_utils, "process_identity", lambda pid: expected if pid == 4321 else None)
    monkeypatch.setattr(process_utils.os, "kill", lambda pid, sig: pid_signals.append((pid, sig)))
    monkeypatch.setattr(process_utils.signal, "SIGKILL", 9, raising=False)

    assert process_utils.terminate_tree(
        4321,
        process_group=7777,
        expected_identity=expected,
        grace_seconds=0.1,
        process_handle=_ProcessHandle(4321),
    ) is False
    assert pid_signals == []


def test_terminate_tree_stops_when_group_liveness_is_unverifiable(monkeypatch):
    calls = []
    pid_checks = []
    expected = {"pid": 4321, "creation_identity": 1234}

    def killpg(group_id, sig):
        calls.append((group_id, sig))
        if sig == 0:
            raise OSError("group state unavailable")

    monkeypatch.setattr(process_utils.os, "name", "posix")
    monkeypatch.setattr(process_utils.os, "killpg", killpg, raising=False)
    monkeypatch.setattr(process_utils.os, "getpgid", lambda pid: 7777, raising=False)
    monkeypatch.setattr(process_utils, "process_identity", lambda pid: expected if pid == 4321 else None)
    monkeypatch.setattr(process_utils.os, "kill", lambda pid, sig: calls.append((pid, sig)))
    monkeypatch.setattr(process_utils, "pid_alive", lambda pid: pid_checks.append(pid) or True)
    monkeypatch.setattr(process_utils.signal, "SIGKILL", 9, raising=False)
    ticks = iter([0.0, 0.0, 1.0])
    monkeypatch.setattr(process_utils.time, "monotonic", lambda: next(ticks, 10.0))
    monkeypatch.setattr(process_utils.time, "sleep", lambda seconds: None)

    assert process_utils.terminate_tree(
        4321,
        process_group=7777,
        expected_identity=expected,
        grace_seconds=0.1,
        process_handle=_ProcessHandle(4321),
    ) is False
    assert calls == [(7777, process_utils.signal.SIGTERM), (7777, 0)]
    assert pid_checks == []


def test_terminate_tree_does_not_escalate_when_group_liveness_returns_eperm(monkeypatch):
    calls = []
    pid_checks = []
    expected = {"pid": 4321, "creation_identity": 1234}

    def killpg(group_id, sig):
        calls.append((group_id, sig))
        if sig == 0:
            raise PermissionError("operation not permitted")

    monkeypatch.setattr(process_utils.os, "name", "posix")
    monkeypatch.setattr(process_utils.os, "killpg", killpg, raising=False)
    monkeypatch.setattr(process_utils.os, "getpgid", lambda pid: 7777, raising=False)
    monkeypatch.setattr(process_utils, "process_identity", lambda pid: expected if pid == 4321 else None)
    monkeypatch.setattr(process_utils.os, "kill", lambda pid, sig: calls.append((pid, sig)))
    monkeypatch.setattr(process_utils, "pid_alive", lambda pid: pid_checks.append(pid) or True)
    monkeypatch.setattr(process_utils.signal, "SIGKILL", 9, raising=False)
    ticks = iter([0.0, 0.0, 1.0])
    monkeypatch.setattr(process_utils.time, "monotonic", lambda: next(ticks, 10.0))
    monkeypatch.setattr(process_utils.time, "sleep", lambda seconds: None)

    assert process_utils.terminate_tree(
        4321,
        process_group=7777,
        expected_identity=expected,
        grace_seconds=0.1,
        process_handle=_ProcessHandle(4321),
    ) is False
    assert calls == [(7777, process_utils.signal.SIGTERM), (7777, 0)]
    assert pid_checks == []


def test_run_hidden_bounds_drain_when_descendant_keeps_pipes_open(monkeypatch):
    process = _FakeProcess([subprocess.TimeoutExpired(["tool"], 0.01)])
    release_reader = threading.Event()
    reader_closed = threading.Event()

    class HeldPipe(io.BytesIO):
        def read1(self, size=-1):
            if not release_reader.wait(5):
                raise AssertionError("caller did not return before the pipe was released")
            return b""

        def close(self):
            super().close()
            reader_closed.set()

    def terminate(pid, **kwargs):
        assert pid == process.pid
        process.returncode = -9
        return True

    process.stdout.close()
    process.stdout = HeldPipe()
    monkeypatch.setattr(process_utils.os, "name", "posix")
    monkeypatch.setattr(process_utils.subprocess, "Popen", lambda *a, **k: process)
    monkeypatch.setattr(process_utils, "terminate_tree", terminate)

    try:
        with pytest.raises(subprocess.TimeoutExpired):
            process_utils.run_hidden(["tool"], capture_output=True, timeout=0.01)
        assert not reader_closed.is_set()
        assert process.wait_timeouts and all(t is not None and t <= 1.0 for t in process.wait_timeouts)
    finally:
        release_reader.set()
        assert reader_closed.wait(2)
    assert process.stdout.closed
    assert process.stderr.closed


def test_run_hidden_cancellation_terminates_process_tree(monkeypatch):
    process = _FakeProcess([KeyboardInterrupt()])
    calls = []
    monkeypatch.setattr(process_utils.os, "name", "posix")
    monkeypatch.setattr(process_utils.subprocess, "Popen", lambda *a, **k: process)
    monkeypatch.setattr(
        process_utils,
        "terminate_tree",
        lambda pid, **_kwargs: calls.append(pid) or True,
    )

    with pytest.raises(KeyboardInterrupt):
        process_utils.run_hidden(["tool"], capture_output=True)

    assert calls == [4321]
    assert process.wait_timeouts


def test_run_hidden_uses_hidden_windows_process_group(monkeypatch):
    class StartupInfo:
        dwFlags = 0
        wShowWindow = 1

    process = _FakeProcess([(b"ok", None)])
    process._handle = 1234
    process._thread = 5678
    spawned = {}
    monkeypatch.setattr(process_utils.os, "name", "nt")
    monkeypatch.setattr(process_utils.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(process_utils.subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200, raising=False)
    monkeypatch.setattr(process_utils.subprocess, "STARTF_USESHOWWINDOW", 1, raising=False)
    monkeypatch.setattr(process_utils.subprocess, "STARTUPINFO", StartupInfo, raising=False)
    monkeypatch.setattr(process_utils, "create_job_object_kill_on_close", lambda: 77)
    monkeypatch.setattr(process_utils, "assign_process_to_job", lambda job, handle: True)
    monkeypatch.setattr(process_utils, "_resume_suspended_process", lambda child: True)
    monkeypatch.setattr(process_utils, "close_job_object", lambda job: True)

    def popen(*args, **kwargs):
        spawned.update(kwargs)
        return process

    monkeypatch.setattr(process_utils.subprocess, "Popen", popen)
    result = process_utils.run_hidden(["tool"], capture_output=True)

    assert spawned["creationflags"] == 0x08000204
    assert spawned["startupinfo"].wShowWindow == 0
    assert result.stdout == b"ok"
    assert result.returncode == 0


def test_run_hidden_preserves_explicit_posix_start_new_session(monkeypatch):
    process = _FakeProcess([(None, None)])
    spawned = {}

    def popen(*args, **kwargs):
        spawned.update(kwargs)
        return process

    monkeypatch.setattr(process_utils.os, "name", "posix")
    monkeypatch.setattr(process_utils.subprocess, "Popen", popen)
    process_utils.run_hidden(["tool"], start_new_session=False)

    assert spawned["start_new_session"] is False


def test_run_hidden_preserves_explicit_posix_process_group(monkeypatch):
    process = _FakeProcess([(None, None)])
    spawned = {}

    def popen(*args, **kwargs):
        spawned.update(kwargs)
        return process

    monkeypatch.setattr(process_utils.os, "name", "posix")
    monkeypatch.setattr(process_utils.subprocess, "Popen", popen)
    process_utils.run_hidden(["tool"], process_group=0)

    assert spawned["process_group"] == 0
    assert "start_new_session" not in spawned


def test_run_hidden_assigns_suspended_windows_process_to_job_before_resume(monkeypatch):
    _install_windows_startupinfo_double(monkeypatch)
    process = _FakeProcess([(None, None)])
    process._handle = 1234
    process._thread = 5678
    events = []

    def popen(*args, **kwargs):
        events.append(("popen", kwargs))
        return process

    monkeypatch.setattr(process_utils.os, "name", "nt")
    monkeypatch.setattr(process_utils.subprocess, "Popen", popen)
    monkeypatch.setattr(
        process_utils, "create_job_object_kill_on_close",
        lambda: events.append(("create_job",)) or 77,
    )
    monkeypatch.setattr(
        process_utils, "assign_process_to_job",
        lambda job, handle: events.append(("assign", job, handle)) or True,
    )
    monkeypatch.setattr(
        process_utils, "_resume_suspended_process",
        lambda child: events.append(("resume", child._thread)) or True,
        raising=False,
    )
    monkeypatch.setattr(
        process_utils, "close_job_object",
        lambda job: events.append(("close_job", job)) or True,
    )

    result = process_utils.run_hidden(["tool"])

    assert result.returncode == 0
    kinds = [event[0] for event in events]
    assert kinds.index("create_job") < kinds.index("popen") < kinds.index("assign")
    assert kinds.index("assign") < kinds.index("resume") < kinds.index("close_job")
    assert ("assign", 77, process.pid) in events
    popen_kwargs = next(event[1] for event in events if event[0] == "popen")
    assert popen_kwargs["creationflags"] & 0x00000004  # CREATE_SUSPENDED
    assert popen_kwargs["startupinfo"].dwFlags & 1  # STARTF_USESHOWWINDOW
    assert popen_kwargs["startupinfo"].wShowWindow == 0  # SW_HIDE


def test_run_hidden_retries_job_cleanup_after_transient_close_failures(monkeypatch):
    process = _FakeProcess([(None, None), (None, None)])
    process._handle = 1234
    process._thread = 5678
    process.poll = lambda: 0
    close_results = iter([False, False, True])
    close_calls = []

    monkeypatch.setattr(process_utils.os, "name", "nt")
    monkeypatch.setattr(process_utils, "hidden_run_kwargs", lambda **kwargs: {})
    monkeypatch.setattr(process_utils, "windows_creationflags", lambda **kwargs: 0)
    monkeypatch.setattr(process_utils.subprocess, "Popen", lambda *a, **k: process)
    monkeypatch.setattr(process_utils, "create_job_object_kill_on_close", lambda: 77)
    monkeypatch.setattr(process_utils, "assign_process_to_job", lambda job, handle: True)
    monkeypatch.setattr(process_utils, "_resume_suspended_process", lambda child: True)
    monkeypatch.setattr(process_utils, "terminate_tree", lambda pid, **kwargs: True)
    monkeypatch.setattr(
        process_utils,
        "close_job_object",
        lambda job: close_calls.append(job) or next(close_results),
    )
    monkeypatch.setattr(process_utils, "terminate_job_object", lambda job: False)

    result = process_utils.run_hidden(["tool"])

    assert result.returncode == 0
    assert close_calls == [77, 77, 77]


def _windows_pid_running(pid):
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return False
    try:
        return kernel32.WaitForSingleObject(handle, 0) == 0x00000102  # WAIT_TIMEOUT
    finally:
        kernel32.CloseHandle(handle)


def _wait_windows_pid_exit(pid, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _windows_pid_running(pid):
            return True
        time.sleep(0.05)
    return not _windows_pid_running(pid)


def _kill_windows_pid(pid):
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.TerminateProcess.restype = wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.OpenProcess(0x0001 | 0x00100000, False, pid)  # TERMINATE | SYNCHRONIZE
    if not handle:
        return
    try:
        kernel32.TerminateProcess(handle, 1)
        kernel32.WaitForSingleObject(handle, 2000)
    finally:
        kernel32.CloseHandle(handle)


@pytest.mark.skipif(os.name != "nt", reason="requires Windows Job Objects")
def test_run_hidden_timeout_kills_real_windows_descendant_after_root_exit(tmp_path):
    pid_file = tmp_path / "grandchild.pid"
    grandchild = (
        "import os,signal,sys,time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "if hasattr(signal, 'SIGBREAK'): signal.signal(signal.SIGBREAK, signal.SIG_IGN)\n"
        "open(sys.argv[1], 'w').write(str(os.getpid()))\n"
        "time.sleep(12)\n"
    )
    parent = "\n".join(
        [
            "import os,subprocess,sys,time",
            "subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2]])",
            "deadline=time.monotonic()+5",
            "while not os.path.exists(sys.argv[2]) and time.monotonic()<deadline:",
            "    time.sleep(.02)",
        ]
    )
    grandchild_pid = None
    try:
        started = time.monotonic()
        with pytest.raises(subprocess.TimeoutExpired):
            process_utils.run_hidden(
                [sys.executable, "-c", parent, grandchild, str(pid_file)],
                capture_output=True,
                timeout=2.0,
            )
        elapsed = time.monotonic() - started
        assert elapsed < 8.0, f"timeout cleanup exceeded bound: {elapsed:.2f}s"
        assert pid_file.exists(), "grandchild did not start"
        grandchild_pid = int(pid_file.read_text())
        assert _wait_windows_pid_exit(grandchild_pid, timeout=1.0), "grandchild survived cleanup"
    finally:
        if pid_file.exists():
            grandchild_pid = int(pid_file.read_text())
        if grandchild_pid is not None:
            _kill_windows_pid(grandchild_pid)


def test_run_hidden_streams_large_stdout_to_consumer_with_bounded_capture():
    payload_size = 5 * 1024 * 1024
    chunks = []
    code = "import sys; sys.stdout.buffer.write(b'x' * (5 * 1024 * 1024))"

    result = process_utils.run_hidden(
        [sys.executable, "-c", code],
        capture_output=True,
        max_output_bytes=1024,
        stdout_consumer=chunks.append,
    )

    assert result.returncode == 0
    assert result.stdout_truncated is True
    assert len(result.stdout) <= 1024
    assert sum(len(chunk) for chunk in chunks) == payload_size


def test_windows_terminate_tree_refuses_unowned_numeric_pid(monkeypatch):
    calls = []
    monkeypatch.setattr(process_utils.os, "name", "nt")
    monkeypatch.setattr(process_utils.os, "kill", lambda *args: calls.append(("kill", args)))
    monkeypatch.setattr(
        process_utils.subprocess,
        "run",
        lambda *args, **kwargs: calls.append(("run", args, kwargs)),
    )

    assert process_utils.terminate_tree(4321) is False
    assert calls == []


def test_windows_terminate_tree_uses_owned_handle_without_taskkill(monkeypatch):
    calls = []

    class OwnedProcess:
        pid = 4321
        returncode = None
        _local_ai_job_handle = None

        def poll(self):
            return self.returncode

        def kill(self):
            calls.append("handle.kill")
            self.returncode = 1

        def wait(self, timeout=None):
            calls.append(("handle.wait", timeout))
            return self.returncode

    process = OwnedProcess()
    monkeypatch.setattr(process_utils.os, "name", "nt")
    monkeypatch.setattr(process_utils.os, "kill", lambda *args: calls.append(("kill", args)))
    monkeypatch.setattr(
        process_utils.subprocess,
        "run",
        lambda *args, **kwargs: calls.append(("run", args, kwargs)),
    )

    assert process_utils.terminate_tree(4321, process_handle=process) is False
    assert calls[0] == "handle.kill"
    assert calls[1][0] == "handle.wait"
    assert not any(isinstance(call, tuple) and call[0] in {"kill", "run"} for call in calls)


def test_windows_managed_process_uses_ctrl_break_before_owned_job_fallback(monkeypatch):
    calls = []

    class OwnedProcess:
        pid = 4321
        returncode = None
        _local_ai_job_handle = "job"
        _local_ai_share_console = True

        def poll(self):
            return self.returncode

        def send_signal(self, sig):
            calls.append(("signal", sig))
            self.returncode = 0

        def wait(self, timeout=None):
            calls.append(("wait", timeout))
            return self.returncode

    process = OwnedProcess()
    monkeypatch.setattr(process_utils.os, "name", "nt")
    monkeypatch.setattr(process_utils.signal, "CTRL_BREAK_EVENT", 1, raising=False)
    monkeypatch.setattr(process_utils, "close_job_object", lambda job: calls.append(("close", job)) or True)

    assert process_utils.terminate_tree(4321, process_handle=process, grace_seconds=0.25) is True
    assert calls == [("signal", 1), ("wait", 0.25), ("close", "job")]
    assert process._local_ai_job_handle is None


def test_windows_console_sharing_is_opt_in(monkeypatch):
    monkeypatch.setattr(process_utils.os, "name", "nt")
    monkeypatch.setattr(process_utils.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(process_utils.subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200, raising=False)

    hidden = process_utils.windows_creationflags(new_group=True)
    shared = process_utils.windows_creationflags(new_group=True, share_console=True)

    assert hidden & 0x08000000
    assert shared & 0x00000200
    assert not shared & 0x08000000


def test_popen_managed_assigns_job_before_resuming_windows_process(monkeypatch):
    _install_windows_startupinfo_double(monkeypatch)
    events = []

    class OwnedProcess:
        pid = 4321

        def kill(self):
            events.append("kill")

        def wait(self, timeout=None):
            events.append("wait")

    process = OwnedProcess()

    def fake_popen(argv, **kwargs):
        events.append(("popen", argv, kwargs.get("creationflags", 0), kwargs))
        return process

    monkeypatch.setattr(process_utils.os, "name", "nt")
    monkeypatch.setattr(process_utils, "create_job_object_kill_on_close", lambda: "job")
    monkeypatch.setattr(
        process_utils,
        "assign_process_to_job",
        lambda job, pid: events.append(("assign", job, pid)) or True,
    )
    monkeypatch.setattr(
        process_utils,
        "_resume_suspended_process",
        lambda proc: events.append(("resume", proc)) or True,
    )
    monkeypatch.setattr(
        process_utils,
        "close_job_object",
        lambda job: events.append(("close", job)) or True,
    )
    monkeypatch.setattr(process_utils.subprocess, "Popen", fake_popen)

    result = process_utils.popen_managed(["worker"])

    assert result is process
    assert result._local_ai_job_handle == "job"
    assert events[1] == ("assign", "job", process.pid)
    assert events[2] == ("resume", process)
    assert events[0][0] == "popen"
    assert events[0][2] & 0x00000004
    assert events[0][3]["startupinfo"].dwFlags & 1
    assert events[0][3]["startupinfo"].wShowWindow == 0
    finalizer = result._local_ai_job_finalizer
    assert process_utils._release_process_job(result) is True
    assert result._local_ai_job_handle is None
    assert finalizer.alive is False


def test_popen_managed_records_posix_process_group(monkeypatch):
    class OwnedProcess:
        pid = 4321

    process = OwnedProcess()
    spawned = {}
    monkeypatch.setattr(process_utils.os, "name", "posix")
    monkeypatch.setattr(process_utils, "process_identity", lambda _pid: {"pid": 4321, "start": 7})

    def fake_popen(argv, **kwargs):
        spawned.update(kwargs)
        return process

    monkeypatch.setattr(process_utils.subprocess, "Popen", fake_popen)

    result = process_utils.popen_managed(["worker"])

    assert result is process
    assert spawned["start_new_session"] is True
    assert result._local_ai_process_group == result.pid
    assert result._local_ai_process_identity == {"pid": 4321, "start": 7}


def test_terminate_tree_infers_group_and_identity_from_managed_handle(monkeypatch):
    calls = []

    class OwnedProcess:
        pid = 4321
        returncode = None
        _waitpid_lock = process_utils.threading.Lock()
        _local_ai_process_group = 4321
        _local_ai_process_identity = {"pid": 4321, "start": 7}

    monkeypatch.setattr(process_utils.os, "name", "posix")
    monkeypatch.setattr(
        process_utils,
        "_terminate_tree_unlocked",
        lambda pid, **kwargs: calls.append((pid, kwargs)) or True,
    )

    assert process_utils.terminate_tree(4321, process_handle=OwnedProcess()) is True
    assert calls[0][1]["process_group"] == 4321
    assert calls[0][1]["expected_identity"] == {"pid": 4321, "start": 7}


class _ApiFunction:
    def __init__(self, callback):
        self.callback = callback
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        return self.callback(*args)


def _job_keeper_kernel(*, live=True, member=True, duplicate=True):
    from ctypes import wintypes

    calls = []

    def is_in_job(process_handle, job_handle, result):
        calls.append(("is_in_job", process_handle, job_handle))
        process_utils.ctypes.cast(result, process_utils.ctypes.POINTER(wintypes.BOOL))[0] = member
        return 1

    def duplicate_handle(source_process, source_handle, target_process, target_handle,
                  desired_access, inherit, options):
        calls.append((
            "duplicate", source_process, source_handle, target_process,
            desired_access, inherit, options,
        ))
        if duplicate:
            process_utils.ctypes.cast(
                target_handle, process_utils.ctypes.POINTER(wintypes.HANDLE)
            )[0] = 222
        return int(duplicate)

    class Kernel32:
        GetCurrentProcess = _ApiFunction(lambda: 99)
        WaitForSingleObject = _ApiFunction(
            lambda handle, timeout: calls.append(("wait", handle, timeout))
            or (0x00000102 if live else 0)
        )
        IsProcessInJob = _ApiFunction(is_in_job)
        DuplicateHandle = _ApiFunction(duplicate_handle)

    return Kernel32(), calls


def _managed_job_process():
    class Process:
        pid = 4321
        _handle = 111
        _local_ai_job_handle = 77

    return Process()


def test_retain_process_job_in_child_duplicates_synchronize_keeper_from_retained_handles(monkeypatch):
    monkeypatch.setattr(process_utils.os, "name", "nt")
    kernel32, calls = _job_keeper_kernel()
    monkeypatch.setattr(process_utils, "_job_kernel32", lambda: kernel32)
    process = _managed_job_process()

    assert process_utils.retain_process_job_in_child(process) is True
    assert process._local_ai_job_keeper_remote_handle == 222
    assert calls == [
        ("wait", 111, 0),
        ("is_in_job", 111, 77),
        ("duplicate", 99, 77, 111, 0x00100000, False, 0),
    ]


def test_retain_process_job_in_child_is_idempotent(monkeypatch):
    monkeypatch.setattr(process_utils.os, "name", "nt")
    kernel32, calls = _job_keeper_kernel()
    monkeypatch.setattr(process_utils, "_job_kernel32", lambda: kernel32)
    process = _managed_job_process()

    assert process_utils.retain_process_job_in_child(process) is True
    assert process_utils.retain_process_job_in_child(process) is True
    assert [call[0] for call in calls].count("duplicate") == 1


def test_job_kernel_loader_types_keeper_winapi(monkeypatch):
    from ctypes import wintypes

    class Kernel32:
        CreateJobObjectW = _ApiFunction(lambda *_args: 1)
        SetInformationJobObject = _ApiFunction(lambda *_args: 1)
        OpenProcess = _ApiFunction(lambda *_args: 1)
        AssignProcessToJobObject = _ApiFunction(lambda *_args: 1)
        TerminateJobObject = _ApiFunction(lambda *_args: 1)
        GetCurrentProcess = _ApiFunction(lambda: 1)
        WaitForSingleObject = _ApiFunction(lambda *_args: 0x102)
        IsProcessInJob = _ApiFunction(lambda *_args: 1)
        DuplicateHandle = _ApiFunction(lambda *_args: 1)
        ResumeThread = _ApiFunction(lambda *_args: 1)
        CloseHandle = _ApiFunction(lambda *_args: 1)

    kernel32 = Kernel32()
    monkeypatch.setattr(process_utils.ctypes, "windll", type("WinDll", (), {"kernel32": kernel32})(), raising=False)

    assert process_utils._job_kernel32() is kernel32
    assert kernel32.WaitForSingleObject.argtypes == [wintypes.HANDLE, wintypes.DWORD]
    assert kernel32.IsProcessInJob.argtypes == [
        wintypes.HANDLE, wintypes.HANDLE, process_utils.ctypes.POINTER(wintypes.BOOL),
    ]
    assert kernel32.DuplicateHandle.argtypes == [
        wintypes.HANDLE, wintypes.HANDLE, wintypes.HANDLE,
        process_utils.ctypes.POINTER(wintypes.HANDLE), wintypes.DWORD, wintypes.BOOL, wintypes.DWORD,
    ]


@pytest.mark.parametrize(
    ("case", "live", "member", "duplicate"),
    [
        ("missing-process", True, True, True),
        ("missing-job", True, True, True),
        ("closed-job", True, True, True),
        ("closed-process", True, True, True),
        ("invalid-process", True, True, True),
        ("invalid-job", True, True, True),
        ("exited", False, True, True),
        ("not-in-job", True, False, True),
        ("duplicate-failed", True, True, False),
    ],
)
def test_retain_process_job_in_child_fails_closed_without_signalling(
    monkeypatch, case, live, member, duplicate,
):
    monkeypatch.setattr(process_utils.os, "name", "nt")
    kernel32, calls = _job_keeper_kernel(live=live, member=member, duplicate=duplicate)
    monkeypatch.setattr(process_utils, "_job_kernel32", lambda: kernel32)
    process = _managed_job_process()
    if case == "missing-process":
        process._handle = None
    elif case == "missing-job":
        process._local_ai_job_handle = None
    elif case == "closed-job":
        class ClosedHandle:
            closed = True

            def __int__(self):
                return 77

        process._local_ai_job_handle = ClosedHandle()
    elif case == "closed-process":
        class ClosedHandle:
            closed = True

            def __int__(self):
                return 111

        process._handle = ClosedHandle()
    elif case == "invalid-process":
        process._handle = 0
    elif case == "invalid-job":
        process._local_ai_job_handle = 0

    assert process_utils.retain_process_job_in_child(process) is False
    assert not hasattr(process, "_local_ai_job_keeper_remote_handle")
    if case in {
        "missing-process", "missing-job", "closed-job", "closed-process",
        "invalid-process", "invalid-job",
    }:
        assert calls == []
    if case == "exited":
        assert [call[0] for call in calls] == ["wait"]
    if case == "not-in-job":
        assert [call[0] for call in calls] == ["wait", "is_in_job"]
    if case == "duplicate-failed":
        assert [call[0] for call in calls] == ["wait", "is_in_job", "duplicate"]


def test_terminate_tree_explicitly_terminates_job_when_child_holds_keeper(monkeypatch):
    events = []
    process = _managed_job_process()
    process._local_ai_job_keeper_remote_handle = 222
    monkeypatch.setattr(process_utils.os, "name", "nt")
    monkeypatch.setattr(
        process_utils, "terminate_job_object",
        lambda job: events.append(("terminate", job)) or True,
    )
    monkeypatch.setattr(
        process_utils, "wait_job_object_empty",
        lambda job, **kwargs: events.append(("wait_empty", job, kwargs)) or True,
    )
    monkeypatch.setattr(
        process_utils, "close_job_object",
        lambda job: events.append(("close", job)) or True,
    )

    assert process_utils.terminate_tree(process.pid, process_handle=process) is True
    assert events[0] == ("terminate", 77)
    assert events[1] == ("wait_empty", 77, {"timeout_ms": 2500})
    assert events[2] == ("close", 77)
    assert process._local_ai_job_handle is None


@pytest.mark.parametrize("terminated,empty", [(False, True), (True, False)])
def test_keeper_cleanup_retains_job_when_tree_exit_is_unconfirmed(monkeypatch, terminated, empty):
    process = _managed_job_process()
    process._local_ai_job_keeper_remote_handle = 222
    monkeypatch.setattr(process_utils.os, "name", "nt")
    monkeypatch.setattr(process_utils, "terminate_job_object", lambda _job: terminated)
    monkeypatch.setattr(process_utils, "wait_job_object_empty", lambda _job, **_kwargs: empty)
    monkeypatch.setattr(process_utils, "close_job_object", lambda _job: pytest.fail("unconfirmed tree handle must remain owned"))
    assert process_utils.terminate_tree(process.pid, process_handle=process) is False
    assert process._local_ai_job_handle == 77
