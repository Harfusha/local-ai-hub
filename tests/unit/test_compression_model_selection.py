from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from local_ai_hub.service_code_assist import compress


def services():
    return SimpleNamespace(
        config={"models": {"general": "general-local", "fast_code": "fast-local"}},
        deterministic=SimpleNamespace(compress_text=Mock(return_value={
            "success": True, "confidence": 1.0, "text": "deterministic",
        })),
        _generate=Mock(return_value={"success": True, "text": "model summary"}),
        laya_advisory_available=lambda: False,
        artifacts=SimpleNamespace(compact=lambda value, **kwargs: value),
    )


def test_default_compression_uses_deterministic_path():
    hub = services()
    result = compress(hub, {"text": "A short log."})
    assert result["text"] == "deterministic"
    hub._generate.assert_not_called()


@pytest.mark.parametrize("selection", [{"model": "fast-local"}, {"model_role": "fast_code"}])
def test_explicit_compression_model_is_not_bypassed(selection):
    hub = services()
    result = compress(hub, {"text": "A short narrative.", **selection})
    assert result["success"] is True
    assert result["text"] == "model summary"
    assert hub._generate.call_args.args[0] == "fast-local"
    hub.deterministic.compress_text.assert_not_called()


@pytest.mark.parametrize("selection", [{"model": "unknown"}, {"model_role": "unknown"},
                                      {"model": "fast-local", "model_role": "fast_code"}])
def test_invalid_compression_selection_is_rejected_before_work(selection):
    hub = services()
    result = compress(hub, {"text": "A short log.", **selection})
    assert result["success"] is False
    hub.deterministic.compress_text.assert_not_called()
    hub._generate.assert_not_called()


@pytest.mark.parametrize("flags", [
    {"complete": False}, {"final_response_produced": False},
    {"final_response_status": "truncated"}, {"stop_reason": "length"},
    {"_lah_repetition_loop_detected": True}, {"text": ""},
])
def test_compression_does_not_promote_incomplete_model_output(flags):
    hub = services()
    hub._generate.return_value = {"success": True, "text": "partial", **flags}
    result = compress(hub, {"text": "A short narrative.", "model": "fast-local"})
    assert result["success"] is False
    assert result["retryable"] is False
    assert hub._generate.call_count == 1


def test_custom_compression_instruction_reaches_model():
    hub = services()
    result = compress(hub, {"text": "A short log.", "instruction": "Keep only error codes."})
    assert result["text"] == "model summary"
    hub.deterministic.compress_text.assert_not_called()
    assert "Keep only error codes." in hub._generate.call_args.args[1]


def test_mcp_compression_forwards_explicit_model(mcp_diagnostics_enabled, configured_mcp_text_route):
    import asyncio
    from local_ai_hub import mcp_server
    from unittest.mock import patch

    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value={"success": True, "text": "summary"}) as post:
        asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "compress", "text": "A short log.", "model": "fast-local",
        }))
    call = next(call for call in post.call_args_list if call.args[0] == "/api/compress")
    assert call.args[1]["model"] == "fast-local"


def test_mcp_compression_preserves_default_and_custom_instruction(mcp_diagnostics_enabled, configured_mcp_text_route):
    import asyncio
    from local_ai_hub import mcp_server
    from unittest.mock import patch

    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value={"success": True, "text": "summary"}) as post:
        for task in ("", "Keep only error codes."):
            asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
                "action": "compress", "text": "A short log.", "task": task,
            }))
    payloads = [call.args[1] for call in post.call_args_list if call.args[0] == "/api/compress"]
    assert len(payloads) == 2
    assert "instruction" not in payloads[0]
    assert payloads[1]["instruction"] == "Keep only error codes."


@pytest.mark.parametrize("budget", [128, 8192])
def test_mcp_compression_preserves_result_or_reports_budget(mcp_diagnostics_enabled, configured_mcp_text_route, budget):
    import asyncio
    from local_ai_hub import mcp_server
    from unittest.mock import patch

    summary = "".join(f"Decision {i}: preserve identifier and error.\n" for i in range(120))
    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value={"success": True, "text": summary}):
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "compress", "text": "Source text.", "max_response_tokens": budget,
        }))[1]
    if result.get("success") is True:
        assert result["text"] == summary
    else:
        assert budget != 8192
        assert (result.get("error_code") == "response_budget_exceeded"
                or result.get("error") == "max_response_tokens too small"), result
    if budget == 8192:
        assert result["success"] is True, result


def test_mcp_submit_preserves_explicit_model(mcp_diagnostics_enabled, configured_mcp_text_route):
    import asyncio
    from local_ai_hub import mcp_server
    from unittest.mock import patch

    with patch.object(mcp_server.FEATURES, "async_jobs", True), patch(
        "local_ai_hub.mcp_server.CLIENT.post", return_value={"success": True, "job_id": "job_test", "state": "queued"}
    ) as post:
        response = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "submit", "job_action": "reason", "task": "Explain", "model": "fast-local",
        }))
    calls = [call.args[1] for call in post.call_args_list if call.args[0] == "/api/async-jobs"]
    assert calls, response[1].get("error")
    assert calls[0]["model"] == "fast-local"


def test_async_compression_uses_default_instruction_when_absent():
    from local_ai_hub.app_runtime import AppRuntimeMixin

    runtime = SimpleNamespace(config={}, services=SimpleNamespace(compress=Mock(return_value={"success": True})))
    AppRuntimeMixin._execute_async_task_admitted(runtime, "compress", {"context": "log", "model": "fast-local"})
    payload = runtime.services.compress.call_args.args[0]
    assert payload["model"] == "fast-local"
    assert "instruction" not in payload


@pytest.mark.parametrize("requested,expected", [(None, 650), (0, 650), (1024, 1024)])
def test_async_compression_preserves_default_and_explicit_target(requested, expected):
    from local_ai_hub.app_runtime import AppRuntimeMixin

    runtime = SimpleNamespace(config={}, services=SimpleNamespace(compress=Mock(return_value={"success": True})))
    AppRuntimeMixin._execute_async_task_admitted(
        runtime, "compress", {"context": "log", "max_tokens": requested})
    assert runtime.services.compress.call_args.args[0]["target_tokens"] == expected


@pytest.mark.parametrize("action", ["route", "compress"])
def test_async_text_operations_do_not_compile_task_context(action):
    from local_ai_hub.app_runtime import AppRuntimeMixin

    operation = Mock(return_value={"success": True})
    runtime = SimpleNamespace(config={}, services=SimpleNamespace(compress=operation, route_context=operation))
    AppRuntimeMixin._execute_async_task_admitted(
        runtime, action, {"task_id": "task-1", "task": "needle", "context": "source text"})
    payload = operation.call_args.args[0]
    assert payload["text"] == "source text"
    assert payload["task_id"] == "task-1"
    assert "task_context_id" not in payload
