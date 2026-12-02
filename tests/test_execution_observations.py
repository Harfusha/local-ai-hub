from __future__ import annotations

from types import SimpleNamespace

from capability_evidence_support import config, identity, model, perf, receipt
from local_ai_hub.autotune import RuntimeTuner
from local_ai_hub.execution_observations import (
    admit_execution_estimate, begin_execution_recovery, execution_context,
    finish_execution_observation, prefer_scoped_resident,
)
from local_ai_hub.model_capability_matrix import execution_settings_identity, resolve_execution_manifest
from local_ai_hub.resilience import CircuitBreakerRegistry


def _context(tmp_path, *, load_state="cold", measured_state="cold", model_digest=None):
    cfg = {**config(), "server": {"state_dir": str(tmp_path)}, "autotune": {"persist": False}}
    payload = {"model": "small:1.5b", "options": {"num_ctx": 1024, "num_predict": 64, "temperature": 0}}
    exact = {**identity(), "execution_settings_hash": execution_settings_identity(payload)}
    if model_digest is not None:
        exact["model_digest"] = model_digest
    inventory, qualifier = {**model(), **exact}, {**receipt(), **exact}
    host = {**perf(), **exact, "load_state": measured_state, "cold_load_p95_ms": 500, "queue_p95_ms": 20}
    manifest = resolve_execution_manifest(cfg, installed=[inventory], qualifications=[qualifier], host_results=[host])
    qualified = manifest["tasks"]["classify"]["routes"][0]
    runtime = SimpleNamespace(base_url="http://127.0.0.1:11434")
    context = execution_context(cfg, runtime, qualified, payload,
                                input_tokens=100, output_tokens=64, load_state=load_state)
    assert context is not None
    return cfg, runtime, qualified, payload, context


def test_context_uses_actual_serving_tier_settings_and_exact_host(tmp_path):
    cfg, runtime, qualification, payload, context = _context(tmp_path)
    assert context["endpoint"] == "http://127.0.0.1:11434"
    tiered = SimpleNamespace(_runtime_for_model=lambda _model: (
        "smart", SimpleNamespace(base_url="http://127.0.0.1:11437"), runtime,
    ))
    smart = execution_context(cfg, tiered, qualification, payload, input_tokens=100, output_tokens=64)
    assert smart["endpoint"] == "http://127.0.0.1:11437"
    changed_payload = {**payload, "options": {**payload["options"], "temperature": 0.9}}
    assert execution_context(cfg, runtime, qualification, changed_payload, input_tokens=100, output_tokens=64) is None
    assert execution_context(cfg, runtime, qualification, payload, input_tokens=100, output_tokens=128) is None
    assert execution_context({**cfg, "_capability_host_id": "other"}, runtime, qualification,
                             payload, input_tokens=100, output_tokens=64) is None


def test_qualified_warm_baseline_adds_cold_load_once_and_checks_live_queue(tmp_path):
    cfg, _, _, _, cold = _context(tmp_path, measured_state="warm")
    tuner = RuntimeTuner(cfg)
    assert admit_execution_estimate(tuner, cold, remaining_seconds=2.2)["error_code"] == "execution_estimate_exceeds_deadline"
    accepted = admit_execution_estimate(tuner, cold, remaining_seconds=2.4)
    assert accepted["estimate"]["p95_total_ms"] == 2300
    warm = {**cold, "load_state": "warm"}
    assert admit_execution_estimate(tuner, warm, remaining_seconds=2)["success"]
    queued = admit_execution_estimate(tuner, warm, remaining_seconds=2, queue_ms=500)
    assert queued["operation_not_started"] and queued["estimate"]["p95_total_ms"] == 2280


def test_physical_completion_updates_scoped_timing_once_without_cache_or_subscriber_samples(tmp_path):
    cfg, _, _, _, context = _context(tmp_path, load_state="warm")
    tuner, breakers = RuntimeTuner(cfg), CircuitBreakerRegistry()
    result = {"success": True, "done": True, "_lah_provider": "ollama", "eval_count": 12,
              "prompt_eval_count": 87, "load_duration_ns": 10_000_000}
    for number in range(20):
        admission = begin_execution_recovery(breakers, context)
        assert finish_execution_observation(tuner, breakers, context, admission, result, 100,
                                            physical_id=f"physical-{number}", queue_ms=20, validation_ms=5)
    assert not finish_execution_observation(tuner, breakers, context, None, result, 100,
                                            physical_id="physical-0", queue_ms=20, validation_ms=5)
    for extra in ({"cache_hit": True}, {"coalesced": True}, {"shared_work": {"role": "subscriber"}}):
        assert not finish_execution_observation(tuner, breakers, context, None, {**result, **extra}, 100,
                                                physical_id="not-physical", queue_ms=20)
    accepted = admit_execution_estimate(tuner, context, remaining_seconds=0.2)
    assert accepted["estimate"]["source"] == "runtime_bucket"
    assert accepted["scheduler_options"]["estimated_service_ms"] == 70
    assert accepted["scheduler_options"]["estimated_load_ms"] == 500
    assert not admit_execution_estimate(tuner, context, remaining_seconds=0.15, queue_ms=80)["success"]
    observations = next(iter(tuner._executions.values()))["observations"]
    assert len(observations) == 20 and observations[0]["output_tokens"] == 12


def test_physical_resource_outage_does_not_invalidate_other_device_or_quality(tmp_path):
    cfg, _, _, _, context = _context(tmp_path)
    tuner, breakers = RuntimeTuner(cfg), CircuitBreakerRegistry()
    admission = begin_execution_recovery(breakers, context)
    finish_execution_observation(tuner, breakers, context, admission,
                                 {"success": False, "error": "out of memory"}, 100, physical_id="oom")
    denied = begin_execution_recovery(breakers, context)
    assert not denied and denied.blocked_scope == "resource"
    other_device = {**context, "identity": {**context["identity"], "device": "other-cpu"}}
    assert begin_execution_recovery(breakers, other_device)
    assert not prefer_scoped_resident(tuner, context, other_device)


def test_scheduler_preparation_and_queue_are_counted_once_in_actual_load_bucket(tmp_path):
    cfg, _, _, _, context = _context(tmp_path, load_state="cold")
    tuner, breakers = RuntimeTuner(cfg), CircuitBreakerRegistry()
    timing = {"job_id": 1, "model": "small:1.5b", "queue_ms": 30.0, "preparation_ms": 200.0,
              "load_state": "cold", "concurrency": 2}
    result = {"success": True, "done": True, "_lah_provider": "ollama", "load_duration": 5_000_000}
    assert finish_execution_observation(tuner, breakers, context, None, result, 50,
                                        physical_id="cold-physical", scheduler_timing=timing)
    profile = next(iter(tuner._executions.values()))
    assert profile["bucket"]["load_state"] == "cold" and profile["bucket"]["concurrency"] == 2
    row = profile["observations"][0]
    assert row["total_ms"] == 280 and row["queue_ms"] == 30
    assert row["load_ms"] == 205 and row["service_ms"] == 250 and row["execution_ms"] == 45
    warm = {**timing, "job_id": 2, "preparation_ms": 0, "load_state": "warm", "concurrency": 1}
    assert finish_execution_observation(tuner, breakers, context, None, result, 50,
                                        physical_id="warm-physical", scheduler_timing=warm)
    assert {profile["bucket"]["load_state"] for profile in tuner._executions.values()} == {"cold", "warm"}


def test_unknown_residency_and_aggregate_transport_retries_do_not_teach_clean_samples(tmp_path):
    cfg, _, _, _, context = _context(tmp_path)
    tuner, breakers = RuntimeTuner(cfg), CircuitBreakerRegistry()
    timing = {"model": "small:1.5b", "queue_ms": 0, "preparation_ms": 0,
              "load_state": "unknown", "concurrency": 1}
    assert not finish_execution_observation(tuner, breakers, context, None, {"success": True}, 50,
                                            physical_id="unknown-residency", scheduler_timing=timing)
    admission = begin_execution_recovery(breakers, context)
    assert not finish_execution_observation(tuner, breakers, context, admission,
                                            {"success": True, "_lah_retry_count": 1}, 50, physical_id="retried")
    assert not tuner._executions
