from unittest.mock import Mock

import pytest

from local_ai_hub.benchmark import HardwareBenchmarkRunner, _retired_benchmark_response
from local_ai_hub.scheduler import SchedulerTimeoutError
from types import SimpleNamespace


@pytest.fixture(autouse=True)
def adam_host(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "ADAMPC")


def test_other_hosts_can_select_supported_benchmark_models(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "OTHERPC")
    assert _retired_benchmark_response("qwen2.5-coder:3b") is None


def test_t12_default_records_the_selected_primary_role(tmp_path):
    class Scheduler:
        def submit(self, model, **kwargs):
            assert model == "primary-model"
            raise SchedulerTimeoutError(SimpleNamespace(id=1), "pending", 0.1)

    runner = HardwareBenchmarkRunner(tmp_path / "bench.json", runtime=object(), scheduler=Scheduler(),
                                     config={"models": {"primary": "primary-model", "fast_code": "fast-model"}})
    result = runner.run_t12_case(task="test", model="", prompt="test", num_tokens=1,
                                 expected={}, evidence_paths=[])
    assert result["model"] == "primary-model"
    assert result["routed_profile"] == "primary"


@pytest.mark.parametrize("model", ["qwen2.5-coder:3b", " QWEN2.5-CODER:3B-instruct-q4_K_M ",
                                   "library/qwen2.5-coder:3b-q4_K_M", "fast_code"])
def test_t12_rejects_retired_model_before_dispatch(tmp_path, model):
    runtime, scheduler = Mock(), Mock()
    runner = HardwareBenchmarkRunner(tmp_path / "bench.json", runtime=runtime, scheduler=scheduler,
                                     config={"models": {"fast_code": "qwen2.5-coder:3b"}})
    result = runner.run_t12_case(task="review", model=model, prompt="test", num_tokens=1,
                                 expected={}, evidence_paths=[])
    assert result["operation_not_started"] and result["terminal"] and not result["retryable"]
    assert not runtime.mock_calls and not scheduler.mock_calls


@pytest.mark.parametrize("model", ["", "qwen2.5-coder:3b", "fast_code"])
def test_hardware_benchmark_rejects_retired_model_before_dispatch(tmp_path, model):
    runtime, scheduler = Mock(), Mock()
    runner = HardwareBenchmarkRunner(tmp_path / "bench.json", runtime=runtime, scheduler=scheduler,
                                     config={"models": {"fast_code": "qwen2.5-coder:3b"}})
    result = runner.run(model=model)
    assert result["operation_not_started"] and result["terminal"] and not result["retryable"]
    assert not runtime.mock_calls and not scheduler.mock_calls


def test_hardware_benchmark_resolves_configured_role(tmp_path):
    class Scheduler:
        def submit(self, model, **kwargs):
            assert model == "configured-model"
            raise SchedulerTimeoutError(SimpleNamespace(id=1), "pending", 0.1)

    runner = HardwareBenchmarkRunner(tmp_path / "bench.json", runtime=object(), scheduler=Scheduler(),
                                     config={"models": {"fast_code": "configured-model"}})
    result = runner.run(model="fast_code")
    assert result["model"] == "configured-model"
