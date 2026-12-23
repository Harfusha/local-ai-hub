from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.mcp_tools_task import local_ai_task


@pytest.mark.parametrize("requested", [0, 512])
def test_review_preserves_implicit_and_explicit_output_budgets(monkeypatch, requested):
    post = Mock(return_value={"success": True, "text": '{"verdict":"pass","findings":[]}'})
    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(post=post))
    result = local_ai_task(action="review", code="return 42", max_tokens=requested)
    assert result.get("success") is True
    post.assert_called_once()
    path, payload = post.call_args.args
    assert path == "/api/review"
    if requested:
        assert payload["max_tokens"] == requested
    else:
        assert "max_tokens" not in payload


@pytest.mark.parametrize("requested", [None, 512])
def test_async_review_keeps_unspecified_budget_implicit(requested):
    from local_ai_hub.app_runtime import LocalAIApp

    review = Mock(return_value={"success": True})
    app = SimpleNamespace(services=SimpleNamespace(review=review))
    payload = {"task": "Review", "context": "return 42"}
    if requested is not None:
        payload["max_tokens"] = requested
    LocalAIApp._execute_async_task_admitted(app, "review", payload)
    review.assert_called_once()
    actual = review.call_args.args[0]
    if requested is None:
        assert "max_tokens" not in actual
    else:
        assert actual["max_tokens"] == requested


@pytest.mark.parametrize(("action", "fields"), [
    ("delegate", {"task": "Explain addition"}),
    ("reason", {"problem": "Explain addition"}),
    ("second_opinion", {"question": "Is this correct?", "candidate": "42"}),
])
@pytest.mark.parametrize("requested", [0, 512])
def test_semantic_actions_preserve_implicit_budget(monkeypatch, action, fields, requested):
    post = Mock(return_value={"success": True, "text": "Confirmed answer"})
    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(post=post))
    local_ai_task(action=action, max_tokens=requested, **fields)
    post.assert_called_once()
    payload = post.call_args.args[1]
    if requested:
        assert payload["max_tokens"] == requested
    else:
        assert "max_tokens" not in payload


@pytest.mark.parametrize("action", ["delegate", "reason", "second_opinion"])
@pytest.mark.parametrize("requested", [0, 256])
def test_semantic_default_reaches_small_context_backend(tmp_path, monkeypatch, action, requested):
    from test_generation_execution_policy import _service

    service, runtime, _ = _service(tmp_path)

    def post(path, payload, **kwargs):
        if path == "/api/delegate":
            return service.delegate(payload)
        if path == "/api/reason":
            return service.reason(payload)
        assert path == "/api/second-opinion"
        return service.second_opinion(payload)

    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(post=post))
    fields = {
        "delegate": {"task": "Explain addition"},
        "reason": {"problem": "Explain addition"},
        "second_opinion": {"question": "Is this correct?", "candidate": "42"},
    }
    local_ai_task(action=action, max_tokens=requested, **fields[action])
    assert len(runtime.calls) == 1
    options = runtime.calls[0]["payload"]["options"]
    assert 0 < options["num_predict"] < options["num_ctx"]
    if requested:
        assert options["num_predict"] == requested


@pytest.mark.parametrize("configured", ["fast_code", "heavy_code", "reasoning", "general"])
@pytest.mark.parametrize("task_type", ["code", "review", "reasoning", "general"])
def test_router_uses_a_configured_role_when_preferred_role_is_missing(configured, task_type):
    from local_ai_hub.router import ModelRouter

    router = ModelRouter({"models": {configured: "fixture:local"}})
    for complexity in ("fast", "heavy"):
        route = router.classify("bounded request", task_type=task_type, complexity=complexity)
        assert route["model"] == "fixture:local"
