from __future__ import annotations

import pytest


class _Scheduler:
    def __init__(self, active_model: str):
        self.active_model = active_model

    def status(self) -> dict:
        return {"active_model": self.active_model}


class _Tuner:
    def __init__(self, ready: bool, prefer_resident: bool):
        self._ready = ready
        self._prefer_resident = prefer_resident

    def ready(self, *_models: str) -> bool:
        return self._ready

    def prefer_resident(self, *_models: str) -> bool:
        return self._prefer_resident


def _service(tuner):
    from local_ai_hub.services import LocalAIServices

    service = LocalAIServices.__new__(LocalAIServices)
    service.config = {
        "routing": {"prefer_resident_model": True, "heavy_min_score": 3},
        "models": {"fast_code": "qwen2.5-coder:7b", "heavy_code": "qwen3.5:9b", "general": "qwen2.5-coder:7b"},
    }
    service.scheduler = _Scheduler("qwen3.5:9b")
    service.tuner = tuner
    return service


def _fast_route() -> dict:
    return {"task_type": "code", "complexity_score": 0, "model": "qwen2.5-coder:7b"}


def test_resident_router_does_not_require_timing_calibration():
    service = _service(_Tuner(ready=False, prefer_resident=False))
    service.config["_execution_manifest"] = {}
    route = service._resident_optimize(_fast_route(), "auto", "auto")

    assert route["model"] == "qwen3.5:9b"
    assert route["resident_optimization"] == "resident-heavy-substitutes-fast"


def test_resident_router_reuses_model_with_declared_task_scope_after_timing_calibration():
    route = _service(_Tuner(ready=True, prefer_resident=True))._resident_optimize(_fast_route(), "auto", "auto")

    assert route["model"] == "qwen3.5:9b"
    assert route["resident_optimization"] == "resident-heavy-substitutes-fast"


def test_resident_router_never_promotes_general_work_to_smart_model():
    route = _service(_Tuner(ready=True, prefer_resident=True))._resident_optimize(
        {"task_type": "general", "complexity_score": 0, "model": "qwen2.5-coder:7b"}, "auto", "auto"
    )

    assert route["model"] == "qwen2.5-coder:7b"
    assert "resident_optimization" not in route


def test_auto_reasoning_may_reuse_resident_fast_model_with_fast_execution_role():
    service = _service(_Tuner(ready=False, prefer_resident=True))
    service.config["routing"]["reasoning_resident_fallback"] = True
    service.scheduler = _Scheduler("qwen2.5-coder:7b")

    route = service._resident_optimize(
        {"task_type": "reasoning", "complexity_score": 4, "model": "qwen3.5:9b"},
        "auto", "auto",
    )

    assert route["model"] == "qwen2.5-coder:7b"
    assert route["resident_optimization"] == "resident-fast-reasoning-fallback"
    assert route["resident_execution_role"] == "fast_code"


@pytest.mark.parametrize("task_type", ["code", "review", "reasoning"])
def test_residency_never_changes_explicit_heavy_route(task_type):
    service = _service(_Tuner(ready=True, prefer_resident=True))
    service.config["routing"]["reasoning_resident_fallback"] = True
    service.scheduler = _Scheduler("qwen2.5-coder:7b")
    original = {"task_type": task_type, "complexity_score": 3, "model": "qwen3.5:9b"}

    result = service._resident_optimize(original, "auto", "heavy")

    assert result is original
    assert "resident_optimization" not in result


def test_residency_preserves_an_explicit_model_override():
    service = _service(_Tuner(ready=True, prefer_resident=True))
    original = {**_fast_route(), "model_override": True}

    assert service._resident_optimize(original, "auto", "auto") is original


@pytest.mark.parametrize("task_type", ["code", "review", "reasoning"])
@pytest.mark.parametrize("resident_model", [
    "qwen2.5-coder:0.5b", "qwen2.5-coder:3b", "fixture-preprocess:custom",
    "unknown:14b", "qwen3-vl:4b",
])
def test_residency_uses_configured_fast_role_without_name_qualification(task_type, resident_model, monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "fixture-host")
    service = _service(_Tuner(ready=True, prefer_resident=True))
    service.config["routing"]["reasoning_resident_fallback"] = True
    service.config["models"]["fast_code"] = resident_model
    service.scheduler = _Scheduler(resident_model)
    original = {"task_type": task_type, "complexity_score": 3, "model": "qwen3.5:9b"}

    result = service._resident_optimize(original, "auto", "auto")
    assert result["model"] == resident_model
    assert result["original_model"] == original["model"]


@pytest.mark.parametrize("unknown_model", ["unknown:7b", "custom-vl:14b", "qwen2.5-coder:7b-finetuned"])
def test_residency_accepts_configured_custom_fast_role(unknown_model):
    service = _service(_Tuner(ready=True, prefer_resident=True))
    service.config["models"]["fast_code"] = unknown_model
    original = {**_fast_route(), "model": unknown_model}

    assert service._resident_optimize(original, "auto", "auto")["model"] == "qwen3.5:9b"


def test_residency_accepts_configured_custom_heavy_role():
    service = _service(_Tuner(ready=True, prefer_resident=True))
    service.config["models"]["heavy_code"] = "custom:70b"
    service.scheduler = _Scheduler("custom:70b")
    original = _fast_route()

    assert service._resident_optimize(original, "auto", "auto")["model"] == "custom:70b"


def test_residency_can_reuse_a_declared_patch_model_for_simple_patch_scope():
    service = _service(_Tuner(ready=True, prefer_resident=True))
    service.config["models"]["fast_code"] = "qwen2.5-coder:3b"
    original = {**_fast_route(), "model": "qwen2.5-coder:3b"}

    result = service._resident_optimize(original, "auto", "auto")

    assert result["model"] == "qwen3.5:9b"
    assert result["original_model"] == original["model"]
    assert original["model"] == "qwen2.5-coder:3b"


def test_reasoning_substitution_ignores_unrelated_vision_scope_and_keeps_variant_identity():
    service = _service(_Tuner(ready=False, prefer_resident=True))
    service.config["routing"]["reasoning_resident_fallback"] = True
    service.config["models"]["fast_code"] = "qwen2.5-coder:7b-instruct-q4_K_M"
    service.scheduler = _Scheduler("qwen2.5-coder:7b-instruct-q4_K_M")
    original = {"task_type": "reasoning", "complexity_score": 4, "model": "qwen3.5:9b-nvfp4"}

    result = service._resident_optimize(original, "auto", "auto")

    assert result["model"] == "qwen2.5-coder:7b-instruct-q4_K_M"
    assert result["original_model"] == "qwen3.5:9b-nvfp4"
    assert result["resident_execution_role"] == "fast_code"


def test_explicit_reasoning_task_does_not_enable_resident_fallback():
    service = _service(_Tuner(ready=False, prefer_resident=True))
    service.config["routing"]["reasoning_resident_fallback"] = True
    service.scheduler = _Scheduler("qwen2.5-coder:7b")
    original = {"task_type": "reasoning", "complexity_score": 4, "model": "qwen3.5:9b"}

    assert service._resident_optimize(original, "reasoning", "auto") is original


def test_generate_accepts_route_with_resident_execution_role():
    from unittest.mock import MagicMock
    from local_ai_hub.resilience import CircuitBreakerAdmission
    from local_ai_hub.services import LocalAIServices

    service = LocalAIServices.__new__(LocalAIServices)
    service.config = {"server": {}, "token_saving": {}, "resilience": {}, "models": {}}
    service.model_policy = MagicMock()
    service.model_policy.profile.return_value = MagicMock(prompt_budget_tokens=4000, cache_scope=lambda: {})
    service.model_policy.apply_payload.return_value = (
        {"model": "qwen2.5-coder:7b"},
        MagicMock(prompt_budget_tokens=4000, cache_scope=lambda: {}),
    )
    service._available_vram_mb = lambda: 10000
    service.semantic_cache = MagicMock()
    service.generation_cache = MagicMock()
    service.runtime = MagicMock()
    service.runtime.is_online.return_value = True
    service.runtime.request_stream.return_value = {
        "response": "ok",
        "done": True,
        "outcome_unknown": False,
        "cleanup_unconfirmed": False,
        "_lah_partial_response": False,
    }
    service._fallback_models = lambda m: []
    service.breakers = MagicMock()
    service.breakers.allow.return_value = CircuitBreakerAdmission(True)
    service.scheduler = MagicMock()
    service.scheduler.submit.side_effect = lambda candidate, execute, **kw: execute()
    service.telemetry = MagicMock()
    service.artifacts = MagicMock()
    service.artifacts.compact = lambda r, **kw: r
    service.tuner = None

    route = {
        "model": "qwen2.5-coder:7b",
        "resident_execution_role": "fast_code",
    }
    res = service._generate(
        "qwen2.5-coder:7b",
        "hello",
        "system",
        100,
        0.1,
        source="delegate:reasoning",
        priority=5,
        use_cache=False,
        route=route,
    )
    assert res.get("success") is True
    roles = [c[1]["role"] for c in service.model_policy.profile.call_args_list]
    assert "fast_code" in roles


def test_two_text_model_profile_keeps_reasoning_on_shared_smart_route():
    from local_ai_hub.model_policy import ModelExecutionPolicy
    from local_ai_hub.router import ModelRouter
    mini = "minicpm5:15b-a2.5b-q4-k-m"
    qwen = "basalt:qwen4-35b-a3b-stq3"
    service = _service(_Tuner(ready=False, prefer_resident=True))
    service.config["models"] = {
        **dict.fromkeys(("fast_code", "draft_code", "background_code", "context_relevance_model"), mini),
        **dict.fromkeys(("general", "heavy_code", "reasoning", "opencode"), qwen),
        "vision": "qwen3.5:9b-nvfp4-vision",
    }
    service.config["routing"].update(reasoning_resident_fallback=False, resident_fast_margin=0)
    service.scheduler = _Scheduler(mini)
    router = ModelRouter(service.config)
    policy = ModelExecutionPolicy(service.config)
    route = router.classify("reason about dependencies", task_type="reasoning", complexity="heavy")
    assert route["model"] == qwen
    assert service._resident_optimize(route, "auto", "auto")["model"] == qwen
    assert policy.resolve_task_strategy(qwen, role="reasoning") == "smart"
    assert policy.resolve_task_strategy(qwen, role="opencode") == "opencode"
    assert policy.resolve_task_strategy(mini, role="background_code") == "background"
    service.scheduler.active_model = qwen
    fast = {"task_type": "code", "complexity_score": 0, "model": mini}
    assert service._resident_optimize(fast, "auto", "auto")["model"] == qwen
