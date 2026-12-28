import pytest

from local_ai_hub.benchmark import HardwareBenchmarkRunner


@pytest.mark.parametrize("value", ["bad", float("inf"), float("nan"), True, -2, {}])
def test_invalid_backend_metrics_do_not_become_verified_counts(tmp_path, value):
    class Runtime:
        def generate(self, model, prompt, options=None):
            return {"response": "visible output", "eval_count": value, "eval_duration": value}

    runner = HardwareBenchmarkRunner(tmp_path / "benchmarks.json", runtime=Runtime())
    result = runner.run(model="fixture-model", prompt="fixture")
    assert result["success"] is True
    assert result["token_count_estimated"] is True
    assert result["token_count_method"] == "whitespace_token_estimate_not_model_tokenization"
    assert result["load_duration_ms"] is None


@pytest.mark.parametrize("value", [True, float("inf"), float("nan"), -1, "bad"])
def test_stream_invalid_metrics_do_not_claim_backend_token_count(tmp_path, value):
    class Runtime:
        def generate_stream(self, model, prompt, options=None):
            yield {"response": "visible output", "eval_count": value, "eval_duration": value}

    runner = HardwareBenchmarkRunner(tmp_path / "benchmarks.json", runtime=Runtime())
    result = runner.run(model="fixture-model", prompt="fixture")
    assert result["success"] is True
    assert result["token_count_estimated"] is True
    assert result["token_count_method"] == "whitespace_token_estimate_not_model_tokenization"
