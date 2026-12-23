from __future__ import annotations

import pytest

from local_ai_hub.ollama import OllamaRuntime


@pytest.mark.parametrize("placement,expected", [
    ({"models": []}, None),
    ({"error": "unavailable"}, None),
    ({"models": [{"name": "small", "digest": "a" * 64, "size": 100, "size_vram": 100,
                   "context_length": 4096}]}, "gpu"),
    ({"models": [{"name": "small", "digest": "a" * 64, "size": 100, "size_vram": 50,
                   "context_length": 4096}]}, ""),
    ({"models": [{"name": "small", "digest": "a" * 64, "size": 100, "size_vram": 0,
                   "context_length": 4096}]}, "cpu"),
    ({"models": [{"name": "small", "digest": "a" * 64, "size": 100, "size_vram": False,
                   "context_length": 4096}]}, ""),
])
def test_cpu_request_intent_cannot_replace_observed_backend_placement(placement, expected):
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}, "_hardware": {"gpus": [{"name": "observed-gpu"}]}}
    runtime.model_digest = lambda _: "a" * 64
    responses = {"/api/show": {"template": "actual template", "model_info": {},
                              "details": {"quantization_level": "Q4_K_M"}},
                 "/api/version": {"version": "test-runtime"}, "/api/ps": placement}
    runtime._request_json_interruptible = (
        lambda endpoint, payload, *, timeout, should_stop, deadline: responses[endpoint]
    )
    actual = runtime.execution_identity("small", provider="ollama", payload={"options": {"num_gpu": 0}})
    if expected is None:
        assert actual is None
    else:
        assert actual is not None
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
    runtime._request_json_interruptible = (
        lambda endpoint, payload, *, timeout, should_stop, deadline: responses[endpoint]
    )
    assert runtime.execution_identity("small", provider="ollama", payload={"options": {"num_gpu": 0, "num_ctx": 4096}}) is None


def test_execution_identity_rebinds_residency_to_same_digest_alias():
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}, "_hardware": {"gpus": [{"name": "observed-gpu"}]}}
    runtime.model_digest = lambda model: "a" * 64 if model == "requested-alias:latest" else None
    responses = {
        "/api/show": {"template": "actual template", "model_info": {},
                      "details": {"quantization_level": "Q4_K_M"}},
        "/api/version": {"version": "test-runtime"},
        "/api/ps": {"models": [{"name": "warm-alias:latest", "digest": "sha256:" + "a" * 64,
                                  "size": 100, "size_vram": 100, "context_length": 4096}]},
    }
    runtime._request_json_interruptible = (
        lambda endpoint, payload, *, timeout, should_stop, deadline: responses[endpoint]
    )

    actual = runtime.execution_identity(
        "requested-alias:latest", provider="ollama", payload={"options": {"num_ctx": 4096}},
    )

    assert actual is not None
    assert actual["model_digest"] == "a" * 64
    assert actual["device_kind"] == "gpu"


def test_execution_identity_uses_exact_resident_alias_digest_and_context():
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}, "_hardware": {"gpus": [{"name": "observed-gpu"}]}}
    runtime.model_digest = lambda _: "a" * 64
    responses = {
        "/api/show": {"template": "actual template", "model_info": {},
                      "details": {"quantization_level": "Q4_K_M"}},
        "/api/version": {"version": "test-runtime"},
        "/api/ps": {"models": [{"name": "requested-alias:latest", "digest": "sha256:" + "a" * 64,
                                  "size": 100, "size_vram": 100, "context_length": 4096}]},
    }
    runtime._request_json_interruptible = (
        lambda endpoint, payload, *, timeout, should_stop, deadline: responses[endpoint]
    )

    actual = runtime.execution_identity(
        "requested-alias:latest", provider="ollama", payload={"options": {"num_ctx": 4096}},
    )

    assert actual is not None
    assert actual["model_digest"] == "a" * 64
    assert actual["device_kind"] == "gpu"


def test_execution_identity_rejects_resident_alias_with_stale_digest():
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}}
    runtime.model_digest = lambda _model: "a" * 64
    responses = {
        "/api/show": {"template": "actual template", "model_info": {},
                      "details": {"quantization_level": "Q4_K_M"}},
        "/api/version": {"version": "test-runtime"},
        "/api/ps": {"models": [{"name": "warm-alias:latest", "digest": "b" * 64,
                                  "size": 100, "size_vram": 0, "context_length": 4096}]},
    }
    runtime._request_json_interruptible = (
        lambda endpoint, payload, *, timeout, should_stop, deadline: responses[endpoint]
    )

    assert runtime.execution_identity(
        "requested-alias:latest", provider="ollama", payload={"options": {"num_ctx": 4096}},
    ) is None
