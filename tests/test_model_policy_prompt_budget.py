from local_ai_hub.model_policy import ModelExecutionPolicy
import pytest


@pytest.mark.parametrize("role", ["classify", "extract", "summarize"])
def test_short_assistance_disables_implicit_thinking(role):
    policy = ModelExecutionPolicy({"model_execution": {"fast": {"reasoning_effort": "medium"}}})
    payload, profile = policy.apply_payload(
        "minicpm5:15b", {"prompt": "fixture"}, role=role, task_strategy="fast",
        input_tokens=100, output_tokens=128, host_memory_free_mb=8192,
    )
    assert profile.think is False and profile.reasoning_effort == "none"
    assert payload["think"] is False
    explicit = policy.profile("minicpm5:15b", role=role, task_strategy="fast",
                              input_tokens=100, output_tokens=128, force_think=True)
    assert explicit.think is True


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


@pytest.mark.parametrize("free_vram", [None, 0, 1024, 4096])
def test_observed_resident_context_is_reused_under_pressure(free_vram):
    policy = ModelExecutionPolicy({"model_execution": {"fast": {
        "context_tokens": 32768, "large_context_tokens": 32768, "max_context_tokens": 32768,
    }}})
    payload, profile = policy.apply_payload(
        "fixture", {"prompt": "test"}, role="fast", input_tokens=20000, output_tokens=512,
        vram_free_mb=free_vram, resource_device="gpu", resident_context_tokens=32768,
    )
    assert profile.num_ctx == payload["options"]["num_ctx"] == 32768
    assert profile.prompt_budget_tokens >= 20000
    assert profile.to_dict()["context_adjustment"]["reasons"] == []


def test_resident_context_does_not_authorize_larger_allocation():
    policy = ModelExecutionPolicy({"model_execution": {"fast": {
        "context_tokens": 32768, "large_context_tokens": 32768, "max_context_tokens": 32768,
    }}})
    profile = policy.profile("fixture", role="fast", vram_free_mb=0, resource_device="gpu",
                             resident_context_tokens=16384)
    assert profile.num_ctx == 16384
    assert profile.to_dict()["context_adjustment"]["reasons"] == ["vram_headroom"]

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
    smart, profile = policy.apply_payload("qwen3", original, role="worker", task_strategy="smart", host_memory_free_mb=8192)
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
    assert simple.think is False and simple.reasoning_effort == "none"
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
    routed = ModelExecutionPolicy({**policy.config, "llama_cpp": {"mode": "auto", "models": {
        "qwen2.5-coder:7b": {"context_length": 32768},
    }}})
    old_model = routed.profile("qwen2.5-coder:7b", role="fast", requested_ctx=131072, vram_free_mb=13000)
    assert old_model.num_ctx == old_model.max_ctx == 32768
    assert policy.profile("qwen2.5-coder:7b", role="fast", requested_ctx=131072,
                          vram_free_mb=13000).max_ctx == cold.max_ctx


@pytest.mark.parametrize("context", [131072, 262144])
def test_fixed_native_resident_context_obeys_exact_route_and_tier_caps(context):
    name = "basalt:qwen4-35b-a3b"
    cfg = {"basalt": {"enabled": True, "models": {name: {}}, "pack": "fixture.basalt",
                      "alias": "Qwen4", "executable": "basalt.exe", "python": "python.exe",
                      "context_tokens": context},
           "model_execution": {"generic": {"context_tokens": 32768, "large_context_tokens": 65536,
                                            "max_context_tokens": context}}}
    policy = ModelExecutionPolicy(cfg)
    request = {"model": name, "prompt": "Synthetic test", "options": {"num_ctx": context}}
    payload, profile = policy.apply_payload(name, request, role="proxy", output_tokens=512,
        host_memory_free_mb=8192, vram_free_mb=2500, fixed_resident_context_tokens=context)
    assert payload["options"]["num_ctx"] == profile.num_ctx == profile.max_ctx == context
    # An unobserved configured context doesn't authorize expanding the cold route.
    _, cold = policy.apply_payload(name, request, role="proxy", output_tokens=512,
        host_memory_free_mb=8192, vram_free_mb=13000)
    assert cold.max_ctx == cold.num_ctx == 65536
    # Neither a fresh exact resident nor caller request may exceed the operator tier.
    cfg["model_execution"]["generic"]["max_context_tokens"] = 65536
    _, tier_limited = policy.apply_payload(name, request, role="proxy", output_tokens=512,
        host_memory_free_mb=8192, vram_free_mb=2500, fixed_resident_context_tokens=context)
    assert tier_limited.num_ctx == tier_limited.max_ctx == 65536
    cfg["model_execution"]["generic"]["max_context_tokens"] = context
    cfg["basalt"]["context_tokens"] = 32768
    _, route_limited = policy.apply_payload(name, request, role="proxy", output_tokens=512,
        host_memory_free_mb=8192, vram_free_mb=2500, fixed_resident_context_tokens=context)
    assert route_limited.num_ctx == route_limited.max_ctx == 32768


def test_isolated_native_card_respects_requested_window_with_larger_resident_cache():
    policy = ModelExecutionPolicy({"_preprocessing_igpu": {"enabled": True}})
    profile = policy.profile("fixture", role="file-card", background=True,
                             requested_ctx=4096, fixed_resident_context_tokens=16384,
                             resource_device="gpu", output_tokens=512)
    assert profile.num_ctx == 4096
    assert profile.prompt_budget_tokens <= 4096 - 512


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
        "basalt": {"enabled": True, "models": {name: {}}, "pack": "fixture.basalt",
                   "alias": "Qwen4-35B-A3B", "executable": "basalt.exe",
                   "python": "python.exe", "context_tokens": 32768},
        "model_execution": {"fast": {"reasoning_effort": "medium"},
                            "smart": {"reasoning_effort": "high"},
                            "opencode": {"reasoning_effort": "max"}},
    })
    for role, expected in (("fast", "medium"), ("smart", "high"), ("opencode", "max")):
        payload, profile = policy.apply_payload(name, {"model": name, "prompt": "Classify this."},
                                                role=role, input_tokens=100, output_tokens=128,
                                                host_memory_free_mb=8192)
        assert profile.think is True
        assert profile.reasoning_effort == expected
        assert payload["think"] is True and payload["reasoning_effort"] == expected
        native = build_chat_payload("/api/generate", payload, "Qwen4-35B-A3B", context=32768,
                                    effort=payload["reasoning_effort"])
        assert native["reasoning_effort"] == expected
    payload, profile = policy.apply_payload(name, {"model": name, "prompt": "Classify this."},
                                            role="classify", input_tokens=100, output_tokens=128)
    assert profile.think is False and profile.reasoning_effort == "none"
    assert build_chat_payload("/api/generate", payload, "Qwen4-35B-A3B", context=32768)["reasoning_effort"] == "none"
    payload, profile = policy.apply_payload(name, {"model": name, "prompt": "Classify this.", "reasoning_effort": "low"},
                                            role="classify", input_tokens=100, output_tokens=128)
    assert profile.think is True and payload["reasoning_effort"] == "low"
    payload, profile = policy.apply_payload(name, {"model": name, "prompt": "Extract.", "think": False},
                                            role="smart", host_memory_free_mb=8192)
    assert profile.think is False and payload["think"] is False
    assert build_chat_payload("/api/generate", payload, "Qwen4-35B-A3B", context=32768)["reasoning_effort"] == "none"


def _reference_qwen_caveman_config():
    from local_ai_hub.config import deep_merge
    # Existing AdamPC wildcard exclusions remain for specialized routes. The
    # operator explicitly enables only the registered normal generation models.
    base = {"token_saving": {"concise_local_output": True, "compress_local_input": True,
                             "caveman_by_model": {"qwen*": False, "hub-qwen*": False,
                                                  "minicpm*": True, "hub-minicpm*": True}},
            "llama_cpp": {"models": {"qwen3.8:27b-iq3-s": {"served_model": "hub-qwen38-27b"}}}}
    return deep_merge(base, {"token_saving": {"caveman_by_model": {
        "basalt:qwen4-35b-a3b-stq3": True, "qwen3.8:27b-iq3-s": True, "hub-qwen38-27b": True,
    }}})


@pytest.mark.parametrize("model", ["basalt:qwen4-35b-a3b-stq3", "qwen3.8:27b-iq3-s", "MiniCPM5:15b"])
@pytest.mark.parametrize("role", ["explorer", "worker", "opencode"])
def test_registered_qwen_normal_caveman_on_preparation_work_and_opencode(model, role):
    from local_ai_hub.prompt_contracts import TASK_PREPARATION_SYSTEM
    policy = ModelExecutionPolicy(_reference_qwen_caveman_config())
    system = TASK_PREPARATION_SYSTEM if role == "explorer" else "Preserve exact code and values."
    original = {"prompt": "Implement the current task.", "system": system, "think": False}
    payload, _ = policy.apply_payload(model, original, role=role)
    assert payload["prompt"] == original["prompt"]
    assert payload["system"].startswith(system)
    assert payload["system"].count("Caveman style (full)") == 1
    assert "Caveman style (ultra)" not in payload["system"]
    assert "Preserve exact code, JSON schema, tool arguments, strings and values" in payload["system"]


def test_exact_caveman_name_and_served_alias_take_priority_over_globs():
    from local_ai_hub.caveman_instructions import caveman_flags
    from local_ai_hub.config import deep_merge
    cfg = _reference_qwen_caveman_config()
    assert caveman_flags(cfg, "QWEN3.8:27B-IQ3-S") == (True, True)
    assert caveman_flags(cfg, "hub-qwen38-27b") == (True, True)
    aliases = deep_merge(cfg, {"llama_cpp": {"models": {"candidate": {"served_model": "hub-qwen38-27b"}}}})
    assert caveman_flags(aliases, "candidate") == (True, True)
    conflicts = deep_merge(aliases, {"token_saving": {"caveman_by_model": {"candidate": False}}})
    assert caveman_flags(conflicts, "candidate") == (False, False)
    # Strict bool filtering and original wildcard order still apply when exact names are absent.
    ordered = {"token_saving": {"caveman_by_model": {"qwen*": False, "qwen3*": True, "qwen3.5": "true"}}}
    assert caveman_flags(ordered, "qwen3.5") == (False, False)


def test_registered_qwen_caveman_keeps_specialist_input_and_raw_contracts():
    from local_ai_hub.caveman_instructions import compact_local_prompt
    policy = ModelExecutionPolicy(_reference_qwen_caveman_config())
    schema = {"type": "object", "properties": {"count": {"type": "integer"}}}
    original = {"prompt": "Return  exact values: [1, 2].", "system": "Return this schema.", "format": schema, "think": False}
    vision, _ = policy.apply_payload("qwen3.5:9b-nvfp4-vision", {**original, "images": ["synthetic-image"]}, role="vision")
    assert vision["system"] == original["system"]
    assert vision["prompt"] == original["prompt"] and vision["format"] == schema
    assert vision["images"] == ["synthetic-image"]
    for options in ({"role": "background", "background": True}, {"role": "complete_code"}):
        payload, _ = policy.apply_payload("qwen3.8:27b-iq3-s", original, **options)
        assert payload["system"] == original["system"] and payload["format"] == schema
    raw, _ = policy.apply_payload("qwen3.8:27b-iq3-s", {**original, "raw": True}, role="worker")
    assert raw["system"] == original["system"] and raw["format"] == schema
    text, system = compact_local_prompt(original["prompt"], original["system"],
                                            input_enabled=True, output_enabled=True, structured=True)
    assert text == original["prompt"] and "Caveman style (full)" in system


@pytest.mark.parametrize("profile,vram", [("high", 16384), ("max", 24576)])
def test_reference_cuda_capacity_enables_exact_qwen_generation_identity(profile, vram):
    from local_ai_hub.hardware import native_cuda_text_routes
    from local_ai_hub.caveman_instructions import caveman_flags
    from local_ai_hub.config import deep_merge
    cfg = native_cuda_text_routes({"platform": "win32", "arch": "AMD64",
                                   "gpus": [{"vendor": "nvidia", "vram_mb": vram}], "ram": {"total_gb": 32}})
    model = next(name for name in cfg["llama_cpp"]["models"] if name.startswith("qwen3.8"))
    alias = cfg["llama_cpp"]["models"][model]["served_model"]
    cfg = deep_merge({"token_saving": {"caveman_by_model": {"qwen*": False, "hub-qwen*": False}}}, cfg)
    assert model.startswith("qwen3.8") and alias == "hub-qwen38-27b"
    assert caveman_flags(cfg, model) == (True, True)
    assert caveman_flags(cfg, alias) == (True, True)
    assert caveman_flags(cfg, cfg["models"]["vision"]) == (False, False)
def test_legacy_hardware_profile_labels_do_not_change_mixed_cuda_routes():
    from local_ai_hub.hardware import native_cuda_text_routes

    hardware = {
        "platform": "win32", "arch": "AMD64",
        "gpus": [{"vendor": "nvidia", "vram_mb": 16 * 1024}],
        "ram": {"total_gb": 32},
    }

    assert native_cuda_text_routes({**hardware, "profile": "balanced"}) == native_cuda_text_routes({**hardware, "profile": "max"})


def test_explicit_smaller_context_does_not_allocate_default_window():
    from local_ai_hub.model_policy import ModelExecutionPolicy

    policy = ModelExecutionPolicy({})
    profile = policy.profile("fixture", task_strategy="fast", requested_ctx=8192,
                             resource_device="cpu")
    assert profile.num_ctx == 8192



def test_execution_summary_separates_configured_context_from_unobserved_preview():
    mini = "minicpm5:15b-a2.5b-q4-k-m"
    qwen = "basalt:qwen4-35b-a3b-stq3"
    vision = "qwen3.5:9b-nvfp4-vision"
    config = {
        "models": {"fast_code": mini, "heavy_code": qwen, "reasoning": qwen, "general": qwen,
                   "opencode": qwen, "vision": vision},
        "llama_cpp": {"mode": "on", "models": {mini: {"context_length": 131072}, vision: {"context_length": 8192}}},
        "basalt": {"enabled": True, "models": {qwen: {"context_tokens": 262144, "pack": "fixture.basalt",
                    "alias": "fixture", "executable": "fixture.exe", "python": "fixture-python.exe"}}},
        "model_execution": {tier: {"context_tokens": 65536, "large_context_tokens": 131072,
                                     "max_context_tokens": 262144, "max_prompt_tokens": 240000}
                            for tier in ("fast", "smart", "opencode", "generic")},
    }
    policy = ModelExecutionPolicy(config)
    rows = policy.summary()["models"]
    assert len(rows) == 5
    for row in rows:
        model, tier = row["model"], row["tier"]
        assert row["context_preview_basis"] == "conservative_without_runtime_observation"
        assert row["admitted_context_tokens"] is None
        # All existing cache and admission fields remain exact. The summary
        # does not pretend the unobserved preview was a native allocation.
        for key, value in policy.profile(model, task_strategy=tier).cache_scope().items():
            assert row[key] == value
        if model == vision:
            assert [row[name] for name in ("configured_context_tokens", "configured_large_context_tokens", "configured_max_context_tokens", "configured_runtime_context_limit_tokens", "num_ctx", "max_ctx")] == [8192]*6
        else:
            cap = 131072 if model == mini else 262144
            assert [row[name] for name in ("configured_context_tokens", "configured_large_context_tokens", "configured_max_context_tokens", "configured_runtime_context_limit_tokens", "num_ctx", "max_ctx")] == [65536, 131072, cap, cap, 16384, 65536]
            assert policy.profile(model, task_strategy=tier, vram_free_mb=13346).num_ctx == 65536
    # The qualified exact fixed native path still owns the larger admission.
    qualified = policy.profile(qwen, task_strategy="smart", requested_ctx=262144,
                               fixed_resident_context_tokens=262144, explicit_native_context_limit=262144)
    assert qualified.num_ctx == qualified.max_ctx == 262144
    assert "configured_context_tokens" not in qualified.cache_scope()


def test_execution_summary_never_treats_operator_tier_maximum_as_native_capacity():
    policy = ModelExecutionPolicy({"models": {"fast_code": "plain-model", "background_code": "plain-model"},
                                   "model_execution": {"fast": {"context_tokens": 32768, "large_context_tokens": 65536, "max_context_tokens": 131072},
                                                       "background": {"context_tokens": 8192, "background_context_tokens": 4096}}})
    fast, background = sorted(policy.summary()["models"], key=lambda row: row["tier"], reverse=True)
    assert fast["tier"] == "fast" and fast["configured_max_context_tokens"] == 131072
    assert fast["configured_runtime_context_limit_tokens"] is None and fast["admitted_context_tokens"] is None
    assert fast["num_ctx"] == 16384 and fast["max_ctx"] == 65536
    assert background["tier"] == "background" and background["configured_context_tokens"] == 8192
    assert background["configured_background_context_tokens"] == 4096
