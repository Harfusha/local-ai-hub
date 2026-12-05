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


def test_installed_completion_without_qualification_does_not_start_backend(tmp_path):
    from test_generation_execution_policy import _service

    hub, runtime, _scheduler = _service(tmp_path)
    result = hub.complete_code({"prefix": "def x():"})
    assert result["error_code"] == "model_task_not_qualified"
    assert runtime.calls == []


def test_qualified_completion_keeps_raw_payload_and_reuses_only_current_receipt(tmp_path):
    from test_generation_execution_policy import MODEL, _service
    from capability_evidence_support import sync_host_result_task_identity
    from local_ai_hub.budget import estimate_tokens
    from local_ai_hub.model_capability_matrix import execution_settings_identity

    hub, runtime, _scheduler = _service(tmp_path)
    prefix = "def x():\n"
    prompt = f"<|fim_prefix|>{prefix}<|fim_suffix|><|fim_middle|>"
    stop = ["<|fim_prefix|>", "<|fim_suffix|>", "<|fim_middle|>", "<|endoftext|>", "<|file_separator|>"]
    payload, _ = hub.model_policy.apply_payload(MODEL, {"model": MODEL, "prompt": prompt, "system": "",
        "stream": False, "keep_alive": "-1", "raw": True, "think": False,
        "options": {"num_predict": 8, "temperature": 0.0, "stop": stop, "num_gpu": 0, "num_thread": 1}},
        role="complete_code", input_tokens=estimate_tokens(prompt), output_tokens=8,
        background=False, preserve_explicit_think=True)
    path = tmp_path / "model-capability-evidence.json"
    records = json.loads(path.read_text())
    for group in ("installed", "qualifications", "host_results"):
        records[group][0].update(prompt_contract="qwen-fim-v1", execution_settings_hash=execution_settings_identity(payload))
    records["qualifications"][0].update(task_kind="code_generation", purpose="complete_code", domain="code")
    sync_host_result_task_identity(records)
    path.write_text(json.dumps(records))
    runtime.identity = records["installed"][0]
    runtime.behavior = lambda **_kw: {"response": "    return 42\n", "done": True, "done_reason": "stop",
        "prompt_eval_count": 30, "eval_count": 5, "_lah_provider": "ollama"}
    args = {"prefix": prefix, "max_tokens": 8}
    first = hub.complete_code(args)
    assert first["success"] is True, first
    assert first["completion"] == "    return 42\n"
    actual = runtime.calls[0]["payload"]
    assert actual["raw"] is True and actual["options"]["stop"] == stop
    assert actual["options"]["num_predict"] == 8 and actual["prompt"] == prompt
    assert first["execution_budget"]["usage"]["model_calls"] == 1
    second = hub.complete_code(args)
    assert second["success"] is True and second["cache_hit"] is True and len(runtime.calls) == 1
    path.write_text("{}")
    rejected = hub.complete_code(args)
    assert rejected["error_code"] == "model_task_not_qualified" and len(runtime.calls) == 1
