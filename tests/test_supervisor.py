from __future__ import annotations

import io
import json
import threading
from types import SimpleNamespace

from local_ai_hub.supervisor import Supervisor
import local_ai_hub.supervisor as supervisor_module


def test_managed_llama_worker_is_single_owned_and_stops_cooperatively():
    supervisor = Supervisor.__new__(Supervisor)
    supervisor.config = {"llama_cpp": {"mode": "on", "managed_with_ollama": True}}
    supervisor.stopping = False
    supervisor._stop_event = threading.Event()
    supervisor._managed_llama_worker = None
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
    supervisor._start_managed_llama_cpp()
    assert entered.wait(2)
    supervisor._start_managed_llama_cpp()
    supervisor._stop_managed_llama_cpp()
    assert calls == ["start", "stop"]
    assert not supervisor._managed_llama_worker.is_alive()


def test_managed_llama_worker_does_not_require_ollama_mixed_mode():
    supervisor = Supervisor.__new__(Supervisor)
    supervisor.config = {"llama_cpp": {"mode": "on"}}
    supervisor.stopping = False
    supervisor._stop_event = threading.Event()
    supervisor._managed_llama_worker = None
    entered = threading.Event()

    def ensure_running(*, should_stop):
        entered.set()
        while not should_stop():
            supervisor._stop_event.wait(0.01)
        return False

    owner = SimpleNamespace(ensure_running=ensure_running, _managed_process=None)
    supervisor.runtime = SimpleNamespace(llama_cpp_managed=owner)
    supervisor.log = lambda _message: None

    supervisor._start_managed_llama_cpp()

    assert entered.wait(1)
    assert supervisor._managed_llama_worker.is_alive()
    supervisor._stop_managed_llama_cpp()
    assert not supervisor._managed_llama_worker.is_alive()


def test_managed_llama_shutdown_never_stops_unowned_process():
    supervisor = Supervisor.__new__(Supervisor)
    supervisor.config = {"llama_cpp": {"mode": "on", "managed_with_ollama": True}}
    supervisor.stopping = False
    supervisor._stop_event = threading.Event()
    supervisor._managed_llama_worker = None
    calls = []
    owner = SimpleNamespace(ensure_running=lambda **_kw: True, stop=lambda: calls.append("stop"), _managed_process=None)
    supervisor.runtime = SimpleNamespace(llama_cpp_managed=owner)
    supervisor.log = lambda _message: None
    supervisor._start_managed_llama_cpp()
    supervisor._managed_llama_worker.join(timeout=2)
    supervisor._stop_managed_llama_cpp()
    assert calls == []


def test_managed_llama_false_start_result_is_logged_once():
    supervisor = Supervisor.__new__(Supervisor)
    supervisor.config = {"llama_cpp": {"mode": "on", "managed_with_ollama": True}}
    supervisor.stopping = False
    supervisor._stop_event = threading.Event()
    supervisor._managed_llama_worker = None
    messages = []
    owner = SimpleNamespace(
        ensure_running=lambda **_kw: False,
        _managed_process=None,
        _last_error="port bind failed",
    )
    supervisor.runtime = SimpleNamespace(llama_cpp_managed=owner)
    supervisor.log = messages.append

    supervisor._start_managed_llama_cpp()
    supervisor._managed_llama_worker.join(timeout=2)
    supervisor._start_managed_llama_cpp()
    supervisor._managed_llama_worker.join(timeout=2)

    assert messages == ["managed llama.cpp startup incomplete: port bind failed"]


def test_managed_llama_delayed_worker_releases_owned_process_after_shutdown():
    supervisor = Supervisor.__new__(Supervisor)
    supervisor.config = {"llama_cpp": {"mode": "on", "managed_with_ollama": True}}
    supervisor.stopping = False
    supervisor._stop_event = threading.Event()
    supervisor._managed_llama_worker = None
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
    supervisor._start_managed_llama_cpp()
    assert entered.wait(2)
    worker = supervisor._managed_llama_worker
    original_join = worker.join
    worker.join = lambda timeout=None: None
    supervisor._stop_managed_llama_cpp()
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


def test_write_status_reuses_atomic_hub_owner_persistence(tmp_path, monkeypatch):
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
    instance.restarts = 0
    instance.hub_ready = lambda: True
    hub_owner = {"pid": 123}
    instance._read_owner = lambda _path: hub_owner
    instance._remove_stale_owner = lambda *_args: None
    messages = []
    instance.log = messages.append
    calls = []
    persist_hub_owner = instance._persist_hub_owner

    def record_persist(owner):
        calls.append(owner)
        return persist_hub_owner(owner)

    monkeypatch.setattr(instance, "_persist_hub_owner", record_persist)
    monkeypatch.setattr(supervisor_module, "process_owner_record", lambda *_args: None)
    monkeypatch.setattr(supervisor_module, "process_owner_state", lambda *_args: "owned")

    instance.write_status("running")

    assert calls == [hub_owner]
    assert instance.hub_pid_path.read_text(encoding="utf-8") == "123"

    monkeypatch.setattr(instance, "_persist_hub_owner", lambda _owner: False)
    instance.write_status("running")

    assert messages == ["hub owner marker persistence failed"]
    assert json.loads(instance.status_path.read_text(encoding="utf-8"))["hub_pid"] == 123


def test_lazy_native_supervisor_does_not_eagerly_start_router():
    supervisor = Supervisor.__new__(Supervisor)
    supervisor.config = {"ollama":{"enabled":False},"llama_cpp":{"mode":"on","backend":"cuda","lazy_load_models":True}}
    supervisor._start_managed_llama_cpp()  # No runtime instance or worker accessed.
