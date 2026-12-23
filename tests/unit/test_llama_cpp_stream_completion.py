"""Deferred bundle regressions: memory streams only, no model/server processes."""
import copy
import json
from contextlib import nullcontext
from io import BytesIO

import pytest

from local_ai_hub import llama_cpp as module
from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime


def _call(monkeypatch, events, *, raw=False, requests=None):
    router = module.LlamaCppRouter({"llama_cpp": {"mode": "on", "models": {
        "fake": {"url": "http://127.0.0.1:12438", "served_model": "fake"},
    }}})
    monkeypatch.setattr(router, "ensure_model", lambda *args, **kwargs: True)
    lines = [b"data: " + (event.encode() if isinstance(event, str) else json.dumps(event).encode()) + b"\n\n"
             for event in events]
    def open_response(request, *args, **kwargs):
        if requests is not None:
            requests.append(request)
        return BytesIO(b"".join(lines))

    monkeypatch.setattr(module, "_open_interruptible_response", open_response)
    monkeypatch.setattr(module, "_cancel_response_on_stop", lambda *args, **kwargs: nullcontext())
    chunks, thinking = [], []
    result = router.request_stream("/api/generate", {"model": "fake", "prompt": "x", "raw": raw}, chunks.append,
                                   on_thinking=thinking.append)
    return result, chunks, thinking


def test_raw_completion_uses_unwrapped_prompt_and_stream(monkeypatch):
    requests = []
    result, chunks, _ = _call(monkeypatch, [
        {"choices": [{"text": "value", "finish_reason": None}]},
        {"choices": [{"text": " * value", "finish_reason": "stop"}]}, "[DONE]",
    ], raw=True, requests=requests)
    assert result["done"] and result["response"] == "value * value"
    assert chunks == ["value", " * value"]
    assert requests[0].full_url.endswith("/v1/completions")
    payload = json.loads(requests[0].data)
    assert payload["prompt"] == "x" and "messages" not in payload


def test_raw_completion_rejects_chat_fields():
    with pytest.raises(ValueError):
        module.LlamaCppRouter._openai_payload("/api/generate", {"raw": True, "system": "instruction"}, {})


@pytest.mark.parametrize("events", [[], ["{"], [42], [{"choices": [{"delta": {"content": "partial"}}]}]])
def test_eof_and_malformed_events_never_report_success(monkeypatch, events):
    result, chunks, _thinking = _call(monkeypatch, events)
    assert result["success"] is False and "error" in result
    assert not result.get("done")
    assert result["_lah_partial_response"] == bool(chunks)
    assert result["retryable"] is False


def test_thinking_then_oom_preserves_partial_status_without_replay(monkeypatch):
    result, chunks, thinking = _call(monkeypatch, [
        {"choices": [{"delta": {"reasoning_content": "reason"}}]}, {"error": "SYCL out of memory"},
    ])
    assert result["_lah_partial_response"] and result["success"] is False
    assert thinking == ["reason"] and chunks == []


@pytest.mark.parametrize("marker", ["[DONE]", {"choices": [{"delta": {}, "finish_reason": "stop"}]}])
def test_explicit_completion_marker_accepts_valid_stream(monkeypatch, marker):
    result, chunks, _thinking = _call(monkeypatch, [
        {"choices": [{"delta": {"content": "ok"}}]}, marker,
    ])
    assert result["done"] is True and result["response"] == "ok"
    assert chunks == ["ok"]


def test_preset_retains_configured_context_without_mutating_config(tmp_path):
    config = {"server": {"state_dir": str(tmp_path)}, "llama_cpp": {"models": {
        "fake": {"served_model": "fake", "url": "http://127.0.0.1:12438", "context_length": 8192},
    }}}
    original = copy.deepcopy(config)
    runtime = LlamaCppManagedRuntime(config)
    runtime._write_preset()
    assert "ctx-size = 8192" in (runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
    assert config == original


@pytest.mark.parametrize("cache_type", ["q4_0", "q4_1", "iq4_nl"])
def test_preset_applies_supported_4bit_kv_cache_types(tmp_path, cache_type):
    config = {"server": {"state_dir": str(tmp_path)}, "llama_cpp": {
        "cache_type_k": cache_type, "cache_type_v": cache_type,
        "models": {"fake": {"served_model": "fake", "url": "http://127.0.0.1:12438", "context_length": 8192}},
    }}
    runtime = LlamaCppManagedRuntime(config)

    runtime._write_preset()

    preset = (runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
    assert f"cache-type-k = {cache_type}" in preset
    assert f"cache-type-v = {cache_type}" in preset


def test_preset_keeps_legacy_coder_f16_and_flash_disabled_per_model(tmp_path):
    runtime = LlamaCppManagedRuntime({"server": {"state_dir": str(tmp_path)}, "llama_cpp": {
        "cache_type_k": "q4_0", "cache_type_v": "q4_0", "models": {
            "coder": {"served_model": "coder", "url": "http://127.0.0.1:12438",
                      "cache_type_k": "f16", "cache_type_v": "f16", "flash_attention": "off"},
            "other": {"served_model": "other", "url": "http://127.0.0.1:12438"},
        },
    }})
    runtime._write_preset()
    preset = (runtime.runtime_dir / "hub.models.ini").read_text(encoding="utf-8")
    coder = preset.split("[coder]", 1)[1].split("[other]", 1)[0]
    assert "cache-type-k = f16" in coder and "cache-type-v = f16" in coder
    assert "flash-attn = off" in coder
    assert "flash-attn = off" not in preset.split("[other]", 1)[1]


def test_preset_rejects_disabled_flash_with_quantized_value_cache(tmp_path):
    runtime = LlamaCppManagedRuntime({"server": {"state_dir": str(tmp_path)}, "llama_cpp": {
        "models": {"coder": {"served_model": "coder", "url": "http://127.0.0.1:12438", "flash_attention": "off"}},
    }})
    with pytest.raises(ValueError, match="requires f16 cache_type_v"):
        runtime._write_preset()

@pytest.mark.parametrize("option", ["cache_type_k", "cache_type_v"])
def test_preset_rejects_unknown_kv_cache_type_without_overwriting(tmp_path, option):
    runtime = LlamaCppManagedRuntime({"server": {"state_dir": str(tmp_path)}, "llama_cpp": {
        option: "q9_0", "models": {"fake": {"served_model": "fake", "url": "http://127.0.0.1:12438"}},
    }})
    runtime.runtime_dir.mkdir(parents=True)
    preset = runtime.runtime_dir / "hub.models.ini"
    preset.write_text("existing", encoding="utf-8")

    with pytest.raises(ValueError):
        runtime._write_preset()

    assert preset.read_text(encoding="utf-8") == "existing"


@pytest.mark.parametrize("context", [-1, True, "invalid", float("inf"), 8192.5])
def test_invalid_preset_context_never_overwrites_existing_preset(tmp_path, context):
    runtime = LlamaCppManagedRuntime({"server": {"state_dir": str(tmp_path)}, "llama_cpp": {"models": {
        "fake": {"served_model": "fake", "url": "http://127.0.0.1:12438", "context_length": context},
    }}})
    runtime.runtime_dir.mkdir(parents=True)
    preset = runtime.runtime_dir / "hub.models.ini"
    preset.write_text("existing", encoding="utf-8")
    with pytest.raises(ValueError):
        runtime._write_preset()
    assert preset.read_text(encoding="utf-8") == "existing"
