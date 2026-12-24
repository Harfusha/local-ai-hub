from __future__ import annotations

import threading

import pytest
from local_ai_hub.request_budget import current_execution_budget
from local_ai_hub.prompt_contracts import TASK_PREPARATION_SYSTEM
from tests.test_t12_project_model_consumer import _task_services


@pytest.mark.parametrize("mode, calls_expected", [("normal", 2), ("implicit", 2), ("one-call", 1), ("aggregate-cap", 1), ("simple", 1),
    ("unknown", 1), ("cancel", 1), ("truncated", 1), ("unstarted", 2), ("generic-delegate", 1)])
def test_one_shot_reason_preparation_preserves_route_schema_and_budget(tmp_path, monkeypatch, mode, calls_expected):
    service = _task_services(tmp_path)
    calls = []
    stop = threading.Event()
    schema = {"type": "object", "properties": {"answer": {"type": "integer"}}}
    def generate(model, prompt, system, maximum, temperature, **kwargs):
        prep = TASK_PREPARATION_SYSTEM in system
        calls.append((model, prompt, system, maximum, kwargs, prep))
        budget = current_execution_budget()
        if prep and mode == "unstarted":
            return {"success": False, "operation_not_started": True, "request_not_sent": True}
        ticket = budget.reserve(model, 30, maximum)
        ticket.complete(input_tokens=30, output_tokens=6, confirmed=True)
        if prep and mode == "unknown":
            return {"success": False, "outcome_unknown": True, "error_code": "gpu_outcome_unknown"}
        if prep and mode == "cancel":
            stop.set()
            return {"success": True, "text": "plan"}
        if prep and mode == "truncated":
            return {"success": True, "text": "partial plan", "output_truncated": True}
        return {"success": True, "text": "Observe inputs then validate the result." if prep else '{"answer":7}'}
    monkeypatch.setattr(service, "_generate", generate)
    args = {"problem": "Analyse the transaction rollback and concurrency race", "context": "source facts",
            "complexity": "simple" if mode == "simple" else "heavy", "max_tokens": 80,
            "format": schema, "execution_budget": ({"max_model_calls": 1} if mode == "one-call" else
                {"max_output_tokens": 80} if mode == "aggregate-cap" else {})}
    if mode == "implicit":
        service.config["_execution_manifest"] = {}
        args.pop("execution_budget")
        args.pop("max_tokens")
    if mode == "generic-delegate":
        args["task"] = args.pop("problem")
        args["task_type"] = "reasoning"
        args["operation"] = "reason"  # direct delegate must not opt in via a caller field
        result = service.delegate(args, cancel_event=stop)
    else:
        result = service.reason(args, cancel_event=stop)
    assert len(calls) == calls_expected, result
    if mode in {"unknown", "cancel", "truncated"}:
        assert not result["success"] and "text" not in result
        return
    assert result["success"] is True
    assert calls[-1][3] == (4096 if mode == "implicit" else 80) and calls[-1][4]["format"] == schema
    assert calls[-1][4]["route"]["model"] == calls[-1][0]
    if mode in {"normal", "implicit"}:
        assert calls[0][0] == calls[1][0] and calls[0][5] and not calls[1][5]
        assert calls[0][4].get("format") is None and calls[0][4]["allow_model_fallback"] is False
        assert calls[1][4]["allow_model_fallback"] is False
        assert "UNVERIFIED PREPARATION NOTES" in calls[1][1] and "source facts" in calls[1][1]
        if mode == "normal":
            assert result["execution_budget"]["usage"]["model_calls"] == 2
            assert result["execution_budget"]["usage"]["output_tokens"] == 12
    elif mode == "unstarted":
        assert "UNVERIFIED PREPARATION NOTES" not in calls[-1][1]
        assert result["execution_budget"]["usage"]["model_calls"] == 1
    else:
        assert not calls[-1][5]
