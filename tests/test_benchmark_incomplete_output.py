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


def test_admission_rejection_preserves_bounded_vram_evidence(tmp_path):
    from local_ai_hub.scheduler import QueueFullError

    class Runtime:
        def generate(self, *args, **kwargs):
            raise AssertionError("Rejected admission must not generate")

    class Scheduler:
        def submit(self, *args, **kwargs):
            raise QueueFullError("rejected", reason="vram_budget_after_unload", retryable=False,
                                 admission={"state": "rejected", "reason": "vram_budget_after_unload",
                                            "vram_admission": "rejected",
                                            "vram_admission_phase": "post_unload",
                                            "vram_estimate_source": "configured",
                                            "vram_required_bytes": 200,
                                            "vram_admission_budget_bytes": 100,
                                            "vram_available_bytes": True,
                                            "private_payload": "omit"})

    result = HardwareBenchmarkRunner(tmp_path / "benchmark.json", runtime=Runtime(),
                                     scheduler=Scheduler()).run(model="example", num_tokens=4)
    assert result["success"] is False
    assert result["error_code"] == "vram_budget_after_unload"
    assert result["vram_required_bytes"] == 200
    assert result["vram_admission_budget_bytes"] == 100
    assert result["vram_admission_phase"] == "post_unload"
    assert result["vram_estimate_source"] == "configured"
    assert "vram_available_bytes" not in result
    assert "private_payload" not in result
