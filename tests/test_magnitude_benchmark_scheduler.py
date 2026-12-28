"""Magnitude benchmarks must retain scheduler ownership."""

from types import SimpleNamespace

import pytest

from local_ai_hub.benchmark import HardwareBenchmarkRunner


@pytest.mark.parametrize("provider_present", [True, False])
def test_magnitude_benchmark_requires_scheduler(tmp_path, monkeypatch, provider_present):
    def forbidden(*args, **kwargs):
        pytest.fail("generation must not run without scheduler admission")

    provider = SimpleNamespace(supports=lambda model: model == "fixture",
                               verify_candidate=lambda **kwargs: {})
    runtime = SimpleNamespace(generate=forbidden, magnitude=provider if provider_present else None)
    runner = HardwareBenchmarkRunner(
        tmp_path / "benchmarks.json", runtime=runtime,
        config={"magnitude": {"enabled": True, "model": "fixture"}},
    )
    monkeypatch.setattr(runner, "_persist_record", lambda _record: None)
    result = runner._run_attempt(model="fixture", prompt="test")
    assert result["success"] is False
    assert result["operation_not_started"] is True
    assert result["terminal"] is True and result["retryable"] is False
    assert "Scheduler required for Magnitude" in result["error"]
