from __future__ import annotations

import inspect
import json
import threading
from types import SimpleNamespace

import pytest


pytestmark = pytest.mark.usefixtures("configured_mcp_text_route")

from local_ai_hub.service_code_assist import complete_code
from local_ai_hub.services import LocalAIServices


def service(generate):
    return SimpleNamespace(config={"_execution_manifest": {}, "models": {"fast_code": "qwen2.5-coder:3b"}},
        _generate=generate, runtime=SimpleNamespace(request=lambda *_a, **_k: pytest.fail("raw backend bypass")))


def test_installed_completion_uses_shared_owner_with_exact_full_raw_fim_prompt():
    calls = []
    prefix, suffix = "x" * 3500, "y" * 1800

    def generate(*args, **kwargs):
        # Bind to the production signature so a mocked service cannot hide a
        # stale or misspelled keyword at this boundary.
        inspect.signature(LocalAIServices._generate).bind(None, *args, **kwargs)
        calls.append((args, kwargs))
        return {"success": True, "model": "qualified-fim", "text": "\n    return 42\n", "cache_hit": True}

    result = complete_code(service(generate), {"prefix": prefix, "suffix": suffix, "max_tokens": 8})
    assert result["success"] is True and result["completion"] == "\n    return 42\n"
    assert result["validated"] is False and result["cache_hit"] is True
    assert len(calls) == 1
    args, kwargs = calls[0]
    assert args[1] == f"<|fim_prefix|>{prefix}<|fim_suffix|>{suffix}<|fim_middle|>"
    assert args[3] == 8 and kwargs["raw"] is True and kwargs["allow_model_fallback"] is False
    assert kwargs["route"]["prompt_contract"] == "qwen-fim-v1"
    assert kwargs["stop"] == ["<|fim_prefix|>", "<|fim_suffix|>", "<|fim_middle|>", "<|endoftext|>", "<|file_separator|>"]


def test_installed_completion_preserves_unknown_owner_after_caller_cancellation():
    cancel = threading.Event()
    unknown = {"success": False, "outcome_unknown": True, "cleanup_unconfirmed": True,
               "job_id": "running-fim", "terminal": False, "retryable": False, "error_code": "running"}

    def generate(*_args, **_kwargs):
        cancel.set()
        return dict(unknown)

    result = complete_code(service(generate), {"prefix": "def x():"}, cancel_event=cancel)
    assert all(result[key] == value for key, value in unknown.items())
    assert "completion" not in result


@pytest.mark.parametrize("value", [True, 0, -1, 257, "80", float("nan")])
def test_installed_completion_rejects_invalid_token_envelope_before_generation(value):
    result = complete_code(service(lambda *_a, **_k: pytest.fail("invalid envelope reached generation")),
                           {"prefix": "def x():", "max_tokens": value})
    assert result["error_code"] == "invalid_request"


def test_installed_completion_runs_without_offline_qualification(tmp_path):
    from test_generation_execution_policy import MODEL, _service

    hub, runtime, _scheduler = _service(tmp_path)
    result = hub.complete_code({"prefix": "def x():"})
    assert result["success"] is True, result
    assert result["validated"] is False
    assert len(runtime.calls) == 1
    assert runtime.calls[0]["payload"]["model"] == MODEL


def test_installed_scaffold_runs_without_offline_qualification(tmp_path):
    from test_generation_execution_policy import _service

    hub, runtime, _scheduler = _service(tmp_path)
    runtime.behavior = lambda **_kwargs: {
        "response": "def generated():\n    return 42\n", "done": True,
        "done_reason": "stop", "prompt_eval_count": 30, "eval_count": 8,
        "_lah_provider": "ollama",
    }
    result = hub.task_scaffold({"prompt": "Create a function that returns 42.", "max_tokens": 32})

    assert result["success"] is True, result
    assert result["validated"] is True
    assert result["validation"] == {"kind": "syntax", "language": "python", "passed": True}
    assert result["code"] == "def generated():\n    return 42"
    assert len(runtime.calls) == 1


def test_completion_keeps_raw_payload_and_does_not_depend_on_qualification_receipt(tmp_path):
    from test_generation_execution_policy import MODEL, _service
    hub, runtime, _scheduler = _service(tmp_path)
    prefix = "def x():\n"
    prompt = f"<|fim_prefix|>{prefix}<|fim_suffix|><|fim_middle|>"
    stop = ["<|fim_prefix|>", "<|fim_suffix|>", "<|fim_middle|>", "<|endoftext|>", "<|file_separator|>"]
    path = tmp_path / "model-capability-evidence.json"
    assert not path.exists()
    runtime.behavior = lambda **_kw: {"response": "    return 42\n", "done": True, "done_reason": "stop",
        "prompt_eval_count": 30, "eval_count": 5, "_lah_provider": "ollama"}
    args = {"prefix": prefix, "max_tokens": 8, "model": "qwen2.5-coder:3b"}
    first = hub.complete_code(args)
    assert first["success"] is True, first
    assert first["completion"] == "    return 42\n"
    actual = runtime.calls[0]["payload"]
    assert actual["raw"] is True and actual["options"]["stop"] == stop
    assert actual["options"]["num_predict"] == 8 and actual["prompt"] == prompt
    assert "execution_budget" not in first
    second = hub.complete_code(args)
    assert second["success"] is True and second["cache_hit"] is True and len(runtime.calls) == 1
    assert not path.exists()
    after_evidence_removal = hub.complete_code(args)
    assert after_evidence_removal["success"] is True and after_evidence_removal["cache_hit"] is True
    assert len(runtime.calls) == 1


def test_chat_completion_preserves_insertion_and_explicit_model(tmp_path):
    from test_generation_execution_policy import _service
    hub, runtime, _scheduler = _service(tmp_path)
    runtime.behavior = lambda **_kw: {"response": "    return 42\n", "done": True,
        "done_reason": "stop", "prompt_eval_count": 30, "eval_count": 5, "_lah_provider": "ollama"}
    result = hub.complete_code({"prefix": "def x():\n", "suffix": "# end", "max_tokens": 8,
                                "model": "fixture-chat:3b"})
    assert result["success"] is True, result
    assert result["completion"] == "    return 42\n"
    payload = runtime.calls[0]["payload"]
    assert payload["model"] == "fixture-chat:3b"
    assert not payload.get("raw")
    assert "<|fim_" not in payload["prompt"]
    assert json.loads(payload["prompt"]) == {"prefix": "def x():\n", "suffix": "# end"}


@pytest.mark.parametrize("model", ["", " model", 42, "a" + chr(0) + "b"])
def test_completion_rejects_invalid_model_before_dispatch(model):
    result = complete_code(service(lambda *_a, **_kw: pytest.fail("unexpected dispatch")),
                           {"prefix": "x", "model": model})
    assert result["error_code"] == "invalid_model"


def test_mcp_completion_forwards_explicit_model(mcp_diagnostics_enabled):
    import asyncio
    from unittest.mock import patch
    from local_ai_hub import mcp_server
    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value={"success": True, "completion": "    return 42\n"}) as post:
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "complete_code", "prompt": "def x():\n", "candidate": "# end", "model": "fixture-chat:3b",
        }))
    assert result[1]["success"] is True
    assert result[1]["completion"] == "    return 42\n"
    call = next(call for call in post.call_args_list if call.args[0] == "/api/complete")
    assert call.args[1]["model"] == "fixture-chat:3b"


@pytest.mark.parametrize("budget", [128, 512, 1024, 8192])
def test_mcp_completion_does_not_present_clipped_code_as_complete(mcp_diagnostics_enabled, budget):
    import asyncio
    from unittest.mock import patch
    from local_ai_hub import mcp_server
    completion = "".join(f"    value_{i} = {i}\n" for i in range(100))
    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value={"success": True, "completion": completion}):
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "complete_code", "prompt": "def x():\n", "max_response_tokens": budget,
        }))[1]
    if result.get("completion") == completion:
        assert result["success"] is True
    else:
        assert result["success"] is False, result
        assert result["error_code"] == "response_budget_exceeded"
        assert "completed" in result["error"]
        assert "completion" not in result
    if budget == 8192:
        assert result.get("completion") == completion


@pytest.mark.parametrize("budget", [128, 8192])
def test_mcp_generated_tests_do_not_present_clipped_code_as_complete(mcp_diagnostics_enabled, budget, tmp_path):
    import asyncio
    from unittest.mock import patch
    from local_ai_hub import mcp_server

    code = "".join(f"def test_case_{i}():\n    assert {i} == {i}\n" for i in range(100))
    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value={
        "success": True, "test_code": code, "framework": "pytest",
    }):
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "generate_tests", "root": str(tmp_path), "path": "example.py",
            "max_response_tokens": budget,
        }))[1]
    if budget == 8192:
        assert result["success"] is True, result
        assert result["test_code"] == code
    elif result.get("test_code") == code:
        assert result["success"] is True
    else:
        assert result["success"] is False, result
        assert result["error_code"] == "response_budget_exceeded"
        assert "test_code" not in result


@pytest.mark.parametrize("budget", [128, 8192])
def test_mcp_diff_generated_tests_preserve_exact_code(mcp_diagnostics_enabled, budget, tmp_path):
    import asyncio
    from unittest.mock import patch
    from local_ai_hub import mcp_server

    code = "".join(f"def test_case_{i}():\n    assert {i} == {i}\n" for i in range(100))
    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value={
        "success": True, "test_skeleton": code, "complete": True,
    }):
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "generate_tests_for_diff", "root": str(tmp_path),
            "diff": "--- a/a.py\n+++ b/a.py\n", "max_response_tokens": budget,
        }))[1]
    if budget == 8192:
        assert result["success"] is True, result
        assert result["test_skeleton"] == code
    elif result.get("test_skeleton") == code:
        assert result["success"] is True
    else:
        assert result["success"] is False, result
        assert result["error_code"] == "response_budget_exceeded"
        assert "test_skeleton" not in result


@pytest.mark.parametrize("budget", [128, 8192])
def test_mcp_mock_and_fixture_preserve_exact_code(mcp_diagnostics_enabled, budget, tmp_path):
    import asyncio
    from unittest.mock import patch
    from local_ai_hub import mcp_server

    mock_code = "".join(f"mock_{i} = {i}\n" for i in range(150))
    fixture_code = "".join(f"fixture_{i} = {i}\n" for i in range(150))
    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value={
        "success": True, "mock_code": mock_code, "fixture_code": fixture_code,
        "kind": "class", "language": "python", "methods": ["get"],
    }):
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "generate_mocks", "root": str(tmp_path), "path": "example.py",
            "query": "Service", "max_response_tokens": budget,
        }))[1]
    if result.get("success") is True:
        assert result["mock_code"] == mock_code
        assert result["fixture_code"] == fixture_code
    else:
        assert budget != 8192
        assert result["error_code"] == "response_budget_exceeded"
        assert "mock_code" not in result and "fixture_code" not in result
    if budget == 8192:
        assert result["success"] is True, result


def test_mcp_mixed_diff_tests_preserve_format_and_code(mcp_diagnostics_enabled, tmp_path):
    import asyncio
    from unittest.mock import patch
    from local_ai_hub import mcp_server

    fence = chr(96) * 3
    code = (f"{fence}python\ndef test_a(): assert True\n{fence}\n"
            f"{fence}javascript\ntest('a', () => {{}})\n{fence}")
    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value={
        "success": True, "test_skeleton": code, "test_code_format": "fenced_multiple_languages",
        "complete": True,
    }):
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "generate_tests_for_diff", "root": str(tmp_path),
            "diff": "--- a/a.py\n+++ b/a.py\n", "max_response_tokens": 8192,
        }))[1]
    assert result["success"] is True, result
    assert result["test_skeleton"] == code
    assert result["test_code_format"] == "fenced_multiple_languages"
