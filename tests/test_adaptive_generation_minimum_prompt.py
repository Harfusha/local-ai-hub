"""Adaptive output fitting preserves the existing minimum request-prompt allowance."""
from __future__ import annotations

import sys

import pytest

from local_ai_hub.budget import estimate_tokens
from local_ai_hub.execution_admission import model_input_tokens
from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.prompt_contracts import TASK_PREPARATION_SYSTEM
from test_generation_execution_policy import MODEL, _service


def _configured(tmp_path):
    service, runtime, _ = _service(tmp_path)
    service.config["model_execution"] = {tier: {"context_tokens": 4096, "max_context_tokens": 4096}
                                         for tier in ("fast", "smart", "generic")}
    service.model_policy = ModelExecutionPolicy(service.config)
    return service, runtime


def _generate(service, prompt, system=TASK_PREPARATION_SYSTEM, *, ceiling=8000, adaptive=True, format=None):
    return service._generate(MODEL, prompt, system, ceiling, 0.05, source="pipeline:explorer", priority=7,
                             adaptive_output=adaptive, format=format, use_cache=False,
                             route={"preference": "quality", "task_strategy": "smart"})


@pytest.mark.parametrize("system,expect_success", [
    (TASK_PREPARATION_SYSTEM, True),
    ("A required system instruction. " * 2000, False),
], ids=("dispatch", "budget-reject"))
def test_adaptive_output_reuses_prompt_estimate_for_dispatch_and_rejection(
        tmp_path, monkeypatch, system, expect_success):
    import local_ai_hub.service_generation as service_generation

    service, runtime = _configured(tmp_path)
    prompt = "Exact task."
    original_estimate = service_generation.estimate_tokens
    relevant_estimates = []

    def estimate_once(text):
        caller = sys._getframe(1).f_code.co_name
        if text in {prompt, system}:
            relevant_estimates.append((text, caller))
        return original_estimate(text)

    monkeypatch.setattr(service_generation, "estimate_tokens", estimate_once)
    result = _generate(service, prompt, system)
    assert relevant_estimates.count((prompt, "_generate")) == 1
    assert relevant_estimates.count((prompt, "prepare_candidate")) == 0
    assert relevant_estimates.count((system, "_generate")) == 1
    assert relevant_estimates.count((system, "prepare_candidate")) == 0
    if expect_success:
        assert result["success"] is True, result
        assert len(runtime.calls) == 1
        assert runtime.calls[0]["payload"]["prompt"] == prompt
    else:
        assert result["success"] is False and result["error_code"] == "context_budget_exceeded", result
        assert not runtime.calls


def test_adaptive_output_reestimates_changed_candidate_prompt_and_system(tmp_path, monkeypatch):
    import local_ai_hub.caveman_instructions as caveman_instructions
    import local_ai_hub.service_generation as service_generation

    service, runtime = _configured(tmp_path)
    original_prompt = "Exact task."
    original_system = TASK_PREPARATION_SYSTEM
    first_prompt, first_system = "Prepared prompt v1", "Prepared system v1"
    changed_prompt, changed_system = "Prepared prompt v2", "Prepared system v2"
    compact_calls = []

    monkeypatch.setattr(caveman_instructions, "caveman_flags", lambda *_args: (True, False))

    def compact_local_prompt(_prompt, _system, **_kwargs):
        compact_calls.append(True)
        return (first_prompt, first_system) if len(compact_calls) == 1 else (changed_prompt, changed_system)

    monkeypatch.setattr(caveman_instructions, "compact_local_prompt", compact_local_prompt)
    original_estimate = service_generation.estimate_tokens
    estimate_counts = {}

    def count_estimate(text):
        caller = sys._getframe(1).f_code.co_name
        if text in {first_prompt, first_system, changed_prompt, changed_system}:
            key = (text, caller)
            estimate_counts[key] = estimate_counts.get(key, 0) + 1
        return original_estimate(text)

    monkeypatch.setattr(service_generation, "estimate_tokens", count_estimate)
    result = _generate(service, original_prompt, original_system)

    assert result["success"] is True, result
    assert len(compact_calls) >= 2
    assert estimate_counts[(first_prompt, "_generate")] == 1
    assert estimate_counts.get((first_prompt, "prepare_candidate"), 0) == 0
    assert estimate_counts[(first_system, "_generate")] == 1
    assert estimate_counts[(first_system, "prepare_candidate")] == 1
    assert estimate_counts[(changed_prompt, "prepare_candidate")] >= 1
    assert estimate_counts[(changed_system, "prepare_candidate")] >= 1
    assert len(runtime.calls) == 1
    assert runtime.calls[0]["payload"]["prompt"] == changed_prompt
    assert runtime.calls[0]["payload"]["system"] == changed_system


@pytest.mark.parametrize("prompt,format", [
    ("TASK: explain the source.\nEVIDENCE: synthetic source fact.", None),
    ("Prepare the exact bounded task.", {"type": "object", "properties": {"summary": {"type": "string"}}}),
])
def test_short_prompt_with_generous_adaptive_ceiling_can_dispatch(tmp_path, prompt, format):
    assert estimate_tokens(prompt) < 64
    service, runtime = _configured(tmp_path)
    if format is not None:
        runtime.behavior = lambda **_kw: {**runtime.completed(), "response": '{"summary":"plan"}'}
    result = _generate(service, prompt, format=format)
    assert result["success"] is True, result
    assert len(runtime.calls) == 1
    payload = runtime.calls[0]["payload"]
    assert payload["prompt"] == prompt and payload["options"]["num_ctx"] == 4096
    assert 0 < payload["options"]["num_predict"] < 4096
    assert model_input_tokens(payload) + payload["options"]["num_predict"] <= 4096
    if format is not None:
        assert payload["format"] == format


def test_existing_explicit_output_ceiling_not_expanded(tmp_path):
    service, runtime = _configured(tmp_path)
    prompt = "Prepare this exact task."
    result = _generate(service, prompt, ceiling=512)
    assert result["success"] and len(runtime.calls) == 1
    assert runtime.calls[0]["payload"]["options"]["num_predict"] == 512


@pytest.mark.parametrize("system,adaptive", [
    ("A required system instruction. " * 2000, True),
    (TASK_PREPARATION_SYSTEM, False),
], ids=("large-system", "fixed-output"))
def test_genuinely_unfittable_or_fixed_large_output_still_rejects(tmp_path, system, adaptive):
    service, runtime = _configured(tmp_path)
    result = _generate(service, "Exact task.", system, adaptive=adaptive)
    assert result["success"] is False and result["error_code"] == "context_budget_exceeded", result
    assert not runtime.calls


def test_normal_longer_prompt_still_fits_without_truncating(tmp_path):
    service, runtime = _configured(tmp_path)
    prompt = "\n".join(f"Synthetic bounded evidence record {i}: observed statement." for i in range(32))
    assert estimate_tokens(prompt) >= 64
    result = _generate(service, prompt)
    assert result["success"] and len(runtime.calls) == 1
    actual = runtime.calls[0]["payload"]
    assert actual["prompt"] == prompt
    assert model_input_tokens(actual) + actual["options"]["num_predict"] <= 4096


def test_explicit_smaller_prompt_cap_is_not_relaxed(tmp_path):
    service, runtime = _configured(tmp_path)
    for tier in service.config["model_execution"].values():
        tier["max_prompt_tokens"] = 32
    service.model_policy = ModelExecutionPolicy(service.config)
    result = _generate(service, "Exact task.")
    assert result["success"] is False and result["error_code"] == "context_budget_exceeded", result
    assert not runtime.calls


def test_short_preparation_tool_fallback_and_worker_both_run(tmp_path):
    from types import SimpleNamespace
    from test_preparation_fallback_budget import _consume, _pipeline

    pipeline = _pipeline(tmp_path)
    service, runtime = _configured(tmp_path / "actual-service")
    pipeline.config["models"] = {"fast_code": MODEL, "heavy_code": MODEL, "general": MODEL, "reasoning": MODEL}
    calls = []

    def tool(model, role, *_a, **kwargs):
        calls.append(role)
        if role == "explorer":
            return {"success": False, "error_code": "tool_format_unsupported", "request_not_sent": True,
                    "operation_not_started": True, "error": "tool format unsupported"}
        _consume(model, kwargs["max_tokens"], 8)
        return {"success": True, "text": "answer", "model": model}

    pipeline.tool_agent = SimpleNamespace(run=tool)
    pipeline.services._generate = service._generate
    result = pipeline.solve_repo({"root": str(tmp_path), "task": "explain the source", "mode": "quality",
                                  "max_tokens": 400, "execution_budget": {"max_output_tokens": 16000, "max_model_calls": 4}})
    assert result["success"] is True and result["pipeline"]["degraded"] is False, result
    assert calls == ["explorer", "worker"] and len(runtime.calls) == 1
    payload = runtime.calls[0]["payload"]
    assert payload["prompt"] == "TASK:\nexplain the source\n\nREPO EVIDENCE:\nsource evidence"
    assert payload["options"]["num_ctx"] == 4096
    assert model_input_tokens(payload) + payload["options"]["num_predict"] <= 4096
