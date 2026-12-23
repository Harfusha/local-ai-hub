from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest


@pytest.mark.parametrize("path,starts", [
    ("/api/telemetry/tool-accounting", False),
    ("/api/telemetry/tool-accounting?fixture=1", False),
    ("/api/generate", True),
])
def test_private_accounting_does_not_autostart_but_foreground_requests_can(tmp_path, monkeypatch, path, starts):
    from urllib.error import URLError
    from local_ai_hub.client import HubClient
    config = tmp_path / "hub.toml"
    config.write_text("[local_ai_hub]\nconfig_schema_version=1\n[server]\nport=1\n", encoding="utf-8")
    client = HubClient(config_path=str(config), auto_start=True)
    calls, attempts = [], []
    def open_response(*args, **kwargs):
        calls.append(args)
        if len(calls) == 1:
            error = URLError("offline")
            error.request_not_sent = True
            raise error
        return b'{"success":true}'
    monkeypatch.setattr(client, "_open", open_response)
    monkeypatch.setattr(client, "ensure_server", lambda **kwargs: attempts.append(kwargs) or True)
    result = client.post(path, {"prompt": "fixture"}, timeout=0.25)
    assert result["success"] is starts
    assert len(attempts) == int(starts)
    assert len(calls) == 1 + int(starts)
    assert client.auto_start is True


def test_accounting_close_preserves_queued_clients_order_and_idempotency(monkeypatch):
    from local_ai_hub import mcp_server as module
    reporter = module._ProtocolAccountingReporter()
    monkeypatch.setattr(reporter, "_ensure_worker", lambda: None)
    sent = []
    monkeypatch.setattr(reporter, "_send", lambda events, client=None: sent.append((client, events)))
    first, second = object(), object()
    for client, event_id in ((first, "a"), (second, "b"), (first, "c")):
        monkeypatch.setattr(module, "CLIENT", client)
        reporter.record({"id": event_id})
    reporter.close()
    reporter.close()
    assert sent == [(first, [{"id": "a"}, {"id": "c"}]), (second, [{"id": "b"}])]
    assert reporter._queue.empty()


def test_accounting_close_stops_worker_and_rejects_late_records(monkeypatch):
    import threading
    from local_ai_hub import mcp_server as module

    reporter = module._ProtocolAccountingReporter()
    delivered = threading.Event()
    monkeypatch.setattr(reporter, "_send_batch", lambda batch: delivered.set())
    reporter.record({"id": "first"})
    assert delivered.wait(2)
    worker = reporter._thread
    reporter.close()
    assert worker is not None and not worker.is_alive()
    reporter.record({"id": "late"})
    assert reporter._queue.empty()


@pytest.mark.parametrize("operation", ["load", "release", "count", "registered"])
def test_cuda_lifecycle_lock_acquisition_is_bounded(monkeypatch, operation):
    import local_ai_hub.model_lifecycle as module
    calls = []
    class Lock:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def acquire(self, *, timeout):
            calls.append(timeout)
            return False
        def release(self):
            pytest.fail("unacquired lock must not be released")
    monkeypatch.setattr(module, "_CUDA_MODEL_LOCK", Lock())
    class Owner:
        pass
    owner = Owner()
    factory_calls = []
    with pytest.raises(TimeoutError):
        if operation == "load":
            module.load_model(owner, uses_cuda=True, factory=lambda: factory_calls.append(True))
        elif operation == "release":
            module.release_model(owner, used_cuda=True)
        elif operation == "count":
            module.active_cuda_model_count()
        else:
            module.is_cuda_model_registered(owner)
    assert calls and all(0 <= value <= 5 for value in calls)
    assert factory_calls == []


def test_telemetry_flush_does_not_equate_abandoned_records_with_durable_records():
    from local_ai_hub.telemetry import TelemetryStore
    store = object.__new__(TelemetryStore)
    store.enabled = True
    store._stats_lock = threading.Lock()
    store._stats = {"queued": 2, "processed": 2, "written": 1, "lost_after_acceptance": 1}
    assert store.flush(timeout=0.05) is False


def test_application_close_retries_failed_components_without_reclosing_completed_ones(monkeypatch):
    import local_ai_hub.app as module
    calls = {}
    def close(name, fail_once=False):
        def callback(*args, **kwargs):
            calls[name] = calls.get(name, 0) + 1
            if fail_once and calls[name] == 1:
                raise RuntimeError("controlled component failure")
        return callback
    app = object.__new__(module.LocalAIApp)
    app._close_lock = threading.Lock()
    app._closed = False
    app._shutdown = threading.Event()
    app._prewarm_thread = app._watchdog_thread = None
    app.services = SimpleNamespace(close_lint_daemons=close("lint"), close_context_warmup=close("warmup"))
    app._status_dependency_executor = SimpleNamespace(shutdown=close("status"))
    for name in ("recovery", "preprocessor", "external_tools", "work_orchestrator", "async_jobs", "background_gpu", "scheduler", "telemetry", "deterministic", "code_index"):
        setattr(app, name, SimpleNamespace(close=close(name, name == "preprocessor")))
    app.logger = SimpleNamespace(error=close("error_log"))
    monkeypatch.setattr(module, "shutdown_logging", close("logging"))
    app.close()
    app.close()
    assert calls["preprocessor"] == 2
    assert calls["scheduler"] == 1
    assert app.close_report["success"] is True


@pytest.mark.parametrize("timeout", [True, -1, float("inf"), float("nan"), "1", None])
def test_close_coordinator_rejects_invalid_timeout(timeout):
    from local_ai_hub.shutdown import CloseCoordinator

    calls = []
    coordinator = CloseCoordinator([("component", lambda: calls.append("closed"))])
    with pytest.raises(ValueError, match="finite and nonnegative"):
        coordinator.close(timeout)
    assert not calls


@pytest.mark.parametrize("failure", [{"success": False}, {"cleanup_unconfirmed": True}])
def test_close_coordinator_retries_incomplete_receipts_without_reclosing_completed(failure):
    from local_ai_hub.shutdown import CloseCoordinator

    calls = []
    outcomes = iter([failure, {"success": True}])

    def retryable():
        calls.append("retryable")
        return next(outcomes)

    coordinator = CloseCoordinator([("once", lambda: calls.append("once")), ("retryable", retryable)])
    report = coordinator.close(timeout=5)
    assert report["settled"] and not report["success"]
    assert report["failed"] == ["retryable"]
    assert coordinator.close(timeout=5)["success"]
    assert coordinator.close(timeout=0)["success"]
    assert calls == ["once", "retryable", "retryable"]


def test_close_coordinator_timeout_does_not_duplicate_or_terminate_callback():
    from local_ai_hub.shutdown import CloseCoordinator

    started = threading.Event()
    release = threading.Event()
    calls = []

    def close():
        calls.append("entered")
        started.set()
        if not release.wait(10):
            raise RuntimeError("fixture release deadline")

    coordinator = CloseCoordinator([("slow", close)])
    try:
        coordinator.close(timeout=0)
        assert started.wait(5)
        report = coordinator.close(timeout=0)
        assert report["timed_out"] and report["worker_running"]
        assert not report["settled"] and not report["success"]
        assert report["pending"] == ["slow"]
        assert calls == ["entered"]
    finally:
        release.set()
    assert coordinator.close(timeout=5)["success"]
    assert calls == ["entered"]


def test_close_coordinator_reentrant_callback_never_waits_on_itself():
    from local_ai_hub.shutdown import CloseCoordinator

    receipts = []
    coordinator = CloseCoordinator([("reentrant", lambda: receipts.append(coordinator.close(timeout=5)))])
    assert coordinator.close(timeout=5)["success"]
    assert len(receipts) == 1
    assert receipts[0]["worker_running"] and not receipts[0]["settled"]
