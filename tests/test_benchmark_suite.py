from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
import pytest

from local_ai_hub.benchmark import HardwareBenchmarkRunner
from local_ai_hub.scheduler import QueueFullError


@pytest.mark.parametrize("models", [{}, {"fast_code": ""}, {"fast_code": None}, None])
def test_missing_benchmark_default_never_selects_legacy_model(tmp_path, models):
    runtime = MagicMock()
    runner = HardwareBenchmarkRunner(tmp_path / "benchmarks.json", runtime=runtime,
                                     config={"models": models})
    result = runner.run()
    assert result["operation_not_started"] is True
    assert result["terminal"] is True
    assert not runtime.mock_calls

    runner.scheduler = MagicMock()
    result = runner.run_t12_case(task="test", model="", prompt="test", num_tokens=1,
                                 expected={}, evidence_paths=[])
    assert result["operation_not_started"] is True
    assert not runner.scheduler.mock_calls


def test_latest_summary_reuses_unchanged_history_and_invalidates(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "benchmarks.json"
    runner = HardwareBenchmarkRunner(benchmarks_path=path, runtime=MagicMock())
    reads = []
    read_summary = runner._read_latest_summary

    def read():
        reads.append(True)
        return read_summary()

    monkeypatch.setattr(runner, "_read_latest_summary", read)
    assert runner.get_latest_summary() == {"available": False}
    path.write_text(json.dumps([{"model": "first"}]), encoding="utf-8")
    first = runner.get_latest_summary()
    first["model"] = "changed by caller"
    assert runner.get_latest_summary()["model"] == "first"
    assert len(reads) == 1
    path.write_text(json.dumps([{"model": "second-longer"}]), encoding="utf-8")
    assert runner.get_latest_summary()["model"] == "second-longer"
    path.write_text("invalid json", encoding="utf-8")
    assert runner.get_latest_summary() == {"available": False}
    assert len(reads) == 3


def test_latest_summary_distinguishes_unmeasured_metrics_from_zero(tmp_path: Path) -> None:
    path = tmp_path / "benchmarks.json"
    runner = HardwareBenchmarkRunner(benchmarks_path=path, runtime=MagicMock())
    path.write_text(json.dumps([{"model": "legacy-no-metrics"}]), encoding="utf-8")

    unknown = runner.get_latest_summary()

    assert unknown["available"] is True
    assert unknown["tokens_per_second"] is None
    assert unknown["hardware_score"] is None
    assert unknown["timestamp"] is None

    path.write_text(json.dumps([{
        "model": "measured-zero-throughput",
        "tokens_per_second": 0.0,
        "hardware_score": 0.0,
        "timestamp": 0.0,
    }]), encoding="utf-8")
    measured_zero = runner.get_latest_summary()

    assert measured_zero["tokens_per_second"] == 0.0
    assert measured_zero["hardware_score"] == 0.0
    assert measured_zero["timestamp"] == 0.0


def test_failed_attempt_supersedes_stale_successful_summary_without_prompt_storage(tmp_path: Path) -> None:
    path = tmp_path / "benchmarks.json"
    runner = HardwareBenchmarkRunner(path, runtime=MagicMock(), config={"models": {}})
    path.write_text(json.dumps([{
        "model": "old-model", "timestamp": 10.0, "tokens_per_second": 40.0,
        "hardware_score": 21.0, "token_count_estimated": False,
        "token_count_method": "backend_eval_count",
    }]), encoding="utf-8")
    result = runner.run(model="candidate", prompt="private sentinel", num_tokens=2)
    summary = runner.get_latest_summary()
    history = json.loads(path.read_text(encoding="utf-8"))
    assert result["success"] is False and result["attempt_recorded"] is True
    assert summary["available"] is False and summary["state"] == "failed_attempt"
    assert summary["model"] == "candidate" and "tokens_per_second" not in summary
    assert "private sentinel" not in json.dumps(history)
    assert history[-1]["success"] is False


@pytest.mark.parametrize("metadata,expected", [
    ({"token_count_estimated": False, "token_count_method": "backend_eval_count"},
     (False, "backend_eval_count")),
    ({"token_count_estimated": True, "token_count_method": "whitespace_token_estimate_not_model_tokenization"},
     (True, "whitespace_token_estimate_not_model_tokenization")),
    ({}, (None, None)),
    ({"token_count_estimated": False}, (None, None)),
    ({"token_count_method": "backend_eval_count"}, (None, None)),
    ({"token_count_method": "whitespace_token_estimate_not_model_tokenization"}, (None, None)),
    ({"token_count_estimated": True, "token_count_method": "backend_eval_count"}, (None, None)),
    ({"token_count_estimated": False, "token_count_method": "whitespace_token_estimate_not_model_tokenization"}, (None, None)),
    ({"token_count_estimated": 0, "token_count_method": "backend_eval_count"}, (None, None)),
    ({"token_count_estimated": False, "token_count_method": "unknown"}, (None, None)),
])
def test_latest_summary_represents_only_consistent_token_count_provenance(tmp_path, metadata, expected):
    path = tmp_path / "benchmarks.json"
    runner = HardwareBenchmarkRunner(benchmarks_path=path, runtime=MagicMock())
    record = {"model": "synthetic", "tokens_per_second": 40.0, "hardware_score": 21.0, **metadata}
    path.write_text(json.dumps([record]), encoding="utf-8")
    summary = runner.get_latest_summary()
    assert (summary.get("token_count_estimated"), summary.get("token_count_method")) == expected
    assert summary["tokens_per_second"] == 40.0 and summary["hardware_score"] == 21.0
    assert runner.get_latest_summary() == summary
    assert json.loads(path.read_text(encoding="utf-8")) == [record]


def test_benchmark_runner_metrics_and_persistence(tmp_path: Path) -> None:
    benchmarks_file = tmp_path / "benchmarks.json"

    # Mock runtime that simulates token streaming
    mock_runtime = MagicMock()
    mock_runtime.fast = SimpleNamespace(magnitude=None)

    def fake_stream(model, prompt, options=None):
        time.sleep(0.05)  # Simulate 50ms TTFT
        yield "token1 "
        time.sleep(0.01)
        yield "token2 "
        time.sleep(0.01)
        yield "token3 "

    mock_runtime.generate_stream.side_effect = fake_stream

    # Mock VRAM balancer
    mock_balancer = MagicMock()
    mock_balancer.sample_vram.return_value = {
        "vram_used_mb": 4096,
        "vram_total_mb": 8192,
        "utilization_pct": 50.0,
    }

    runner = HardwareBenchmarkRunner(
        benchmarks_path=benchmarks_file,
        runtime=mock_runtime,
        vram_balancer=mock_balancer,
    )

    res = runner.run(model="qwen2.5-coder:7b", prompt="def add(a, b):", num_tokens=3)
    assert res["success"] is True
    assert res["ttft_ms"] >= 40.0
    assert res["tokens_per_second"] > 0
    assert "hardware_score" in res
    assert res["model"] == "qwen2.5-coder:7b"

    # Verify persistence
    assert benchmarks_file.exists()
    saved = json.loads(benchmarks_file.read_text(encoding="utf-8"))
    assert len(saved) == 1
    assert saved[0]["model"] == "qwen2.5-coder:7b"

    # Summary
    summary = runner.get_latest_summary()
    assert summary["available"] is True
    assert summary["model"] == "qwen2.5-coder:7b"
    assert summary["tokens_per_second"] > 0


def test_benchmark_records_backend_reported_model_digest_and_exact_loaded_vram(tmp_path: Path) -> None:
    runtime = MagicMock()
    runtime.fast = SimpleNamespace(magnitude=None)
    runtime.generate_stream.side_effect = lambda *_args, **_kwargs: iter(["one ", "two ", "three"])
    runtime.model_digest.return_value = "a" * 64
    runtime.loaded_model_details.return_value = [
        {"name": "selected-model", "vram_bytes": 1234, "placement_observed": True},
        {"name": "other-model", "vram_bytes": 9876},
    ]
    benchmarks_file = tmp_path / "benchmarks.json"
    runner = HardwareBenchmarkRunner(benchmarks_path=benchmarks_file, runtime=runtime)

    result = runner.run(model="selected-model", prompt="prompt", num_tokens=3)

    assert result["model"] == "selected-model"
    assert result["model_digest"] == "a" * 64
    assert result["model_digest_status"] == "backend_reported_installed"
    assert result["loaded_model_vram_bytes"] == 1234
    assert result["loaded_model_vram_status"] == "observed_loaded_model"
    saved = json.loads(benchmarks_file.read_text(encoding="utf-8"))
    assert saved[0]["model_digest"] == "a" * 64
    assert saved[0]["loaded_model_vram_bytes"] == 1234


def test_benchmark_marks_model_evidence_unavailable_without_exact_runtime_data(tmp_path: Path) -> None:
    runtime = MagicMock()
    runtime.fast = SimpleNamespace(magnitude=None)
    runtime.generate_stream.side_effect = lambda *_args, **_kwargs: iter(["one ", "two ", "three"])
    runtime.model_digest.return_value = "invalid-digest"
    runtime.loaded_model_details.return_value = [
        {"name": "different-model", "vram_bytes": 1234},
        {"name": "selected-model", "vram_bytes": 0},
    ]
    runner = HardwareBenchmarkRunner(benchmarks_path=tmp_path / "benchmarks.json", runtime=runtime)

    result = runner.run(model="selected-model", prompt="prompt", num_tokens=3)

    assert result["model_digest"] is None
    assert result["model_digest_status"] == "unavailable"
    assert result["loaded_model_vram_bytes"] is None
    assert result["loaded_model_vram_status"] == "unavailable"


def test_benchmark_does_not_report_planned_or_ambiguous_vram_as_observed(tmp_path: Path) -> None:
    runtime = MagicMock()
    runtime.fast = SimpleNamespace(magnitude=None)
    runtime.generate_stream.side_effect = lambda *_args, **_kwargs: iter(["one"])
    runtime.loaded_model_details.return_value = [
        {"name": "selected-model", "vram_bytes": 1234, "placement_observed": False},
    ]
    runner = HardwareBenchmarkRunner(benchmarks_path=tmp_path / "benchmarks.json", runtime=runtime)
    result = runner.run(model="selected-model", prompt="prompt", num_tokens=1)
    assert result["loaded_model_vram_bytes"] is None
    assert result["loaded_model_vram_status"] == "unavailable"


def test_benchmark_preserves_observed_zero_vram(tmp_path: Path) -> None:
    runtime = MagicMock()
    runtime.fast = SimpleNamespace(magnitude=None)
    runtime.generate_stream.side_effect = lambda *_args, **_kwargs: iter(["one"])
    runtime.loaded_model_details.return_value = [
        {"name": "selected-model", "vram_bytes": 0, "placement_observed": True},
    ]
    runner = HardwareBenchmarkRunner(benchmarks_path=tmp_path / "benchmarks.json", runtime=runtime)
    result = runner.run(model="selected-model", prompt="prompt", num_tokens=1)
    assert result["loaded_model_vram_bytes"] == 0
    assert result["loaded_model_vram_status"] == "observed_loaded_model"


def test_benchmark_does_not_reuse_pre_request_placement(tmp_path: Path) -> None:
    class Runtime:
        generated = False

        def loaded_model_details(self, **_kwargs):
            if self.generated:
                return []
            return [{"name": "selected-model", "vram_bytes": 1234,
                     "placement_observed": True, "context_length": 4096}]

        def generate_stream(self, *_args, **_kwargs):
            self.generated = True
            yield "answer"

    runner = HardwareBenchmarkRunner(benchmarks_path=tmp_path / "benchmarks.json", runtime=Runtime())
    result = runner.run(model="selected-model", prompt="prompt", num_tokens=1)
    assert result["loaded_model_vram_bytes"] is None
    assert result["loaded_model_vram_status"] == "unavailable"
    assert "loaded_model_context_tokens" not in result


def test_benchmark_excludes_placement_metadata_from_latency(tmp_path: Path, monkeypatch) -> None:
    import time
    from types import SimpleNamespace
    from local_ai_hub import benchmark

    clock = [0.0]
    monkeypatch.setattr(benchmark, "time", SimpleNamespace(
        perf_counter=lambda: clock[0], time=time.time, monotonic=time.monotonic))

    class Runtime:
        def loaded_model_details(self, **_kwargs):
            clock[0] += 10.0
            return []

        def generate_stream(self, *_args, **_kwargs):
            clock[0] += 0.1
            yield "answer"

    runner = HardwareBenchmarkRunner(benchmarks_path=tmp_path / "benchmarks.json", runtime=Runtime())
    result = runner.run(model="selected-model", prompt="prompt", num_tokens=1)
    assert result["call_latency_ms"] == 100.0


def test_benchmark_rejects_duplicate_placement(tmp_path: Path) -> None:
    runtime = MagicMock()
    runtime.fast = SimpleNamespace(magnitude=None)
    runtime.generate_stream.side_effect = lambda *_args, **_kwargs: iter(["one"])
    runner = HardwareBenchmarkRunner(benchmarks_path=tmp_path / "benchmarks.json", runtime=runtime)
    runtime.loaded_model_details.return_value = [
        {"name": "selected-model", "vram_bytes": 1234, "placement_observed": True},
        {"name": "selected-model", "vram_bytes": 5678, "placement_observed": True},
    ]
    result = runner.run(model="selected-model", prompt="prompt", num_tokens=1)
    assert result["loaded_model_vram_bytes"] is None
    assert result["loaded_model_vram_status"] == "unavailable"


def test_benchmark_measures_ttft_after_queue_and_vram_after_scheduler_preparation(tmp_path: Path) -> None:
    class Scheduler:
        inside_execution = False

        def submit(self, _model, *, execute, **_kwargs):
            time.sleep(0.1)
            self.inside_execution = True
            try:
                result = execute()
            finally:
                self.inside_execution = False
            return {**result, "_lah_scheduler_queue_wait_ms": 100.0}

    scheduler = Scheduler()

    class Runtime:
        def loaded_model_details(self, *, force_refresh=False):
            if scheduler.inside_execution:
                return [{"name": "selected-model", "vram_bytes": 4321, "placement_observed": True}]
            return []

        def generate_stream(self, *_args, **_kwargs):
            time.sleep(0.02)
            yield {"response": "one two", "eval_count": 2, "eval_duration": 20_000_000}

    runner = HardwareBenchmarkRunner(
        benchmarks_path=tmp_path / "benchmarks.json",
        runtime=Runtime(),
        scheduler=scheduler,
    )

    result = runner.run(model="selected-model", prompt="prompt", num_tokens=2)

    assert result["queue_wait_ms"] == 100.0
    assert result["ttft_ms"] < result["queue_wait_ms"]
    assert result["loaded_model_vram_bytes"] == 4321
    assert result["loaded_model_vram_status"] == "observed_loaded_model"


def test_benchmark_uses_callback_streaming_runtime_for_true_ttft(tmp_path: Path) -> None:
    class Scheduler:
        inside_execution = False

        def submit(self, _model, *, execute, **_kwargs):
            time.sleep(0.1)
            self.inside_execution = True
            try:
                result = execute()
            finally:
                self.inside_execution = False
            return {**result, "_lah_scheduler_queue_wait_ms": 100.0}

    scheduler = Scheduler()

    class Runtime:
        def loaded_model_details(self, *, force_refresh=False):
            if scheduler.inside_execution:
                return [{"name": "selected-model", "vram_bytes": 4321, "placement_observed": True}]
            return []

        def request_stream(self, endpoint, payload, on_chunk, timeout=None):
            assert endpoint == "/api/generate"
            assert payload["stream"] is True
            assert payload["model"] == "selected-model"
            time.sleep(0.02)
            on_chunk("one two")
            return {"eval_count": 2, "eval_duration": 20_000_000}

    runner = HardwareBenchmarkRunner(
        benchmarks_path=tmp_path / "benchmarks.json",
        runtime=Runtime(),
        scheduler=scheduler,
    )

    result = runner.run(model="selected-model", prompt="prompt", num_tokens=2)

    assert result["streaming"] is True
    assert result["queue_wait_ms"] == 100.0
    assert result["ttft_ms"] < result["queue_wait_ms"]
    assert result["tokens_generated"] == 2
    assert result["loaded_model_vram_bytes"] == 4321


def test_benchmark_runner_handles_offline_runtime(tmp_path: Path) -> None:
    benchmarks_file = tmp_path / "benchmarks.json"
    mock_runtime = MagicMock()
    mock_runtime.fast = SimpleNamespace(magnitude=None)
    mock_runtime.generate_stream.side_effect = ConnectionError("Ollama offline")

    runner = HardwareBenchmarkRunner(
        benchmarks_path=benchmarks_file,
        runtime=mock_runtime,
    )

    res = runner.run(model="qwen2.5-coder:7b")
    assert res["success"] is False
    assert "Ollama offline" in res["error"]


def test_benchmark_runner_supports_non_streaming_runtime(tmp_path: Path) -> None:
    class GenerateOnlyRuntime:
        def generate(self, model, prompt, options=None):
            assert model == "qwen2.5-coder:7b"
            assert prompt == "return 42"
            assert options == {"num_predict": 4, "think": False}
            return {"text": "42"}

    runner = HardwareBenchmarkRunner(
        benchmarks_path=tmp_path / "benchmarks.json",
        runtime=GenerateOnlyRuntime(),
    )

    result = runner.run(model="qwen2.5-coder:7b", prompt="return 42", num_tokens=4)

    assert result["success"] is True
    assert result["streaming"] is False
    assert result["ttft_ms"] is None
    assert result["latency_basis"] == "full_call"
    assert result["call_latency_ms"] > 0
    latest = runner.get_latest_summary()
    assert latest["ttft_ms"] is None
    assert latest["call_latency_ms"] == result["call_latency_ms"]
    assert latest["latency_basis"] == "full_call"
    runner.benchmarks_path.write_text(
        json.dumps([{"model": "legacy", "streaming": False, "ttft_ms": 12.5}]),
        encoding="utf-8",
    )
    stale_latest = runner.get_latest_summary()
    assert stale_latest["ttft_ms"] is None
    assert stale_latest["call_latency_ms"] is None
    assert stale_latest["latency_basis"] is None
    assert result["tokens_generated"] == 1
    assert result["whitespace_token_estimate"] == 1
    assert result["token_count_method"] == "whitespace_token_estimate_not_model_tokenization"


def test_benchmark_runner_does_not_treat_error_response_as_success(tmp_path: Path) -> None:
    class ErrorRuntime:
        def generate(self, model, prompt, options=None):
            return {"error": "HTTP 404: model not found"}

    runner = HardwareBenchmarkRunner(
        benchmarks_path=tmp_path / "benchmarks.json",
        runtime=ErrorRuntime(),
    )

    result = runner.run(model="qwen3.5:9b", prompt="Return BENCH_OK", num_tokens=16)

    assert result["success"] is False
    assert result["model"] == "qwen3.5:9b"
    assert "404" in result["error"]
    history = json.loads((tmp_path / "benchmarks.json").read_text(encoding="utf-8"))
    assert history[-1]["record_type"] == "hardware_attempt" and history[-1]["success"] is False


def test_hardware_benchmark_uses_scheduler_for_model_preparation(tmp_path: Path) -> None:
    class Runtime:
        def generate_stream(self, model, prompt, options=None):
            assert model == "candidate"
            assert options == {"num_predict": 2, "think": False}
            yield {"response": "ok", "eval_count": 2, "eval_duration": 1_000_000}

    class Scheduler:
        def __init__(self):
            self.calls = []

        def submit(self, model, *, source, execute, priority, wait_timeout):
            self.calls.append((model, source, priority, wait_timeout))
            result = execute()
            result["_lah_scheduler_queue_wait_ms"] = 12.5
            return result

    scheduler = Scheduler()
    runner = HardwareBenchmarkRunner(
        benchmarks_path=tmp_path / "benchmarks.json",
        runtime=Runtime(),
        scheduler=scheduler,
        config={"server": {"request_timeout_seconds": 8}},
    )

    result = runner.run(model="candidate", prompt="measure", num_tokens=2)

    assert result["success"] is True
    assert scheduler.calls == [("candidate", "benchmark", 2, 8.0)]
    assert result["queue_wait_ms"] == 12.5


def test_managed_mixed_backend_benchmark_fails_closed_without_scheduler(tmp_path: Path) -> None:
    class Runtime:
        def generate(self, *_args, **_kwargs):
            raise AssertionError("benchmark must not bypass managed model preparation")

    benchmarks_file = tmp_path / "benchmarks.json"
    runner = HardwareBenchmarkRunner(
        benchmarks_path=benchmarks_file,
        runtime=Runtime(),
        config={"llama_cpp": {"managed_with_ollama": True}},
    )

    result = runner.run(model="candidate", prompt="measure", num_tokens=2)

    assert result["success"] is False
    assert "Scheduler required" in result["error"]
    assert json.loads(benchmarks_file.read_text(encoding="utf-8"))[-1]["success"] is False


def test_hardware_benchmark_preserves_scheduler_admission_failure(tmp_path: Path) -> None:
    class Runtime:
        def generate(self, *_args, **_kwargs):
            raise AssertionError("rejected benchmark must not reach inference")

    class Scheduler:
        def submit(self, *_args, **_kwargs):
            return {"success": False, "error": "model preparation required",
                    "error_code": "model_preparation_required", "operation_not_started": True}

    benchmarks_file = tmp_path / "benchmarks.json"
    runner = HardwareBenchmarkRunner(
        benchmarks_path=benchmarks_file,
        runtime=Runtime(),
        scheduler=Scheduler(),
    )

    result = runner.run(model="candidate", prompt="measure", num_tokens=2)

    assert result["success"] is False
    assert result["error_code"] == "model_preparation_required"
    assert result["operation_not_started"] is True
    assert json.loads(benchmarks_file.read_text(encoding="utf-8"))[-1]["error_code"] == "model_preparation_required"


def test_hardware_benchmark_preserves_scheduler_queue_rejection_reason(tmp_path: Path) -> None:
    class Runtime:
        def generate(self, *_args, **_kwargs):
            raise AssertionError("rejected benchmark must not reach inference")

    class Scheduler:
        def submit(self, *_args, **_kwargs):
            raise QueueFullError(
                "insufficient VRAM for model admission",
                admission={
                    "state": "rejected",
                    "reason": "vram_budget",
                    "vram_admission": "rejected",
                    "retryable": False,
                },
                retryable=False,
            )

    benchmarks_file = tmp_path / "benchmarks.json"
    runner = HardwareBenchmarkRunner(
        benchmarks_path=benchmarks_file,
        runtime=Runtime(),
        scheduler=Scheduler(),
    )

    result = runner.run(model="candidate", prompt="measure", num_tokens=2)

    assert result["success"] is False
    assert result["error"] == "insufficient VRAM for model admission"
    assert result["error_code"] == "vram_budget"
    assert result["admission_state"] == "rejected"
    assert result["retryable"] is False
    assert result["terminal"] is True
    assert result["vram_admission"] == "rejected"
    assert json.loads(benchmarks_file.read_text(encoding="utf-8"))[-1]["error_code"] == "vram_budget"


def test_hardware_benchmark_reports_peak_device_vram_during_generation(tmp_path: Path) -> None:
    class Balancer:
        def __init__(self):
            self.samples = 0
            self.sampled_twice = threading.Event()

        def sample_vram(self):
            self.samples += 1
            if self.samples >= 3:
                self.sampled_twice.set()
            used = {1: 80, 2: 100, 3: 110}.get(self.samples, 90)
            return {"vram_used_mb": used, "vram_total_mb": 16303}

    class Runtime:
        def generate_stream(self, model, prompt, options=None):
            assert balancer.sampled_twice.wait(1.0)
            yield {"response": "ok", "eval_count": 2, "eval_duration": 1_000_000}

    balancer = Balancer()
    runner = HardwareBenchmarkRunner(
        benchmarks_path=tmp_path / "benchmarks.json",
        runtime=Runtime(),
        vram_balancer=balancer,
    )

    result = runner.run(model="candidate", prompt="measure", num_tokens=2)

    assert result["success"] is True
    assert result["peak_vram_bytes"] == 110 * 1024 * 1024
    assert result["peak_vram_scope"] == "device_wide_sampled_during_inference"


def test_benchmark_runner_reports_insufficient_sample_for_one_token_output(tmp_path: Path) -> None:
    class ShortRuntime:
        def generate(self, model, prompt, options=None):
            return {"response": "OK", "eval_count": 1, "eval_duration": 1_000_000}

    runner = HardwareBenchmarkRunner(
        benchmarks_path=tmp_path / "benchmarks.json",
        runtime=ShortRuntime(),
    )

    result = runner.run(model="qwen2.5-coder:7b", prompt="Return OK", num_tokens=16)

    assert result["success"] is True
    assert result["tokens_generated"] == 1
    assert result["measurement_warning"] == "insufficient_output_tokens"
    assert result["hardware_score"] is None


def test_benchmark_runner_rejects_thinking_only_stream(tmp_path: Path) -> None:
    class ThinkingOnlyRuntime:
        def generate_stream(self, model, prompt, options=None):
            assert options == {"num_predict": 16, "think": False}
            yield {"thinking": "internal reasoning without visible answer"}

    runner = HardwareBenchmarkRunner(
        benchmarks_path=tmp_path / "benchmarks.json",
        runtime=ThinkingOnlyRuntime(),
    )

    result = runner.run(model="qwen3.5:9b", prompt="Return BENCH_OK", num_tokens=16)

    assert result["success"] is False
    assert result["measurement_warning"] == "thinking_only_output"
    history = json.loads((tmp_path / "benchmarks.json").read_text(encoding="utf-8"))
    assert history[-1]["record_type"] == "hardware_attempt" and history[-1]["success"] is False


def test_benchmark_runner_reports_model_load_duration_from_runtime(tmp_path: Path) -> None:
    class RuntimeWithLoadMetric:
        def generate(self, model, prompt, options=None):
            return {"response": "loaded and ready", "eval_count": 2, "load_duration": 250_000_000}

    runner = HardwareBenchmarkRunner(benchmarks_path=tmp_path / "benchmarks.json", runtime=RuntimeWithLoadMetric())

    result = runner.run(model="qwen2.5-coder:7b", prompt="return OK", num_tokens=2)

    assert result["success"] is True
    assert result["load_duration_ms"] == 250.0


def test_benchmark_runner_reports_model_load_duration_from_stream_metadata(tmp_path: Path) -> None:
    class StreamingRuntimeWithLoadMetric:
        def generate_stream(self, model, prompt, options=None):
            yield {"response": "ready"}
            yield {"done": True, "load_duration": 75_000_000}

    runner = HardwareBenchmarkRunner(benchmarks_path=tmp_path / "benchmarks.json", runtime=StreamingRuntimeWithLoadMetric())

    result = runner.run(model="qwen2.5-coder:7b", prompt="return OK", num_tokens=2)

    assert result["success"] is True
    assert result["load_duration_ms"] == 75.0


def test_stream_ttft_uses_first_visible_chunk_and_backend_token_metrics(tmp_path: Path) -> None:
    class RuntimeWithThinkingAndMetrics:
        def generate_stream(self, model, prompt, options=None):
            yield {"thinking": "hidden warm-up"}
            time.sleep(0.04)
            yield {"response": "visible answer", "eval_count": 5, "eval_duration": 500_000_000}

    runner = HardwareBenchmarkRunner(benchmarks_path=tmp_path / "benchmarks.json", runtime=RuntimeWithThinkingAndMetrics())

    result = runner.run(model="qwen3.5:9b", prompt="return OK", num_tokens=8)

    assert result["success"] is True
    assert result["ttft_ms"] >= 30.0
    assert result["tokens_generated"] == 5
    assert result["token_count_estimated"] is False
    assert result["whitespace_token_estimate"] is None
    assert result["token_count_method"] == "backend_eval_count"
    assert result["tokens_per_second"] == 10.0


def test_run_t12_case_reports_live_metrics_and_persists_no_prompt_or_output(tmp_path: Path) -> None:
    prompt_secret = "private t12 prompt marker"
    generated_json = '{"answer":"42"}'

    class Runtime:
        def generate_stream(self, model, prompt, options=None):
            assert model == "qwen2.5-coder:7b"
            assert prompt == prompt_secret
            assert options["num_predict"] == 8
            time.sleep(0.3)
            yield {
                "response": generated_json,
                "load_duration": 200_000_000,
                "prompt_eval_count": 6,
            }

    class Scheduler:
        def submit(self, model, *, source, execute, **kwargs):
            result = execute()
            result["_lah_scheduler_queue_wait_ms"] = 12.5
            return result

    class VramSampler:
        samples = iter(({"available": True, "vram_used_mb": 100.0}, {"available": True, "vram_used_mb": 110.0}))

        def sample_vram(self):
            return next(self.samples)

    runner = HardwareBenchmarkRunner(
        benchmarks_path=tmp_path / "benchmarks.json",
        runtime=Runtime(),
        scheduler=Scheduler(),
        vram_balancer=VramSampler(),
        config={"models": {"reasoning": "qwen2.5-coder:7b"}, "_hardware": "test-gpu"},
    )

    result = runner.run_t12_case(
        task="reason",
        model="qwen2.5-coder:7b",
        prompt=prompt_secret,
        num_tokens=8,
        expected={"answer": "42"},
        evidence_paths=["docs/source.md"],
    )

    assert result["success"] is True
    assert result["queue_wait_ms"] == 12.5
    assert result["ttft_ms"] >= 0.0
    assert result["load_duration_ms"] == 200.0
    assert result["model_load_event"] is None
    assert result["model_reuse_event"] is None
    assert result["prefill_tokens"] == 6
    assert result["peak_vram_bytes"] == 110 * 1024 * 1024
    assert result["peak_vram_scope"] == "device_wide_sampled_during_inference"
    assert result["quality_score_pct"] == 100.0
    assert result["quality_evaluator_id"] == "model_quality.evaluate_case:t12.v2"
    assert result["routed_profile"] == "reasoning"
    assert "output_text" not in result

    persisted = (tmp_path / "benchmarks.json").read_text(encoding="utf-8")
    assert prompt_secret not in persisted
    assert generated_json not in persisted
    assert "model_quality.evaluate_case:t12.v2" in persisted


def test_run_t12_case_omits_unobserved_live_metrics(tmp_path: Path) -> None:
    class Runtime:
        def generate(self, model, prompt, options=None):
            return {"response": '{"answer":"42"}'}

    class Scheduler:
        def submit(self, model, *, source, execute, **kwargs):
            return execute()

    runner = HardwareBenchmarkRunner(
        benchmarks_path=tmp_path / "benchmarks.json",
        runtime=Runtime(),
        scheduler=Scheduler(),
    )

    result = runner.run_t12_case(
        task="reason",
        model="qwen2.5-coder:7b",
        prompt="Return structured JSON.",
        num_tokens=8,
        expected={"answer": "42"},
        evidence_paths=[],
    )

    assert result["success"] is True
    assert result["quality_score_pct"] == 100.0
    assert "queue_wait_ms" not in result
    assert "ttft_ms" not in result
    assert "load_duration_ms" not in result
    assert "model_load_event" not in result
    assert "model_reuse_event" not in result
    assert "prefill_tokens" not in result
    assert "peak_vram_bytes" not in result


def test_run_t12_case_does_not_infer_reuse_from_zero_backend_load(tmp_path: Path) -> None:
    class Runtime:
        def generate(self, model, prompt, options=None):
            return {"response": '{"answer":"42"}', "load_duration": 0}

    class Scheduler:
        def submit(self, model, *, source, execute, **kwargs):
            return execute()

    runner = HardwareBenchmarkRunner(
        benchmarks_path=tmp_path / "benchmarks.json",
        runtime=Runtime(),
        scheduler=Scheduler(),
        config={"models": {"fast_code": "qwen2.5-coder:1.5b"}},
    )

    result = runner.run_t12_case(
        task="compress",
        model="qwen2.5-coder:1.5b",
        prompt="Return structured JSON.",
        num_tokens=8,
        expected={"answer": "42"},
        evidence_paths=[],
    )

    assert result["load_duration_ms"] == 0.0
    assert result["model_load_event"] is None
    assert result["model_reuse_event"] is None
    assert result["routed_profile"] == "fast_code"


pytestmark = pytest.mark.slow
def test_manual_model_benchmark_budgets_each_distinct_configured_model():
    from local_ai_hub.request_budget import current_execution_budget
    from local_ai_hub.services import ServiceDelegationMixin

    class Service(ServiceDelegationMixin):
        config = {"_execution_manifest": {}, "hardware": {"profile": "cpu"},
                  "models": {"fast_code": "a", "heavy_code": "b", "reasoning": "b", "general": "c"}}
        tuner = None

        def _generate(self, model, _prompt, _system, tokens, *_args, **_kwargs):
            current_execution_budget().reserve(model, 10, tokens).complete()
            return {"success": True, "model": model, "text": "OK"}

    from local_ai_hub.request_budget import ExecutionBudget, execution_budget_scope

    budget = ExecutionBudget.from_request(Service.config, {}, action="benchmark")
    with execution_budget_scope(budget):
        result = Service().benchmark()
    assert result["success"] is True
    assert [row["model"] for row in result["results"]] == ["a", "b", "c"]
    assert budget.snapshot()["usage"]["model_calls"] == 3
    assert budget.snapshot()["limits"]["max_output_tokens"] >= 3 * 32


def test_manual_benchmark_budget_uses_primary_route() -> None:
    from local_ai_hub.request_budget import ExecutionBudget
    from local_ai_hub.router import benchmark_models

    config = {"hardware": {"profile": "cpu"}, "models": {
        "primary": "chosen", "fast_code": "shadowed", "general": "other"}}
    budget = ExecutionBudget.from_request(config, {}, action="benchmark")
    assert benchmark_models(config) == ["chosen"]
    assert budget.limits["max_model_calls"] == 1
    assert budget.limits["max_output_tokens"] == 32


def test_hardware_benchmark_respects_requested_output_and_budget(tmp_path):
    from types import SimpleNamespace

    calls = []

    def request_stream(_path, payload, on_delta, **kwargs):
        calls.append(payload["options"]["num_predict"])
        on_delta("OK")
        callback = kwargs.get("on_request_attempt")
        if callable(callback):
            callback(time.monotonic(), True, "")
        return {"done": True, "response": "OK", "eval_count": 1}

    policy = SimpleNamespace(apply_payload=lambda _model, payload, **_kwargs:
                             (payload, SimpleNamespace(prompt_budget_tokens=65536)))
    runtime = SimpleNamespace(request_stream=request_stream, model_policy=policy,
                              _supports_http_attempt_telemetry=True)
    runner = HardwareBenchmarkRunner(tmp_path / "benchmarks.json", runtime=runtime,
        config={"_execution_manifest": {}, "hardware": {"profile": "cpu"}})
    result = runner.run(model="fixture", prompt="test", num_tokens=512)
    assert result["success"] is True, result.get("error")
    assert calls == [512]
    assert result["inference_attempts"] == 1
    assert result["inference_attempts_status"] == "observed"
    denied = runner.run(model="fixture", prompt="test", num_tokens=512,
                        execution_budget={"max_output_tokens": 64})
    assert denied["error_code"] == "execution_budget_exceeded"
    assert denied["inference_attempts"] == 0
    assert denied["inference_attempts_status"] == "observed_zero"
    assert calls == [512]


def test_hardware_benchmark_provider_preflight_rejection_is_zero_attempt(tmp_path):
    from types import SimpleNamespace

    def request_stream(_path, _payload, _on_delta, **_kwargs):
        return {"success": False, "error": "provider mismatch", "error_code": "execution_contract_mismatch",
                "operation_not_started": True, "terminal": True, "retryable": False}

    policy = SimpleNamespace(apply_payload=lambda _model, payload, **_kwargs:
                             (payload, SimpleNamespace(prompt_budget_tokens=65536)))
    runtime = SimpleNamespace(request_stream=request_stream, model_policy=policy,
                              _supports_http_attempt_telemetry=True)
    path = tmp_path / "benchmarks.json"
    runner = HardwareBenchmarkRunner(path, runtime=runtime,
        config={"_execution_manifest": {}, "hardware": {"profile": "cpu"}})

    result = runner.run(model="fixture", prompt="test", num_tokens=32)

    assert result["error_code"] == "execution_contract_mismatch"
    assert result["operation_not_started"] is True
    assert result["inference_attempts"] == 0
    assert result["inference_attempts_status"] == "observed_zero"
    persisted = json.loads(path.read_text(encoding="utf-8"))[-1]
    assert persisted["inference_attempts"] == 0
    assert persisted["inference_attempts_status"] == "observed_zero"


def test_hardware_benchmark_missing_attempt_callback_is_unknown(tmp_path):
    from types import SimpleNamespace

    def request_stream(_path, _payload, _on_delta, **_kwargs):
        return {"done": True, "response": "OK", "eval_count": 2}

    policy = SimpleNamespace(apply_payload=lambda _model, payload, **_kwargs:
                             (payload, SimpleNamespace(prompt_budget_tokens=65536)))
    runtime = SimpleNamespace(request_stream=request_stream, model_policy=policy,
                              _supports_http_attempt_telemetry=True)
    result = HardwareBenchmarkRunner(tmp_path / "benchmarks.json", runtime=runtime,
        config={"_execution_manifest": {}, "hardware": {"profile": "cpu"}}).run(
            model="fixture", prompt="test", num_tokens=32)
    assert result["success"] is True
    assert result["inference_attempts"] is None
    assert result["inference_attempts_status"] == "unknown"
