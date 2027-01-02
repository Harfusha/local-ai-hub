import json

import pytest

from local_ai_hub.llmfit_adapter import LLMFIT_CLI_VERSION, LlmfitAdapterError, parse_recommendations


def _document():
    return {
        "system": {
            "total_ram_gb": 32.0, "available_ram_gb": 24.0, "cpu_cores": 16,
            "cpu_name": "fixture", "has_gpu": True, "gpu_vram_gb": 16.0,
            "gpu_available_gb": 12.0, "gpu_name": "fixture GPU", "gpu_count": 1,
            "unified_memory": False, "backend": "CUDA", "gpus": [{
                "name": "fixture GPU", "vram_gb": 16.0, "backend": "CUDA", "count": 1,
                "unified_memory": False, "free_vram_gb": 12.0,
                "memory_bandwidth_gbps": 500.0, "pcie_links": [],
            }],
        },
        "models": [{
            "name": "fixture/model", "provider": "fixture", "parameter_count": "8B",
            "params_b": 8.0, "context_length": 32768, "usable_context": 16384,
            "effective_context_length": 8192, "use_case": "text", "category": "Coding",
            "release_date": None, "is_moe": False, "fit_level": "good", "fit_label": "Good",
            "run_mode": "gpu", "run_mode_label": "GPU", "score": 80.0,
            "score_components": {"quality": 80.0, "speed": 70.0, "fit": 90.0, "context": 60.0},
            "estimated_tps": 42.0, "runtime": "llamacpp", "runtime_label": "llama.cpp",
            "best_quant": "Q4_K_M", "quantization": "Q4_K_M", "format": "gguf",
            "memory_required_gb": 9.0, "memory_available_gb": 12.0,
            "moe_offloaded_gb": None, "total_memory_gb": 9.0, "utilization_pct": 75.0,
            "notes": [], "gguf_sources": [], "capabilities": [], "capability_ids": [],
            "license": None, "supports_tp": [1], "installed": False, "disk_size_gb": 8.0,
            "ollama_name": None,
            "estimate_basis": {"method": "gpu_bandwidth_roofline", "gpu_bandwidth_gbps": 500.0,
                               "ddr_bandwidth_gbps": None, "efficiency": 0.3,
                               "assumed_context": 8192, "local_calibration": None},
            "estimate_confidence": "estimated", "estimate_confidence_label": "estimated",
            "verify_command": None, "measured_tps": None, "prefill_tps": None, "ttft_ms": None,
            "tp_size": None, "layout_refusal": None, "runnable": True,
        }],
    }


def test_pinned_json_contract_returns_estimates_without_hardware_authority():
    result = parse_recommendations(json.dumps(_document()), "llmfit 1.1.28")

    assert result["cli_version"] == LLMFIT_CLI_VERSION
    assert result["advisory_only"] is True
    assert "system" not in result
    assert result["models"][0]["best_quant"] == "Q4_K_M"
    assert result["models"][0]["estimated_tps"] == 42.0
    assert result["models"][0]["runnable_advisory"] is True
    assert "backend" not in result["models"][0]


def test_rejects_wrong_binary_version_and_invalid_model_types():
    with pytest.raises(LlmfitAdapterError, match="expected 1.1.28"):
        parse_recommendations(json.dumps(_document()), "llmfit 1.1.29")

    document = _document()
    document["models"][0]["estimated_tps"] = True
    with pytest.raises(LlmfitAdapterError, match="estimated_tps"):
        parse_recommendations(json.dumps(document), "llmfit 1.1.28")


def test_rejects_non_json_constants_and_keeps_unknown_fields_forward_compatible():
    document = _document()
    document["unknown_future_field"] = {"ignored": True}
    document["models"][0]["unknown_future_field"] = "ignored"
    assert parse_recommendations(json.dumps(document), "llmfit 1.1.28")["models"]

    with pytest.raises(LlmfitAdapterError, match="invalid JSON numeric constant"):
        parse_recommendations('{"system":NaN,"models":[]}', "llmfit 1.1.28")


def test_large_finite_integer_estimate_does_not_overflow_numeric_validation():
    document = _document()
    document["models"][0]["estimated_tps"] = 10 ** 400

    result = parse_recommendations(json.dumps(document), "llmfit 1.1.28")

    assert result["models"][0]["estimated_tps"] == 10 ** 400


def test_plan_machine_codes_are_advisory_estimates():
    from local_ai_hub.llmfit_adapter import parse_plan

    doc = {"request": {"context": 8192, "quantization": "Q4_K_M", "target_tps": 25.0},
           "current": {"fit_level": "good", "run_mode": "gpu"},
           "run_paths": [{"path": "gpu", "fit_level": "good", "fit_label": "Good"},
                         {"path": "cpu_offload", "fit_level": None, "fit_label": None}],
           "upgrade_deltas": [{"target": "gpu", "target_fit": "perfect", "target_fit_label": "Perfect"}],
           "disk_size_gb": 8.0, "minimum_hardware": {}, "recommended_hardware": {}}
    result = parse_plan(json.dumps(doc), "llmfit v1.1.28")
    assert result["advisory_only"] is True
    assert result["current"] == {"fit_level": "good", "run_mode": "gpu"}
    assert result["run_paths"][1]["fit_level"] is None
    assert "system" not in result
    doc["current"]["run_mode"] = "CUDA"
    with pytest.raises(LlmfitAdapterError, match="machine code"):
        parse_plan(json.dumps(doc), "llmfit 1.1.28")


def test_concurrency_memory_ceilings_keep_gpu_pools_separate_and_no_throughput():
    from local_ai_hub.llmfit_adapter import parse_concurrency

    regular = {"model": "fixture/model", "fit_level": "good", "run_mode": "gpu",
               "max_sessions": 4, "memory_required_gb": 8.0, "memory_available_gb": 12.0,
               "estimated_tps": 9999}
    result = parse_concurrency(json.dumps(regular), "llmfit 1.1.28")
    assert result["advisory_only"] is True
    assert result["memory_ceiling_advisory"]["max_sessions"] == 4
    assert "estimated_tps" not in result["memory_ceiling_advisory"]

    instances = {"model": "fixture/model", "mode": "instances", "instances": {
        "requested_context": 8192, "effective_context": 8192, "clamped": False,
        "native_context": 32768, "kv_quant": "f16", "pool_kind": "gpu_cards",
        "pool_basis": "free", "pools_gb": [8.0, 12.0], "pooled_fallback": True,
        "rows": [{"quant": "Q4_K_M", "per_instance_gb": 7.0, "instances": 2,
                  "per_pool": [1, 1], "pooled": False, "left_over_gb": 6.0}]}}
    result = parse_concurrency(json.dumps(instances), "llmfit 1.1.28", instances=True)
    assert result["memory_ceiling_advisory"]["pools_gb"] == [8.0, 12.0]
    assert "fit_level" not in result
    assert "run_mode" not in result
    instances["instances"]["pool_kind"] = "aggregated_gpu_pool"
    with pytest.raises(LlmfitAdapterError, match="pool kind"):
        parse_concurrency(json.dumps(instances), "llmfit 1.1.28", instances=True)


def test_storage_reports_configured_allowance_not_free_disk_or_installed_artifacts():
    from local_ai_hub.llmfit_adapter import parse_storage

    doc = {"system": {"would_be_hardware": True}, "storage": {
        "selection": "score", "keep_requested": 3, "selected_count": 1,
        "eligible_count": 1, "os_reserve_gb": 100.0, "library_gb": 8.0,
        "download_scratch_gb": 8.0, "need_gb": 116.0, "target_capacity_gb": 136.5,
        "headroom_percent": 15.0, "minimum_ssd_gb": 256.0, "suggested_ssd_gb": 256.0,
        "perfect": False, "estimate_notice": "planning estimate", "warnings": [],
        "scratch_policy": {"mode": "auto"}, "models": [{"name": "fixture/model",
            "best_quant": "Q4_K_M", "fit_level": "good", "fit_label": "Good",
            "runtime": "llamacpp", "runtime_label": "llama.cpp", "score": 80.0,
            "disk_size_gb": 8.0, "effective_context_length": 8192, "installed": True}]}}
    result = parse_storage(json.dumps(doc), "llmfit 1.1.28")
    storage = result["configured_allowance_advisory"]
    assert result["advisory_only"] is True
    assert storage["library_gb"] == 8.0
    assert "system" not in result
    assert "installed" not in storage["models"][0]
    assert not any("free" in key.lower() for key in storage)
    doc["storage"]["models"][0]["runtime"] = "ready"
    with pytest.raises(LlmfitAdapterError, match="machine code"):
        parse_storage(json.dumps(doc), "llmfit 1.1.28")


def test_local_runner_uses_exact_argv_and_no_shell_for_each_allowed_command(monkeypatch):
    import io
    from local_ai_hub import llmfit_adapter as adapter

    outputs = [
        b'llmfit 1.1.28\n',
        json.dumps(_document()).encode(),
        b'llmfit 1.1.28\n',
        json.dumps({"request": {"context": 8192}, "current": {"fit_level": "good", "run_mode": "gpu"},
                    "run_paths": [], "upgrade_deltas": []}).encode(),
        b'llmfit 1.1.28\n',
        json.dumps({"model": "fixture/model", "fit_level": "good", "run_mode": "gpu",
                    "max_sessions": 2}).encode(),
        b'llmfit 1.1.28\n',
        json.dumps({"storage": {"selection": "score", "keep_requested": 2, "selected_count": 0,
            "eligible_count": 0, "minimum_ssd_gb": None, "suggested_ssd_gb": None, "perfect": False,
            "scratch_policy": {"mode": "auto"}, "warnings": [], "models": []}}).encode(),
    ]
    calls = []

    class Proc:
        def __init__(self, data):
            self.stdout = io.BytesIO(data)
        def wait(self, timeout=None):
            return 0
        def kill(self):
            raise AssertionError("unexpected kill")

    def fake_popen(argv, *, shell, stdout, stderr):
        calls.append((argv, shell, stdout, stderr))
        return Proc(outputs.pop(0))

    monkeypatch.setattr(adapter.subprocess, "Popen", fake_popen)
    recommended = adapter.run_llmfit(
        "recommend", model="fixture/model", context=8192, quantization="Q4_K_M",
        runtime="llamacpp", format="gguf",
    )
    plan = adapter.run_llmfit("plan", model="fixture/model", context=8192, quantization="Q4_K_M")
    concurrency = adapter.run_llmfit("concurrency", model="fixture/model")
    storage = adapter.run_llmfit("storage", keep=2, selection="largest")

    assert recommended["advisory_only"] and recommended["model"]["name"] == "fixture/model"
    assert recommended["request"] == {
        "model": "fixture/model", "runtime": "llamacpp", "format": "gguf",
        "context": 8192, "quantization": "Q4_K_M",
    }
    assert plan["advisory_only"] and concurrency["advisory_only"] and storage["advisory_only"]
    assert [call[0] for call in calls] == [
        ["llmfit", "--version"],
        ["llmfit", "recommend", "--json", "--codes", "--models", "fixture/model", "--max-context", "8192"],
        ["llmfit", "--version"],
        ["llmfit", "plan", "fixture/model", "--context", "8192", "--quant", "Q4_K_M", "--json", "--codes"],
        ["llmfit", "--version"],
        ["llmfit", "concurrency", "fixture/model", "--json", "--codes"],
        ["llmfit", "--version"],
        ["llmfit", "storage", "--keep", "2", "--selection", "largest", "--json", "--codes"],
    ]
    assert all(call[1] is False and call[2] == adapter.subprocess.PIPE for call in calls)
    assert all(call[3] == adapter.subprocess.DEVNULL for call in calls)


@pytest.mark.parametrize("mutation,expected", [
    (lambda doc: doc["models"].append(dict(doc["models"][0])), "exactly the selected model"),
    (lambda doc: doc["models"][0].update(runtime="mlx"), "runtime or format mismatch"),
    (lambda doc: doc["models"][0].update(quantization="Q5_K_M"), "quantization mismatch"),
    (lambda doc: doc["models"][0].update(effective_context_length=4096), "context mismatch"),
])
def test_exact_recommendation_rejects_mismatched_identity(monkeypatch, mutation, expected):
    import io
    from local_ai_hub import llmfit_adapter as adapter

    document = _document()
    mutation(document)

    class Proc:
        def __init__(self, data): self.stdout = io.BytesIO(data)
        def wait(self, timeout=None): return 0
        def kill(self): raise AssertionError("unexpected kill")

    monkeypatch.setattr(adapter.subprocess, "Popen", lambda argv, **_kwargs: Proc(
        b"llmfit 1.1.28\n" if argv[-1] == "--version" else json.dumps(document).encode()
    ))
    with pytest.raises(LlmfitAdapterError, match=expected):
        adapter.run_llmfit("recommend", model="fixture/model", context=8192, quantization="Q4_K_M",
                           runtime="llamacpp", format="gguf")


def test_exact_recommendation_rejects_multiple_model_selector_without_launching(monkeypatch):
    from local_ai_hub import llmfit_adapter as adapter
    monkeypatch.setattr(adapter.subprocess, "Popen", lambda *_args, **_kwargs: pytest.fail("must not launch"))
    with pytest.raises(LlmfitAdapterError, match="exactly one model identifier"):
        adapter.run_llmfit("recommend", model="fixture/one,fixture/two", runtime="llamacpp", format="gguf")


def test_local_runner_instances_uses_json_without_codes_and_validates_version(monkeypatch):
    import io
    from local_ai_hub import llmfit_adapter as adapter

    calls = []
    payload = {"model": "fixture/model", "mode": "instances", "instances": {
        "requested_context": 8192, "effective_context": 8192, "clamped": False,
        "native_context": 32768, "kv_quant": "f16", "pool_kind": "gpu_cards",
        "pool_basis": "capacity", "pools_gb": [8.0, 12.0], "pooled_fallback": True, "rows": []}}

    class Proc:
        def __init__(self, data): self.stdout = io.BytesIO(data)
        def wait(self, timeout=None): return 0
        def kill(self): raise AssertionError("unexpected kill")

    def fake_popen(argv, *, shell, stdout, stderr):
        calls.append(argv)
        data = b"llmfit v1.1.28\n" if argv[-1] == "--version" else json.dumps(payload).encode()
        return Proc(data)

    monkeypatch.setattr(adapter.subprocess, "Popen", fake_popen)
    result = adapter.run_llmfit("concurrency", model="fixture/model", instances=True)
    assert result["memory_ceiling_advisory"]["pools_gb"] == [8.0, 12.0]
    assert calls == [["llmfit", "--version"], ["llmfit", "concurrency", "fixture/model", "--instances", "--json"]]

    calls.clear()
    def wrong_version(argv, **kwargs):
        calls.append(argv)
        return Proc(b"llmfit 1.1.29\\n")
    monkeypatch.setattr(adapter.subprocess, "Popen", wrong_version)
    with pytest.raises(LlmfitAdapterError, match="expected 1.1.28"):
        adapter.run_llmfit("storage")
    assert calls == [["llmfit", "--version"]]


def test_local_runner_fails_closed_on_timeout_and_oversized_stdout(monkeypatch):
    import io
    import subprocess
    from local_ai_hub import llmfit_adapter as adapter

    class TimeoutProc:
        def __init__(self, data, timeout=False): self.stdout, self.timeout, self.killed = io.BytesIO(data), timeout, False
        def wait(self, timeout=None):
            if self.timeout and not self.killed:
                raise subprocess.TimeoutExpired("llmfit", timeout)
            return 0
        def kill(self): self.killed = True

    procs = [TimeoutProc(b"llmfit 1.1.28\n"), TimeoutProc(b"", timeout=True)]
    monkeypatch.setattr(adapter.subprocess, "Popen", lambda *a, **k: procs.pop(0))
    with pytest.raises(LlmfitAdapterError, match="timed out"):
        adapter.run_llmfit("storage")

    procs = [TimeoutProc(b"llmfit 1.1.28\n"), TimeoutProc(b"{" + b"x" * 1024)]
    monkeypatch.setattr(adapter.subprocess, "Popen", lambda *a, **k: procs.pop(0))
    with pytest.raises(LlmfitAdapterError, match="exceeded"):
        adapter.run_llmfit("storage", max_stdout_bytes=256)


def test_local_runner_rejects_unsafe_command_arguments_without_launching(monkeypatch):
    from local_ai_hub import llmfit_adapter as adapter
    monkeypatch.setattr(adapter.subprocess, "Popen", lambda *a, **k: pytest.fail("must not launch"))
    with pytest.raises(LlmfitAdapterError, match="only recommend, plan, concurrency, and storage"):
        adapter.run_llmfit("bench")
    with pytest.raises(LlmfitAdapterError, match="plain model identifier"):
        adapter.run_llmfit("plan", model="--share")
    with pytest.raises(LlmfitAdapterError, match="executable name"):
        adapter.run_llmfit("storage", executable="python")


def test_local_runner_applies_short_timeout_and_rejects_nonzero_command_exit(monkeypatch):
    import io
    from local_ai_hub import llmfit_adapter as adapter

    waits = []
    calls = []
    class Proc:
        def __init__(self, data, return_code):
            self.stdout, self.return_code = io.BytesIO(data), return_code
        def wait(self, timeout=None):
            waits.append(timeout)
            return self.return_code
        def kill(self):
            raise AssertionError("unexpected kill")

    def fake_popen(argv, *, shell, stdout, stderr):
        calls.append(argv)
        if argv[-1] == "--version":
            return Proc(b"llmfit 1.1.28\n", 0)
        return Proc(b"", 2)

    monkeypatch.setattr(adapter.subprocess, "Popen", fake_popen)
    with pytest.raises(LlmfitAdapterError, match="command failed"):
        adapter.run_llmfit("storage", timeout_seconds=2.0)
    assert calls == [["llmfit", "--version"],
                     ["llmfit", "storage", "--keep", "3", "--selection", "score", "--json", "--codes"]]
    assert waits == [2.0, 2.0]
