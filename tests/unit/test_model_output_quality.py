from local_ai_hub.benchmark import HardwareBenchmarkRunner
from local_ai_hub.model_quality import aggregate_metrics, evaluate_case


def _score(output, expected, *, transport_success=True):
    return evaluate_case(
        task="Return expected structured answer",
        evidence_paths=[],
        output=output,
        expected=expected,
        transport_success=transport_success,
    )


def test_empty_response_fails_quality_even_when_transport_succeeds():
    for output in (None, "", "   ", {}, {"answer": ""}, {"answer": "   "}):
        result = _score(output, {"answer": "42"})

        assert result["transport_success"] is True
        assert result["response_valid"] is False
        assert result["response_issue"] == "empty_output"
        assert result["schema_pass"] is False
        assert result["grounded"] is False


def test_malformed_and_unrelated_outputs_fail_quality():
    malformed = _score("not structured output", {"answer": "42"})
    unrelated = _score({"comment": "different task"}, {"answer": "42"})
    control_only = _score({"valid": False}, {"answer": "42"})

    assert malformed["response_issue"] == "malformed_format"
    assert malformed["response_valid"] is False
    assert unrelated["response_issue"] == "unrelated_output"
    assert unrelated["response_valid"] is False
    assert unrelated["grounded"] is False
    assert control_only["response_issue"] == "unusable_output"


def test_control_only_expectation_is_not_a_usable_quality_case():
    result = _score({"valid": False}, {"valid": False})

    assert result["response_issue"] == "unusable_output"
    assert result["response_valid"] is False
    assert result["grounded"] is False


def test_explicit_empty_structured_value_can_be_a_valid_answer():
    result = _score({"matches": []}, {"matches": []})

    assert result["response_valid"] is True
    assert result["response_issue"] is None
    assert result["schema_pass"] is True
    assert result["grounded"] is True


def test_transport_status_stays_separate_from_response_validity():
    result = _score({"answer": "42"}, {"answer": "42"}, transport_success=False)

    assert result["transport_success"] is False
    assert result["response_valid"] is True
    assert result["schema_pass"] is True
    assert result["grounded"] is True


def test_aggregate_metrics_report_response_and_transport_rates_separately():
    valid = _score({"answer": "42"}, {"answer": "42"})
    empty = _score(None, {"answer": "42"}, transport_success=False)

    metrics = aggregate_metrics([valid, empty])

    assert metrics["response_valid_rate"] == 0.5
    assert metrics["transport_success_rate"] == 0.5


def test_t12_benchmark_result_separates_transport_and_response_quality(tmp_path):
    class Runtime:
        def __init__(self, chunks):
            self.chunks = chunks

        def generate_stream(self, model, prompt, options=None):
            del model, prompt, options
            yield from self.chunks

        def model_digest(self, model):
            del model
            return "a" * 64

        def loaded_model_details(self, *, force_refresh=False):
            del force_refresh
            return [{"name": "test-model", "vram_bytes": 400 * 1024 * 1024}]

    class Scheduler:
        def submit(self, model, *, source, execute, **kwargs):
            del model, source, kwargs
            self.last_result = execute()
            return self.last_result

    cases = (
        ("empty", [{"response": ""}], True, True, False, "empty_output"),
        ("malformed", [{"response": '{"answer":"42"'}], True, True, False, "malformed_format"),
        (
            "transport_error",
            [{"error": "connection error", "transport_success": False}],
            False,
            False,
            False,
            "empty_output",
        ),
    )
    expected = {"answer": "42"}

    for name, chunks, scheduler_transport, transport_success, response_valid, response_issue in cases:
        scheduler = Scheduler()
        runner = HardwareBenchmarkRunner(
            benchmarks_path=tmp_path / f"{name}.json",
            runtime=Runtime(chunks),
            scheduler=scheduler,
            config={"models": {"heavy_code": "test-model"}},
        )
        result = runner.run_t12_case(
            task="review",
            model="test-model",
            prompt="Return one JSON object.",
            num_tokens=32,
            expected=expected,
            evidence_paths=[],
        )

        assert scheduler.last_result["transport_success"] is scheduler_transport
        assert result["transport_success"] is transport_success
        assert result["response_valid"] is response_valid
        assert result["response_issue"] == response_issue
        assert result["quality_evaluator_id"] == "model_quality.evaluate_case:t12.v1"
        assert "success" in result
        assert "quality_schema_pass" in result
        assert "quality_expected_match" in result
        assert "quality_paths_grounded" in result
