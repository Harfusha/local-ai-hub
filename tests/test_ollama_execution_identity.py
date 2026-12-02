from __future__ import annotations

import pytest

from local_ai_hub.ollama import OllamaRuntime


@pytest.mark.parametrize("placement,expected", [
    ({"models": []}, ""),
    ({"error": "unavailable"}, ""),
    ({"models": [{"name": "small", "size": 100, "size_vram": 100}]}, "gpu"),
    ({"models": [{"name": "small", "size": 100, "size_vram": 50}]}, ""),
    ({"models": [{"name": "small", "size": 100, "size_vram": 0}]}, "cpu"),
    ({"models": [{"name": "small", "size": 100, "size_vram": False}]}, ""),
])
def test_cpu_request_intent_cannot_replace_observed_backend_placement(placement, expected):
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}, "_hardware": {"gpus": [{"name": "observed-gpu"}]}}
    runtime.model_digest = lambda _: "a" * 64
    responses = {"/api/show": {"template": "actual template", "model_info": {},
                              "details": {"quantization_level": "Q4_K_M"}},
                 "/api/version": {"version": "test-runtime"}, "/api/ps": placement}
    runtime._request_json_interruptible = lambda endpoint, *_args, **_kwargs: responses[endpoint]
    actual = runtime.execution_identity("small", provider="ollama", payload={"options": {"num_gpu": 0}})
    assert actual["device_kind"] == expected


@pytest.mark.parametrize("actual_context", [None, 2048, 8192, True])
def test_final_context_must_match_the_prepared_allocation(actual_context):
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}}
    runtime.model_digest = lambda _: "a" * 64
    responses = {"/api/show": {"template": "actual template", "model_info": {},
                              "details": {"quantization_level": "Q4_K_M"}},
                 "/api/version": {"version": "test-runtime"},
                 "/api/ps": {"models": [{"name": "small", "size": 100, "size_vram": 0,
                                         "context_length": actual_context}]}}
    runtime._request_json_interruptible = lambda endpoint, *_args, **_kwargs: responses[endpoint]
    assert runtime.execution_identity("small", provider="ollama", payload={"options": {"num_gpu": 0, "num_ctx": 4096}}) is None
