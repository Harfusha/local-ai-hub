from __future__ import annotations

import copy
import json

import pytest

from local_ai_hub.autotune import RuntimeTuner


def _config(tmp_path):
    return {"server": {"state_dir": str(tmp_path)}, "_capability_host_id": "host-one",
            "autotune": {"persist_interval_seconds": 0, "min_samples": 2}}


def _identity(**changes):
    return {
        "model": "qualified-tiny", "model_digest": "sha256:weights", "provider": "local",
        "quantization": "Q4_K_M", "tokenizer_digest": "tokenizer-v1", "template_digest": "template-v1",
        "prompt_contract": "classify-v1", "recipe_version": "direct-v1", "stop_contract": "complete-v1",
        "execution_settings_hash": "packed-settings", "host_id": "host-one", "device": "CPU",
        "runtime_version": "backend-v1", "memory_budget_bytes": 2 * 1024**3, **changes,
    }


def _record(tuner, identity, number, *, elapsed=100.0, load_state="warm", **changes):
    result = {"success": True, "load_duration_ns": 10_000_000,
              "prompt_eval_duration_ns": 20_000_000, "eval_duration_ns": 30_000_000, **changes}
    return tuner.observe_execution(
        identity, result, elapsed, input_tokens=100, output_tokens=20, context_tokens=1024,
        physical_id=f"{identity['model_digest']}:{load_state}:{number}", load_state=load_state,
        queue_ms=5, validation_ms=2,
    )


def _estimate(tuner, identity, **changes):
    return tuner.execution_estimate(identity, input_tokens=100, output_tokens=20, context_tokens=1024, **changes)


def test_performance_is_exact_identity_bucket_and_does_not_create_quality_or_name_grants(tmp_path):
    tuner = RuntimeTuner(_config(tmp_path))
    identity = _identity()
    for number in range(20):
        assert _record(tuner, identity, number)
    estimate = _estimate(tuner, identity)
    assert estimate["state"] == "measured" and estimate["sample_count"] == 20
    assert estimate["p95_total_ms"] == 100
    assert estimate["p95_service_ms"] == 93
    assert estimate["p95_load_ms"] == 10
    assert not tuner.ready("qualified-tiny")
    assert tuner.stats()["models"] == {}
    for field in ("model_digest", "provider", "quantization", "tokenizer_digest", "template_digest",
                  "prompt_contract", "recipe_version", "stop_contract", "execution_settings_hash",
                  "device", "runtime_version"):
        changed = _identity(**{field: "different"})
        assert _estimate(tuner, changed)["state"] != "measured", field
    assert _estimate(tuner, identity, concurrency=2)["state"] == "insufficient_evidence"
    assert _estimate(tuner, identity, load_state="cold")["state"] == "insufficient_evidence"
    assert tuner.execution_estimate(identity, input_tokens=5000, output_tokens=20, context_tokens=8192)["state"] != "measured"


def test_latency_tail_uses_bounded_samples_and_not_exponential_average(tmp_path):
    tuner = RuntimeTuner(_config(tmp_path))
    identity = _identity()
    for number in range(20):
        _record(tuner, identity, number, elapsed=1000 if number < 2 else 100)
    estimate = _estimate(tuner, identity)
    assert estimate["p95_total_ms"] == 1000
    assert estimate["sample_count"] == 20
    for number in range(20, 200):
        _record(tuner, identity, number)
    estimate = _estimate(tuner, identity)
    assert estimate["sample_count"] == 128 and estimate["p95_total_ms"] == 100


@pytest.mark.parametrize("reused", [
    {"cache_hit": True}, {"coalesced": True}, {"cache_layer": "single-flight"},
    {"_lah_cache_origin": "semantic"}, {"shared_work": {"role": "subscriber"}},
    {"shared_work": {"role": "cache"}}, {"fallback_used": True},
])
def test_cache_shared_and_aggregate_fallback_results_do_not_add_physical_samples(tmp_path, reused):
    tuner = RuntimeTuner(_config(tmp_path))
    assert not _record(tuner, _identity(), 0, **reused)
    assert _estimate(tuner, _identity())["sample_count"] == 0


def test_physical_observation_is_deduplicated_across_calls_and_restart(tmp_path):
    tuner = RuntimeTuner(_config(tmp_path))
    assert _record(tuner, _identity(), 0)
    assert not _record(tuner, _identity(), 0)
    restored = RuntimeTuner(_config(tmp_path))
    assert not _record(restored, _identity(), 0)
    assert _estimate(restored, _identity())["sample_count"] == 1


def test_timeout_is_lower_bound_and_requires_sustained_success_before_preference(tmp_path):
    tuner = RuntimeTuner(_config(tmp_path))
    identity = _identity()
    for number in range(20):
        _record(tuner, identity, number)
    assert _record(tuner, identity, 20, elapsed=5000, success=False, timed_out=True)
    estimate = _estimate(tuner, identity)
    assert estimate["state"] == "degraded"
    assert estimate["sample_count"] == 20 and estimate["censored_count"] == 1
    assert estimate["p95_total_ms"] == 100 and estimate["unfinished_lower_bound_ms"] == 4993
    for number in range(21, 24):
        _record(tuner, identity, number)
    assert _estimate(tuner, identity)["state"] == "measured"


def test_compatible_history_survives_package_version_but_not_material_identity_change(tmp_path):
    tuner = RuntimeTuner(_config(tmp_path))
    identity = _identity()
    for number in range(20):
        _record(tuner, identity, number)
    path = tmp_path / "runtime-tuner.json"
    data = json.loads(path.read_text())
    data["version"] = "older-package"
    path.write_text(json.dumps(data))
    restored = RuntimeTuner(_config(tmp_path))
    assert _estimate(restored, identity)["state"] == "measured"
    assert _estimate(restored, _identity(runtime_version="new-backend"))["state"] == "insufficient_evidence"
    assert _estimate(restored, _identity(host_id="other-host"))["state"] == "unknown"
    assert not _record(restored, _identity(host_id="other-host"), 22)
    assert "bounded result" not in path.read_text()


def test_old_observations_do_not_claim_current_measurement(tmp_path, monkeypatch):
    import local_ai_hub.autotune as autotune

    tuner = RuntimeTuner(_config(tmp_path))
    for number in range(20):
        _record(tuner, _identity(), number)
    now = autotune.time.time()
    monkeypatch.setattr(autotune.time, "time", lambda: now + 8 * 86400)
    assert _estimate(tuner, _identity())["state"] == "stale"
    restored = RuntimeTuner(_config(tmp_path))
    assert _estimate(restored, _identity())["sample_count"] == 0


def test_residency_comparison_counts_cold_load_once_and_preserves_hysteresis(tmp_path):
    tuner = RuntimeTuner(_config(tmp_path))
    desired, resident = _identity(model_digest="large"), _identity(model_digest="small")
    for number in range(20):
        _record(tuner, desired, number, elapsed=1000, load_state="cold", load_duration_ns=700_000_000)
        _record(tuner, resident, number, elapsed=800)
    kwargs = {"input_tokens": 100, "output_tokens": 20, "context_tokens": 1024}
    assert tuner.prefer_resident_execution(desired, resident, **kwargs)
    for number in range(20, 40):
        _record(tuner, resident, number, elapsed=1050)
    assert tuner.prefer_resident_execution(desired, resident, **kwargs)
    for number in range(40, 60):
        _record(tuner, resident, number, elapsed=1200)
    assert not tuner.prefer_resident_execution(desired, resident, **kwargs)
    assert not tuner.prefer_resident_execution(_identity(model_digest="unmeasured"), resident, **kwargs)


def test_targeted_reset_and_malformed_disk_buckets_preserve_unaffected_history(tmp_path):
    tuner = RuntimeTuner(_config(tmp_path))
    for number in range(20):
        _record(tuner, _identity(), number)
        _record(tuner, _identity(model_digest="other"), number)
    tuner.reset_execution(_identity())
    assert _estimate(tuner, _identity())["sample_count"] == 0
    assert _estimate(tuner, _identity(model_digest="other"))["sample_count"] == 20
    path = tmp_path / "runtime-tuner.json"
    data = json.loads(path.read_text())
    valid = next(iter(data["executions"].values()))
    for bad_bucket in ({}, {"load_state": []}, {**valid["bucket"], "extra": "untrusted"}):
        bad = copy.deepcopy(valid)
        bad["bucket"] = bad_bucket
        data["executions"]["malformed"] = bad
        path.write_text(json.dumps(data))
        restored = RuntimeTuner(_config(tmp_path))
        assert _estimate(restored, _identity(model_digest="other"))["sample_count"] == 20
