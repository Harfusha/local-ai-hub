from __future__ import annotations

import threading

import pytest

from local_ai_hub.prompt_contracts import TASK_PREPARATION_SYSTEM
from local_ai_hub.request_budget import current_execution_budget
from tests.test_t12_project_model_consumer import _task_services


@pytest.mark.parametrize("complexity", ["simple", "heavy", "auto"])
@pytest.mark.parametrize("explicit_budget", [False, True])
def test_reason_generates_answer_without_a_preparation_call(tmp_path, monkeypatch, complexity, explicit_budget):
    service = _task_services(tmp_path)
    calls = []

    def generate(model, prompt, system, maximum, temperature, **kwargs):
        calls.append((model, prompt, system, maximum, kwargs))
        budget = current_execution_budget()
        if budget is not None:
            ticket = budget.reserve(model, 30, maximum)
            ticket.complete(input_tokens=30, output_tokens=6, confirmed=True)
        return {"success": True, "text": '{"answer":7}'}

    monkeypatch.setattr(service, "_generate", generate)
    schema = {"type": "object", "properties": {"answer": {"type": "integer"}}}
    args = {"problem": "Analyse transaction rollback and concurrency race", "context": "source facts",
            "complexity": complexity, "max_tokens": 80, "format": schema}
    if explicit_budget:
        args["execution_budget"] = {"max_model_calls": 1, "max_output_tokens": 80}
    result = service.reason(args, cancel_event=threading.Event())
    assert result["success"] is True
    assert len(calls) == 1
    assert TASK_PREPARATION_SYSTEM not in calls[0][2]
    assert calls[0][4]["format"] == schema
    if explicit_budget:
        assert result["execution_budget"]["usage"]["model_calls"] == 1
        assert result["execution_budget"]["usage"]["output_tokens"] == 6
