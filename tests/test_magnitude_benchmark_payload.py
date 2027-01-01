"""Exercise benchmark request shaping without starting a model."""

import tomllib

import pytest
from pathlib import Path
from types import SimpleNamespace

from local_ai_hub.benchmark import HardwareBenchmarkRunner
from local_ai_hub.magnitude_transport import build_payload
from local_ai_hub.model_policy import ModelExecutionPolicy


def test_benchmark_payload_is_accepted_by_magnitude(monkeypatch, tmp_path):
    with (Path(__file__).resolve().parents[1] / "config.toml.example").open("rb") as source:
        config = tomllib.load(source)
    model = "magnitude:nemochonk-nano-95b-a7b-iq2-xxs"
    config["magnitude"] = {"enabled": True, "model": model, "context_tokens": 131072}
    config["_execution_manifest"] = {}
    policy = ModelExecutionPolicy(config)
    candidate = {"model_sha256": "a" * 64, "executable_sha256": "b" * 64,
                 "runtime_closure_verified": True, "runtime_closure_sha256": "e" * 64}
    identity = {"model": model, "model_digest": candidate["model_sha256"], "provider": "magnitude",
                "device_kind": "gpu", "device": "cuda:0", "runtime_version": "fixture:sha256:" + "b" * 64,
                "template_digest": "c" * 64, "tokenizer_digest": "d" * 64, "quantization": "IQ2_XXS"}
    magnitude = SimpleNamespace(supports=lambda target: target == model, verify_candidate=lambda **_: candidate)
    runtime = SimpleNamespace(model_policy=policy, magnitude=magnitude, execution_identity=lambda *a, **k: identity,
                              request_stream=lambda *a, **k: None)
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
        return {"success": True, "done": True, "eval_count": 1, "_lah_provider": "magnitude"}

    monkeypatch.setattr("local_ai_hub.benchmark.explicit_evaluation_request", evaluate)
    monkeypatch.setattr(runner, "_persist_record", lambda _record: None)
    result = runner._run_attempt(model=model, prompt="Reply OK", num_tokens=3)
    assert result["success"] is True, result
    assert len(observed) == 1
    assert observed[0]["enable_thinking"] is False
    assert observed[0]["max_tokens"] == 3


@pytest.mark.parametrize("failure", [None, "missing", "changed", "provider", "digest", "closure"])
def test_magnitude_benchmark_receipt_requires_owned_identity(monkeypatch, tmp_path, failure):
    candidate = {
        "schema": "magnitude-candidate/1", "model_sha256": "a" * 64,
        "declared_revision": "b" * 40, "executable_sha256": "c" * 64,
        "manifest_sha256": "d" * 64, "native_build": "fixture",
        "runtime_closure_verified": failure != "closure",
        "runtime_closure_sha256": "e" * 64,
    }
    identity = {
        "model": "fixture", "model_digest": "a" * 64, "provider": "magnitude",
        "device_kind": "gpu", "device": "cuda:0", "runtime_version": "fixture:sha256:" + "c" * 64,
        "template_digest": "e" * 64, "tokenizer_digest": "f" * 64,
        "quantization": "IQ2_XXS", "max_context_tokens": 131072,
    }
    calls = []
    def observe(*_args, **_kwargs):
        if failure == "missing":
            return None
        if failure == "digest":
            return {**identity, "model_digest": "0" * 64}
        if failure == "changed" and calls:
            return {**identity, "device": "cuda:1"}
        return identity

    magnitude = SimpleNamespace(supports=lambda model: model == "fixture",
                                verify_candidate=lambda **_: candidate)
    runtime = SimpleNamespace(fast=SimpleNamespace(magnitude=magnitude), magnitude=magnitude,
                              execution_identity=observe, request_stream=lambda *_a, **_k: None)
    scheduler = SimpleNamespace(submit=lambda *a, **k: k["execute"]())
    runner = HardwareBenchmarkRunner(tmp_path / "benchmarks.json", runtime=runtime,
                                     scheduler=scheduler, config={"_execution_manifest": {}})

    def evaluate(_runtime, _payload, *, on_delta, **_kwargs):
        calls.append(True)
        on_delta("OK")
        return {"success": True, "done": True, "eval_count": 2,
                "_lah_provider": "other" if failure == "provider" else "magnitude"}

    monkeypatch.setattr("local_ai_hub.benchmark.explicit_evaluation_request", evaluate)
    monkeypatch.setattr(runner, "_persist_record", lambda _record: None)
    result = runner._run_attempt(model="fixture", prompt="Reply OK", num_tokens=3)
    if failure is None:
        assert result["success"] is True, result
        assert result["model_digest_status"] == "owned_magnitude_verified"
        assert result["execution_identity"]["model_digest"] == candidate["model_sha256"]
        assert result["candidate_provenance"]["declared_revision"] == candidate["declared_revision"]
        assert result["candidate_provenance"]["runtime_closure_verified"] is True
        assert result["candidate_provenance"]["runtime_closure_sha256"] == candidate["runtime_closure_sha256"]
        assert result["request_identity"]["max_output_tokens"] == 3
        assert len(result["request_identity"]["prompt_sha256"]) == 64
    else:
        assert result["success"] is False, result
        assert bool(calls) is (failure not in {"missing", "digest", "closure"})
