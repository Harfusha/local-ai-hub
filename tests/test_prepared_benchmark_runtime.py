"""Prepared qualification runtimes must remain compatible with benchmark admission."""

from types import SimpleNamespace

import pytest

from local_ai_hub.benchmark import HardwareBenchmarkRunner
from local_ai_hub.task_qualification import _PreparedRuntime


@pytest.mark.parametrize("magnitude", [False, True])
def test_prepared_runtime_reaches_scheduler_without_provider_collision(tmp_path, monkeypatch, magnitude):
    prepared = _PreparedRuntime(
        SimpleNamespace(), system="system", prompt="prompt", output_tokens=3,
        deadline=SimpleNamespace(), budget=SimpleNamespace(), magnitude=magnitude,
    )
    calls = []

    def submit(*args, **kwargs):
        calls.append(args[0])
        return {"success": False, "error": "fixture admission rejected",
                "operation_not_started": True}

    runner = HardwareBenchmarkRunner(
        tmp_path / "benchmarks.json", runtime=prepared,
        scheduler=SimpleNamespace(submit=submit), config={},
    )
    monkeypatch.setattr(runner, "_persist_record", lambda _record: None)
    result = runner._run_attempt(model="fixture", prompt="prompt", num_tokens=3)
    assert calls == ["fixture"]
    assert result["success"] is False
    assert result["operation_not_started"] is True
