"""Loopback HTTP acceptance for resident inventory and stored benchmark summaries."""

import json
from types import SimpleNamespace
from urllib.request import urlopen

from local_ai_hub.benchmark import HardwareBenchmarkRunner
from tests.test_http_route_operation_acceptance import running_http_hub


def _get(url):
    with urlopen(url, timeout=10) as response:
        return response.status, json.load(response)


def test_http_resident_inventory_preserves_partial_observation(running_http_hub, monkeypatch):
    base_url, app = running_http_hub
    inventory = {
        "backend_available": True, "complete": False,
        "models": [{
            "name": "fixture:1", "backend": "ollama", "placement_observed": True,
            "placement_source": "ollama_loaded_inventory", "size_bytes": 2048,
            "vram_bytes": 1024, "cpu_bytes": 1024, "context_length": 4096,
        }],
    }
    runtime = SimpleNamespace(loaded_model_inventory=lambda **kwargs: inventory)
    monkeypatch.setattr(app, "runtime", runtime)
    status, partial = _get(base_url + "/api/models/resident")
    assert status == 200 and partial["success"] is True
    assert partial["loaded_models_available"] is False
    assert partial["loaded_model_inventory_partial"] is True
    row = partial["loaded_model_details"][0]
    assert row["name"] == "fixture:1" and row["placement_observed"] is True
    assert row["vram_bytes"] == 1024 and row["cpu_bytes"] == 1024
    assert row["gpu_fraction"] == 0.5
    inventory["complete"] = True
    _, complete = _get(base_url + "/api/models/resident")
    assert complete["loaded_models_available"] is True
    assert complete["loaded_model_inventory_partial"] is False


def test_http_benchmark_summary_reports_failed_and_completed_runs(running_http_hub, monkeypatch, tmp_path):
    base_url, app = running_http_hub
    history = tmp_path / "benchmarks.json"
    runner = HardwareBenchmarkRunner(history)
    monkeypatch.setattr(app, "benchmark_runner", runner)
    monkeypatch.setattr(app.debug_traces, "enabled", True)
    history.write_text(json.dumps([
        {"record_type": "hardware_attempt", "success": False, "model": "fixture:1",
         "outcome_unknown": True, "timestamp": "failed"},
    ]), encoding="utf-8")
    status, failed = _get(base_url + "/api/benchmark/summary")
    assert status == 200 and failed["available"] is False
    assert failed["state"] == "failed_attempt" and failed["outcome_unknown"] is True
    history.write_text(json.dumps([
        {"model": "fixture:2", "ttft_ms": 42, "tokens_per_second": 12,
         "token_count_estimated": False, "token_count_method": "backend_eval_count",
         "timestamp": "completed"},
    ]), encoding="utf-8")
    _, completed = _get(base_url + "/api/benchmark/summary")
    assert completed["available"] is True and completed["model"] == "fixture:2"
    assert completed["ttft_ms"] == 42 and completed["tokens_per_second"] == 12
