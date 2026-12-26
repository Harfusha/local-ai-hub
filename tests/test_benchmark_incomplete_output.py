import pytest

from local_ai_hub.benchmark import HardwareBenchmarkRunner


@pytest.mark.parametrize("stream", [False, True])
def test_partial_runtime_output_is_not_a_successful_measurement(tmp_path, stream):
    failure = {"success": False, "response": "partial", "timed_out": True, "job_id": 17}

    class Runtime:
        def generate(self, *args, **kwargs):
            return failure

    runtime = Runtime()
    if stream:
        runtime.generate_stream = lambda *args, **kwargs: iter([{"response": "visible"}, failure])
    result = HardwareBenchmarkRunner(tmp_path / "benchmark.json", runtime=runtime).run(
        model="example", prompt="measure", num_tokens=4,
    )
    assert result["success"] is False
    assert result["timed_out"] and result["outcome_unknown"] and result["job_id"] == 17
    assert not result.get("retryable")
