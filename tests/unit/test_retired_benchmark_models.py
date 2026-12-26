from unittest.mock import Mock

import pytest

from local_ai_hub.benchmark import HardwareBenchmarkRunner, _retired_benchmark_response
from local_ai_hub.scheduler import SchedulerTimeoutError
from local_ai_hub.ollama_benchmark import OllamaBenchmarkMixin
from local_ai_hub.service_code_assist import compress
from local_ai_hub.service_code_assist import generate_tests
from local_ai_hub.token_router import LosslessTokenRouter
from local_ai_hub.router import ModelRouter, benchmark_models
from local_ai_hub.services import LocalAIServices
from types import SimpleNamespace


@pytest.fixture(autouse=True)
def adam_host(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "ADAMPC")


def test_other_hosts_can_select_supported_benchmark_models(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "OTHERPC")
    assert _retired_benchmark_response("qwen2.5-coder:3b") is None


def test_implicit_routes_skip_retired_primary_and_role():
    config = {"models": {"primary": "qwen2.5-coder:3b", "general": "current",
                         "fast_code": "registry.ollama.ai/library/qwen2.5-coder:3b"}}
    router = ModelRouter(config)
    assert router.model_for_role("primary") == ""
    assert router.model_for_role("fast_code") == "current"
    assert benchmark_models(config) == ["current"]


def test_implicit_compression_and_selector_do_not_use_retired_model(tmp_path):
    config = {"server": {"state_dir": str(tmp_path)}, "models": {"primary": "qwen2.5-coder:3b"}}
    hub = SimpleNamespace(config=config, deterministic=None, _generate=Mock())
    assert compress(hub, {"text": "narrative"})["error_code"] == "model_retired"
    routed = LosslessTokenRouter(config, hub).route_text("alpha\nbeta", "beta", force_local=True)
    assert routed["selector_unavailable"] == "model_retired"
    hub._generate.assert_not_called()


def test_compression_skips_retired_primary_for_configured_general(tmp_path):
    generate = Mock(return_value={"success": True, "text": "summary"})
    hub = SimpleNamespace(
        config={"server": {"state_dir": str(tmp_path)},
                "models": {"primary": "qwen2.5-coder:3b", "general": "current"}},
        deterministic=None, _generate=generate,
        artifacts=SimpleNamespace(compact=lambda value, **kwargs: value),
    )
    assert compress(hub, {"text": "narrative"})["success"] is True
    assert generate.call_args.args[0] == "current"


def test_implicit_generation_rejects_retired_role_before_dispatch():
    config = {"models": {"primary": "qwen2.5-coder:3b"}}
    hub = SimpleNamespace(config=config, router=ModelRouter(config))
    result = LocalAIServices._generate(hub, "", "test", "", 32, 0.1, source="delegate", priority=1)
    assert result["error_code"] == "model_retired"
    assert result["request_not_sent"] is True


def test_generated_tests_reject_retired_configured_model():
    generate = Mock()
    services = SimpleNamespace(config={"models": {"primary": "qwen2.5-coder:3b"}}, _generate=generate)
    result = generate_tests(services, {"code": "def f(): return 1", "framework": "pytest"})
    assert result["error_code"] == "model_retired"
    assert result["request_not_sent"] is True
    generate.assert_not_called()


def test_context_advisories_skip_retired_configured_model():
    guard = SimpleNamespace(structured_evidence=lambda *a, **k: [{"evidence_id": "e1"}],
                            postprocess_model_claims=lambda *a, **k: None)
    service = LocalAIServices.__new__(LocalAIServices)
    service.consistency_guard = guard
    service.config = {"models": {"context_relevance_model": "qwen2.5-coder:3b",
                                 "semantic_critic_model": "qwen2.5-coder:3b"}}
    service._generate = Mock()
    request = SimpleNamespace(phase="review", focus=(), preload_profile="default", task_id="t", session_id="s")
    evidence = ({"evidence_id": "e1"},)
    assert service._adaptive_relevance(request, evidence, "rev", "mem")["degraded_reason"] == "model_retired"
    assert service._semantic_critic(request, evidence, "rev")["degraded_reason"] == "model_retired"
    service._generate.assert_not_called()


def test_local_review_rejects_retired_model_before_backend_access():
    from local_ai_hub.app import LocalAIApp
    from local_ai_hub.laya_decisions import DecisionCategory, _CATEGORY_INSTRUCTIONS, allowed_decision_options

    category = DecisionCategory.MODEL_ROUTE
    options = sorted(allowed_decision_options(category))
    request = {"candidate_id": "candidate-1", "task_id": "task-1", "candidate_sha256": "a" * 64,
               "candidate": {"category": category.value, "state": {"task_input": "test"}, "options": options,
                             "questions": {category.value: {"id": category.value, "type": "choice",
                                "instructions": _CATEGORY_INSTRUCTIONS[category],
                                "criteria": {option: option.replace("_", " ") for option in options}}}}}
    app = LocalAIApp.__new__(LocalAIApp)
    app.config = {"models": {"primary": "qwen2.5-coder:3b"}}
    with pytest.raises(RuntimeError, match="retired"):
        app._review_laya_candidate_locally(request)


@pytest.mark.parametrize("retired_field", ["model", "fallback_model"])
def test_scenario_rejects_retired_candidates_before_dispatch(retired_field):
    inputs = {"model": "primary", "profile": "primary", "fallback_model": "fallback",
              "fallback_profile": "fallback", "items": [{"id": "one", "prompt": "test"}],
              "expected": {"answer": "42"}, "quality_floor_pct": 80}
    inputs[retired_field] = "registry.ollama.ai/library/qwen2.5-coder:3b"
    scheduler = Mock()
    runtime = OllamaBenchmarkMixin()
    runtime.config = {}
    result = runtime.run_benchmark_scenario(
        name="fallback", contract={"scenario": "fallback", "required_fields": ["success"],
                                   "scenario_inputs": inputs}, scheduler=scheduler,
    )
    assert result["error_type"] == "retired_benchmark_model"
    assert not scheduler.mock_calls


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
                                   "library/qwen2.5-coder:3b-q4_K_M",
                                   "registry.ollama.ai/library/qwen2.5-coder:3b", "fast_code"])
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
