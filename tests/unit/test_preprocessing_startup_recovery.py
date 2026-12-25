from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import Mock

from local_ai_hub.background_gpu import IdleGPUWorker
from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime


def test_isolated_ready_listener_rechecks_same_owned_birth_once(tmp_path, monkeypatch):
    runtime = LlamaCppManagedRuntime({"server": {"state_dir": str(tmp_path)}})
    process = SimpleNamespace(pid=42, poll=lambda: None)
    identity = {"creation_identity": 991}
    lookup = Mock(side_effect=[None, 42])
    monkeypatch.setattr("local_ai_hub.llama_cpp_runtime.find_listening_pid", lookup)
    monkeypatch.setattr("local_ai_hub.llama_cpp_runtime.read_process_identity", lambda _: identity)
    assert runtime._startup_listener_identity(process, 12441, should_stop=lambda: False) == (identity, None)
    assert lookup.call_count == 2


def test_isolated_ready_listener_never_adopts_foreign_or_changed_birth(tmp_path, monkeypatch):
    runtime = LlamaCppManagedRuntime({"server": {"state_dir": str(tmp_path)}})
    process = SimpleNamespace(pid=42, poll=lambda: None)
    lookup = Mock(return_value=90)
    monkeypatch.setattr("local_ai_hub.llama_cpp_runtime.find_listening_pid", lookup)
    monkeypatch.setattr("local_ai_hub.llama_cpp_runtime.read_process_identity", lambda _: {"creation_identity": 991})
    assert runtime._startup_listener_identity(process, 12441, should_stop=lambda: False) == (None, "listener_foreign")
    assert lookup.call_count == 1
    lookup = Mock(side_effect=[None, 42])
    identity = Mock(side_effect=[{"creation_identity": 991}, {"creation_identity": 992}])
    monkeypatch.setattr("local_ai_hub.llama_cpp_runtime.find_listening_pid", lookup)
    monkeypatch.setattr("local_ai_hub.llama_cpp_runtime.read_process_identity", identity)
    assert runtime._startup_listener_identity(process, 12441, should_stop=lambda: False) == (None, "process_identity_changed")
    assert lookup.call_count == 2


def _worker(tmp_path, backend):
    scheduler = SimpleNamespace(acquire_background_gpu=lambda *_: True,
        release_background_gpu=lambda: True, foreground_busy=lambda: False,
        foreground_idle_seconds=lambda: 999.0)
    worker = IdleGPUWorker({"server": {"state_dir": str(tmp_path)},
        "models": {"background_code": "first"},
        "background_gpu": {"enabled": True, "start_failure_retry_initial_seconds": 15,
            "start_failure_retry_max_seconds": 60, "start_failure_max_attempts": 2}}, scheduler)
    worker.runtime = backend
    worker._preprocessing_models = {"first", "second"}
    return worker


def _backend(result, failure=None):
    backend = SimpleNamespace(is_online=lambda: False, ensure_running=Mock(return_value=result),
        stop_managed_server=Mock(return_value=True), managed_profile_status=lambda: {"managed": True},
        prepare_model=Mock(), loaded_model_details=lambda: [{"name": "first"}, {"name": "second"}])
    if failure is not None:
        backend.llama_cpp_managed = SimpleNamespace(startup_failure_status=lambda: failure)
    return backend


def test_transient_native_identity_failure_defers_without_poisoning_gpu(tmp_path):
    backend = _backend(False, {"reason": "listener_identity_unverified", "detail": "same owned listener not yet verified",
                              "attempted": True, "retryable": True, "retry_after_seconds": 12})
    worker = _worker(tmp_path, backend)
    try:
        assert not worker._acquire_session("first")
        assert worker._stats["start_failures"] == 0
        assert not worker._startup_circuit_open
        assert "listener_identity_unverified" in worker._last_error
        assert worker._retry_after > time.monotonic()
        worker._retry_after = time.monotonic() - 1
        backend.ensure_running.return_value = True
        assert worker._acquire_session("first")
    finally:
        worker.close()


def test_native_cooldown_without_launch_is_not_another_hard_failure(tmp_path):
    backend = _backend(False, {"reason": "startup_cooldown", "detail": "previous launch failed",
                              "attempted": False, "retryable": True, "retry_after_seconds": 12})
    worker = _worker(tmp_path, backend)
    try:
        assert not worker._acquire_session("first")
        assert worker._stats["start_failures"] == 0
        assert not worker._startup_circuit_open
    finally:
        worker.close()


def test_true_failure_recovery_is_bounded_and_other_candidate_not_poisoned(tmp_path):
    backend = _backend(False)
    worker = _worker(tmp_path, backend)
    try:
        assert not worker._acquire_session("first")
        worker._retry_after = time.monotonic() - 1
        assert not worker._acquire_session("first")
        assert worker._startup_circuit_open and backend.ensure_running.call_count == 2
        worker._retry_after = time.monotonic() - 1
        assert not worker._acquire_session("first")  # one automatic recovery probe
        assert backend.ensure_running.call_count == 3
        worker._retry_after = time.monotonic() - 1
        assert not worker._acquire_session("first")
        assert backend.ensure_running.call_count == 3
        backend.ensure_running.return_value = True
        assert worker._acquire_session("second")
        assert backend.ensure_running.call_count == 4
        assert worker._stop_and_release_gpu()
        assert not worker._acquire_session("first")  # returning to failed candidate does not reset it
        assert backend.ensure_running.call_count == 4
    finally:
        worker.close()


def test_cpu_fallback_diagnostic_does_not_replace_gpu_startup_cause(tmp_path):
    worker = _worker(tmp_path, _backend(False))
    try:
        assert not worker._acquire_session("first")
        original = worker._last_error
        worker._defer_cpu_session("background CPU fallback unavailable: native CPU route identity or capacity changed")
        status = worker.status()
        assert worker._last_error == original
        assert status["last_error"] == original
        assert "identity or capacity" in status["cpu_fallback"]["last_error"]
        assert status["stats"]["start_failures"] == 1
    finally:
        worker.close()


def test_confirmed_native_failed_cleanup_releases_lease_without_redundant_stop(tmp_path):
    backend = _backend(False, {"reason": "listener_identity_unverified", "detail": "same owned process stopped",
        "attempted": True, "retryable": True, "retry_after_seconds": 60, "cleanup_confirmed": True})
    worker = _worker(tmp_path, backend)
    try:
        assert not worker._acquire_session("first")
        assert not worker._lease and not worker._stop_unconfirmed
        assert backend.stop_managed_server.call_count == 0
        assert worker._stats["start_failures"] == 0
    finally:
        worker.close()


def test_actual_managed_route_generation_change_is_new_candidate(tmp_path):
    old = _backend(False)
    worker = _worker(tmp_path, old)
    try:
        assert not worker._acquire_session("first")
        worker._retry_after = time.monotonic() - 1
        assert not worker._acquire_session("first")
        worker._retry_after = time.monotonic() - 1
        assert not worker._acquire_session("first")
        assert worker._startup_circuit_open and worker._startup_recovery_used
        worker.runtime = _backend(True)  # real managed profile/runtime rebuild
        assert worker._acquire_session("first")
        assert not worker._startup_circuit_open
    finally:
        worker.close()


def test_unmanaged_foreign_listener_is_deferred_without_stop_or_hard_failure(tmp_path):
    backend = _backend(False)
    backend.is_online = lambda: True
    backend.managed_profile_status = lambda: {"managed": False}
    worker = _worker(tmp_path, backend)
    try:
        assert not worker._acquire_session("first")
        assert not worker._lease and not worker._startup_circuit_open
        assert worker._stats["start_failures"] == 0
        assert backend.ensure_running.call_count == 0
        assert backend.stop_managed_server.call_count == 0
    finally:
        worker.close()


def _scripted_native_start(tmp_path, monkeypatch, listeners):
    runtime = LlamaCppManagedRuntime({"server": {"state_dir": str(tmp_path)},
        "_preprocessing_cuda": {"name": "fixture", "model_dir": str(tmp_path)},
        "llama_cpp": {"mode": "on", "models": {"first": {"url": "http://127.0.0.1:12441", "served_model": "first"}}}})
    process = SimpleNamespace(pid=42, poll=lambda: None)
    identity = {"creation_identity": 991}
    popen = Mock(return_value=process)
    terminate = Mock(return_value=True)
    from contextlib import nullcontext
    monkeypatch.setattr("local_ai_hub.llama_cpp_runtime.socket.socket", lambda *_: nullcontext(SimpleNamespace(bind=lambda *_: None, setsockopt=lambda *_: None)))
    monkeypatch.setattr(runtime, "is_online", lambda: False)
    monkeypatch.setattr(runtime, "provision", lambda **_: None)
    monkeypatch.setattr(runtime, "_find_server", lambda _: tmp_path / "llama-server.exe")
    monkeypatch.setattr(runtime, "device_attempts", lambda: [("CUDA0", 3)])
    monkeypatch.setattr(runtime, "_runner_options", lambda _: frozenset())
    monkeypatch.setattr(runtime, "_write_preset", lambda **_: None)
    monkeypatch.setattr(runtime, "_router_start_args", lambda *_: ["synthetic-native"])
    monkeypatch.setattr(runtime, "_child_environment", lambda *_: None)
    monkeypatch.setattr(runtime, "_ready", lambda *_a, **_kw: True)
    monkeypatch.setattr(runtime, "_terminate_owned_process", terminate)
    monkeypatch.setattr("local_ai_hub.llama_cpp_runtime.windows_console_attached", lambda: False)
    monkeypatch.setattr("local_ai_hub.llama_cpp_runtime.popen_managed", popen)
    monkeypatch.setattr("local_ai_hub.llama_cpp_runtime.read_process_identity", lambda _: identity)
    monkeypatch.setattr("local_ai_hub.llama_cpp_runtime.find_listening_pid", Mock(side_effect=listeners))
    return runtime, process, popen, terminate


def test_isolated_native_startup_verifies_same_process_before_publishing_generation(tmp_path, monkeypatch):
    runtime, process, popen, terminate = _scripted_native_start(tmp_path, monkeypatch, [None, 42])
    assert runtime.ensure_running()
    assert runtime._managed_process is process and runtime._managed_process_identity == {"creation_identity": 991}
    assert runtime.owned_startup_generation() == ("http://127.0.0.1:12441", 42, 991)
    assert popen.call_count == 1 and terminate.call_count == 0


def test_ready_but_unverified_native_startup_is_typed_and_cleaned_once(tmp_path, monkeypatch):
    runtime, _, popen, terminate = _scripted_native_start(tmp_path, monkeypatch, [None, None])
    assert not runtime.ensure_running()
    failure = runtime.startup_failure_status()
    assert failure["reason"] == "listener_identity_unverified" and failure["retryable"] is True
    assert failure["attempted"] is True and failure["cleanup_confirmed"] is True
    assert runtime.owned_startup_generation() is None
    assert not runtime.pid_path.exists() and popen.call_count == terminate.call_count == 1
    assert not runtime.ensure_running()  # native cooldown, no new process
    failure = runtime.startup_failure_status()
    assert failure["reason"] == "startup_cooldown" and failure["attempted"] is False
    assert popen.call_count == terminate.call_count == 1


def test_new_owned_native_generation_invalidates_only_stale_route_and_loads_once(tmp_path, monkeypatch):
    import json
    from contextlib import contextmanager, nullcontext
    from local_ai_hub.ollama import OllamaRuntime
    url, other = "http://127.0.0.1:12441", "http://127.0.0.1:12442"
    cfg = {"server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11434"}, "ollama": {"enabled": False},
           "llama_cpp": {"mode": "on", "models": {"first": {"url": url, "served_model": "first"}}}}
    runtime = OllamaRuntime(cfg)
    router = runtime.llama_cpp
    generation = [None]
    monkeypatch.setattr(runtime.llama_cpp_managed, "ensure_running", lambda **_: True)
    monkeypatch.setattr(runtime.llama_cpp_managed, "owned_startup_generation", lambda: generation[0], raising=False)
    now = time.monotonic()
    router._health.update({url: (now, False), other: (now, True)})
    router._models.update({url: (now, {}), other: (now, {"other": {}}), "__loaded_details__": (now, [])})
    assert runtime.ensure_running()  # foreign/unverified generation cannot clear anything
    assert router._health[url] == (now, False)
    generation[0] = (url, 42, 991)
    assert runtime.ensure_running()
    assert url not in router._health and url not in router._models and "__loaded_details__" not in router._models
    assert router._health[other] == (now, True) and router._models[other] == (now, {"other": {}})
    calls = []
    loaded = False

    @contextmanager
    def reply(_runtime, request, *_a, **_k):
        nonlocal loaded
        path = request.full_url.removeprefix(url)
        calls.append(path)
        if path == "/models/load":
            loaded = True
            body = {"success": True}
        elif path == "/models":
            body = {"data": [{"id": "first", "status": {"value": "loaded" if loaded else "unloaded"}}]}
        else:
            body = {"status": "ok"}
        yield SimpleNamespace(status=200, payload=json.dumps(body).encode(), close=lambda: None)

    monkeypatch.setattr("local_ai_hub.llama_cpp.socket.create_connection", lambda *_a, **_k: nullcontext())
    monkeypatch.setattr("local_ai_hub.llama_cpp._open_managed_route_response", reply)
    monkeypatch.setattr("local_ai_hub.llama_cpp._read_response_body", lambda response, *_a, **_k: response.payload)
    assert router.ensure_model("first", timeout=3)
    assert calls.count("/models/load") == 1
    before = (dict(router._health), dict(router._models))
    assert runtime.ensure_running()  # same owner never clears a valid cache
    assert (router._health, router._models) == before
    generation[0] = (other, 90, 992)  # unrelated endpoint cannot affect configured routes
    assert runtime.ensure_running()
    assert (router._health, router._models) == before


def test_isolated_preload_publication_is_typed_but_sent_load_failure_is_not(tmp_path, monkeypatch):
    from contextlib import contextmanager
    from local_ai_hub.ollama import OllamaRuntime
    url = "http://127.0.0.1:12441"
    runtime = OllamaRuntime({"server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11434"},
        "ollama": {"enabled": False}, "llama_cpp": {"mode": "on", "models": {"first": {"url": url, "served_model": "first"}}}})
    router = runtime.llama_cpp
    health = Mock(return_value=False)
    info = Mock(return_value={})
    load_calls = []

    @contextmanager
    def reply(_runtime, request, *_a, **_kw):
        load_calls.append(request.full_url)
        yield SimpleNamespace(status=200, payload=b'{"success":false}', close=lambda: None)

    monkeypatch.setattr(router, "_healthy", health)
    monkeypatch.setattr(router, "_model_info", info)
    monkeypatch.setattr("local_ai_hub.llama_cpp._open_managed_route_response", reply)
    monkeypatch.setattr("local_ai_hub.llama_cpp._read_response_body", lambda response, *_a, **_kw: response.payload)
    assert not router.ensure_model("first", timeout=3)
    assert router.model_preparation_defer_reason() == "route_health_pending" and not load_calls
    health.return_value = True
    assert not router.ensure_model("first", timeout=3)
    assert router.model_preparation_defer_reason() == "route_inventory_pending" and not load_calls
    info.return_value = {"first": {"status": {"value": "unloaded"}}}
    assert not router.ensure_model("first", timeout=3)
    assert router.model_preparation_defer_reason() is None
    assert load_calls == [f"{url}/models/load"]


def test_old_inflight_health_and_inventory_cannot_publish_into_new_owned_generation(tmp_path, monkeypatch):
    from contextlib import contextmanager, nullcontext
    from local_ai_hub.ollama import OllamaRuntime
    url = "http://127.0.0.1:12441"
    runtime = OllamaRuntime({"server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11434"},
        "ollama": {"enabled": False}, "llama_cpp": {"mode": "on", "models": {"first": {"url": url, "served_model": "first"}}}})
    router = runtime.llama_cpp
    birth = [991]
    monkeypatch.setattr(runtime.llama_cpp_managed, "owned_startup_generation", lambda: (url, 42, birth[0]))
    assert router.refresh_owned_startup_cache()

    @contextmanager
    def reply(_runtime, _request, *_a, **_kw):
        birth[0] += 1
        assert router.refresh_owned_startup_cache()
        yield SimpleNamespace(status=200, payload=b'{"data":[{"id":"first","status":{"value":"loaded"}}]}', close=lambda: None)

    monkeypatch.setattr("local_ai_hub.llama_cpp.socket.create_connection", lambda *_a, **_kw: nullcontext())
    monkeypatch.setattr("local_ai_hub.llama_cpp._open_managed_route_response", reply)
    monkeypatch.setattr("local_ai_hub.llama_cpp._read_response_body", lambda response, *_a, **_kw: response.payload)
    assert not router._healthy(url, timeout=1)
    assert url not in router._health
    assert router._model_info(url) == {}
    assert url not in router._models
