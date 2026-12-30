import hashlib
import json
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest

from local_ai_hub import http_server
from local_ai_hub import mcp_server
import local_ai_hub.app as app_module
from local_ai_hub.app import LocalAIApp
from local_ai_hub.laya_lifecycle import DEFAULT_IDLE_UNLOAD_SECONDS, LayaSessionLifecycle
from local_ai_hub.telemetry import TelemetryStore




_STATUS_EXECUTOR = None


def live_status_cache_key(app, *, light=False, scope="process"):
    security = app.config.get("security", {})
    identity = hashlib.sha256(repr(security).encode("utf-8")).hexdigest()
    return f"{'light' if light else 'full'}:{scope}:{identity}"


def test_light_status_reuses_loaded_capability_evidence(monkeypatch):
    from local_ai_hub import model_capability_matrix

    app = make_live_app(monkeypatch)
    snapshot = model_capability_matrix.load_execution_manifest(app.config)
    app.config["_execution_manifest"] = snapshot
    calls = []
    evidence = {}
    monkeypatch.setattr(model_capability_matrix, "load_capability_evidence", lambda _config, *, captured_bytes: evidence)
    def projections(_config, *, evidence):
        calls.append(evidence)
        return snapshot, {}
    monkeypatch.setattr(model_capability_matrix, "load_capability_projections", projections)
    light = app.realtime_status(light=True)
    assert light["capability_evidence_source"] == "loaded_snapshot"
    assert not calls
    full = app.realtime_status(light=False)
    assert full["capability_evidence_source"] == "refreshed"
    assert calls == [evidence] and calls[0] is evidence


@pytest.fixture(scope="module", autouse=True)
def status_dependency_executor():
    global _STATUS_EXECUTOR
    _STATUS_EXECUTOR = app_module._new_status_dependency_executor()
    yield
    _STATUS_EXECUTOR.shutdown(wait=False, cancel_futures=True)


def test_preprocessing_status_has_bounded_budget_for_large_registered_projects() -> None:
    assert app_module._status_dependency_timeout_seconds("preprocessing.status") == 2.0
    assert app_module._status_dependency_timeout_seconds("preprocessing") == 2.0
    assert app_module._status_dependency_timeout_seconds("headless") == 1.0


def test_vram_balancer_status_budget_covers_bounded_hardware_sampling() -> None:
    assert app_module._status_dependency_timeout_seconds("vram_balancer") == 9.0


def test_ollama_profile_probe_has_separate_bounded_budget() -> None:
    assert app_module._status_dependency_timeout_seconds("ollama_profile") == 3.0
    assert app_module._status_dependency_timeout_seconds("headless") == 1.0


def test_full_status_applies_extended_ollama_profile_budget() -> None:
    app = make_app()

    def slow_profile():
        time.sleep(0.30)
        return {"managed": True}

    app.runtime.managed_profile_status = slow_profile

    result = app.status()

    assert result["ollama_profile"] == {"managed": True}
    assert result["dependency_status"]["ollama_profile"]["degraded"] is False
    assert result["dependency_status"]["ollama_profile"]["deadline_ms"] == 3000


def test_live_status_gives_scheduler_and_profile_probes_a_bounded_load_window(monkeypatch):
    app = make_live_app(monkeypatch)

    def slow_but_healthy():
        time.sleep(1.1)
        return {"state": "ready"}

    app.scheduler.status = slow_but_healthy
    app.runtime.managed_profile_status = slow_but_healthy

    result = app.realtime_status(light=True)

    assert result["success"] is True
    assert result["dependency_status"]["scheduler"]["degraded"] is False
    assert result["dependency_status"]["ollama_profile"]["degraded"] is False


def test_light_live_status_bounds_optional_vram_probe(monkeypatch):
    app = make_live_app(monkeypatch)
    started = threading.Event()
    release = threading.Event()

    def slow_vram(*, force=False):
        started.set()
        release.wait(1.0)
        return {"available": True}

    app.vram_balancer.status = slow_vram
    try:
        start = time.monotonic()
        result = app.realtime_status(light=True)
        elapsed = time.monotonic() - start
    finally:
        release.set()

    assert started.is_set()
    assert elapsed < 1.5
    assert result["success"] is True
    assert result["dependency_status"]["vram_balancer"]["deadline_ms"] == 500
    assert result["dependency_status"]["vram_balancer"]["degraded"] is True


def test_full_status_applies_extended_preprocessing_budget() -> None:
    app = make_app()

    def slow_stats():
        time.sleep(0.30)
        return {"projects": 1}

    app.preprocessor.stats = slow_stats

    result = app.status()

    assert result["preprocessing"] == {"projects": 1}
    assert result["dependency_status"]["preprocessing"]["degraded"] is False
    assert result["dependency_status"]["preprocessing"]["deadline_ms"] == 2000


def test_recovery_status_has_extended_dependency_budget() -> None:
    assert app_module._status_dependency_timeout_seconds("recovery") == 3.0


class Probe:
    def __init__(self, **responses):
        self.calls = {}
        self.responses = responses

    def __getattr__(self, name):
        if name not in {"status", "stats", "summary", "snapshot_stats"}:
            raise AttributeError(name)

        def call(*args, **kwargs):
            self.calls[name] = self.calls.get(name, 0) + 1
            response = self.responses.get(name, {})
            if callable(response):
                return response(*args, **kwargs)
            return response

        return call


class RuntimeProbe(Probe):
    def __init__(self, online=True, **responses):
        super().__init__(**responses)
        self.online = online

    def is_online(self):
        self.calls["is_online"] = self.calls.get("is_online", 0) + 1
        return self.online

    def version(self):
        self.calls["version"] = self.calls.get("version", 0) + 1
        return "test-version"

    def installed_models(self):
        self.calls["installed_models"] = self.calls.get("installed_models", 0) + 1
        return ["model-a"]

    def loaded_model_details(self):
        self.calls["loaded_model_details"] = self.calls.get("loaded_model_details", 0) + 1
        return [{"name": "model-a"}]

    def loaded_model_inventory(self, **_kwargs):
        self.calls["loaded_model_inventory"] = self.calls.get("loaded_model_inventory", 0) + 1
        return {"backend_available": self.online, "complete": self.online,
                "models": [{"name": "model-a", "backend": "ollama", "status": "loaded"}] if self.online else []}

    def managed_profile_status(self):
        self.calls["managed_profile_status"] = self.calls.get("managed_profile_status", 0) + 1
        return {"active": "test"}


def make_app(*, scheduler=None, runtime=None):
    app = LocalAIApp.__new__(LocalAIApp)
    app.config = {"models": {}, "features": {}, "_hardware": {}}
    app.started_at = time.time()
    app.runtime = runtime or RuntimeProbe()
    app.laya_lifecycle = LayaSessionLifecycle(DEFAULT_IDLE_UNLOAD_SECONDS)
    app.telemetry = Probe(summary={"events": 1})
    app.services = SimpleNamespace(
        model_policy=Probe(summary={"policy": "test"}),
        generation_cache=Probe(stats={}),
        semantic_cache=Probe(stats={}),
        repo_cache=Probe(stats={}),
        breakers=Probe(status={}),
        fallback_count=0,
    )
    app.recovery = Probe(status={})
    app.background_gpu = Probe(status={})
    app.scheduler = scheduler or Probe(status={"state": "ready"})
    app.commands = Probe(stats={})
    app.repo_tools = Probe(snapshot_stats={})
    app.token_router = Probe(stats={})
    app.pipeline = Probe(stats={})
    app.preprocessor = Probe(stats={})
    app.tool_agent = Probe(stats={})
    app.code_index = Probe(status={})
    app.deterministic = Probe(status={})
    app.evidence = Probe(stats={})
    app.learner = Probe(stats={})
    app.tuner = Probe(stats={})
    app.embeddings = Probe(status={})
    app.reranker = Probe(status={})
    app.external_tools = Probe(status={})
    app.debug_traces = Probe(stats={})
    app._status_full_cache = {}
    app._status_full_cache_lock = threading.Lock()
    app._live_status_cache = {}
    app._live_status_lock = threading.Lock()
    app._status_dependency_lock = threading.Lock()
    app._status_dependency_inflight = {}
    app._status_dependency_slots = threading.BoundedSemaphore(app_module._STATUS_MAX_INFLIGHT_DEPENDENCIES)
    app._status_dependency_executor = _STATUS_EXECUTOR
    return app


def test_status_reports_laya_runtime_lifecycle_without_claiming_hardware_release():
    app = make_app()

    status = app.status()

    assert status["laya_runtime"] == {
        "available": False,
        "model_configuration": "unconfigured",
        "missing_configuration_fields": ["checkpoint_path", "revision", "expected_sha256"],
        "provider_close_configured": False,
        "idle_unload_seconds": DEFAULT_IDLE_UNLOAD_SECONDS,
        "inflight": 0,
        "loading": False,
        "closing": False,
        "shutdown": False,
        "unload_count": 0,
        "last_close_error": None,
        "runtime_verification": "NOT_VERIFIED",
        "device_fallback": None,
        "device_policy": "prefer_accelerator_allow_cpu",
        "loaded_device_class": None,
        "npu_cache_state": "not_configured",
    }


def make_realtime_app():
    app = make_app()
    app._live_status_lock = threading.Lock()
    app._live_status_cache = {}
    app._headless_status = lambda: {"supervisor": True, "ollama_online": True}
    app.started_at = time.time()
    app.config.update({"ollama": {}, "scheduler": {}})
    app.telemetry.realtime_summary = lambda **_kwargs: {}
    app.external_tools = Probe(status={})
    app.repo_state = Probe(stats={})
    return app


@pytest.mark.parametrize("configured,expected", [
    ({}, "q4_0"), ({"kv_cache_type": "q4_0"}, "q4_0"),
    ({"kv_cache_type": "q8_0"}, "q8_0"), ({"kv_cache_type": "f16"}, "f16"),
    ({"kv_cache_type": "invalid-private-text"}, None), ({"kv_cache_type": None}, None),
])
def test_runtime_profile_marks_kv_cache_as_configured_but_unverified(configured, expected):
    app = make_realtime_app()
    app.config["ollama"] = configured

    profile = app.realtime_status(light=True)["runtime_profile"]

    assert profile["kv_cache_type_configured"] == expected
    assert profile["kv_cache_type_configured_backend"] == "ollama"
    assert profile["kv_cache_type_runtime_verified"] is False
    assert "kv_cache_type" not in profile


def test_light_status_reads_cached_vram_probe_with_bounded_response():
    assert app_module._status_dependency_timeout_seconds("vram_balancer") == 9.0

    class SlowVram:
        def status(self, *, force=False):
            assert force is False
            time.sleep(0.4)
            return {"available": True, "pressure_level": "nominal"}

    app = make_realtime_app()
    app.vram_balancer = SlowVram()

    result = app.realtime_status(light=True)

    assert result["vram_balancer"]["pressure_level"] == "nominal"
    assert result["dependency_status"]["vram_balancer"]["degraded"] is False


def test_light_live_status_preserves_bounded_preprocessing_progress(monkeypatch):
    from local_ai_hub import preprocess_project_page

    monkeypatch.setattr(preprocess_project_page, "bounded_live_preprocessing_status",
                        lambda preprocessor, config, **kwargs: (200, preprocessor.status()))
    app = make_realtime_app()
    project = {
        "root": "C:/repo", "project": "repo", "status": "running", "phase": "lexical",
        "overall_progress_pct": 25.7, "phase_progress_pct": 14.4, "files": 1921,
        "hashed_files": 897, "rag_files": 0, "rag_indexed_files": 23,
        "rag_chunked_files": 18, "rag_chunks": 147, "file_cards": 0,
        "pending_file_card_enrichment": 13,
        "active_detail": "FTS5 full-text indexing: 276/1921 files (14.4%)",
        "progress_age_seconds": 20.0, "git_common_dir": "C:/repo/.git", "is_worktree": False,
        "error_code": "rag_outcome_unknown",
        "recovery_action": "inspect_unknown_outcome",
        "preprocessing_route_error": "registered_preprocessing_cpu_route_unavailable",
        "stats": {"large_private_payload": "must not be copied"},
    }
    app.preprocessor = Probe(status={"success": True, "projects": [project]}, stats={})
    row = app.realtime_status(light=True)["preprocessing"]["projects"][0]
    assert row["files"] == 1921
    assert row["hashed_files"] == 897
    assert row["rag_files"] == 0
    assert row["rag_indexed_files"] == 23
    assert row["rag_chunked_files"] == 18
    assert row["rag_chunks"] == 147
    assert row["pending_file_card_enrichment"] == 13
    assert row["phase_progress_pct"] == 14.4
    assert row["active_detail"] == project["active_detail"]
    assert row["is_worktree"] is False
    assert row["error_code"] == "rag_outcome_unknown"
    assert row["recovery_action"] == "inspect_unknown_outcome"
    assert row["preprocessing_route_error"] == "registered_preprocessing_cpu_route_unavailable"
    assert "stats" not in row


def test_light_live_status_does_not_invent_completed_project(monkeypatch):
    from local_ai_hub import preprocess_project_page

    monkeypatch.setattr(preprocess_project_page, "bounded_live_preprocessing_status",
                        lambda preprocessor, config, **kwargs: (200, preprocessor.status()))
    app = make_realtime_app()
    app.preprocessor = Probe(status={"success": True, "projects": [{"root": "C:/repo"}]}, stats={})
    row = app.realtime_status(light=True)["preprocessing"]["projects"][0]
    assert "status" not in row
    assert "phase" not in row
    assert "overall_progress_pct" not in row


def test_light_live_status_starts_core_health_probes_concurrently():
    app = make_realtime_app()
    probe_barrier = threading.Barrier(2)

    def wait_for_peer(*_args, **_kwargs):
        probe_barrier.wait(timeout=0.5)
        return True

    app.runtime.is_online = wait_for_peer
    app.scheduler.status = wait_for_peer

    result = app.realtime_status(light=True)

    assert result["ollama_online"] is True
    assert result["scheduler"] is True


def read_concurrent(callback, count=12):
    barrier = threading.Barrier(count)
    results = [None] * count
    durations = [None] * count
    errors = [None] * count

    def read(index):
        try:
            barrier.wait(timeout=1.0)
            started = time.perf_counter()
            results[index] = callback()
            durations[index] = time.perf_counter() - started
        except BaseException as exc:
            errors[index] = exc

    threads = [threading.Thread(target=read, args=(index,)) for index in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(1.0)

    assert all(not thread.is_alive() for thread in threads)
    assert all(error is None for error in errors), errors
    assert all(duration is not None for duration in durations)
    return results, max(duration for duration in durations if duration is not None)


def test_cached_status_snapshot_isolated_from_caller_mutation():
    app = make_app()

    first = app.status()
    first["installed_models"].append("caller-added")
    second = app.status()

    assert second["installed_models"] == ["model-a"]
    assert app.scheduler.calls.get("status") == 1, (second["success"], second["scheduler"], len(app._status_dependency_inflight))


def test_hot_cached_status_serves_concurrent_poll_burst_without_dependency_calls():
    app = make_app()
    initial = app.status()
    calls_before = dict(app.scheduler.calls)

    results, max_elapsed = read_concurrent(app.status, count=24)

    assert len(results) == 24
    assert max_elapsed < 0.10
    assert all(result["snapshot_cached"] is True for result in results)
    assert all(result["success"] is initial["success"] for result in results)
    assert all(result["degraded"] is initial["degraded"] for result in results)
    assert app.scheduler.calls == calls_before


def test_cold_concurrent_status_request_returns_warming_without_waiting():
    entered = threading.Event()
    release = threading.Event()

    def slow_status():
        entered.set()
        assert release.wait(1.0)
        return {"state": "ready"}

    scheduler = Probe(status=slow_status)
    app = make_app(scheduler=scheduler)
    results = []
    first = threading.Thread(target=lambda: results.append(app.status()))

    first.start()
    assert entered.wait(1.0)
    started = time.perf_counter()
    warming = app.status()
    elapsed = time.perf_counter() - started
    try:
        assert scheduler.calls["status"] == 1
    finally:
        release.set()
        first.join(1.0)

    assert len(results) == 1
    assert elapsed < 0.05
    assert warming["snapshot_warming"] is True
    assert warming["retry_after_ms"] == 100
    assert warming["success"] is True
    assert warming["degraded"] is True
    assert warming["status_code"] == 200
    assert scheduler.calls["status"] == 1


def test_fresh_and_cached_full_status_provenance():
    app = make_app()
    fresh = app.status()
    assert fresh["snapshot_cached"] is False
    assert fresh["snapshot_stale"] is False
    assert fresh["status_age_ms"] == 0
    cached = app.status()
    assert cached["snapshot_cached"] is True
    assert cached["snapshot_stale"] is False
    assert cached["status_age_ms"] >= 0


@pytest.mark.parametrize("light", [False, True])
def test_fresh_and_cached_realtime_snapshot_provenance(light):
    app = make_realtime_app()
    fresh = app.realtime_status(light=light)
    assert fresh["snapshot_cached"] is False
    assert fresh["snapshot_stale"] is False
    assert fresh["status_age_ms"] == 0
    cached = app.realtime_status(light=light)
    assert cached["snapshot_cached"] is True
    assert cached["snapshot_stale"] is False
    assert cached["status_age_ms"] >= 0


def test_cold_realtime_status_contention_returns_warming_without_waiting():
    class RecordingLock:
        def __init__(self):
            self.lock = threading.Lock()
            self.calls = []
            self.lock.acquire()

        def acquire(self, **kwargs):
            self.calls.append(kwargs)
            return self.lock.acquire(**kwargs)

    app = make_app()
    cache_key = live_status_cache_key(app, light=True)
    busy = RecordingLock()
    app._live_status_refresh_locks = {cache_key: busy}
    try:
        warming = app.realtime_status(light=True)
    finally:
        busy.lock.release()

    # Wall-clock timing includes OS scheduling jitter under background indexing.
    assert busy.calls[0] == {"blocking": False}
    assert len(busy.calls) == 2
    assert 0 < busy.calls[1]["timeout"] <= 0.05
    assert warming["snapshot_warming"] is True
    assert warming["success"] is True
    assert warming["degraded"] is True
    assert warming["retryable"] is True
    assert warming["terminal"] is False
    assert warming["status_code"] == 200
    assert warming["error"] == "status snapshot is warming"


@pytest.mark.parametrize("previously_degraded", [False, True])
def test_expired_status_cache_returns_stale_snapshot_while_refresh_runs(previously_degraded):
    entered = threading.Event()
    release = threading.Event()
    app = make_app()
    app.status()
    app._status_full_cache["process"]["data"]["degraded"] = previously_degraded
    app._status_full_cache["process"]["time"] = time.monotonic() - 3.0

    def slow_status():
        entered.set()
        assert release.wait(1.0)
        return {"state": "refreshed"}

    app.scheduler = Probe(status=slow_status)
    refresh = threading.Thread(target=app.status)
    refresh.start()
    try:
        assert entered.wait(1.0)
        started = time.monotonic()
        stale = app.status()
        elapsed = time.monotonic() - started
    finally:
        release.set()
        refresh.join(1.0)

    assert elapsed < 0.05
    assert stale["snapshot_cached"] is True
    assert stale["snapshot_stale"] is True
    assert stale["status_age_ms"] >= 3000
    assert stale["degraded"] is previously_degraded
    assert stale["hub_online"] is True
    assert stale["success"] is True
    assert stale["status_code"] == 200
    assert stale["terminal"] is False
    assert stale["retryable"] is True
    assert stale["error"] == "status snapshot is stale"


def test_status_cache_ttl_starts_after_snapshot_collection(monkeypatch):
    now = [10.0]

    def advance_during_collection():
        now[0] += 3.0
        return {"state": "ready"}

    scheduler = Probe(status=advance_during_collection)
    app = make_app(scheduler=scheduler)
    monkeypatch.setattr(app_module.time, "monotonic", lambda: now[0])

    app.status()
    app.status()

    assert scheduler.calls["status"] == 1


def test_slow_status_dependency_degrades_within_deadline_and_keeps_shape(monkeypatch):
    def slow_online():
        time.sleep(0.12)
        return True

    runtime = RuntimeProbe()
    runtime.is_online = slow_online
    app = make_app(runtime=runtime)
    monkeypatch.setattr(app_module, "_STATUS_DEPENDENCY_TIMEOUT_SECONDS", 0.02, raising=False)
    monkeypatch.setattr(app_module, "_STATUS_RUNTIME_ONLINE_TIMEOUT_SECONDS", 0.02, raising=False)

    started = time.monotonic()
    result = app.status()
    elapsed = time.monotonic() - started

    assert elapsed < 0.10
    assert result["success"] is False
    assert result["degraded"] is True
    assert result["ollama_online"] is False
    assert result["ollama_status"] == "unknown"
    assert result["scheduler"] == {"state": "ready"}
    assert result["dependency_status"]["runtime.online"]["degraded"] is True
    assert result["degraded"] is True
    assert result["dependency_status"]["runtime.online"]["reason"] == "probe_timeout"
    assert 10 <= result["dependency_status"]["runtime.online"]["duration_ms"] < 100


def test_telemetry_summary_timeout_does_not_degrade_core_hub_status(monkeypatch):
    app = make_realtime_app()
    monkeypatch.setattr(app_module, "accelerator_status", lambda _config: {})
    executor = app_module._new_status_dependency_executor()
    app._status_dependency_executor = executor
    release_summary = threading.Event()
    finished = threading.Event()

    def slow_summary(*args, **kwargs):
        try:
            if not release_summary.wait(timeout=5):
                raise TimeoutError("test did not release telemetry summary probe")
            return {"events": 1}
        finally:
            finished.set()

    app.telemetry.realtime_summary = slow_summary

    try:
        result = app.realtime_status(light=True)
        telemetry = result["dependency_status"]["telemetry.summary"]
        release_summary.set()
        assert finished.wait(timeout=1), telemetry
        assert telemetry["degraded"] is True
        assert telemetry["reason"] == "probe_timeout"
        assert result["degraded"] is False, {
            name: diagnostic for name, diagnostic in result["dependency_status"].items()
            if diagnostic.get("degraded") is True
        }
        assert result["success"] is True
    finally:
        release_summary.set()
        executor.shutdown(wait=True, cancel_futures=True)


def test_telemetry_summary_within_diagnostic_budget_does_not_time_out(monkeypatch):
    app = make_realtime_app()
    monkeypatch.setattr(app_module, "accelerator_status", lambda _config: {})
    executor = app_module._new_status_dependency_executor()
    app._status_dependency_executor = executor
    finished = threading.Event()

    def slow_summary(*args, **kwargs):
        try:
            time.sleep(1.1)
            return {"events": 1}
        finally:
            finished.set()

    app.telemetry.realtime_summary = slow_summary

    try:
        result = app.realtime_status(light=True)
        telemetry = result["dependency_status"]["telemetry.summary"]
        assert finished.wait(timeout=1), telemetry
        assert telemetry["degraded"] is False
        assert telemetry["deadline_ms"] == 2000
        assert result["degraded"] is False
        assert result["success"] is True
    finally:
        executor.shutdown(wait=True, cancel_futures=True)


def test_full_status_telemetry_summary_uses_diagnostic_budget(monkeypatch):
    app = make_app()
    monkeypatch.setattr(app_module, "accelerator_status", lambda _config: {})
    executor = app_module._new_status_dependency_executor()
    app._status_dependency_executor = executor
    finished = threading.Event()

    def slow_summary(*args, **kwargs):
        try:
            time.sleep(app_module._STATUS_TELEMETRY_SUMMARY_TIMEOUT_SECONDS - 0.05)
            return {"events": 1}
        finally:
            finished.set()

    app.telemetry.responses["summary"] = slow_summary

    try:
        result = app.status()
        telemetry = result["dependency_status"]["telemetry.summary"]
        assert finished.wait(timeout=1), telemetry
        assert telemetry["degraded"] is False
        assert telemetry["deadline_ms"] == 2000
    finally:
        executor.shutdown(wait=True, cancel_futures=True)


def test_local_ai_status_keeps_telemetry_timeout_visible_without_global_degraded(monkeypatch):
    telemetry_diagnostic = {"degraded": True, "reason": "probe_timeout", "deadline_ms": 250}
    status = {
        "success": True,
        "hub_online": True,
        "version": "test",
        "degraded": False,
        "dependency_status": {"telemetry.summary": telemetry_diagnostic},
    }
    monkeypatch.setattr(
        mcp_server,
        "FEATURES",
        SimpleNamespace(status=True, hardware_profile="low", capability_status=lambda: {}),
    )
    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(get=lambda _path: status))

    result = mcp_server.local_ai_status()

    assert result["success"] is True
    assert result["degraded"] is False
    # Agent status keeps only the degraded flag; detailed timeout reasons are
    # available through full telemetry mode.
    assert result["dependency_status"] == {"telemetry.summary": {"degraded": True}}


def test_local_ai_status_preserves_snapshot_freshness(monkeypatch):
    status = {
        "success": True,
        "hub_online": True,
        "version": "test",
        "degraded": False,
        "snapshot_cached": True,
        "snapshot_stale": True,
        "status_age_ms": 250,
    }
    monkeypatch.setattr(
        mcp_server,
        "FEATURES",
        SimpleNamespace(status=True, hardware_profile="low", capability_status=lambda: {}),
    )
    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(get=lambda _path: status))
    monkeypatch.setattr(mcp_server, "agent_diagnostics_enabled", lambda *_args: True)

    result = mcp_server.local_ai_status()

    assert result["snapshot_cached"] is True
    assert result["snapshot_stale"] is True
    assert result["status_age_ms"] == 250


def test_status_dependency_reports_probe_exception_without_exception_text():
    def broken_probe():
        raise RuntimeError("private /home/user/config token=secret")

    app = make_app(scheduler=Probe(status=broken_probe))

    result = app.status()

    assert result["success"] is False
    scheduler = result["dependency_status"]["scheduler"]
    assert scheduler["degraded"] is True
    assert scheduler["reason"] == "probe_error"
    assert scheduler["error_type"] == "RuntimeError"
    assert "private" not in repr(scheduler)


def test_status_dependency_reports_worker_capacity_exhaustion():
    app = make_app()
    app._status_dependency_slots = threading.BoundedSemaphore(0)

    result = app.status()

    assert result["success"] is False
    assert result["dependency_status"]["runtime.online"]["reason"] == "worker_capacity_exhausted"
    assert result["dependency_status"]["scheduler"]["reason"] == "worker_capacity_exhausted"


def test_status_route_surfaces_structured_probe_failure(monkeypatch):
    def broken_probe():
        raise RuntimeError("private /home/user/config token=secret")

    app = make_app(scheduler=Probe(status=broken_probe))
    app.config["debug_traces"] = {"enabled": True}
    app.debug_traces.enabled = True
    failures = []
    app.logger = object()
    monkeypatch.setattr(http_server, "_log_http_failure", lambda _logger, _method, _path, error, **_kwargs: failures.append(repr(error)))
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args, **_kwargs: None)
    handler = http_server.Handler.__new__(http_server.Handler)
    handler.path = "/api/status?scope=process"
    handler.client_address = ("127.0.0.1", 12345)
    handler.headers = {}
    handler.server = None
    handler._begin_trace = lambda _path: None
    handler._require_authorized = lambda: True
    handler.responses = []
    handler._send = lambda status, payload: handler.responses.append((status, payload))

    handler.do_GET()

    status, payload = handler.responses[0]
    assert status == 200, (payload, failures)
    assert payload["success"] is False
    assert payload["dependency_status"]["scheduler"]["reason"] == "probe_error"
    assert payload["dependency_status"]["scheduler"]["error_type"] == "RuntimeError"
    assert isinstance(payload["dependency_status"]["scheduler"]["duration_ms"], int)
    assert payload["dependency_status"]["scheduler"]["duration_ms"] >= 0
    assert "private" not in repr(payload["dependency_status"])


def test_light_status_cache_hit_does_not_requery_dependencies():
    app = make_realtime_app()

    first = app.realtime_status(light=True)
    scheduler_calls = app.scheduler.calls.get("status", 0)
    second = app.realtime_status(light=True)

    assert isinstance(first["success"], bool)
    assert second["snapshot_cached"] is True
    assert app.scheduler.calls.get("status", 0) == scheduler_calls


def test_realtime_status_surfaces_stored_sqlite_error_summary(monkeypatch, tmp_path):
    app = make_realtime_app()
    store = TelemetryStore(tmp_path / "telemetry", enabled=True)
    error = json.JSONDecodeError(
        'PROMPT-PRIVATE at /private/project/config.json token=TOKEN-PRIVATE',
        '{"source":"/private/project/source.py"}',
        0,
    )
    try:
        store.record_error("configuration", "decode", error)
        assert store.flush(10)
        app.telemetry = store
        monkeypatch.setattr(app_module, "_STATUS_DEPENDENCY_TIMEOUT_SECONDS", 1.0)
        monkeypatch.setattr(app_module, "accelerator_status", lambda _config: {"available": False})

        result = app.realtime_status(light=False)
    finally:
        store.close()

    recent = result["observability"]["recent_errors"]
    assert len(recent) == 1
    assert recent[0]["error_type"] == "JSONDecodeError"
    assert recent[0]["safe_message"] == "JSONDecodeError: invalid JSON"
    assert len(recent[0]["safe_message"]) <= 96
    assert "PROMPT-PRIVATE" not in repr(result)
    assert "TOKEN-PRIVATE" not in repr(result)
    assert "/private/project" not in repr(result)


def test_status_distinguishes_offline_from_successful_runtime_probe():
    app = make_app(runtime=RuntimeProbe(online=False))

    result = app.status()

    assert result["ollama_online"] is False
    assert result["ollama_status"] == "offline"


def test_status_records_successful_probe_duration(monkeypatch):
    def slow_online():
        time.sleep(0.02)
        return True

    app = make_app(runtime=RuntimeProbe())
    app.runtime.is_online = slow_online
    monkeypatch.setattr(app_module, "_STATUS_DEPENDENCY_TIMEOUT_SECONDS", 0.15)

    result = app.status()

    probe = result["dependency_status"]["runtime.online"]
    assert probe["degraded"] is False
    assert 10 <= probe["duration_ms"] < 100
def test_realtime_status_reports_worker_capacity_exhaustion():
    app = make_realtime_app()
    app._status_dependency_slots = threading.BoundedSemaphore(0)

    result = app.realtime_status(light=True)

    assert result["success"] is False
    assert result["dependency_status"]["runtime.online"]["reason"] == "worker_capacity_exhausted"
    assert result["dependency_status"]["accelerators"]["reason"] == "worker_capacity_exhausted"


def test_native_inventory_and_independent_stats_start_before_runtime_wait(monkeypatch):
    from local_ai_hub import resident_model_projection

    app = make_app()
    app.config["basalt"] = {"enabled": True}
    app.runtime.fast = SimpleNamespace(basalt=object())
    inventory_started = threading.Event()
    stats_started = threading.Event()

    def inventory():
        inventory_started.set()
        return {"complete": stats_started.wait(0.5), "models": [{"name": "local"}]}

    app.runtime.is_online = lambda: inventory_started.wait(0.5)
    app.runtime.model_listing_inventory = inventory
    app.debug_traces.stats = lambda: stats_started.set() or {"available": True}
    monkeypatch.setattr(resident_model_projection, "native_backend_summary", lambda *_: {})

    result = app.status()

    assert result["ollama_online"] is True
    assert result["installed_models_available"] is True
    assert result["installed_models"] == ["local"]
    assert result["debug_traces"] == {"available": True}


def test_status_uses_one_deadline_across_slow_dependencies(monkeypatch):
    def slow(*_args, **_kwargs):
        time.sleep(0.06)
        return {"state": "late"}

    app = make_app()
    app.telemetry.responses["summary"] = slow
    app.services.model_policy.responses["summary"] = slow
    app.background_gpu.responses["status"] = slow
    app.services.semantic_cache.responses["stats"] = slow
    app.commands.responses["stats"] = slow
    monkeypatch.setattr(app_module, "accelerator_status", slow)
    monkeypatch.setattr(app_module, "_STATUS_DEPENDENCY_TIMEOUT_SECONDS", 0.02)
    monkeypatch.setattr(app_module, "_STATUS_TELEMETRY_SUMMARY_TIMEOUT_SECONDS", 0.02)

    started = time.monotonic()
    result = app.status()
    elapsed = time.monotonic() - started

    assert elapsed < 0.10
    assert result["success"] is True, result.get("dependency_status")
    assert result["degraded"] is False
    assert result["observability"] == {}
    assert result["model_execution"] == {}
    assert result["background_gpu"] == {}
    assert result["scheduler"] == {"state": "ready"}
    assert result["dependency_status"]["background_gpu"]["degraded"] is True
    assert result["dependency_status"]["accelerators"]["degraded"] is True


def test_default_status_dependency_deadline_allows_probe_jitter():
    assert app_module._status_dependency_timeout_seconds("accelerators") == 1.0
    assert app_module._status_dependency_timeout_seconds("model_execution") == 1.0
    assert app_module._status_dependency_timeout_seconds("runtime.online") == 2.0


def test_slow_accelerator_probe_degrades_within_deadline_and_keeps_shape(monkeypatch):
    def slow_probe(_config):
        time.sleep(0.20)
        return {"openvino": {"installed": True, "available": True, "devices": ["GPU"]}}

    app = make_app()
    monkeypatch.setattr(app_module, "accelerator_status", slow_probe)
    monkeypatch.setattr(app_module, "_STATUS_DEPENDENCY_TIMEOUT_SECONDS", 0.02)

    started = time.monotonic()
    result = app.status()
    elapsed = time.monotonic() - started

    assert elapsed < 0.10
    assert result["success"] is True
    assert result["degraded"] is False
    assert result["accelerators"] == app_module._accelerator_status_fallback(app.config)
    assert set(result["accelerators"]) == {"openvino", "embedding"}
    assert result["dependency_status"]["accelerators"]["degraded"] is True


@pytest.mark.parametrize("slow_probe", ("is_online", "managed_profile_status"))
def test_realtime_status_bounds_runtime_health_probes(monkeypatch, slow_probe):
    app = make_realtime_app()

    def slow(*_args, **_kwargs):
        time.sleep(0.12)
        return True if slow_probe == "is_online" else {"managed": True}

    setattr(app.runtime, slow_probe, slow)
    monkeypatch.setattr(app_module, "_STATUS_DEPENDENCY_TIMEOUT_SECONDS", 0.02)
    monkeypatch.setattr(app_module, "_STATUS_OLLAMA_PROFILE_TIMEOUT_SECONDS", 0.02)
    monkeypatch.setattr(app_module, "_STATUS_RUNTIME_ONLINE_TIMEOUT_SECONDS", 0.02)

    started = time.monotonic()
    result = app.realtime_status(light=True)
    elapsed = time.monotonic() - started

    assert elapsed < 0.10
    assert result["success"] is False
    if slow_probe == "is_online":
        assert result["ollama_online"] is None
        assert result["ollama_status"] == "unknown"
        assert result["headless"]["ollama_online"] is None
        assert result["dependency_status"]["runtime.online"]["reason"] == "probe_timeout"
    else:
        assert result["ollama_online"] is True
        assert result["ollama_status"] == "online"
        assert result["ollama_profile"] == {}
        assert result["dependency_status"]["ollama_profile"]["reason"] == "probe_timeout"


def test_realtime_status_allows_slow_managed_profile_within_extended_budget():
    app = make_realtime_app()

    def slow_profile(*_args, **_kwargs):
        time.sleep(0.30)
        return {"managed": True}

    app.runtime.managed_profile_status = slow_profile

    result = app.realtime_status(light=True)
    profile = result["dependency_status"]["ollama_profile"]

    assert result["success"] is True
    assert result["degraded"] is False
    assert result["ollama_profile"] == {"managed": True}
    assert profile["degraded"] is False
    assert profile["deadline_ms"] == 3000


def test_slow_agent_state_summary_uses_dependency_deadline(monkeypatch):
    def slow_summary():
        time.sleep(0.12)
        return {"enabled": True}

    app = make_app()
    app._agent_state_summary = slow_summary
    monkeypatch.setattr(app_module, "_STATUS_DEPENDENCY_TIMEOUT_SECONDS", 0.02)
    monkeypatch.setattr(app_module, "_STATUS_AGENT_STATE_TIMEOUT_SECONDS", 0.02)

    started = time.monotonic()
    result = app.status()
    elapsed = time.monotonic() - started

    assert elapsed < 0.10, {"elapsed": elapsed, "dependency_status": result.get("dependency_status")}
    assert result["success"] is True
    assert result["degraded"] is False
    assert result["agent_state"] == {"enabled": None, "status": "unavailable"}
    assert result["dependency_status"]["agent_state"]["degraded"] is True


def test_timed_out_agent_state_is_reused_across_status_cache_hits(monkeypatch):
    release = threading.Event()
    entered = threading.Event()
    lock = threading.Lock()
    calls = [0]
    active = [0]
    peak_active = [0]

    def blocked_summary():
        with lock:
            calls[0] += 1
            active[0] += 1
            peak_active[0] = max(peak_active[0], active[0])
        entered.set()
        try:
            release.wait(1.0)
            return {"enabled": True}
        finally:
            with lock:
                active[0] -= 1

    status_dependency = app_module._status_dependency

    def isolate_agent_state(callback, fallback, **kwargs):
        if kwargs.get("key") == "agent_state":
            return status_dependency(callback, fallback, **kwargs)
        return fallback, True

    monkeypatch.setattr(app_module, "_STATUS_DEPENDENCY_TIMEOUT_SECONDS", 0.10)
    monkeypatch.setattr(app_module, "_STATUS_AGENT_STATE_TIMEOUT_SECONDS", 0.10)
    monkeypatch.setattr(app_module, "_status_dependency", isolate_agent_state)
    app = make_app()
    executor = app_module._new_status_dependency_executor()
    app._status_dependency_executor = executor
    app.status()
    # Exercise a fresh dependency probe, then verify T18 cache hits reuse it.
    app._status_full_cache.clear()
    app._agent_state_summary = blocked_summary
    with app._status_full_cache_lock:
        app._status_full_cache.pop("process", None)

    try:
        first = app.status()
        assert entered.wait(0.5)
        cached = [app.status() for _ in range(4)]
        with lock:
            assert calls[0] == 1
            assert peak_active[0] == 1
        assert first["agent_state"] == {"enabled": None, "status": "unavailable"}
        assert all(item["agent_state"] == {"enabled": None, "status": "unavailable"} for item in cached)
        assert "agent_state" in app._status_dependency_inflight
    finally:
        release.set()

    deadline = time.monotonic() + 1.0
    while app._status_dependency_inflight and time.monotonic() < deadline:
        time.sleep(0.005)
    executor.shutdown(wait=True, cancel_futures=True)
    assert "agent_state" not in app._status_dependency_inflight
    with lock:
        assert active[0] == 0


def make_live_app(monkeypatch, runtime=None):
    app = make_app(runtime=runtime)
    app._live_status_cache = {}
    app._live_status_lock = threading.Lock()
    app.repo_state = Probe(stats={})
    app.vram_balancer = Probe(status={})
    app.benchmark_runner = SimpleNamespace(get_latest_summary=lambda: {"available": False})
    app._headless_status = lambda: {"enabled": False, "supervisor": False}
    app.telemetry.realtime_summary = lambda **kwargs: {"events": 1}
    app._agent_state_summary = lambda: {"enabled": True}
    monkeypatch.setattr(app_module, "accelerator_status", lambda config: {})
    return app


@pytest.mark.parametrize("available", [True, False])
def test_live_preprocessing_uses_bounded_reader(monkeypatch, available):
    from local_ai_hub import preprocess_project_page

    app = make_live_app(monkeypatch)
    calls = []

    def bounded(preprocessor, config, *, deadline):
        calls.append(deadline)
        assert deadline > time.monotonic()
        if available:
            return 200, {"success": True, "projects": [{"root": "C:/repo", "status": "running"}]}
        return 503, {"success": False, "error_code": "inventory_deadline", "projects": []}

    monkeypatch.setattr(preprocess_project_page, "bounded_live_preprocessing_status", bounded)
    app.preprocessor = Probe(status=lambda: pytest.fail("unbounded status called"), stats={})
    result = app.realtime_status(light=True)
    assert len(calls) == 1
    assert result["dependency_status"]["preprocessing.status"]["degraded"] is not available
    assert bool(result["preprocessing"]["projects"]) is available


def test_live_status_exposes_gpu_admission_as_operational_status(monkeypatch):
    app = make_live_app(monkeypatch)
    monkeypatch.setattr(app.scheduler, "status", lambda: {"gpu_admission_state": "available"})

    result = app.realtime_status(light=True)

    assert result["gpu_admission_state"] == "available"


def test_live_status_exposes_vram_pressure_as_operational_status(monkeypatch):
    app = make_live_app(monkeypatch)
    monkeypatch.setattr(app.vram_balancer, "status", lambda **_kwargs: {"pressure_level": "high"})

    result = app.realtime_status(light=True)

    assert result["vram_pressure"] == "high"


def test_live_status_cache_does_not_requery_agent_state(monkeypatch):
    app = make_live_app(monkeypatch)

    first = app.realtime_status(light=True)
    app._agent_state_summary = lambda: (_ for _ in ()).throw(AssertionError("unexpected live status dependency call"))
    cached = app.realtime_status(light=True)

    assert cached["agent_state"] == first["agent_state"]
    assert cached["snapshot_cached"] is True


def test_live_status_cache_covers_normal_operator_poll_interval(monkeypatch):
    now = [10.0]
    monkeypatch.setattr(app_module.time, "monotonic", lambda: now[0])
    app = make_live_app(monkeypatch)

    app.realtime_status(light=True)
    calls_after_first_snapshot = dict(app.runtime.calls)
    now[0] += 1.1
    cached = app.realtime_status(light=True)

    assert cached["snapshot_cached"] is True
    assert app.runtime.calls == calls_after_first_snapshot


def test_live_status_cache_ttl_starts_after_snapshot_collection(monkeypatch):
    now = [10.0]
    monkeypatch.setattr(app_module.time, "monotonic", lambda: now[0])
    app = make_live_app(monkeypatch)
    original_headless = app._headless_status

    def advance_during_collection():
        now[0] += 6.0
        return original_headless()

    app._headless_status = advance_during_collection
    app.realtime_status(light=True)
    now[0] += 1.0

    cached = app.realtime_status(light=True)

    assert cached["snapshot_cached"] is True
    assert app._live_status_cache[live_status_cache_key(app, light=True)][0] == 16.0


def test_live_status_reads_vram_snapshot_without_forcing_probe(monkeypatch):
    calls = []
    app = make_live_app(monkeypatch)
    app.vram_balancer = SimpleNamespace(
        status=lambda *, force=False: calls.append(force) or {"telemetry_stale": True},
    )

    result = app.realtime_status(light=True)

    assert calls == [False]
    assert result["dependency_status"]["vram_balancer"]["degraded"] is False


def test_unavailable_request_journal_degrades_live_and_full_status(monkeypatch):
    app = make_live_app(monkeypatch)
    app.recovery = Probe(status={
        "counts": {},
        "recent": [],
        "journal_available": False,
        "journal_unavailable_reason": "request journal completion write failed: database is locked",
        "writer_error_type": "OperationalError",
    })

    for result in (app.realtime_status(light=True), app.status()):
        assert result["success"] is False
        assert result["degraded"] is True
        assert result["dependency_status"]["recovery"]["degraded"] is True
        assert result["dependency_status"]["recovery"]["reason"].endswith("database is locked")


def test_unavailable_journal_status_is_projected_without_creating_database(monkeypatch, tmp_path):
    from local_ai_hub.resilience import RecoveryJournal

    app = make_live_app(monkeypatch)
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "recovery.unavailable").touch()
    app.recovery = RecoveryJournal(state_dir)
    database = state_dir / "recovery.sqlite3"

    for result in (app.realtime_status(light=True), app.status()):
        assert result["success"] is False
        assert result["degraded"] is True
        assert result["dependency_status"]["recovery"]["degraded"] is True
        assert result["dependency_status"]["recovery"]["reason"] == "request journal is unavailable"
        assert result["recovery"]["counts"] == {}
        assert result["recovery"]["recent"] == []
        assert result["recovery"]["journal_available"] is False
        assert database.exists() is False


def test_live_status_http_route_reports_unavailable_journal_without_database_side_effect(
    monkeypatch, tmp_path
):
    from local_ai_hub.resilience import RecoveryJournal

    app = make_live_app(monkeypatch)
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "recovery.unavailable").touch()
    app.recovery = RecoveryJournal(state_dir)
    database = state_dir / "recovery.sqlite3"
    monkeypatch.setattr(http_server, "APP", app)

    handler = object.__new__(http_server.Handler)
    handler.headers = {}
    handler.command = "GET"
    handler.path = "/api/live/status?scope=process"
    handler.client_address = ("127.0.0.1", 23456)
    handler.server = None
    handler._reject_identity_fields = lambda _query: True
    handler._reject_retired_http_fields = lambda *_args: None
    handler._require_authorized = lambda: True
    handler._begin_trace = lambda *_args: None
    handler._finish_debug_trace = lambda *_args, **_kwargs: None
    handler._close_trace_context = lambda: None
    responses = []
    handler._send = lambda status, payload: responses.append((status, payload))

    http_server.Handler.do_GET(handler)

    assert len(responses) == 1
    status_code, result = responses[0]
    assert status_code == 200
    assert result["success"] is False
    assert result["degraded"] is True
    assert result["dependency_status"]["recovery"]["reason"] == "request journal is unavailable"
    assert result["recovery"]["counts"] == {}
    assert result["recovery"]["recent"] == []
    assert result["recovery"]["journal_available"] is False
    assert database.exists() is False


@pytest.mark.parametrize("journal_state", ["available", "unavailable_marker", "missing_schema"])
def test_status_endpoint_keeps_http_200_and_reports_temporary_journal_health(
    monkeypatch, tmp_path, journal_state
):
    from local_ai_hub.resilience import RecoveryJournal

    app = make_app()
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    database = state_dir / "recovery.sqlite3"
    original_database = None
    if journal_state == "unavailable_marker":
        (state_dir / "recovery.unavailable").touch()
    elif journal_state == "missing_schema":
        import sqlite3

        connection = sqlite3.connect(database)
        connection.close()
        original_database = database.read_bytes()
    app.recovery = RecoveryJournal(state_dir)
    journal_available = journal_state == "available"
    for component in http_server.READINESS_COMPONENTS:
        if not hasattr(app, component):
            setattr(app, component, object())
    if journal_available:
        app.recovery.begin("temporary-status-request", action="/api/reason", payload={"query": "synthetic"})

    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "detailed_diagnostics_enabled", lambda *_args, **_kwargs: True)

    def get(path):
        handler = object.__new__(http_server.Handler)
        handler.headers = {}
        handler.command = "GET"
        handler.path = path
        handler.client_address = ("127.0.0.1", 23456)
        handler.server = None
        handler._reject_identity_fields = lambda _query: True
        handler._reject_retired_http_fields = lambda *_args: None
        handler._require_authorized = lambda *_args, **_kwargs: True
        handler._begin_trace = lambda *_args: None
        handler._finish_debug_trace = lambda *_args, **_kwargs: None
        handler._close_trace_context = lambda: None
        responses = []
        handler._send = lambda status, payload: responses.append((status, payload))
        http_server.Handler.do_GET(handler)
        assert len(responses) == 1
        return responses[0]

    status_code, status = get("/api/status?scope=process")
    assert status_code == 200
    assert status["recovery"]["journal_available"] is journal_available
    if journal_available:
        assert status["success"] is True
        assert status["recovery"]["counts"] == {"running": 1}
        assert database.is_file()
        ready_code, ready = get("/ready")
        assert ready_code == 200
        assert ready["ready"] is True
    else:
        assert status["success"] is False
        assert status["degraded"] is True
        assert status["recovery"]["counts"] == {}
        assert status["recovery"]["recent"] == []
        if journal_state == "missing_schema":
            assert status["dependency_status"]["recovery"]["reason"].startswith(
                "incompatible recovery journal schema"
            )
        else:
            assert status["dependency_status"]["recovery"]["reason"] == "request journal is unavailable"
        if journal_state == "unavailable_marker":
            assert database.exists() is False
        else:
            assert database.is_file()
            assert database.read_bytes() == original_database
        ready_code, ready = get("/ready")
        assert ready_code == 503
        assert ready["ready"] is False
        if journal_state == "unavailable_marker":
            assert database.exists() is False
        else:
            assert database.read_bytes() == original_database


def test_degraded_health_routes_over_loopback_keep_200_and_readiness_503(
    monkeypatch, tmp_path
):
    import http.client

    from local_ai_hub.resilience import RecoveryJournal

    app = make_live_app(monkeypatch)
    app.config["security"] = {}
    app.logger = object()
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    marker = state_dir / "recovery.unavailable"
    marker.write_bytes(b"synthetic unavailable journal")
    app.recovery = RecoveryJournal(state_dir)
    for component in http_server.READINESS_COMPONENTS:
        if not hasattr(app, component):
            setattr(app, component, Probe(status={}, stats={}))
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "detailed_diagnostics_enabled", lambda *_args, **_kwargs: True)
    failures = []
    monkeypatch.setattr(
        http_server,
        "_log_http_failure",
        lambda _logger, method, path, exc, **_kwargs: failures.append((method, path, repr(exc))),
    )

    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    connection = http.client.HTTPConnection(*server.server_address, timeout=5)
    try:
        for path in ("/api/status?scope=process", "/api/live/status?scope=process&light=1"):
            connection.request("GET", path)
            response = connection.getresponse()
            payload = json.loads(response.read())
            assert response.status == 200, (payload, failures)
            assert payload["success"] is False
            assert payload["degraded"] is True
            assert payload["recovery"]["journal_available"] is False
            assert payload["recovery"]["counts"] == {}
            assert payload["recovery"]["recent"] == []

        connection.request("GET", "/ready")
        ready = connection.getresponse()
        ready_payload = json.loads(ready.read())
        assert ready.status == 503
        assert ready_payload["ready"] is False
        assert ready_payload["reason"] == "recovery_journal_unavailable"
        assert failures == []
        assert not (state_dir / "recovery.sqlite3").exists()
        assert marker.read_bytes() == b"synthetic unavailable journal"
    finally:
        connection.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_loopback_status_keeps_200_after_synthetic_completion_failure(
    monkeypatch, tmp_path
):
    import http.client

    from local_ai_hub.resilience import RecoveryJournal
    from local_ai_hub.sqlite_support import BoundedWriteTransaction

    app = make_live_app(monkeypatch)
    app.config["security"] = {}
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    journal = RecoveryJournal(state_dir)
    app.recovery = journal
    claim = journal.begin(
        "completion-timeout-status",
        action="/api/reason",
        payload={"query": "synthetic"},
    )
    assert claim["claimed"] is True

    original_commit = BoundedWriteTransaction.commit

    def exceed_completion_budget(transaction: BoundedWriteTransaction) -> None:
        if transaction.rollback_label == "recovery journal completion":
            raise sqlite3.OperationalError("synthetic commit failure")
        original_commit(transaction)

    with monkeypatch.context() as patch:
        patch.setattr(BoundedWriteTransaction, "commit", exceed_completion_budget)
        journal.finish(
            "completion-timeout-status",
            True,
            response={"success": True, "synthetic": True},
        )
        with journal._changed:
            assert journal._changed.wait_for(lambda: journal._journal_unavailable, timeout=3)

    assert journal._writer_error is not None
    assert isinstance(journal._writer_error, sqlite3.OperationalError)
    assert not (state_dir / "recovery.unavailable").exists()
    database = state_dir / "recovery.sqlite3"
    database_before = database.read_bytes()
    for component in http_server.READINESS_COMPONENTS:
        if not hasattr(app, component):
            setattr(app, component, Probe(status={}, stats={}))
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "detailed_diagnostics_enabled", lambda *_args, **_kwargs: True)

    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    connection = http.client.HTTPConnection(*server.server_address, timeout=5)
    try:
        for path in ("/api/status?scope=process", "/api/live/status?scope=process&light=1"):
            connection.request("GET", path)
            response = connection.getresponse()
            payload = json.loads(response.read())
            assert response.status == 200, payload
            assert payload["success"] is False
            assert payload["degraded"] is True
            assert payload["recovery"]["journal_available"] is False
            assert payload["recovery"]["writer_error_type"] == "OperationalError"
            assert payload["recovery"]["journal_unavailable_reason"] == "request journal completion write failed"
            assert payload["dependency_status"]["recovery"]["reason"] == "request journal completion write failed"
            assert "synthetic commit failure" not in json.dumps(payload)
            assert payload["recovery"]["counts"] == {}
            assert payload["recovery"]["recent"] == []

        connection.request("GET", "/ready")
        ready = connection.getresponse()
        ready_payload = json.loads(ready.read())
        assert ready.status == 503
        assert ready_payload["reason"] == "recovery_journal_unavailable"
        assert ready_payload["retryable"] is False
        assert database.read_bytes() == database_before
        assert not (state_dir / "recovery.unavailable").exists()
    finally:
        connection.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        journal.close()


def test_live_status_refresh_locks_are_isolated_by_scope(monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    app = make_live_app(monkeypatch)

    def slow_window_telemetry(*, scope, light):
        if scope == "window":
            entered.set()
            assert release.wait(2.0)
        return {"events": 1}

    app.telemetry.realtime_summary = slow_window_telemetry
    window_refresh = threading.Thread(
        target=lambda: app.realtime_status(light=True, scope="window")
    )
    window_refresh.start()
    try:
        assert entered.wait(1.0)
        process_status = app.realtime_status(light=True, scope="process")
    finally:
        release.set()
        window_refresh.join(2.0)

    assert process_status["hub_online"] is True
    assert process_status.get("snapshot_warming") is not True
    assert not window_refresh.is_alive()


@pytest.mark.parametrize("previously_degraded", [False, True])
def test_expired_live_status_cache_preserves_last_health_while_refresh_runs(monkeypatch, previously_degraded):
    entered = threading.Event()
    release = threading.Event()
    app = make_live_app(monkeypatch)
    app.realtime_status(light=True)
    cache_key = live_status_cache_key(app, light=True)
    cached_at, cached_data = app._live_status_cache[cache_key]
    cached_data = dict(cached_data)
    cached_data["degraded"] = previously_degraded
    app._live_status_cache[cache_key] = (cached_at - 6.0, cached_data)

    def slow_status():
        entered.set()
        assert release.wait(1.0)
        return {"state": "refreshed"}

    app.scheduler = Probe(status=slow_status)
    refresh = threading.Thread(target=lambda: app.realtime_status(light=True))
    refresh.start()
    try:
        assert entered.wait(1.0)
        stale_results, max_elapsed = read_concurrent(lambda: app.realtime_status(light=True))
    finally:
        release.set()
        refresh.join(1.0)

    assert max_elapsed < 0.2
    assert len(stale_results) == 12
    assert all(result["snapshot_cached"] is True for result in stale_results)
    assert all(result["snapshot_stale"] is True for result in stale_results)
    assert all(result["status_age_ms"] >= 6000 for result in stale_results)
    assert all(result["degraded"] is previously_degraded for result in stale_results)
    assert all(result["hub_online"] is True for result in stale_results)
    assert all(result["success"] is True for result in stale_results)
    assert all(result["status_code"] == 200 for result in stale_results)
    assert all(result["terminal"] is False for result in stale_results)
    assert all(result["retryable"] is True for result in stale_results)
    assert all(result["error"] == "status snapshot is stale" for result in stale_results)


def test_live_status_slow_dependency_returns_degraded_within_deadline(monkeypatch):
    runtime = RuntimeProbe()

    def slow_online():
        time.sleep(0.12)
        return True

    runtime.is_online = slow_online
    app = make_live_app(monkeypatch, runtime=runtime)
    monkeypatch.setattr(app_module, "_STATUS_DEPENDENCY_TIMEOUT_SECONDS", 0.02)
    monkeypatch.setattr(app_module, "_STATUS_RUNTIME_ONLINE_TIMEOUT_SECONDS", 0.02)

    started = time.monotonic()
    result = app.realtime_status(light=True)

    assert time.monotonic() - started < 0.30
    assert result["degraded"] is True
    assert result["success"] is False
    assert result["dependency_status"]["runtime.online"]["degraded"] is True


def test_cached_status_snapshot_does_not_requery_agent_state():
    app = make_app()
    first = app.status()
    app._agent_state_summary = lambda: (_ for _ in ()).throw(AssertionError("unexpected status dependency call"))

    cached = app.status()

    assert cached["agent_state"] == first["agent_state"]
    assert cached["snapshot_cached"] is True


def test_concurrent_status_requests_share_one_snapshot_build():
    entered = threading.Event()
    release = threading.Event()

    def slow_status():
        entered.set()
        assert release.wait(1.0)
        return {"state": "ready"}

    scheduler = Probe(status=slow_status)
    app = make_app(scheduler=scheduler)
    results = []
    first = threading.Thread(target=lambda: results.append(app.status()))
    second = threading.Thread(target=lambda: results.append(app.status()))

    first.start()
    assert entered.wait(1.0)
    second.start()
    try:
        time.sleep(0.03)
        assert scheduler.calls["status"] == 1
    finally:
        release.set()
        first.join(1.0)
        second.join(1.0)

    assert len(results) == 2
    assert scheduler.calls["status"] == 1


def test_live_status_cache_covers_normal_dashboard_poll_interval(monkeypatch):
    now = [10.0]
    monkeypatch.setattr(app_module.time, "monotonic", lambda: now[0])
    app = make_live_app(monkeypatch)

    app.realtime_status(light=True)
    calls_after_first_snapshot = dict(app.runtime.calls)
    now[0] += 1.1
    cached = app.realtime_status(light=True)

    assert cached["snapshot_cached"] is True
    assert app.runtime.calls == calls_after_first_snapshot


def test_full_realtime_status_reads_vram_snapshot_without_forcing_probe(monkeypatch):
    calls = []
    app = make_live_app(monkeypatch)
    app.vram_balancer = SimpleNamespace(
        status=lambda *, force=False: calls.append(force) or {"telemetry_stale": True},
    )
    result = app.realtime_status(light=False)
    assert calls == [False]
    assert result["vram_balancer"]["telemetry_stale"] is True


def test_unavailable_journal_status_read_degrades_without_disabling_journal(monkeypatch):
    app = make_live_app(monkeypatch)
    app.recovery = Probe(status={"journal_available": True, "status_available": False, "counts": {}, "recent": []})
    for result in (app.realtime_status(light=True), app.status()):
        assert result["recovery"]["journal_available"] is True
        assert result["dependency_status"]["recovery"]["degraded"] is True
        assert result["dependency_status"]["recovery"]["reason"] == "request journal status is unavailable"


def test_status_distinguishes_task_management_from_text_models(tmp_path, monkeypatch):
    app = make_app()
    app.config = {"features": {"tasks": True, "local_models": False},
                  "server": {"state_dir": str(tmp_path)}}
    app.repo_state = Probe(stats={})
    manifest = {"schema_version": 1, "generation_id": "test", "profile": "low",
                "tasks": {}, "capabilities": {}, "available_kinds": []}
    monkeypatch.setattr("local_ai_hub.model_capability_matrix.load_execution_manifest",
                        lambda _config, **_kwargs: manifest)
    for result in (app.capabilities(), app.realtime_status()):
        assert result["features"]["tasks"] is True
        assert result["features"]["text_model_tasks"] is False


def test_full_status_uses_authoritative_basalt_inventory_even_when_legacy_runtime_offline():
    from local_ai_hub.http_admin import HTTPAdminMixin

    runtime = RuntimeProbe(online=False)
    resident = {"name": "basalt:35b", "backend": "basalt-cuda", "status": "loaded",
                "context_length": 32768, "placement_observed": False}
    runtime.loaded_model_inventory = lambda **_kwargs: {
        "backend_available": True, "complete": True, "models": [resident],
    }
    runtime.loaded_model_details = lambda: []
    app = make_app(runtime=runtime)
    result = app.status()
    expected = HTTPAdminMixin._resident_model_snapshot(runtime)
    assert result["ollama_online"] is False
    assert result["loaded_models"] == ["basalt:35b"]
    assert result["loaded_model_details"] == expected["loaded_model_details"]
    assert result["loaded_model_details"][0]["context_length"] == 32768
    assert result["loaded_models_available"] is True
    assert result["loaded_model_inventory_partial"] is False


def test_full_status_exposes_partial_resident_inventory_and_unknown_empty_separately():
    runtime = RuntimeProbe(online=False)
    runtime.loaded_model_inventory = lambda **_kwargs: {
        "backend_available": True, "complete": False,
        "models": [{"name": "known", "backend": "basalt-cuda", "status": "loaded"}],
    }
    partial = make_app(runtime=runtime).status()
    assert partial["loaded_models"] == ["known"]
    assert partial["loaded_models_available"] is False
    assert partial["loaded_model_inventory_partial"] is True
    runtime.loaded_model_inventory = lambda **_kwargs: {"backend_available": False, "complete": False, "models": []}
    unknown = make_app(runtime=runtime).status()
    assert unknown["loaded_models"] == []
    assert unknown["loaded_models_available"] is False
    assert unknown["loaded_model_inventory_partial"] is False
    runtime.loaded_model_inventory = lambda **_kwargs: {"backend_available": True, "complete": True, "models": []}
    empty = make_app(runtime=runtime).status()
    assert empty["loaded_models"] == []
    assert empty["loaded_models_available"] is True
    assert empty["loaded_model_inventory_partial"] is False


@pytest.mark.parametrize('state',['cold','resident','unverified','incomplete','unavailable'])
def test_full_status_reports_native_installation_and_residency_without_falsifying_legacy_online(state):
    from unittest.mock import Mock
    model='basalt:fixture'
    runtime=RuntimeProbe(online=False)
    runtime.basalt=SimpleNamespace(supports=lambda target: target==model) if state!='unavailable' else None
    listing={'complete':state!='incomplete','models':[{'name':model,'backend':'basalt-cuda','installed':True,
        'digest':None if state=='unverified' else 'a'*64}]}
    resident_rows=[] if state not in {'resident','unverified'} else [{'name':model,'backend':'basalt-cuda','status':'loaded',
        'context_length':65536,'placement_observed':False,'identity_verified':state=='resident',
        'digest':'a'*64 if state=='resident' else None}]
    runtime.model_listing_inventory=Mock(return_value=listing)
    runtime.loaded_model_inventory=Mock(return_value={'complete':state not in {'incomplete','unavailable'},
        'backend_available':state not in {'incomplete','unavailable'},'models':resident_rows})
    runtime.ensure_running=Mock(side_effect=AssertionError('passive status must not start a provider'))
    app=make_app(runtime=runtime)
    app.config['basalt']={'enabled':True,'models':{model:{'pack':'fixture.basalt','alias':'fixture','executable':'fixture.exe','python':'fixture-python.exe'}}}
    result=app.status()
    assert result['ollama_online'] is False and result['online'] is False and result['ollama_version'] is None
    backend=result['native_backend']
    assert backend['enabled'] is True and backend['configured_models']==1
    assert backend['provider_available'] is (state!='unavailable')
    row=backend['models'][0]
    assert row['name']==model and 'digest' not in row
    if state in {'incomplete','unavailable'}:
        assert row['installed'] is None and row['artifact_identity_verified'] is None
        assert row['resident'] is None and backend['running'] is None
        assert result['installed_models']==[]
    else:
        assert row['installed'] is True and row['artifact_identity_verified'] is (state!='unverified')
        assert row['resident'] is (state in {'resident','unverified'})
        assert row['resident_identity_verified'] is (True if state=='resident' else False if state=='unverified' else None)
        assert backend['running'] is (state in {'resident','unverified'})
        assert result['installed_models']==[model]
    assert runtime.model_listing_inventory.call_count==int(state!='unavailable')
    assert runtime.loaded_model_inventory.call_count==1
    runtime.ensure_running.assert_not_called()


@pytest.fixture
def real_counter_preprocessor(tmp_path):
    from local_ai_hub.preprocess import ProjectPreprocessor

    worker = ProjectPreprocessor(
        {"server": {"state_dir": str(tmp_path / "preprocess")},
         "preprocessing": {"enabled": False}},
        None, None, SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
        None, None,
    )
    try:
        yield worker
    finally:
        assert worker.close()


def test_real_preprocessing_live_counters_are_detached_and_db_free(
    real_counter_preprocessor, monkeypatch
):
    worker = real_counter_preprocessor
    with worker._stats_lock:
        worker._stats.update({"steps": 7, "file_card_hits": 4,
                              "gpu_card_steps": 1})
    def forbidden(*_args, **_kwargs):
        pytest.fail("live counters must not read the registry or full stats")

    with monkeypatch.context() as patch:
        patch.setattr(worker, "_connect", forbidden)
        patch.setattr(worker, "stats", forbidden)
        first = worker.live_counters()
        assert first["scope"] == "process_local_since_hub_start"
        assert 0 < first["sampled_at"] <= time.time()
        assert first["counters"]["steps"] == 7
        first["counters"]["steps"] = 999
        with worker._stats_lock:
            worker._stats["steps"] += 1
        second = worker.live_counters()
        assert second["counters"]["steps"] == 8
        assert second["counters"]["file_card_hits"] == 4
        assert second["sampled_at"] >= first["sampled_at"]


def test_live_counter_snapshot_uses_the_stats_lock(real_counter_preprocessor, monkeypatch):
    worker = real_counter_preprocessor
    lock = worker._stats_lock
    attempted = threading.Event()
    finished = threading.Event()
    receipts = []

    class ObservedLock:
        def __enter__(self):
            attempted.set()
            lock.acquire()

        def __exit__(self, *_args):
            lock.release()

    monkeypatch.setattr(worker, "_stats_lock", ObservedLock())

    def read():
        try:
            receipts.append(worker.live_counters())
        except AttributeError as exc:
            receipts.append(exc)
        finally:
            finished.set()

    with lock:
        worker._stats.update({"steps": 1, "file_card_hits": 1})
        thread = threading.Thread(target=read)
        thread.start()
        assert attempted.wait(1.0), "counter sampler did not acquire the stats lock"
        assert not finished.is_set()
        worker._stats.update({"steps": 2, "file_card_hits": 2})
    thread.join(1.0)
    assert finished.is_set()
    assert receipts[0]["counters"]["steps"] == receipts[0]["counters"]["file_card_hits"] == 2


@pytest.mark.parametrize("scope", ["process", "window"])
@pytest.mark.parametrize("restricted", [False, True])
def test_light_status_projects_real_preprocessing_work_without_full_stats(
    real_counter_preprocessor, monkeypatch, scope, restricted
):
    worker = real_counter_preprocessor
    with worker._stats_lock:
        worker._stats.update({
            "steps": 7, "gpu_card_steps": 1, "file_card_hits": 4,
            "module_failures": 0, "errors": -1, "yields": True,
            "rag_steps": 1.5, "unpublished_counter": 11,
            "diagnostic": "synthetic internal marker",
        })
    app = make_live_app(monkeypatch)
    app.preprocessor = worker
    if restricted:
        app.config["security"] = {"allowed_roots": []}
    calls = []
    reader = getattr(worker, "live_counters", None)
    if callable(reader):
        def observe():
            calls.append("live")
            return reader()
        monkeypatch.setattr(worker, "live_counters", observe)
    def full_stats():
        calls.append("full")
        raise AssertionError("light status must not read full stats")
    monkeypatch.setattr(worker, "stats", full_stats)

    result = app.realtime_status(light=True, scope=scope)
    assert result["preprocessing"]["success"] is True
    assert result["dependency_status"]["preprocessing.stats"]["degraded"] is False
    if restricted:
        assert "live_counters" not in result["preprocessing"]
        assert calls == []
        return
    receipt = result["preprocessing"]["live_counters"]
    assert calls == ["live"]
    assert receipt["scope"] == "process_local_since_hub_start"
    assert 0 < receipt["sampled_at"] <= time.time()
    counts = receipt["counters"]
    assert {key: counts[key] for key in ("steps", "gpu_card_steps", "file_card_hits", "module_failures")} == {
        "steps": 7, "gpu_card_steps": 1, "file_card_hits": 4, "module_failures": 0}
    assert set(counts).isdisjoint({"errors", "yields", "rag_steps", "unpublished_counter", "diagnostic"})
    assert "file_card_generations" in counts and counts["file_card_generations"] == 0
    assert "db_maintenance_runs" not in counts



def _overlap_preprocessing_status_reads(app, worker, monkeypatch, *,
                                        first_light, second_light, restrict_second=False,
                                        first_scope="process", second_scope="process"):
    # Observe the real dependency executor scheduling boundary, not a mock
    # result or a fixed sleep. Keep the first actual reader in flight until
    # the second app snapshot has attempted its own reader admission.
    import local_ai_hub.app_status as status_module

    entered, release, second_scheduled = (threading.Event() for _ in range(3))
    original_readers = {True: worker.live_counters, False: worker.stats}
    call_types = []
    read_lock = threading.Lock()
    for light, reader in original_readers.items():
        def observe(light=light, reader=reader):
            with read_lock:
                call_types.append(light)
                first = len(call_types) == 1
            if first:
                entered.set()
                assert release.wait(5.0)
            return reader()
        monkeypatch.setattr(worker, "live_counters" if light else "stats", observe)

    original_schedule = status_module._schedule_status_dependency
    results = {}
    errors = []

    def read(label, light, scope):
        try:
            results[label] = app.realtime_status(light=light, scope=scope)
        except Exception as exc:
            errors.append(exc)

    first = threading.Thread(target=read, args=("first", first_light, first_scope))
    second = threading.Thread(target=read, args=("second", second_light, second_scope))

    def schedule(*args, **kwargs):
        handle = original_schedule(*args, **kwargs)
        key = kwargs["key"]
        if (threading.current_thread() is second
                and (key == "preprocessing.stats" or key.endswith(":preprocessing.stats"))):
            second_scheduled.set()
        return handle

    monkeypatch.setattr(status_module, "_schedule_status_dependency", schedule)
    first.start()
    try:
        assert entered.wait(2.0)
        if restrict_second:
            app.config["security"] = {"allowed_roots": []}
        second.start()
        assert second_scheduled.wait(3.0)
    finally:
        release.set()
        first.join(5.0)
        if second.ident is not None:
            second.join(5.0)
    assert not first.is_alive() and not second.is_alive()
    assert not errors
    assert set(results) == {"first", "second"}
    for result in results.values():
        assert result["preprocessing"]["success"] is True
        assert result["dependency_status"]["preprocessing.stats"]["degraded"] is False
    return results, call_types


@pytest.mark.parametrize("first_light", [False, True])
def test_preprocessing_live_and_full_status_do_not_coalesce_incompatible_reads(
    real_counter_preprocessor, monkeypatch, first_light
):
    worker = real_counter_preprocessor
    with worker._stats_lock:
        worker._stats["steps"] = 7
    app = make_live_app(monkeypatch)
    app.preprocessor = worker
    results, calls = _overlap_preprocessing_status_reads(
        app, worker, monkeypatch, first_light=first_light, second_light=not first_light)
    light = results["first" if first_light else "second"]["preprocessing"]
    full = results["second" if first_light else "first"]["preprocessing"]
    assert light["live_counters"]["counters"]["steps"] == 7
    assert "file_refs" not in light
    assert full["file_refs"] == 0 and full["steps"] == 7
    assert "live_counters" not in full and "counters" not in full
    assert calls == [first_light, not first_light]


def test_restricted_full_live_snapshot_does_not_join_unscoped_global_stats(
    real_counter_preprocessor, monkeypatch
):
    worker = real_counter_preprocessor
    with worker._stats_lock:
        worker._stats["steps"] = 7
    app = make_live_app(monkeypatch)
    app.preprocessor = worker
    results, calls = _overlap_preprocessing_status_reads(
        app, worker, monkeypatch, first_light=False, second_light=False, restrict_second=True)
    assert results["first"]["preprocessing"]["file_refs"] == 0
    assert results["first"]["preprocessing"]["steps"] == 7
    restricted = results["second"]["preprocessing"]
    assert restricted["scope_complete"] is True
    assert "file_refs" not in restricted and "steps" not in restricted
    assert "live_counters" not in restricted and "counters" not in restricted
    assert calls == [False]


@pytest.mark.parametrize("light", [False, True])
def test_identical_process_local_preprocessing_reads_still_coalesce_across_status_scopes(
    real_counter_preprocessor, monkeypatch, light
):
    worker = real_counter_preprocessor
    app = make_live_app(monkeypatch)
    app.preprocessor = worker
    results, calls = _overlap_preprocessing_status_reads(
        app, worker, monkeypatch, first_light=light, second_light=light,
        first_scope="process", second_scope="window")
    assert calls == [light]
    if light:
        assert results["first"]["preprocessing"]["live_counters"] == results["second"]["preprocessing"]["live_counters"]
    else:
        assert results["first"]["preprocessing"]["file_refs"] == results["second"]["preprocessing"]["file_refs"] == 0


def test_full_status_cache_does_not_reuse_different_security_scope(
    real_counter_preprocessor, monkeypatch
):
    worker = real_counter_preprocessor
    app = make_app()
    app.preprocessor = worker
    first = app.status()
    assert first["preprocessing"]["file_refs"] == 0
    app.config["security"] = {"allowed_roots": []}
    restricted = app.status()
    assert restricted["preprocessing"] == {"scope": "authorized_registered", "available": False}
    assert restricted["snapshot_cached"] is False
    assert app.status()["snapshot_cached"] is True
    app.config["security"] = {}
    restored = app.status()
    assert restored["preprocessing"]["file_refs"] == 0
    assert restored["snapshot_cached"] is False


def test_full_status_scope_change_does_not_return_stale_unscoped_snapshot(
    real_counter_preprocessor, monkeypatch
):
    app = make_app()
    app.preprocessor = real_counter_preprocessor
    assert app.status()["preprocessing"]["file_refs"] == 0
    app.config["security"] = {"allowed_roots": []}
    with app._status_full_cache_lock:
        restricted = app.status()
    assert restricted["snapshot_warming"] is True
    assert "file_refs" not in restricted.get("preprocessing", {})
    assert app.status()["preprocessing"] == {"scope": "authorized_registered", "available": False}



def test_full_status_uses_immutable_entry_preprocessing_authorization(
    real_counter_preprocessor, monkeypatch
):
    worker = real_counter_preprocessor
    app = make_app()
    app.preprocessor = worker
    app.config["security"] = {"allowed_roots": []}
    entered, release = threading.Event(), threading.Event()

    def online():
        entered.set()
        assert release.wait(3.0)
        return True

    app.runtime.is_online = online
    results = []
    thread = threading.Thread(target=lambda: results.append(app.status()))
    thread.start()
    try:
        assert entered.wait(1.0)
        # This request was admitted under the restrictive configuration.
        app.config["security"] = {}
    finally:
        release.set()
        thread.join(5.0)
    assert not thread.is_alive() and len(results) == 1
    assert results[0]["preprocessing"] == {"scope": "authorized_registered", "available": False}
    assert app.status()["preprocessing"]["file_refs"] == 0


def test_restricted_full_status_does_not_join_timed_out_unscoped_preprocessing_reader(
    real_counter_preprocessor, monkeypatch
):
    import local_ai_hub.app_status as status_module

    worker = real_counter_preprocessor
    app = make_app()
    app.preprocessor = worker
    entered, release, completed = (threading.Event() for _ in range(3))
    reader = worker.stats

    def slow_stats():
        entered.set()
        try:
            assert release.wait(5.0)
            return reader()
        finally:
            completed.set()

    original_timeout = status_module._status_dependency_timeout_seconds
    monkeypatch.setattr(status_module, "_status_dependency_timeout_seconds",
                        lambda key: 0.1 if key == "preprocessing" else original_timeout(key))
    monkeypatch.setattr(worker, "stats", slow_stats)
    try:
        ordinary = app.status()
        assert entered.is_set() and not completed.is_set()
        assert ordinary["dependency_status"]["preprocessing"]["degraded"] is True
        # Explicitly expire the outer snapshot to exercise the dependency fence
        # independently of the separate full-status cache correction.
        app._status_full_cache.clear()
        app.config["security"] = {"allowed_roots": []}
        restricted = app.status()
        assert restricted["preprocessing"] == {"scope": "authorized_registered", "available": False}
        assert restricted["dependency_status"]["preprocessing"]["degraded"] is False
        assert not completed.is_set()
    finally:
        release.set()
        assert completed.wait(3.0)

