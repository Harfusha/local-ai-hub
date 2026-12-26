from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from local_ai_hub.service_delegation import ServiceDelegationMixin


@pytest.mark.parametrize("flag", [
    {"partial": True}, {"outcome_unknown": True}, {"in_progress": True},
    {"output_truncated": True}, {"stop_reason": "length"}, {"cancelled": True},
    {"cleanup_unconfirmed": True}, {"final_response_produced": False},
])
def test_scaffold_never_promotes_incomplete_generation(flag):
    calls = []

    def generate(*args, **kwargs):
        calls.append((args, kwargs))
        return {"success": True, "text": "def x(): pass", **flag}

    service = SimpleNamespace(config={"models": {"fast_code": "default"}}, _generate=generate)
    result = ServiceDelegationMixin.task_scaffold(service, {"prompt": "make x", "model": "chosen"})
    assert result["success"] is False
    assert result["code"] == ""
    assert all(result[key] == value for key, value in flag.items())
    assert calls[0][0][0] == "chosen"
    assert calls[0][1]["allow_model_fallback"] is False
    assert calls[0][1]["route"]["model_override"] is True
    assert calls[0][1]["route"]["model"] == "chosen"


@pytest.mark.parametrize("args", [
    {"max_tokens": 0}, {"max_tokens": True}, {"max_tokens": "32"},
    {"model": ""}, {"model": " bad"}, {"model": 42},
])
def test_scaffold_rejects_invalid_input_without_generation(args):
    def unexpected(*_args, **_kwargs):
        pytest.fail("unexpected generation")

    service = SimpleNamespace(config={}, _generate=unexpected)
    result = ServiceDelegationMixin.task_scaffold(service, {"prompt": "make x", **args})
    assert result["success"] is False
    assert result["operation_not_started"] is True


@pytest.mark.parametrize(("action", "field"), [
    ("scaffold", "code"), ("speculative_draft", "draft"),
])
@pytest.mark.usefixtures("configured_mcp_text_route")
def test_mcp_code_products_are_exact_or_explicitly_unavailable(mcp_diagnostics_enabled, action, field):
    from local_ai_hub import mcp_server
    code = "".join(f"    value_{i} = {i}\n" for i in range(100))
    for budget in (128, 512, 1024, 8192):
        with patch("local_ai_hub.mcp_server.CLIENT.post", return_value={"success": True, field: code}):
            result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
                "action": action, "prompt" if action == "scaffold" else "task": "make x",
                "max_response_tokens": budget,
            }))[1]
        if result.get(field) == code:
            assert result["success"] is True
        else:
            assert result["success"] is False, result
            assert result["error_code"] == "response_budget_exceeded"
        if budget == 8192:
            assert result.get(field) == code


def _scaffold_result(code: str, language: str = "python"):
    service = SimpleNamespace(
        config={"models": {"fast_code": "qwen2.5-coder:3b"}},
        _generate=lambda *_args, **_kwargs: {
            "success": True, "complete": True, "text": code, "model": "qwen2.5-coder:3b",
        },
    )
    return ServiceDelegationMixin.task_scaffold(
        service, {"prompt": "Create a small add function", "language": language},
    )


def test_scaffold_rejects_syntax_invalid_python_as_failed_and_withholds_code():
    result = _scaffold_result("def adds(a(a: int), b (int)) -> int:\n    return a + b")

    assert result["success"] is False
    assert result["code"] == ""
    assert result["error_code"] == "generated_code_invalid"
    assert result["validated"] is False
    assert result["validation"]["passed"] is False


def test_scaffold_marks_python_syntax_validation_without_claiming_semantic_proof():
    result = _scaffold_result("def add(a: int, b: int) -> int:\n    return a + b")

    assert result["success"] is True
    assert result["validated"] is True
    assert result["validation"] == {"kind": "syntax", "language": "python", "passed": True}


def test_scaffold_reports_unsupported_language_validation_explicitly():
    result = _scaffold_result("function add(a, b) { return a + b; }", "javascript")

    assert result["success"] is True
    assert result["validated"] is False
    assert result["validation"] == {"kind": "syntax", "language": "javascript", "passed": None}
