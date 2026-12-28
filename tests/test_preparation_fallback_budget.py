"""One logical preparation allowance across a certain tool-format fallback."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.planner import AdaptivePlanner
from local_ai_hub.request_budget import BudgetExceededError, current_execution_budget
from test_generation_execution_policy import MODEL, _service
from test_pipeline_request_deadline import make_pipeline


def _pipeline(tmp_path):
    pipeline, _ = make_pipeline(tmp_path, SimpleNamespace(now=0), timeout=20)
    pipeline.planner = AdaptivePlanner(pipeline.config)
    pipeline.direct_smart_enabled = True
    pipeline.direct_smart_risk_score = 0
    return pipeline


def _consume(model, ceiling, used):
    ledger = current_execution_budget()
    assert ledger is not None
    ticket = ledger.reserve(model, 20, ceiling)
    ticket.complete(input_tokens=20, output_tokens=used, confirmed=True)


@pytest.mark.parametrize("spent,expected_fallback", [(0, 500), (400, 100), (500, None)])
def test_preparation_fallback_retains_remaining_phase_budget(tmp_path, spent, expected_fallback):
    pipeline = _pipeline(tmp_path)
    calls = []

    def tool(model, role, *_a, **kwargs):
        ceiling = kwargs["max_tokens"]
        calls.append((role + "-tool", ceiling, kwargs.get("adaptive_output")))
        try:
            if role == "explorer":
                if spent:
                    _consume(model, ceiling, spent)
                return {"success": False, "error_code": "tool_format_unsupported", "error": "tool format unsupported"}
            _consume(model, ceiling, 8)
            return {"success": True, "text": "answer", "model": model}
        except BudgetExceededError as error:
            return error.result()

    def plain(model, _prompt, _system, ceiling, *_a, **kwargs):
        calls.append((kwargs["source"], ceiling, kwargs.get("adaptive_output")))
        try:
            _consume(model, ceiling, ceiling)
            return {"success": True, "text": "preparation", "model": model}
        except BudgetExceededError as error:
            return error.result()

    pipeline.tool_agent = SimpleNamespace(run=tool)
    pipeline.services._generate = plain
    result = pipeline.solve_repo({"root": str(tmp_path), "task": "explain the source", "mode": "quality",
                                  "max_tokens": 400, "execution_budget": {"max_output_tokens": 1000, "max_model_calls": 4}})
    expected = [("explorer-tool", 500, True)]
    if expected_fallback is not None:
        expected.append(("pipeline:explorer-fallback", expected_fallback, True))
    expected.append(("worker-tool", 400, True))
    assert calls == expected
    assert result["success"] is True, result
    assert result["execution_budget"]["usage"]["output_tokens"] == 508
    physical_calls = int(spent > 0) + int(expected_fallback is not None) + 1
    assert result["execution_budget"]["usage"]["physical_calls"] == physical_calls
    assert result["pipeline"]["degraded"] is (expected_fallback is None)
    assert result["repo_context"]["evidence"][0]["evidence_id"] == "ev-a"


@pytest.mark.parametrize("state", [{"outcome_unknown": True}, {"partial": True}, {"cancelled": True}])
def test_preparation_uncertain_partial_or_cancelled_never_replays(tmp_path, state):
    pipeline = _pipeline(tmp_path)
    calls = []

    def tool(_model, role, *_a, **_kwargs):
        calls.append(role)
        return {"success": False, "error_code": "tool_format_unsupported", "error": "tool format unsupported", **state}

    pipeline.tool_agent = SimpleNamespace(run=tool)
    pipeline.services._generate = lambda *_a, **_kw: pytest.fail("must not replay preparation")
    result = pipeline.solve_repo({"root": str(tmp_path), "task": "explain the source", "mode": "quality"})
    assert result["success"] is False and calls == ["explorer"]


def test_preparation_plain_fallback_fits_actual_provider_context(tmp_path):
    pipeline = _pipeline(tmp_path)
    # Exercise a realistic nontrivial evidence context. This also distinguishes
    # the existing short-input adaptive reservation issue from this fallback.
    original_context = pipeline.services._hybrid_context
    pipeline.services._hybrid_context = lambda *a, **kw: {
        **original_context(*a, **kw),
        "context": "\n".join(f"Synthetic bounded evidence record {i}: observed statement." for i in range(32)),
    }
    service, runtime, _ = _service(tmp_path / "actual-service")
    pipeline.config["models"] = {"fast_code": MODEL, "heavy_code": MODEL, "general": MODEL, "reasoning": MODEL}
    service.config["model_execution"] = {tier: {"context_tokens": 4096, "max_context_tokens": 4096}
                                         for tier in ("fast", "smart", "generic")}
    service.model_policy = ModelExecutionPolicy(service.config)

    def tool(model, role, *_a, **kwargs):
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
    assert len(runtime.calls) == 1
    payload = runtime.calls[0]["payload"]
    assert payload["options"]["num_ctx"] == 4096
    assert 0 < payload["options"]["num_predict"] < 4096
    assert "Do not solve the task yet" in payload["system"]
