import io
import subprocess
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from local_ai_hub import process_utils


def test_reaper_retains_exited_leader_until_owned_job_released(monkeypatch):
    targets = []
    child = SimpleNamespace(poll=lambda: 0, wait=lambda: 0, _local_ai_job_handle=object())

    class QueuedThread:
        def __init__(self, *, target, **_kwargs):
            self.target = target

        def start(self):
            targets.append(self.target)

    def release_job(process):
        if release_job.calls:
            process._local_ai_job_handle = None
            return True
        release_job.calls += 1
        return False

    release_job.calls = 0
    monkeypatch.setattr(process_utils, "threading", SimpleNamespace(Thread=QueuedThread))
    monkeypatch.setattr(process_utils, "_release_process_job", release_job)
    try:
        process_utils._reap_owned_process_when_exited(child)
        targets.pop(0)()
        assert process_utils._OWNED_REAP_PENDING[id(child)] is child
        process_utils._collect_finished_owned_processes()
        assert release_job.calls == 1
        assert process_utils._OWNED_REAP_PENDING[id(child)] is child
        targets.pop(0)()
        assert id(child) not in process_utils._OWNED_REAP_PENDING
    finally:
        child._local_ai_job_handle = None
        process_utils._collect_finished_owned_processes()


def test_managed_start_failure_releases_job_even_when_reaper_cannot_start(monkeypatch):
    state = {"finished": False}
    original = OSError("identity unavailable")
    released = Mock(return_value=True)

    def wait(timeout=None):
        raise subprocess.TimeoutExpired(["owned-tool"], timeout)

    child = SimpleNamespace(pid=123, kill=lambda: None, wait=wait,
                            poll=lambda: -1 if state["finished"] else None)

    def fail_identity(_pid):
        raise original

    def fail_start(_thread):
        raise RuntimeError("thread limit")

    monkeypatch.setattr(process_utils, "os", SimpleNamespace(name="posix"))
    monkeypatch.setattr(process_utils, "hidden_run_kwargs", lambda **kwargs: {})
    monkeypatch.setattr(process_utils.subprocess, "Popen", lambda *args, **kwargs: child)
    monkeypatch.setattr(process_utils, "process_identity", fail_identity)
    monkeypatch.setattr(process_utils, "_release_process_job", released)
    monkeypatch.setattr(threading.Thread, "start", fail_start)
    try:
        with pytest.raises(OSError) as exc:
            process_utils.popen_managed(["owned-tool"])
        assert exc.value is original
        assert exc.value.cleanup_unconfirmed
        assert exc.value.cleanup_process is child
        assert process_utils._OWNED_REAP_PENDING[id(child)] is child
        released.assert_called_once_with(child)
    finally:
        state["finished"] = True
        process_utils._collect_finished_owned_processes()


def test_reaper_start_failure_preserves_original_error_and_ownership(monkeypatch):
    state = {"finished": False}
    child = SimpleNamespace(pid=123, stdin=None, stdout=None, stderr=None,
                            poll=lambda: -1 if state["finished"] else None)

    def fail_start(_thread):
        raise RuntimeError("thread limit")

    monkeypatch.setattr(threading.Thread, "start", fail_start)
    monkeypatch.setattr(process_utils, "popen_managed", lambda *args, **kwargs: child)
    monkeypatch.setattr(process_utils, "_request_tree_cleanup", lambda *args: False)
    try:
        with pytest.raises(subprocess.TimeoutExpired) as exc:
            process_utils.run_hidden(["owned-tool"], timeout=0)
        assert exc.value.cleanup_unconfirmed
        assert process_utils._OWNED_REAP_PENDING[id(child)] is child
    finally:
        state["finished"] = True
        process_utils._collect_finished_owned_processes()
    assert id(child) not in process_utils._OWNED_REAP_PENDING


def test_unconfirmed_cleanup_retains_owned_child_until_exit(monkeypatch):
    waiting, release, finished = threading.Event(), threading.Event(), threading.Event()

    def wait():
        waiting.set()
        release.wait(5)
        finished.set()
        return -1

    child = SimpleNamespace(pid=123, stdin=None, stdout=None, stderr=None,
                            poll=lambda: -1 if finished.is_set() else None, wait=wait)
    monkeypatch.setattr(process_utils, "popen_managed", lambda *args, **kwargs: child)
    monkeypatch.setattr(process_utils, "_request_tree_cleanup", lambda *args: False)
    try:
        with pytest.raises(subprocess.TimeoutExpired) as exc:
            process_utils.run_hidden(["owned-tool"], timeout=0)
        assert exc.value.cleanup_unconfirmed
        assert waiting.wait(2)
    finally:
        release.set()
        assert finished.wait(2)



@pytest.mark.parametrize("timed_out", [False, True])
def test_windows_run_hidden_wakes_on_process_and_pipe_completion(monkeypatch, timed_out):
    now = 0.0
    intervals = []
    process = SimpleNamespace(pid=123, returncode=None, stdout=object())
    process.poll = lambda: process.returncode

    def wait(timeout=None):
        nonlocal now
        if process.returncode is None:
            intervals.append(("process", timeout))
            if timed_out:
                now += timeout
                raise subprocess.TimeoutExpired(["tool"], timeout)
            now += 0.01
            process.returncode = 0
        return process.returncode

    process.wait = wait
    process._local_ai_job_handle = 1
    monkeypatch.setattr(process_utils, "_release_process_job", lambda child: True)
    reader = Mock()
    reader.is_alive.return_value = True

    def join(timeout):
        intervals.append(("reader", timeout))
        reader.is_alive.return_value = False

    reader.join.side_effect = join

    def cleanup(child, options):
        child.returncode = -1
        return True

    monkeypatch.setattr(process_utils, "os", SimpleNamespace(name="nt"))
    clock = SimpleNamespace(monotonic=lambda: now, sleep=lambda _: pytest.fail("unexpected fixed polling sleep"))
    monkeypatch.setattr(process_utils, "time", clock)
    monkeypatch.setattr(process_utils, "threading", SimpleNamespace(Thread=lambda **kwargs: reader, Lock=threading.Lock))
    monkeypatch.setattr(process_utils, "popen_managed", lambda *args, **kwargs: process)
    monkeypatch.setattr(process_utils, "_request_tree_cleanup", cleanup)

    if timed_out:
        with pytest.raises(subprocess.TimeoutExpired) as exc:
            process_utils.run_hidden(["tool"], timeout=0.15)
        assert exc.value.timeout == 0.15
        assert process.returncode == -1
        assert [kind for kind, _ in intervals] == ["process", "process", "reader"]
        assert [delay for _, delay in intervals[:2]] == pytest.approx([0.1, 0.05])
    else:
        assert process_utils.run_hidden(["tool"], timeout=0.05).returncode == 0
        assert [kind for kind, _ in intervals] == ["process", "reader"]
        assert [delay for _, delay in intervals] == pytest.approx([0.05, 0.04])


@pytest.mark.parametrize(
    ("cancel", "drains_on_cleanup", "expected"),
    [
        (False, False, subprocess.TimeoutExpired),
        (True, False, process_utils.ProcessCleanupUnverifiedError),
        (True, True, process_utils.ProcessCancelledError),
    ],
)
def test_windows_run_hidden_blocked_pipe_after_exit(monkeypatch, cancel, drains_on_cleanup, expected):
    now = 0.0
    intervals = []
    cancelled = threading.Event()
    child = Mock(pid=123, stdin=None, stderr=None, returncode=0, _local_ai_job_handle=1)
    child.poll.return_value = child.wait.return_value = 0
    reader = Mock()
    reader.is_alive.return_value = True
    cleanup = Mock(return_value=True)

    def join(timeout):
        nonlocal now
        if cleanup.called:
            assert 0 <= timeout <= process_utils._POST_TERMINATION_DRAIN_SECONDS
            reader.is_alive.return_value = not drains_on_cleanup
            return
        assert len(intervals) < 2, "missed cancellation or shared deadline"
        intervals.append(timeout)
        now += timeout
        if cancel:
            cancelled.set()

    reader.join.side_effect = join
    clock = SimpleNamespace(monotonic=lambda: now, sleep=lambda _: pytest.fail("unexpected fixed polling sleep"))
    monkeypatch.setattr(process_utils, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(process_utils, "time", clock)
    monkeypatch.setattr(process_utils, "threading", SimpleNamespace(Thread=lambda **kwargs: reader, Lock=threading.Lock))
    monkeypatch.setattr(process_utils, "popen_managed", lambda *args, **kwargs: child)
    monkeypatch.setattr(process_utils, "_request_tree_cleanup", cleanup)

    with pytest.raises(expected) as exc:
        process_utils.run_hidden(["tool"], timeout=0.15, cancel_event=cancelled, cancel_grace_seconds=0.25)

    assert intervals == pytest.approx([0.1] if cancel else [0.1, 0.05])
    cleanup.assert_called_once_with(child, {"grace_seconds": 0.25} if cancel else {})
    assert exc.value.output_capture_unconfirmed is (not drains_on_cleanup)
    child.stdout.close.assert_not_called()


def test_run_hidden_timeout_closes_drained_text_streams(monkeypatch):
    child = Mock(pid=123, stdin=None)
    child.stdout = io.TextIOWrapper(io.BytesIO(b"partial"))
    child.stderr = io.TextIOWrapper(io.BytesIO(b"error"))
    child.poll.return_value = None

    def cleanup(process, options):
        process.poll.return_value = -1
        return True

    monkeypatch.setattr(process_utils, "popen_managed", lambda *args, **kwargs: child)
    monkeypatch.setattr(process_utils, "_request_tree_cleanup", cleanup)
    with pytest.raises(subprocess.TimeoutExpired) as exc:
        process_utils.run_hidden(["tool"], timeout=0, capture_output=True, text=True)
    assert child.stdout.closed and child.stderr.closed
    assert exc.value.output == "partial"
    assert exc.value.stderr == "error"
    assert not exc.value.output_capture_unconfirmed
