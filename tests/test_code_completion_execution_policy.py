from __future__ import annotations

import inspect
import json
import threading
from types import SimpleNamespace

import pytest

from local_ai_hub.service_code_assist import complete_code
from local_ai_hub.services import LocalAIServices


def service(generate):
    return SimpleNamespace(config={"_execution_manifest": {}, "models": {"fast_code": "qualified-fim"}},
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
    assert result["validated"] is False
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
    args = {"prefix": prefix, "max_tokens": 8}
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
