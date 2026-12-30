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


@pytest.mark.parametrize("route", ["generate", "generate_stream", "request_stream"])
@pytest.mark.parametrize(
    ("count", "expected", "estimated"),
    [(1.5, 3, True), (2.25, 3, True), (7.000000000000001, 3, True),
     (7, 7, False), (7.0, 7, False), (0, 3, True)],
)
def test_backend_token_counts_must_be_integral_without_changing_duration(
    tmp_path, route, count, expected, estimated
):
    from types import SimpleNamespace

    response = {
        "response": "three visible words", "eval_count": count,
        "eval_duration": 1_500_000.5,
    }

    def generate(_model, _prompt, options=None):
        return response

    def stream(_model, _prompt, options=None):
        yield response

    def request_stream(_path, _payload, on_delta, **kwargs):
        on_delta(response["response"])
        return {**response, "done": True}

    runtime = SimpleNamespace(**{route: {
        "generate": generate, "generate_stream": stream, "request_stream": request_stream,
    }[route]})
    runner = HardwareBenchmarkRunner(tmp_path / "benchmarks.json", runtime=runtime)
    result = runner.run(model="fixture-model", prompt="fixture")
    assert result["success"] is True
    assert result["tokens_generated"] == expected
    assert result["token_count_estimated"] is estimated
    assert result["token_count_method"] == (
        "whitespace_token_estimate_not_model_tokenization" if estimated else "backend_eval_count"
    )
    assert result["whitespace_token_estimate"] == (expected if estimated else None)
    assert result["generation_duration_ms"] == 1.5
