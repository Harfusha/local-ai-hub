from types import SimpleNamespace

import pytest

from local_ai_hub.app_runtime import AppRuntimeMixin
from local_ai_hub.async_jobs import AsyncJobManager
from local_ai_hub.request_budget import RequestBudget


def test_async_task_identity_does_not_require_agent_state():
    calls = []
    app = SimpleNamespace(config={}, services=SimpleNamespace(
        reason=lambda payload: calls.append(payload) or {"success": True, "text": "answer"},
    ))
    result = AppRuntimeMixin._execute_async_task_admitted(
        app, "reason", {"task": "Explain", "task_id": "tracking-id", "context": "caller input"},
    )
    assert result["success"] is True
    assert calls[0]["context"] == "caller input"
    assert "task_context_id" not in result


@pytest.mark.parametrize("value", ["true", 1, None])
def test_async_context_opt_in_requires_boolean(value):
    with pytest.raises(ValueError, match="boolean"):
        AsyncJobManager._safe_payload({"task_id": "tracking-id", "include_task_context": value})


def test_async_context_opt_in_requires_task_identity():
    with pytest.raises(ValueError, match="task_id"):
        AsyncJobManager._safe_payload({"include_task_context": True})


@pytest.mark.parametrize("action", ["reason", "review_diff"])
def test_tracking_id_does_not_reserve_compiled_context_budget(action):
    payload = {"task": "Explain", "task_id": "tracking-id", "max_tokens": 4000}
    options = dict(max_attempts=1, deadline_seconds=30, completion_reserve_seconds=3)
    tracking = RequestBudget.create(action, payload, **options)
    contextual = RequestBudget.create(action, {**payload, "include_task_context": True}, **options)
    assert contextual.input_tokens_per_attempt >= tracking.input_tokens_per_attempt + 4000
