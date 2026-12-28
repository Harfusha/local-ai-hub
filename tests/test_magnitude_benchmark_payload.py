"""Exercise benchmark request shaping without starting a model."""

import tomllib
from pathlib import Path
from types import SimpleNamespace

from local_ai_hub.benchmark import HardwareBenchmarkRunner
from local_ai_hub.magnitude_transport import build_payload
from local_ai_hub.model_policy import ModelExecutionPolicy


def test_benchmark_payload_is_accepted_by_magnitude(monkeypatch, tmp_path):
    with (Path(__file__).resolve().parents[1] / "config.toml.example").open("rb") as source:
        config = tomllib.load(source)
    config["magnitude"]["enabled"] = True
    config["_execution_manifest"] = {}
    model = config["magnitude"]["model"]
    policy = ModelExecutionPolicy(config)
    runtime = SimpleNamespace(model_policy=policy, request_stream=lambda *a, **k: None)
    scheduler = SimpleNamespace(submit=lambda *a, **k: k["execute"]())
    runner = HardwareBenchmarkRunner(tmp_path / "benchmarks.json", runtime=runtime,
                                     scheduler=scheduler, config=config)
    observed = []

    def evaluate(runtime, payload, *, on_delta, **kwargs):
        applied, _ = runtime.model_policy.apply_payload(
            model, payload, role="benchmark", task_strategy="generic",
            output_tokens=payload["options"]["num_predict"], preserve_explicit_think=True,
        )
        observed.append(build_payload("/api/generate", applied, alias="fixture", context=32768))
        on_delta("OK")
        return {"success": True, "done": True, "eval_count": 1}

    monkeypatch.setattr("local_ai_hub.benchmark.explicit_evaluation_request", evaluate)
    monkeypatch.setattr(runner, "_persist_record", lambda _record: None)
    result = runner._run_attempt(model=model, prompt="Reply OK", num_tokens=3)
    assert result["success"] is True, result
    assert len(observed) == 1
    assert observed[0]["enable_thinking"] is False
    assert observed[0]["max_tokens"] == 3
