from local_ai_hub.model_policy import ModelExecutionPolicy
import pytest


def test_small_feasible_prompt_budget_is_reported_without_inflating_context():
    policy = ModelExecutionPolicy({"model_execution": {"fast": {
        "context_tokens": 4096, "large_context_tokens": 4096,
        "max_context_tokens": 4096, "context_reserve_tokens": 2048,
    }}})
    profile = policy.profile("fixture", role="fast", input_tokens=100, output_tokens=1500)
    assert profile.num_ctx == 4096
    assert profile.prompt_budget_tokens == 548
    with pytest.raises(ValueError, match="context cannot fit"):
        policy.profile("fixture", role="fast", input_tokens=100, output_tokens=2048)


def test_configured_prompt_cap_is_respected():
    policy = ModelExecutionPolicy({"model_execution": {"fast": {
        "context_tokens": 4096, "large_context_tokens": 4096,
        "max_context_tokens": 4096, "max_prompt_tokens": 200,
    }}})
    assert policy.profile("fixture", role="fast").prompt_budget_tokens == 200


def test_context_adjustment_reports_resource_reason_without_changing_cache_scope():
    policy = ModelExecutionPolicy({"model_execution": {"fast": {
        "context_tokens": 32768, "large_context_tokens": 32768,
        "max_context_tokens": 32768,
    }}})

    profile = policy.profile("larger-model", role="fast", vram_free_mb=1024)
    observed = profile.to_dict()["context_adjustment"]

    assert profile.num_ctx == 8192
    assert observed == {
        "pre_resource_num_ctx": 32768,
        "effective_num_ctx": 8192,
        "changed": True,
        "reasons": ["vram_headroom"],
        "vram_free_mb": 1024,
        "context_budget_factor": 1.0,
    }
    assert "context_adjustment" not in profile.cache_scope()


def test_context_adjustment_distinguishes_unknown_vram_and_budget_factor():
    policy = ModelExecutionPolicy({"model_execution": {"fast": {
        "context_tokens": 32768, "large_context_tokens": 32768,
        "max_context_tokens": 32768,
    }}})

    unknown = policy.profile("larger-model", role="fast").to_dict()["context_adjustment"]
    battery_limited = policy.profile(
        "larger-model", role="fast", vram_free_mb=16384, context_budget_factor=0.5,
    ).to_dict()["context_adjustment"]

    assert unknown["reasons"] == ["vram_telemetry_unknown"] and unknown["vram_free_mb"] is None
    assert unknown["effective_num_ctx"] == 16384
    assert battery_limited["reasons"] == ["context_budget_factor"]
    assert battery_limited["effective_num_ctx"] == 16384


def test_cpu_route_ignores_unknown_or_zero_gpu_headroom():
    policy = ModelExecutionPolicy({"model_execution": {"fast": {
        "context_tokens": 32768, "large_context_tokens": 32768,
        "max_context_tokens": 32768,
    }}})

    profile = policy.profile(
        "cpu-fixture", role="fast", vram_free_mb=0, resource_device="cpu",
        input_tokens=20000, output_tokens=1024,
    )
    adjustment = profile.to_dict()["context_adjustment"]

    assert profile.num_ctx == 32768
    assert profile.prompt_budget_tokens >= 20000
    assert adjustment["reasons"] == []
    assert adjustment["vram_free_mb"] is None

def test_reasoning_effort_and_caveman_preserve_payloads():
    policy = ModelExecutionPolicy({
        "models": {"fast_code": "minicpm5", "heavy_code": "qwen3", "opencode": "gpt-oss"},
        "token_saving": {"concise_local_output": True},
        "model_execution": {
            "fast": {"reasoning_effort": "low"},
            "smart": {"reasoning_effort": "medium"},
            "opencode": {"reasoning_effort": "high"},
        },
    })
    original = {"messages": [{"role": "user", "content": "Return JSON exactly."}], "format": {"type": "object"}}
    fast, profile = policy.apply_payload("minicpm5", original, role="fast", host_memory_free_mb=8192)
    assert profile.think and profile.reasoning_effort == "low"
    assert fast["messages"][1:] == original["messages"] and fast["format"] == original["format"]
    assert "Caveman style" in fast["messages"][0]["content"] and "brief" in fast["messages"][0]["content"]
    smart, profile = policy.apply_payload("qwen3", original, role="worker", host_memory_free_mb=8192)
    assert profile.think and profile.reasoning_effort == "medium"
    heavy, profile = policy.apply_payload("gpt-oss", original, role="opencode", host_memory_free_mb=8192)
    assert profile.think and heavy["think"] == "high"
    explicit, profile = policy.apply_payload("qwen3", {**original, "think": False}, role="smart", host_memory_free_mb=8192)
    assert not profile.think and not explicit["think"]
    background, _ = policy.apply_payload("qwen3", original, role="background", background=True, host_memory_free_mb=8192)
    assert background["messages"] == original["messages"]


def test_thinking_budget_is_opt_in_and_native_passthrough():
    from local_ai_hub.llama_cpp import LlamaCppRouter
    policy = ModelExecutionPolicy({"model_execution": {"fast": {
        "reasoning_effort": "low", "thinking_budget_tokens": 1024
    }}})
    payload, profile = policy.apply_payload("qwen3", {"prompt": "Explain"}, role="fast", host_memory_free_mb=8192)
    assert profile.think and payload["thinking_budget_tokens"] == 1024
    native = LlamaCppRouter._openai_payload("/api/generate", payload, {"served_model": "qwen3"})
    assert native["thinking_budget_tokens"] == 1024
    disabled, _ = policy.apply_payload("qwen3", {"prompt": "Explain", "think": False}, role="fast", host_memory_free_mb=8192)
    assert "thinking_budget_tokens" not in disabled


def test_max_effort_uses_highest_native_gpt_oss_level():
    policy = ModelExecutionPolicy({"model_execution": {
        "fast": {"reasoning_effort": "medium"}, "opencode": {"reasoning_effort": "max"}
    }})
    request = {"prompt": "Solve problem."}
    _, fast = policy.apply_payload("qwen3", request, role="fast", input_tokens=100, output_tokens=512, host_memory_free_mb=8192)
    assert fast.reasoning_effort == "medium"
    _, simple = policy.apply_payload("qwen3", request, role="classify", input_tokens=100, output_tokens=64, host_memory_free_mb=8192)
    assert simple.reasoning_effort == "low"
    payload, highest = policy.apply_payload("gpt-oss", request, role="opencode", host_memory_free_mb=8192)
    assert highest.reasoning_effort == "max" and payload["think"] == "high"
    assert "deepest useful reasoning" in payload["system"]


def test_long_context_uses_measured_resident_capacity_and_respects_model_limit():
    policy = ModelExecutionPolicy({"model_execution": {"fast": {
        "context_tokens": 65536, "large_context_tokens": 65536, "max_context_tokens": 131072,
        "max_prompt_tokens": 120000,
    }}})
    cold = policy.profile("minicpm5", role="fast", requested_ctx=131072, vram_free_mb=13000)
    assert cold.num_ctx == cold.max_ctx == 65536
    resident = policy.profile("minicpm5", role="fast", requested_ctx=131072, vram_free_mb=5000, resident_context_tokens=131072)
    assert resident.num_ctx == resident.max_ctx == 131072
    old_model = policy.profile("qwen2.5-coder:7b", role="fast", requested_ctx=131072, vram_free_mb=13000)
    assert old_model.num_ctx == old_model.max_ctx == 32768


def test_caveman_model_overrides_apply_to_final_backend_payload():
    policy = ModelExecutionPolicy({"token_saving": {"concise_local_output": True, "compress_local_input": True, "caveman_by_model": {"qwen*": False, "minicpm*": True}}})
    for model, enabled in (("qwen3.8:27b", False), ("MiniCPM5:15b", True)):
        for role in ("worker", "opencode", "planner"):
            payload, _ = policy.apply_payload(model, {"prompt": "Keep the exact schema.", "system": "Return JSON."}, role=role)
            assert ("Caveman style" in payload["system"]) is enabled


def test_basalt_qwen4_native_effort_matches_selected_task_strategy():
    from local_ai_hub.basalt_transport import build_chat_payload
    name = "basalt:qwen4-35b-a3b"
    policy = ModelExecutionPolicy({
        "models": {"general": name, "fast_code": name, "heavy_code": name, "opencode": name},
        "basalt": {"enabled": True, "model": name, "pack": "fixture.basalt",
                   "alias": "Qwen4-35B-A3B", "executable": "basalt.exe",
                   "python": "python.exe", "context_tokens": 32768},
        "model_execution": {"fast": {"reasoning_effort": "medium"},
                            "smart": {"reasoning_effort": "high"},
                            "opencode": {"reasoning_effort": "max"}},
    })
    for role, expected in (("fast", "medium"), ("smart", "high"), ("opencode", "max"), ("classify", "low")):
        payload, profile = policy.apply_payload(name, {"model": name, "prompt": "Classify this."},
                                                role=role, input_tokens=100, output_tokens=128,
                                                host_memory_free_mb=8192)
        assert profile.think is True
        assert profile.reasoning_effort == expected
        assert payload["think"] is True and payload["reasoning_effort"] == expected
        native = build_chat_payload("/api/generate", payload, "Qwen4-35B-A3B", context=32768,
                                    effort=payload["reasoning_effort"])
        assert native["reasoning_effort"] == expected
    payload, profile = policy.apply_payload(name, {"model": name, "prompt": "Extract.", "think": False},
                                            role="smart", host_memory_free_mb=8192)
    assert profile.think is False and payload["think"] is False
    assert build_chat_payload("/api/generate", payload, "Qwen4-35B-A3B", context=32768)["reasoning_effort"] == "none"
