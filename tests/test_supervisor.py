from __future__ import annotations

import io
import json
import threading
from types import SimpleNamespace

from local_ai_hub.supervisor import Supervisor
import local_ai_hub.supervisor as supervisor_module


def test_mixed_cuda_worker_is_single_owned_and_stops_cooperatively():
    supervisor = Supervisor.__new__(Supervisor)
    supervisor.config = {"llama_cpp": {"managed_with_ollama": True}}
    supervisor.stopping = False
    supervisor._stop_event = threading.Event()
    supervisor._mixed_cuda_worker = None
    entered = threading.Event()
    calls = []

    def ensure_running(*, should_stop):
        calls.append("start")
        entered.set()
        supervisor._stop_event.wait(2)
        assert should_stop()
        return False

    owner = SimpleNamespace(ensure_running=ensure_running, _managed_process=object())
    def stop():
        calls.append("stop")
        owner._managed_process = None
        return True
    owner.stop = stop
    supervisor.runtime = SimpleNamespace(llama_cpp_managed=owner)
    supervisor.log = lambda _message: None
    supervisor._start_mixed_cuda()
    assert entered.wait(2)
    supervisor._start_mixed_cuda()
    supervisor._stop_mixed_cuda()
    assert calls == ["start", "stop"]
    assert not supervisor._mixed_cuda_worker.is_alive()


def test_mixed_cuda_shutdown_never_stops_unowned_process():
    supervisor = Supervisor.__new__(Supervisor)
    supervisor.config = {"llama_cpp": {"managed_with_ollama": True}}
    supervisor.stopping = False
    supervisor._stop_event = threading.Event()
    supervisor._mixed_cuda_worker = None
    calls = []
    owner = SimpleNamespace(ensure_running=lambda **_kw: True, stop=lambda: calls.append("stop"), _managed_process=None)
    supervisor.runtime = SimpleNamespace(llama_cpp_managed=owner)
    supervisor.log = lambda _message: None
    supervisor._start_mixed_cuda()
    supervisor._mixed_cuda_worker.join(timeout=2)
    supervisor._stop_mixed_cuda()
    assert calls == []


def test_mixed_cuda_false_start_result_is_logged_once():
    supervisor = Supervisor.__new__(Supervisor)
    supervisor.config = {"llama_cpp": {"managed_with_ollama": True}}
    supervisor.stopping = False
    supervisor._stop_event = threading.Event()
    supervisor._mixed_cuda_worker = None
    messages = []
    owner = SimpleNamespace(
        ensure_running=lambda **_kw: False,
        _managed_process=None,
        _last_error="port bind failed",
    )
    supervisor.runtime = SimpleNamespace(llama_cpp_managed=owner)
    supervisor.log = messages.append

    supervisor._start_mixed_cuda()
    supervisor._mixed_cuda_worker.join(timeout=2)
    supervisor._start_mixed_cuda()
    supervisor._mixed_cuda_worker.join(timeout=2)

    assert messages == ["managed CUDA startup incomplete: port bind failed"]


def test_mixed_cuda_delayed_worker_releases_owned_process_after_shutdown():
    supervisor = Supervisor.__new__(Supervisor)
    supervisor.config = {"llama_cpp": {"managed_with_ollama": True}}
    supervisor.stopping = False
    supervisor._stop_event = threading.Event()
    supervisor._mixed_cuda_worker = None
    entered, release = threading.Event(), threading.Event()
    calls = []
    owner = SimpleNamespace(_managed_process=None)

    def ensure_running(*, should_stop):
        entered.set()
        release.wait(2)
        owner._managed_process = object()
        return True

    def stop():
        calls.append("stop")
        owner._managed_process = None
        return True

    owner.ensure_running, owner.stop = ensure_running, stop
    supervisor.runtime = SimpleNamespace(llama_cpp_managed=owner)
    supervisor.log = lambda _message: None
    supervisor._start_mixed_cuda()
    assert entered.wait(2)
    worker = supervisor._mixed_cuda_worker
    original_join = worker.join
    worker.join = lambda timeout=None: None
    supervisor._stop_mixed_cuda()
    release.set()
    original_join(timeout=2)
    assert calls == ["stop"]


def test_supervisor_exposes_sanitized_state_migration_failure(tmp_path, monkeypatch):
    instance = Supervisor.__new__(Supervisor)
    instance.state_dir = tmp_path
    instance.status_path = tmp_path / "supervisor.status.json"
    instance.owner_path = tmp_path / "supervisor.owner.json"
    instance.pid_path = tmp_path / "supervisor.pid"
    instance.hub_pid_path = tmp_path / "hub.pid"
    instance.hub_owner_path = tmp_path / "hub.owner.json"
    instance._log_lock = threading.Lock()
    instance.child = None
    instance.child_owner = None
    instance.started_at = 1.0
    instance.restarts = 3
    instance.hub_ready = lambda: False
    instance._read_owner = lambda _path: None
    instance._remove_stale_owner = lambda *_args: None
    monkeypatch.setattr(supervisor_module, "process_owner_record", lambda *_args: None)

    instance._drain_hub_stderr(
        io.BytesIO(
            b"RuntimeError: State version mismatch (found=11, target=13, "
            b"unexpected=['C:\\\\private\\\\task.json'])\n"
        ),
        123,
    )
    instance.write_status("degraded", "hub failed health check")

    status = json.loads(instance.status_path.read_text(encoding="utf-8"))
    assert status["startup_diagnostic"] == {
        "code": "state_version_mismatch",
        "found": 11,
        "target": 13,
    }
    assert "private" not in json.dumps(status).lower()
