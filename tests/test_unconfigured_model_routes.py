from types import SimpleNamespace

from local_ai_hub.router import ModelRouter
from local_ai_hub.service_eval import eval_suite


def test_missing_model_configuration_does_not_select_retired_weights():
    assert ModelRouter({}).model_for_role("fast_code") == ""
    result = eval_suite(SimpleNamespace(config={}), {})
    assert result["error_code"] == "model_not_configured"


def test_configured_primary_is_used_for_missing_benchmark_model():
    result = eval_suite(SimpleNamespace(config={"models": {"primary": "chosen"}}),
                        {"benchmark_kind": "vision"})
    assert result["error_code"] == "unsupported_benchmark_kind"
    assert ModelRouter({"models": {"fast_code": "chosen"}}).model_for_role("fast_code") == "chosen"


def test_managed_runner_does_not_invent_a_route(tmp_path):
    import pytest
    from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime

    runtime = LlamaCppManagedRuntime({"server": {"state_dir": str(tmp_path)}, "llama_cpp": {"models": {}}})
    assert runtime._configured_routes()[1] == []
    with pytest.raises(RuntimeError, match="No managed llama.cpp model route"):
        runtime._default_alias()


def test_benchmark_default_follows_primary(tmp_path):
    from local_ai_hub.benchmark import HardwareBenchmarkRunner

    runner = HardwareBenchmarkRunner(tmp_path / "bench.json", config={"models": {"primary": "chosen", "fast_code": "other"}})
    assert runner._default_model() == "chosen"


def test_router_primary_and_specialized_roles_are_independent():
    router = ModelRouter({"models": {"primary": "chosen", "fast_code": "old", "vision": "image"}})
    assert router.model_for_role("reasoning") == "chosen"
    assert router.model_for_role("vision") == "image"
    assert router.model_for_role("background_code") == ""


def test_missing_foreground_role_does_not_pick_between_distinct_models():
    router = ModelRouter({"models": {"fast_code": "first", "reasoning": "second"}})
    assert router.model_for_role("fast_code") == "first"
    assert router.model_for_role("reasoning") == "second"
    assert router.model_for_role("general") == ""
    assert ModelRouter({"models": {"reasoning": "only"}}).model_for_role("general") == "only"
