import threading
from types import SimpleNamespace

import pytest

from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.hardware import choose_profile


def test_shared_model_uses_explicit_role_context():
    policy = ModelExecutionPolicy({
        "models": {"fast_code": "shared", "heavy_code": "shared", "reasoning": "shared", "vision": "shared"},
        "model_execution": {
            "fast": {"context_tokens": 8192},
            "smart": {"context_tokens": 16384},
            "vision": {"context_tokens": 32768},
        },
    })

    assert policy.profile("shared", role="fast_code").tier == "fast"
    assert policy.profile("shared", role="reasoning").num_ctx == 16384
    assert policy.profile("shared", role="review").tier == "generic"
    assert policy.profile("shared", role="review", task_strategy="smart").tier == "smart"
    assert policy.profile("shared", role="second-opinion").tier == "smart"
    assert policy.profile("shared", role="vision", vram_free_mb=8192).num_ctx == 32768


def test_background_role_takes_precedence_over_shared_model():
    policy = ModelExecutionPolicy({"models": {"background_code": "shared", "vision": "shared"}})
    assert policy.profile("shared", role="background", background=True).tier == "background"


def test_task_strategy_is_independent_of_model_identity():
    policy = ModelExecutionPolicy({"models": {"fast_code": "fast", "heavy_code": "smart"}})
    assert policy.profile("fast", role="review").tier == "generic"
    assert policy.profile("fast", role="review", task_strategy="fast").tier == "fast"
    assert policy.profile("smart", role="review", task_strategy="smart").tier == "smart"
    assert policy.profile("fast", role="fast_code").tier == "fast"
    assert policy.profile("smart", role="fast_code").tier == "fast"


def test_explicit_opencode_model_uses_its_dedicated_context_ceiling():
    policy = ModelExecutionPolicy({
        "models": {"general": "qwen", "opencode": "gemma4:12b-128k"},
        "model_execution": {"opencode": {
            "context_tokens": 16384,
            "large_context_tokens": 32768,
            "max_context_tokens": 32768,
            "context_reserve_tokens": 3072,
        }},
    })

    assert policy.profile("gemma4:12b-128k").tier == "generic"
    profile = policy.profile(
        "gemma4:12b-128k", role="proxy", task_strategy="opencode",
        requested_ctx=131072, vram_free_mb=16384,
    )
    assert profile.tier == "opencode"
    assert profile.num_ctx == 32768
    assert profile.max_ctx == 32768

    unknown_vram = policy.profile(
        "gemma4:12b-128k", role="proxy", task_strategy="opencode", requested_ctx=131072,
    )
    assert unknown_vram.num_ctx == 16384


def test_16gib_gpu_selects_high_without_overriding_explicit_preference():
    gpu = [{"vram_mb": 16 * 1024, "integrated": False}]
    assert choose_profile(gpu, 32) == "high"
    assert choose_profile(gpu, 32, requested="balanced") == "balanced"


def test_configured_context_adapts_to_input_and_respects_ceiling_and_vram():
    policy = ModelExecutionPolicy({
        "models": {"reasoning": "qwen3.5:9b"},
        "model_execution": {"smart": {"context_tokens": 16384, "large_context_tokens": 32768,
                                       "max_context_tokens": 65536, "context_reserve_tokens": 2048}},
    })
    short = policy.profile("qwen3.5:9b", role="reasoning", input_tokens=1000, output_tokens=500)
    long = policy.profile("qwen3.5:9b", role="reasoning", input_tokens=15000, output_tokens=2000, vram_free_mb=8192)
    expanded = policy.profile("qwen3.5:9b", role="reasoning", requested_ctx=131072, vram_free_mb=16384)
    constrained = policy.profile("qwen3.5:9b", role="reasoning", requested_ctx=65536, vram_free_mb=4096)
    assert (short.num_ctx, long.num_ctx, expanded.num_ctx, constrained.num_ctx) == (16384, 32768, 65536, 8192)
    assert constrained.prompt_budget_tokens < constrained.num_ctx


def test_context_expands_to_fit_input_output_and_reserve_when_possible():
    policy = ModelExecutionPolicy({"models": {"reasoning": "model"}, "model_execution": {
        "smart": {"context_tokens": 8192, "large_context_tokens": 16384,
                  "max_context_tokens": 32768, "context_reserve_tokens": 2048}}})
    profile = policy.profile("model", role="reasoning", input_tokens=15000, output_tokens=4000, vram_free_mb=8192)
    assert profile.num_ctx == 32768
    assert profile.prompt_budget_tokens + 4000 + 2048 <= profile.num_ctx


def test_context_rejects_output_that_leaves_no_safe_prompt_budget():
    policy = ModelExecutionPolicy({"models": {"reasoning": "model"}, "model_execution": {
        "smart": {"context_tokens": 8192, "large_context_tokens": 8192,
                  "max_context_tokens": 8192, "context_reserve_tokens": 2048}}})
    with pytest.raises(ValueError, match="context.*output.*reserve"):
        policy.profile("model", role="reasoning", output_tokens=6144)
    payload = {"options": {"num_ctx": 8192}}
    with pytest.raises(ValueError, match="context.*output.*reserve"):
        policy.apply_payload("model", payload, role="reasoning", output_tokens=6144)
    assert payload == {"options": {"num_ctx": 8192}}


def test_generation_reserves_system_and_schema_before_fitting_prompt(monkeypatch):
    from local_ai_hub.budget import estimate_tokens
    from local_ai_hub.json_utils import dumps as json_dumps
    from local_ai_hub.services import LocalAIServices

    service = object.__new__(LocalAIServices)
    service.config = {}
    service.model_policy = ModelExecutionPolicy({"models": {"reasoning": "model"}, "model_execution": {
        "smart": {"context_tokens": 8192, "large_context_tokens": 8192,
                  "max_context_tokens": 8192, "context_reserve_tokens": 2048}}})
    service._available_vram_mb = lambda: None
    seen = {}
    def capture(_model, payload, **kwargs):
        seen.update(payload=payload, kwargs=kwargs)
        raise RuntimeError("captured before inference")
    monkeypatch.setattr(service.model_policy, "apply_payload", capture)
    system = "system " * 1000
    schema = {"type": "object", "description": "schema " * 200}
    with pytest.raises(RuntimeError, match="captured before inference"):
        service._generate("model", "evidence " * 5000, system, 512, 0.2,
                          source="reason:reasoning", priority=1, format=schema)
    used = (estimate_tokens(seen["payload"]["prompt"]) + estimate_tokens(system)
            + estimate_tokens(json_dumps(schema, ensure_ascii=False)))
    assert used + 512 + 2048 <= 8192
    assert seen["kwargs"]["input_tokens"] == used
    seen.clear()
    failure = service._generate("model", "request", "system " * 5000, 512, 0.2,
                                source="reason:reasoning", priority=1)
    assert failure["error_code"] == "context_budget_exceeded"
    assert failure["operation_not_started"] is True
    assert not seen


def test_background_generation_reserves_system_and_schema(monkeypatch, tmp_path):
    import json
    from local_ai_hub.background_gpu import IdleGPUWorker
    from local_ai_hub.budget import estimate_tokens
    monkeypatch.setattr("local_ai_hub.background_gpu._host_memory_admission", lambda: None)

    worker = object.__new__(IdleGPUWorker)
    worker.model = "model"
    worker.config = {
        "server": {"state_dir": str(tmp_path)},
        "hardware": {"profile": "high"},
        "_hardware": {"profile": "high"},
    }
    worker.runtime = object()
    worker._stop_unconfirmed = False
    worker._cpu_stop_unconfirmed = False
    worker._cancel = threading.Event()
    worker.scheduler = SimpleNamespace(
        foreground_busy=lambda: False,
        foreground_idle_seconds=lambda: 60.0,
    )
    worker._bg_config = {}
    worker.policy = ModelExecutionPolicy({"model_execution": {"background": {
        "context_tokens": 8192, "background_context_tokens": 8192,
        "large_context_tokens": 8192, "max_context_tokens": 8192, "context_reserve_tokens": 2048}}})
    captured = {}
    def capture(_model, payload, **kwargs):
        captured.update(payload=payload, kwargs=kwargs)
        raise RuntimeError("captured before inference")
    monkeypatch.setattr(worker.policy, "apply_payload", capture)
    system = "system " * 1000
    schema = {"type": "object", "description": "schema " * 200}
    with pytest.raises(RuntimeError, match="captured before inference"):
        worker._generate_one({"prompt": "evidence " * 1000, "system": system,
                              "schema": schema, "max_tokens": 512}, preemptible=False)
    used = (estimate_tokens(captured["payload"]["prompt"]) + estimate_tokens(system)
            + estimate_tokens(json.dumps(schema, ensure_ascii=False, separators=(",", ":"))))
    assert used + 512 + 2048 <= 8192
    assert captured["kwargs"]["input_tokens"] == used
    captured.clear()
    result = worker._generate_one({"prompt": "request", "system": "system " * 5000,
                                   "max_tokens": 512}, preemptible=False)
    assert result["success"] is False
    assert "exceed the admitted context" in result["error"]
    assert not captured


def test_preprocess_fallback_reserves_system_and_schema(monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub.budget import estimate_tokens
    from local_ai_hub.json_utils import dumps as json_dumps
    from local_ai_hub.preprocess import ProjectPreprocessor

    worker = object.__new__(ProjectPreprocessor)
    worker.config = {}
    worker.cfg = {}
    worker.state_dir = None
    worker.background_gpu = None
    worker._gpu_yield = lambda: False
    worker._paused = threading.Event()
    worker.scheduler = SimpleNamespace(submit=lambda _model, **kwargs: kwargs["execute"]())
    policy = ModelExecutionPolicy({"model_execution": {"background": {
        "context_tokens": 8192, "background_context_tokens": 8192,
        "large_context_tokens": 8192, "max_context_tokens": 8192, "context_reserve_tokens": 2048}}})
    worker.services = SimpleNamespace(model_policy=policy, _battery_context_budget_factor=lambda: 1.0)
    original_apply = policy.apply_payload
    captured = {}
    def capture(model, payload, **kwargs):
        captured.update(payload=payload, kwargs=kwargs)
        return original_apply(model, payload, **kwargs)
    monkeypatch.setattr(policy, "apply_payload", capture)
    system = "system " * 1000
    schema = {"type": "object", "description": "schema " * 200}
    worker.scheduler.foreground_busy = lambda: False
    worker.runtime = SimpleNamespace(request_interruptible=lambda *_args, **_kwargs: {"response": '{"purpose":"x"}', "done": True})
    result = worker._run_background_generate("model", "evidence " * 5000, system, schema, 512, "preprocess:test")
    assert result["success"] is True
    assert result["prompt_budget"]["truncated"] is True
    used = (estimate_tokens(captured["payload"]["prompt"]) + estimate_tokens(system)
            + estimate_tokens(json_dumps(schema, ensure_ascii=False)))
    assert used + 512 + 2048 <= 8192
    assert captured["kwargs"]["input_tokens"] == used
    monkeypatch.setattr(policy, "apply_payload", original_apply)
    result = worker._run_background_generate("model", "evidence " * 100, system, schema, 512, "preprocess:test")
    assert result["success"] is True
    assert result["prompt_budget"]["truncated"] is False


@pytest.mark.parametrize("prompt,truncated", [("short task", False), ("evidence " * 5000, True)], ids=["complete", "truncated"])
def test_background_generation_respects_prompt_truncation_boundary(monkeypatch, prompt, truncated):
    from types import SimpleNamespace
    from local_ai_hub.background_gpu import IdleGPUWorker
    from local_ai_hub import operational_mode
    monkeypatch.setattr("local_ai_hub.background_gpu._host_memory_admission", lambda: None)

    worker = object.__new__(IdleGPUWorker)
    worker.model = "model"
    worker.config = {
        "server": {"state_dir": "unused"},
        "hardware": {"profile": "high"},
        "_hardware": {"profile": "high"},
    }
    worker._stop_unconfirmed = False
    worker._cpu_stop_unconfirmed = False
    worker._cancel = threading.Event()
    worker.scheduler = SimpleNamespace(
        foreground_busy=lambda: False,
        foreground_idle_seconds=lambda: 60.0,
    )
    worker._bg_config = {}
    worker.request_timeout = 1
    requests = []
    worker.runtime = SimpleNamespace(
        request_interruptible=lambda *_args, **_kwargs: requests.append(True) or {
            "response": '{"purpose":"x"}', "done": True,
        },
    )
    context_tokens = 4096 if truncated else 8192
    worker.policy = ModelExecutionPolicy({"model_execution": {"background": {
        "context_tokens": context_tokens, "background_context_tokens": context_tokens,
        "large_context_tokens": context_tokens, "max_context_tokens": context_tokens}}})
    monkeypatch.setattr(operational_mode, "load_operational_mode", lambda _state: SimpleNamespace(degraded=False, mode="active"))
    result = worker._generate_one({"prompt": prompt, "system": "system", "max_tokens": 512}, preemptible=False)
    if truncated:
        assert result["success"] is False
        assert result["error_code"] == "context_budget_exceeded"
        assert requests == []
    else:
        assert result["success"] is True
        assert result["prompt_budget"]["truncated"] is False
        assert result["prompt_budget"]["estimated_tokens"] <= result["prompt_budget"]["original_estimated_tokens"]
        assert requests == [True]


def test_preprocessing_card_preserves_only_trusted_prompt_budget():
    from local_ai_hub.preprocess import ProjectPreprocessor

    forged = {"purpose": "summary", "_input_prompt_budget": {"truncated": False}}
    budget = {"truncated": True, "estimated_tokens": 100, "original_estimated_tokens": 200}
    card = ProjectPreprocessor._generated_card_data({"data": forged, "prompt_budget": budget})
    assert card["_input_prompt_budget"] == budget
    assert forged["_input_prompt_budget"] == {"truncated": False}
    assert "_input_prompt_budget" not in ProjectPreprocessor._generated_card_data({"data": forged})
    assert "_input_prompt_budget" not in ProjectPreprocessor._generated_card_data(
        {"data": forged, "prompt_budget": {**budget, "truncated": "false"}})


@pytest.mark.parametrize("role,expected", [
    ("worker", "fast"), ("explorer", "fast"), ("explorer-fallback", "fast"),
    ("worker-refine", "fast"), ("general", "fast"), ("reasoning", "smart"),
    ("opencode", "opencode"), ("background", "background"), ("vision", "vision"),
])
def test_shared_identity_strategy_follows_request_role(role, expected):
    model = "minicpm5:15b"
    policy = ModelExecutionPolicy({"models": {key: model for key in (
        "fast_code", "general", "heavy_code", "reasoning", "opencode", "background_code", "vision")}})
    assert policy.profile(model, role=role).tier == expected
    assert policy.profile(model).tier == "generic"


def test_worker_strategy_follows_intent_independently_of_model_identity():
    policy = ModelExecutionPolicy({"models": {"fast_code": "shared", "general": "shared", "reasoning": "smart", "opencode": "shared"}})
    assert policy.resolve_task_strategy("shared", role="worker", complexity="heavy") == "smart"
    assert policy.resolve_task_strategy("shared", role="worker", complexity="heavy", task_strategy="fast") == "fast"
    assert policy.resolve_task_strategy("smart", role="explorer") == "fast"
    assert policy.resolve_task_strategy("smart", role="explorer", complexity="fast") == "fast"


@pytest.mark.parametrize("model", ["opencode-model", "vision-model", "smart-model", "fast-model", "background-model"])
def test_unscoped_request_does_not_inherit_model_role(model):
    policy = ModelExecutionPolicy({"models": {
        "opencode": "opencode-model", "vision": "vision-model", "reasoning": "smart-model",
        "fast_code": "fast-model", "background_code": "background-model",
    }})
    assert policy.profile(model).tier == "generic"
    assert policy.profile(model, role="vision").tier == "vision"
    assert policy.profile(model, task_strategy="smart").tier == "smart"
def test_draft_and_context_relevance_use_fast_strategy_independent_of_identity():
    from local_ai_hub.model_policy import task_strategy_for_role

    assert task_strategy_for_role("draft_code") == "fast"
    assert task_strategy_for_role("context_relevance_model") == "fast"
    assert task_strategy_for_role("draft_code", background=True) == "background"
