from __future__ import annotations

import contextvars
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from capability_evidence_support import config as evidence_config, evidence
from local_ai_hub.model_capability_matrix import execution_settings_identity, load_execution_manifest
from local_ai_hub.operational_mode import set_operational_mode
from local_ai_hub.scheduler import AffinityScheduler, QueueFullError, SchedulerTimeoutError


def _fixture(tmp_path, *, prepare=None):
    config = {"_execution_manifest": {}, "_capability_host_id": "test-host", "_hardware": evidence_config()["_hardware"],
              "server": {"state_dir": str(tmp_path)}, "ollama": {"enabled": True},
              "models": {"fast_code": "small:1.5b"},
              "model_execution": {"fast": {"context_tokens": 4096, "max_context_tokens": 4096}},
              "scheduler": {"switch_cooldown_seconds": 0}}
    payload = {"model": "small:1.5b", "options": {"num_gpu": 0, "num_thread": 1, "num_ctx": 4096, "num_predict": 64}}
    source = evidence()
    for group in ("installed", "qualifications", "host_results"):
        source[group][0]["execution_settings_hash"] = execution_settings_identity(payload)
    path = tmp_path / "model-capability-evidence.json"
    path.write_text(json.dumps(source))
    route = load_execution_manifest(config)["tasks"]["classify"]["routes"][0]
    resource = {key: route[key] for key in ("model", "qualification_id", "model_digest", "provider", "device",
                                          "device_kind", "runtime_version", "execution_settings_hash")}
    resource.update(required_memory_bytes=route["performance"]["peak_memory_bytes"], cpu_threads=1, payload=payload)
    prepared = []

    def prepare_model(model, **kwargs):
        assert kwargs["unload_others"] is False
        admission = kwargs["execution_admission"]
        assert admission["state"] == "accepted" and admission["owner"] and admission["lease_id"]
        prepared.append((model, admission))
        return prepare(model, kwargs) if prepare else []

    runtime = SimpleNamespace(
        loaded_models=lambda: [], loaded_model_details=lambda: [], prepare_model=prepare_model,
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


@pytest.mark.parametrize("failure", ["missing_telemetry", "revoked", "changed_payload", "wrong_budget", "gaming"])
def test_cpu_resource_admission_never_loads_unqualified_unmeasured_or_paused_work(tmp_path, failure):
    scheduler, resource, prepared, source, path = _fixture(tmp_path)
    if failure == "missing_telemetry":
        scheduler.runtime.cpu_resource_status = lambda: {"available": False}
    elif failure == "revoked":
        source["qualifications"][0]["revoked"] = True
        path.write_text(json.dumps(source))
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
        second = scheduler.submit(resource["model"], source="test", execute=lambda: pytest.fail("unknown CPU work duplicated"),
                                  wait_timeout=2, execution_resource=resource)
        assert second["error_code"] == "cpu_outcome_unknown" and second["outcome_unknown"]
        assert len(prepared) == len(scheduler._background_cpu_leases) == 1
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


def test_prewarm_requires_live_exact_qualification_and_mode_on_installed_scheduler(tmp_path):
    scheduler, _resource, prepared, source, path = _fixture(tmp_path)
    try:
        assert not scheduler.prewarm("configured-but-unqualified")
        assert not scheduler.prewarm("small:1.5b"), "a bare model name cannot select CPU execution settings"
        for group in ("installed", "host_results"):
            source[group][0].update(device="gpu:test-device", device_kind="gpu")
        path.write_text(json.dumps(source))
        route = load_execution_manifest(scheduler.config)["tasks"]["classify"]["routes"][0]
        scheduler.runtime.execution_identity = lambda _model, **_kwargs: dict(route)
        scheduler.runtime.prepare_model = lambda model, **_kwargs: prepared.append(model) or []
        scheduler.runtime.resource_status = lambda: {"available": True, "vram_total_mb": 8192,
            "vram_available_mb": 7168, "sample_age_seconds": 0.1, "telemetry_stale": False}
        scheduler.config["scheduler"]["model_vram_estimates_bytes"] = {"small:1.5b": 1024**3}
        assert scheduler.prewarm("small:1.5b")
        assert len(prepared) == 1
        source["qualifications"][0]["revoked"] = True
        path.write_text(json.dumps(source))
        assert not scheduler.prewarm("small:1.5b"), "already resident does not bypass live revocation"
        source["qualifications"][0]["revoked"] = False
        path.write_text(json.dumps(source))
        set_operational_mode(tmp_path, "gaming")
        assert not scheduler.prewarm("small:1.5b") and len(prepared) == 1
    finally:
        scheduler.close()
