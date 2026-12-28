from __future__ import annotations

import contextvars
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from capability_evidence_support import config as evidence_config
from local_ai_hub.model_capability_matrix import execution_settings_identity
from local_ai_hub.operational_mode import set_operational_mode
from local_ai_hub.scheduler import AffinityScheduler, QueueFullError, SchedulerCancelledError, SchedulerTimeoutError


def _fixture(tmp_path, *, prepare=None):
    config = {**evidence_config(),
              "server": {"state_dir": str(tmp_path)}, "ollama": {"enabled": True},
              "models": {"fast_code": "small:1.5b"},
              "model_execution": {"fast": {"context_tokens": 4096, "max_context_tokens": 4096}},
              "scheduler": {"switch_cooldown_seconds": 0}}
    payload = {"model": "small:1.5b", "options": {"num_gpu": 0, "num_thread": 1, "num_ctx": 4096, "num_predict": 64}}
    source = {}
    path = tmp_path / "model-capability-evidence.json"
    resource = {"route_kind": "runtime_cpu", "model": payload["model"], "provider": "ollama",
                "device_kind": "cpu", "model_digest": "a" * 64, "model_size_bytes": 90_000_000,
                "required_memory_bytes": 256_000_000, "cpu_threads": 1,
                "execution_settings_hash": execution_settings_identity(payload), "payload": payload}
    prepared = []
    strategy_prepared = []

    def prepare_model(model, **kwargs):
        assert kwargs["unload_others"] is False
        admission = kwargs["execution_admission"]
        assert admission["state"] == "accepted" and admission["owner"] and admission["lease_id"]
        prepared.append((model, admission))
        return prepare(model, kwargs) if prepare else []

    def prepare_model_for_strategy(model, *, task_strategy, **kwargs):
        strategy_prepared.append((model, task_strategy))
        return prepare_model(model, **kwargs)

    runtime = SimpleNamespace(
        loaded_models=lambda: [], loaded_model_details=lambda: [], prepare_model=prepare_model,
        prepare_model_for_strategy=prepare_model_for_strategy,
        strategy_prepared=strategy_prepared,
        installed_models=lambda: ["small:1.5b"],
        resource_status=lambda: pytest.fail("explicit CPU work queried GPU memory"),
        cpu_resource_status=lambda: {"available": True, "sample_age_seconds": 0.1, "cpu_usage_percent": 5,
                                     "logical_cores": 8, "memory_total_bytes": 16 * 1024**3,
                                     "memory_available_bytes": 12 * 1024**3},
    )
    scheduler = AffinityScheduler(runtime, config)
    return scheduler, resource, prepared, source, path


def test_explicit_cpu_dispatch_preserves_caller_context_and_does_not_claim_external_gpu(tmp_path):
    marker = contextvars.ContextVar("preparation_owner", default="missing")
    expected = []

    def prepare(_model, kwargs):
        expected.append(marker.get())
        assert kwargs["deadline"] > 0
        return []

    scheduler, resource, prepared, _source, _path = _fixture(tmp_path, prepare=prepare)
    scheduler._external_gpu_blocks_scheduler = lambda: True
    scheduler._claim_internal_gpu = lambda: pytest.fail("CPU execution tried to claim GPU ownership")
    marker.set("independent physical owner")
    try:
        result = scheduler.submit(resource["model"], source="test", execute=lambda: {"success": True},
                                  wait_timeout=2, execution_resource=resource)
        assert result["success"] and expected == ["independent physical owner"]
        assert len(prepared) == len(scheduler._background_cpu_leases) == 1
        assert not scheduler._internal_gpu_uncertain
        scheduler.submit(resource["model"], source="test", execute=lambda: {"success": True},
                         wait_timeout=2, execution_resource=resource)
        assert len(prepared) == len(scheduler._background_cpu_leases) == 1
    finally:
        scheduler.close()


def test_scheduler_passes_task_strategy_to_runtime_preparation(tmp_path):
    scheduler, resource, _prepared, _source, _path = _fixture(tmp_path)
    scheduler.runtime.supports_task_strategy_routing = True
    try:
        result = scheduler.submit(
            resource["model"], source="strategy-test", execute=lambda: {"success": True},
            wait_timeout=2, execution_resource=resource, task_strategy="fast",
        )
        assert result["success"] is True
        again = scheduler.submit(
            resource["model"], source="strategy-test", execute=lambda: {"success": True},
            wait_timeout=2, execution_resource=resource, task_strategy="fast",
        )
        assert again["success"] is True
        switched = scheduler.submit(
            resource["model"], source="strategy-test", execute=lambda: {"success": True},
            wait_timeout=2, execution_resource=resource, task_strategy="smart",
        )
        assert switched["success"] is True
        assert scheduler.runtime.strategy_prepared == [
            (resource["model"], "fast"), (resource["model"], "smart"),
        ]
    finally:
        scheduler.close()


def test_cpu_resource_envelope_needs_no_quality_manifest(tmp_path):
    scheduler, resource, _prepared, _source, path = _fixture(tmp_path)
    path.write_text("unavailable")
    try:
        validated = scheduler._validated_execution_resource(resource["model"], resource)
        assert validated["model"] == resource["model"]
        assert validated["required_memory_bytes"] == resource["required_memory_bytes"]
    finally:
        scheduler.close()


def test_definitive_capacity_rejection_finishes_before_dispatch(tmp_path):
    scheduler, resource, prepared, _source, _path = _fixture(tmp_path)
    scheduler._claim_cpu_execution = lambda _resource, **_kwargs: {
        "state": "rejected", "reason": "cpu_memory_estimate_unavailable", "retryable": False,
    }
    try:
        result = scheduler.submit(
            resource["model"], source="test", execute=lambda: pytest.fail("rejected job executed"),
            wait_timeout=2, execution_resource=resource,
        )
        assert result["success"] is False
        assert result["operation_not_started"] is True
        assert result["terminal"] is True and result["retryable"] is False
        assert result["admission"]["reason"] == "cpu_memory_estimate_unavailable"
        assert not prepared and not scheduler._pending
    finally:
        scheduler.close()


@pytest.mark.parametrize("failure", ["missing_telemetry", "invalid_identity", "changed_payload", "wrong_budget", "gaming"])
def test_cpu_resource_admission_checks_live_requirements_before_loading(tmp_path, failure):
    scheduler, resource, prepared, source, path = _fixture(tmp_path)
    if failure == "missing_telemetry":
        scheduler.runtime.cpu_resource_status = lambda: {"available": False}
    elif failure == "invalid_identity":
        resource["model_digest"] = "not-a-runtime-digest"
    elif failure == "changed_payload":
        resource["payload"]["options"]["num_thread"] = 2
    elif failure == "wrong_budget":
        resource["required_memory_bytes"] = 1
    else:
        set_operational_mode(tmp_path, "gaming")
    try:
        with pytest.raises((QueueFullError, ValueError)):
            scheduler.submit(resource["model"], source="test", execute=lambda: pytest.fail("denied job executed"),
                             wait_timeout=1, execution_resource=resource)
        assert not prepared and not scheduler._background_cpu_leases
    finally:
        scheduler.close()


def test_cpu_timeout_keeps_resident_lease_until_confirmed_unload(tmp_path):
    scheduler, resource, _prepared, _source, _path = _fixture(tmp_path)
    entered, finish = threading.Event(), threading.Event()

    def execute():
        entered.set()
        assert finish.wait(3)
        return {"success": True}

    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            call = pool.submit(scheduler.submit, resource["model"], source="test", execute=execute,
                               wait_timeout=0.15, execution_resource=resource)
            assert entered.wait(2)
            status = scheduler.status()
            assert status["cpu_execution"]["inflight"] == 1 and status["gpu_admission_state"] == "available"
            with pytest.raises(SchedulerTimeoutError) as error:
                call.result(timeout=2)
            assert not error.value.job.done.is_set() and len(scheduler._background_cpu_leases) == 1
            finish.set()
            assert error.value.job.done.wait(2)
        assert len(scheduler._background_cpu_leases) == 1, "completed inference leaves its weights resident"
        scheduler.runtime.unload_model = lambda *_args, **_kwargs: True
        scheduler.runtime.loaded_model_inventory = lambda **_kwargs: {"complete": False, "models": []}
        scheduler._perform_idle_unload(resource["model"])
        assert len(scheduler._background_cpu_leases) == 1, "an accepted stop is not confirmed absence"
        scheduler.runtime.loaded_model_inventory = lambda **_kwargs: {
            "complete": True, "backend_available": True, "errors": {}, "models": [],
        }
        scheduler._perform_idle_unload(resource["model"])
        assert not scheduler._background_cpu_leases and not scheduler._cpu_model_leases
    finally:
        finish.set()
        scheduler.close()


def test_cpu_unknown_result_holds_lease_and_blocks_same_model_without_poisoning_gpu(tmp_path):
    scheduler, resource, prepared, _source, _path = _fixture(tmp_path)
    try:
        first = scheduler.submit(resource["model"], source="test", execute=lambda: {"success": False, "outcome_unknown": True},
                                 wait_timeout=2, execution_resource=resource)
        assert first["outcome_unknown"] and not scheduler._internal_gpu_uncertain
        assert scheduler._idle_owned_model is None
        with scheduler._cond:
            assert scheduler._claim_idle_unload(float("inf")) is None
        second = scheduler.submit(resource["model"], source="test", execute=lambda: pytest.fail("unknown CPU work duplicated"),
                                  wait_timeout=2, execution_resource=resource)
        assert second["error_code"] == "cpu_outcome_unknown" and second["outcome_unknown"]
        assert len(prepared) == len(scheduler._background_cpu_leases) == 1
    finally:
        scheduler.close()


def test_unclassified_preparation_failure_reports_only_exception_type(tmp_path):
    def prepare(_model, _kwargs):
        raise ValueError("private native command details")

    scheduler, resource, _prepared, _source, _path = _fixture(tmp_path, prepare=prepare)
    try:
        scheduler.submit(resource["model"], source="test", execute=lambda: pytest.fail("unexpected generation"),
                         wait_timeout=2, execution_resource=resource)
        failure = scheduler._last_model_preparation_failure
        assert failure["reason"] == "unclassified_failure"
        assert failure["exception_type"] == "ValueError"
        assert failure["generation_dispatched"] is False
        assert "private native command details" not in str(failure)
    finally:
        scheduler.close()


def test_preparation_failure_after_cpu_load_retains_lease_and_unknown_result(tmp_path):
    from local_ai_hub.ollama_models import ModelPreparationAdmissionRejected

    def prepare(_model, _kwargs):
        error = ModelPreparationAdmissionRejected({"state": "rejected", "reason": "placement_unverified"})
        error.operation_not_started = False
        raise error

    scheduler, resource, _prepared, _source, _path = _fixture(tmp_path, prepare=prepare)
    try:
        result = scheduler.submit(resource["model"], source="test", execute=lambda: pytest.fail("unverified residency executed"),
                                  wait_timeout=2, execution_resource=resource)
        assert not result["success"] and result["outcome_unknown"] and not scheduler._internal_gpu_uncertain
        assert len(scheduler._background_cpu_leases) == 1
    finally:
        scheduler.close()


def test_confirmed_unstarted_preparation_is_reported_to_caller(tmp_path):
    from local_ai_hub.ollama_models import ModelPreparationNotStarted

    def prepare(_model, _kwargs):
        raise ModelPreparationNotStarted("admission declined")

    scheduler, resource, _prepared, _source, _path = _fixture(tmp_path, prepare=prepare)
    try:
        result = scheduler.submit(resource["model"], source="test",
            execute=lambda: pytest.fail("unstarted preparation dispatched"),
            wait_timeout=2, execution_resource=resource)
        assert result["operation_not_started"] and result["request_not_sent"]
        assert not result.get("outcome_unknown")
        assert scheduler._last_model_preparation_failure["reason"] == "preparation_not_started"
        assert not scheduler._background_cpu_leases
    finally:
        scheduler.close()


def test_native_ram_refusal_defers_card_without_spending_an_attempt(tmp_path):
    from local_ai_hub.basalt_runtime import _safe_preparation_error
    from local_ai_hub.preprocess_card_store import PreprocessCardStoreMixin

    def prepare(_model, _kwargs):
        error = _safe_preparation_error("native_plan", RuntimeError("Basalt RAM reserve low"))
        error.operation_not_started = True
        raise error

    scheduler, resource, _prepared, _source, _path = _fixture(tmp_path, prepare=prepare)
    try:
        result = scheduler.submit(resource["model"], source="test",
            execute=lambda: pytest.fail("resource-refused preparation dispatched"),
            wait_timeout=2, execution_resource=resource)
        assert result["operation_not_started"] and result["retryable"]
        assert result["last_admission_reason"] == "native_plan_ram_reserve_low"
        assert PreprocessCardStoreMixin._file_card_deferral_delay(result) >= 60
        assert PreprocessCardStoreMixin._file_card_deferral_delay({**result, "outcome_unknown": True}) is None
    finally:
        scheduler.close()


def test_prewarm_uses_installed_model_and_live_gpu_capacity_without_evaluation_receipt(tmp_path, monkeypatch):
    monkeypatch.setattr("local_ai_hub.scheduler.opencode_has_priority", lambda: False)
    scheduler, _resource, prepared, _source, _path = _fixture(tmp_path)
    try:
        scheduler.runtime.installed_models = lambda: []
        assert not scheduler.prewarm("small:1.5b")
        scheduler.runtime.installed_models = lambda: ["small:1.5b"]
        scheduler.runtime.prepare_model = lambda model, **_kwargs: prepared.append(model) or []
        scheduler.runtime.resource_status = lambda: {"available": True, "vram_total_mb": 8192,
            "vram_available_mb": 7168, "sample_age_seconds": 0.1, "telemetry_stale": False}
        scheduler.config["scheduler"]["model_vram_estimates_bytes"] = {"small:1.5b": 1024**3}
        assert scheduler.prewarm("small:1.5b")
        assert len(prepared) == 1
        assert scheduler.prewarm("small:1.5b"), "already resident model does not require an evaluation receipt"
        set_operational_mode(tmp_path, "gaming")
        assert not scheduler.prewarm("small:1.5b"), "gaming mode rejects background prewarm"
        assert len(prepared) == 1
    finally:
        scheduler.close()


def test_connection_refused_does_not_fence_cpu_work(tmp_path, monkeypatch):
    from urllib.error import URLError
    from local_ai_hub.ollama import OllamaRuntime

    scheduler, resource, _prepared, _source, _path = _fixture(tmp_path)
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True, "request_attempts": 1}}
    runtime.base_url, runtime.timeout, runtime.llama_cpp = "http://127.0.0.1:1", 2, None
    # Keep resident identity evidence synthetic and bounded; this test measures
    # generation transport refusal, not an unrelated inventory timeout.
    runtime.loaded_model_inventory = lambda **_kwargs: {"complete": True, "models": []}

    def refused(*args, **kwargs):
        raise URLError(ConnectionRefusedError("refused"))

    monkeypatch.setattr("local_ai_hub.ollama.urlopen", refused)
    try:
        first = scheduler.submit(
            resource["model"], source="test", execution_resource=resource, wait_timeout=2,
            execute=lambda: runtime.request_stream(
                "/api/generate", {"model": resource["model"], "prompt": "test"}, None,
            ),
        )
        assert first["operation_not_started"] is True
        assert not first.get("outcome_unknown")
        second = scheduler.submit(
            resource["model"], source="test", execution_resource=resource, wait_timeout=2,
            execute=lambda: {"success": True, "_lah_backend_completed": True},
        )
        assert second["success"] is True
        assert not scheduler._internal_gpu_uncertain
    finally:
        scheduler.close()


def test_cpu_dispatch_can_use_spare_threads_above_eighty_percent(tmp_path):
    scheduler, resource, prepared, _source, _path = _fixture(tmp_path)
    scheduler._cpu_resource_status = lambda: {
        "available": True, "sample_age_seconds": 0.1, "cpu_usage_percent": 85,
        "logical_cores": 32, "memory_total_bytes": 16 * 1024**3,
        "memory_available_bytes": 12 * 1024**3,
    }
    try:
        result = scheduler.submit(
            resource["model"], source="test", execute=lambda: {"success": True},
            wait_timeout=2, execution_resource=resource,
        )
        assert result["success"] is True
        assert len(prepared) == 1
    finally:
        scheduler.close()


@pytest.mark.parametrize("uncertain", [False, True])
def test_cancel_during_gpu_preparation_releases_only_after_switch(tmp_path, monkeypatch, uncertain):
    scheduler, resource, _prepared, _source, _path = _fixture(tmp_path)
    started, finish, cancelled, released = (threading.Event() for _ in range(4))
    lease = {"lease_id": "test-lease", "owner": "scheduler-job:1", "generation": "generation"}
    releases = []

    def claim(job):
        job.gpu_capacity_lease = lease
        return True

    def prepare(*_args, **_kwargs):
        started.set()
        assert finish.wait(3)
        scheduler._switching = False
        scheduler._internal_gpu_uncertain = uncertain

    def release(*args):
        releases.append(args)
        released.set()
        return True

    monkeypatch.setattr(scheduler, "_admission", lambda **_kwargs: {"state": "accepted"})
    monkeypatch.setattr(scheduler, "_external_gpu_blocks_scheduler", lambda: False)
    monkeypatch.setattr(scheduler, "_external_gpu_reserved", lambda: False)
    monkeypatch.setattr(scheduler.runtime, "resource_status", lambda: {"available": True, "telemetry_stale": False})
    monkeypatch.setattr(scheduler, "_capacity_sharing_active", lambda: True)
    monkeypatch.setattr(scheduler, "_claim_internal_gpu", lambda: True)
    monkeypatch.setattr(scheduler, "_claim_job_capacity", claim)
    monkeypatch.setattr(scheduler, "_perform_switch", prepare)
    monkeypatch.setattr(scheduler, "release_gpu_capacity_lease", release)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                scheduler.submit, resource["model"], source="test", execute=lambda: {"success": True},
                wait_timeout=2, cancel_event=cancelled,
            )
            assert started.wait(2), repr(future.exception()) if future.done() else "switch did not start"
            cancelled.set()
            with pytest.raises(SchedulerCancelledError):
                future.result(timeout=2)
            assert not released.is_set()
            finish.set()
            with scheduler._cond:
                assert scheduler._cond.wait_for(lambda: not scheduler._gpu_prepare_in_progress, timeout=2)
            assert released.is_set() is (not uncertain)
        assert releases == ([] if uncertain else [("test-lease", "scheduler-job:1", "generation")])
    finally:
        finish.set()
        scheduler.close()
