from __future__ import annotations

import pytest


def _router():
    from local_ai_hub.router import ModelRouter

    return ModelRouter({
        "models": {"fast_code": "fast", "heavy_code": "smart", "reasoning": "smart", "general": "fast"},
        "routing": {
            "heavy_min_score": 3,
            "review_heavy_min_score": 5,
            "complex_terms": ["one", "two", "tri"],
        },
    })


def test_review_score_three_keeps_review_identity():
    route = _router().classify("review one two tri\n" * 161)

    assert route["task_type"] == "review"
    assert route["complexity_score"] == 3
    assert route["model"] == "smart"


def test_review_score_threshold_is_reachable_and_manual_override_selects_configured_model():
    from local_ai_hub.router import ModelRouter

    router = ModelRouter({
        "models": {"fast_code": "fast", "heavy_code": "smart", "general": "fast"},
        "routing": {
            "heavy_min_score": 3,
            "review_heavy_min_score": 5,
            "complex_terms": ["one", "two", "tri", "four", "five"],
        },
    })

    below_threshold = router.classify("review one two tri four")
    at_threshold = router.classify("review one two tri four five five five")

    assert below_threshold["complexity_score"] == 4
    assert below_threshold["complexity"] == "fast"
    assert below_threshold["model"] == "smart"
    assert at_threshold["complexity_score"] == 5
    assert at_threshold["complexity"] == "heavy"
    assert at_threshold["model"] == "smart"
    same_model_override = router.apply_model_override(at_threshold, "smart")
    assert same_model_override["model"] == "smart"
    assert same_model_override["original_model"] == "smart"
    assert same_model_override["model_override"] is True
    overridden = router.apply_model_override(at_threshold, "fast")
    assert overridden["model"] == "fast"
    assert overridden["original_model"] == "smart"
    assert overridden["model_override"] is True


def test_explicit_heavy_review_uses_smart_model():
    route = _router().classify("review one two tri\n" * 161 + "```\n" + "def\n" * 8, complexity="heavy")

    assert route["task_type"] == "review"
    assert route["complexity_score"] == 5
    assert route["model"] == "smart"


@pytest.mark.parametrize(("task_type", "identity"), [("code", "fast"), ("review", "smart")])
def test_task_identity_is_stable_across_depth(task_type, identity):
    router = _router()
    shallow = router.classify("task", task_type=task_type, complexity="fast")
    deep = router.classify("task", task_type=task_type, complexity="heavy")
    assert shallow["model"] == deep["model"] == identity
    assert shallow["complexity"] == "fast"
    assert deep["complexity"] == "heavy"


def test_large_mechanical_input_does_not_increase_reasoning_complexity():
    router = _router()
    task = "Extract fields from this record"
    short = router.classify(task, context="row\n", task_type="general")
    long = router.classify(task, context="row\n" * 30000, task_type="general")
    assert long["complexity_score"] == short["complexity_score"]
    assert long["complexity"] == short["complexity"]
    assert long["input_chars"] > short["input_chars"]
    assert long["exceeds_fast_context_limit"] is True
    assert short["exceeds_fast_context_limit"] is False


def test_classification_source_words_do_not_escalate_reasoning():
    router = _router()
    route = router.classify("Classify each line", context="one two tri\n" * 500, task_type="classify")
    assert route["complexity"] == "fast"
    assert route["complexity_score"] == 0


def test_reasoning_identity_does_not_change_with_complexity():
    from local_ai_hub.router import ModelRouter

    router = ModelRouter({
        "models": {
            "fast_code": "qwen2.5-coder:1.5b",
            "heavy_code": "qwen2.5-coder:3b",
            "reasoning": "qwen2.5-coder:7b",
            "general": "qwen2.5-coder:1.5b",
        },
        "routing": {"heavy_min_score": 3},
    })

    basic = router.classify("Why does this function fail?", task_type="reasoning")
    complex_task = router.classify(
        "Analyze architecture concurrency deadlock migration rollback protocol",
        task_type="reasoning",
    )

    assert basic["model"] == "qwen2.5-coder:7b"
    assert complex_task["model"] == "qwen2.5-coder:7b"
    assert basic["complexity"] == "fast"
    assert complex_task["complexity"] == "heavy"


def test_reasoning_strategy_preserves_configured_identity():
    from local_ai_hub.router import ModelRouter

    router = ModelRouter({
        "models": {
            "fast_code": "qwen2.5-coder:7b",
            "heavy_code": "qwen2.5-coder:7b",
            "reasoning": "qwen3.5:9b",
            "general": "qwen2.5-coder:7b",
        },
        "routing": {"heavy_min_score": 3},
    })

    ordinary = router.classify("Explain this failure", task_type="reasoning", complexity="fast")
    extreme = router.classify("Analyze the root cause across modules", task_type="reasoning", complexity="heavy")

    assert ordinary["model"] == "qwen3.5:9b"
    assert extreme["model"] == "qwen3.5:9b"


def test_heavy_review_allows_explicit_configured_model_override():
    router = _router()
    route = router.classify("review one two tri\n" * 161 + "```\n" + "def\n" * 8, complexity="heavy")

    assert route["complexity"] == "heavy"
    overridden = router.apply_model_override(route, "fast")
    assert overridden["model"] == "fast"
    assert overridden["original_model"] == "smart"
    assert overridden["model_override"] is True


def test_explicit_configured_background_model_is_allowed_as_foreground_override():
    from local_ai_hub.router import ModelRouter

    router = ModelRouter({"models": {
        "fast_code": "qwen2.5-coder:3b-instruct-q4_K_M",
        "heavy_code": "mimo-v2.6:9b-q4_K_M",
        "general": "qwen2.5-coder:3b-instruct-q4_K_M",
        "background_code": "qwen2.5-coder:1.5b-instruct-q4_K_M",
    }})
    route = router.classify("review the change", task_type="review")

    selected = router.apply_model_override(route, "qwen2.5-coder:1.5b-instruct-q4_K_M")

    assert selected["model"] == "qwen2.5-coder:1.5b-instruct-q4_K_M"
    assert selected["original_model"] == route["model"]
    assert selected["model_override"] is True


@pytest.mark.parametrize("profile", ["balanced", "medium", "high", "max"])
def test_hardware_profiles_allow_explicit_fast_model_for_heavy_review(profile):
    from local_ai_hub.hardware import PROFILE_OVERRIDES
    from local_ai_hub.router import ModelRouter

    models = PROFILE_OVERRIDES[profile]["models"]
    router = ModelRouter({"models": models})
    route = router.classify("review", task_type="review", complexity="heavy")

    assert route["model"] == models["heavy_code"]
    overridden = router.apply_model_override(route, models["fast_code"])
    assert overridden["model"] == models["fast_code"]
    assert overridden["original_model"] == route["model"]
    assert overridden["model_override"] is True


@pytest.mark.parametrize("profile,vram", [("medium", 12288), ("high", 16384), ("max", 24576)])
def test_reasoning_capability_routes_allow_explicit_heavy_model_override(profile, vram):
    from local_ai_hub.hardware import native_cuda_text_routes
    from local_ai_hub.router import ModelRouter

    models = native_cuda_text_routes({"platform": "win32", "arch": "AMD64",
                                      "gpus": [{"vendor": "nvidia", "vram_mb": vram}],
                                      "ram": {"total_gb": 32}})["models"]
    router = ModelRouter({"models": {**models, "draft_code": "explicit-model"}})
    route = router.classify("Analyze root cause", task_type="reasoning", complexity="heavy")

    assert models["reasoning"] == models["heavy_code"] == models["fast_code"]
    assert route["model"] == models["reasoning"]
    overridden = router.apply_model_override(route, "explicit-model")
    assert overridden["model"] == "explicit-model"
    assert overridden["original_model"] == route["model"]
    assert overridden["model_override"] is True


@pytest.mark.parametrize(
    ("profile", "gpus", "ram_gb", "expected_heavy", "expected_reasoning"),
    [
        ("integrated", [{"integrated": True, "vendor": "intel"}], 16, "", ""),
        ("balanced", [{"integrated": False, "vram_mb": 8 * 1024}], 16, "qwen3.5:4b-q4_K_M", ""),
        ("medium", [{"integrated": False, "vram_mb": 12 * 1024}], 16, "gemma4:12b-it-q4_K_M", "gemma4:12b-it-q4_K_M"),
        ("high", [{"integrated": False, "vram_mb": 16 * 1024}], 16, "gemma4:12b-it-q4_K_M", "gemma4:12b-it-q4_K_M"),
        ("max", [{"integrated": False, "vram_mb": 20 * 1024}], 16, "gemma4:12b-it-q4_K_M", "gemma4:12b-it-q4_K_M"),
    ],
)
def test_detected_hardware_profile_feeds_profile_models_to_router(
    profile, gpus, ram_gb, expected_heavy, expected_reasoning
):
    from local_ai_hub.hardware import choose_profile, profile_overrides
    from local_ai_hub.router import ModelRouter

    selected = choose_profile(gpus, ram_gb)
    models = profile_overrides(selected, {"gpus": gpus, "ram": {"total_gb": ram_gb}})["models"]
    router = ModelRouter({"models": models})

    assert selected == profile
    review = router.classify("review", task_type="review", complexity="heavy")
    reasoning = router.classify("analyze root cause", task_type="reasoning", complexity="heavy")
    assert models["heavy_code"] == expected_heavy
    assert models["reasoning"] == (expected_reasoning or expected_heavy)
    assert review["model"] == (expected_heavy or models["fast_code"])
    assert reasoning["model"] == (expected_reasoning or expected_heavy or models["fast_code"])


def test_second_opinion_uses_configured_reasoning_identity():
    from local_ai_hub.router import ModelRouter
    from local_ai_hub.services import LocalAIServices

    service = LocalAIServices.__new__(LocalAIServices)
    service.config = {
        "models": {
            "fast_code": "qwen2.5-coder:1.5b",
            "heavy_code": "qwen2.5-coder:3b",
            "reasoning": "qwen2.5-coder:7b",
            "general": "qwen2.5-coder:1.5b",
        },
        "routing": {"heavy_min_score": 3},
    }
    service.router = ModelRouter(service.config)
    service._generate = lambda model, *args, **kwargs: {"success": True, "model": model}

    result = service.second_opinion(
        {"question": "Why does this function fail?", "candidate": "It has a bug."},
    )

    assert result["model"] == "qwen2.5-coder:7b"


def test_second_opinion_allows_configured_model_and_rejects_unknown_model():
    from local_ai_hub.router import ModelRouter
    from local_ai_hub.services import LocalAIServices

    service = LocalAIServices.__new__(LocalAIServices)
    service.config = {"models": {"fast_code": "qwen2.5-coder:1.5b", "heavy_code": "qwen2.5-coder:3b",
                                 "reasoning": "qwen2.5-coder:7b", "general": "qwen2.5-coder:1.5b"},
                      "routing": {"heavy_min_score": 3}}
    service.router = ModelRouter(service.config)
    calls = []
    def generate(model, *args, **kwargs):
        calls.append(model)
        return {"success": True, "model": model}
    service._generate = generate
    args = {"question": "Why does this function fail?", "candidate": "It has a bug."}
    result = service.second_opinion({**args, "model": "qwen2.5-coder:7b"})
    assert result["model"] == "qwen2.5-coder:7b" and calls == ["qwen2.5-coder:7b"]
    result = service.second_opinion({**args, "model": "qwen2.5-coder:1.5b"})
    assert result["success"] is True and result["model"] == "qwen2.5-coder:1.5b"
    assert calls == ["qwen2.5-coder:7b", "qwen2.5-coder:1.5b"]
    result = service.second_opinion({**args, "model": "unconfigured:latest"})
    assert result["success"] is False and "configured text model" in result["error"]
    assert calls == ["qwen2.5-coder:7b", "qwen2.5-coder:1.5b"]


def test_semantic_language_marks_local_inference_as_required():
    route = _router().classify("Explore the relevant behavior and explain alternatives")

    assert route["task_type"] == "reasoning"
    assert route["semantic_required"] is True


def test_explicit_reasoning_cannot_be_short_circuited_by_exact_evidence():
    route = _router().classify("Why does this behavior happen?", task_type="reasoning")

    assert route["semantic_required"] is True


def test_repository_context_does_not_fake_a_semantic_user_intent():
    route = _router().classify("Find the exact symbol", context="comment: explain alternatives")

    assert route["semantic_required"] is False


def test_override_rejects_retired_or_malformed_configured_model(monkeypatch):
    from local_ai_hub.router import ModelRouter

    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    router = ModelRouter({"models": {"fast_code": "valid", "heavy_code": "qwen2.5-coder:3b",
                                     "general": 123, "reasoning": " invalid "}})
    route = router.classify("small helper", task_type="code")
    for model in ("qwen2.5-coder:3b", "123", "invalid"):
        with pytest.raises(ValueError, match="configured text model"):
            router.apply_model_override(route, model)
    assert router.apply_model_override(route, "valid")["model"] == "valid"


def test_low_and_cpu_profiles_require_explicit_foreground_models():
    from local_ai_hub.hardware import PROFILE_OVERRIDES

    cpu_models = PROFILE_OVERRIDES["cpu"]["models"]
    low_models = PROFILE_OVERRIDES["low"]["models"]
    assert cpu_models == low_models
    assert all(not low_models[role] for role in ("fast_code", "heavy_code", "reasoning"))
    from local_ai_hub.router import ModelRouter

    router = ModelRouter({"models": {**low_models, "fast_code": "operator-picked"}})
    assert router.model_for_role("fast_code") == "operator-picked"


@pytest.mark.parametrize("profile", ["cpu", "low", "integrated", "balanced", "medium", "high", "max"])
def test_fast_route_allows_explicit_configured_background_model(profile):
    from local_ai_hub.hardware import PROFILE_OVERRIDES
    from local_ai_hub.router import ModelRouter

    models = dict(PROFILE_OVERRIDES[profile]["models"])
    models["background_code"] = "qwen2.5-coder:0.5b" if models["fast_code"] == "qwen2.5-coder:1.5b" else "qwen2.5-coder:1.5b"
    router = ModelRouter({"models": models})
    route = router.classify("write a small helper", task_type="code", complexity="fast")

    assert route["model"] == models["fast_code"]
    overridden = router.apply_model_override(route, models["background_code"])
    assert route["model"] == models["fast_code"]
    assert "original_model" not in route
    assert overridden["model"] == models["background_code"]
    assert overridden["original_model"] == route["model"]
    assert overridden["model_override"] is True
