from __future__ import annotations

import math
from pathlib import Path
import pytest

from local_ai_hub.resilience import CircuitBreakerRegistry
from local_ai_hub.response_budget import _safe_limit, _bounded_string, is_valid_evidence_id


def test_circuit_breaker_edge_cases():
    for kwargs in ({"failure_threshold": float("nan")}, {"cooldown_seconds": float("inf")}, {"probe_timeout_seconds": True}):
        with pytest.raises(ValueError):
            CircuitBreakerRegistry(**kwargs)
    cb = CircuitBreakerRegistry()
    for key in (None, "model\x00bad"):
        with pytest.raises(ValueError):
            cb.allow(key)
        with pytest.raises(ValueError):
            cb.failure(key)
    assert cb.allow("model").allowed is True
    for _ in range(3):
        cb.failure("model")
    assert cb.status()["model"]["open"] is True
    assert cb.allow("model").allowed is False
    cb.success("model")
    assert cb.allow("model").allowed is True


def test_execution_scope_keys_preserve_whitespace_sensitive_identity_hashes():
    import hashlib
    import json

    registry = CircuitBreakerRegistry()
    identity = {
        "provider": "ollama", "model_digest": "a" * 64, "device": "cpu",
        "execution_settings_hash": "b" * 64,
    }
    endpoint = "http://127.0.0.1:11434/api/generate"
    shape = "cpu:2x4"
    admission = registry.allow_execution(identity, endpoint=endpoint, resource_shape=shape)
    backend = {"provider": identity["provider"], "endpoint": endpoint}
    resource = {**backend, **identity, "shape": shape}
    expected = (
        ("backend", "backend:" + hashlib.sha256(json.dumps(backend, sort_keys=True).encode()).hexdigest()),
        ("resource", "resource:" + hashlib.sha256(json.dumps(resource, sort_keys=True).encode()).hexdigest()),
    )
    assert admission.allowed is True
    assert tuple((scope, key) for scope, key, _decision in admission.scopes) == expected


def test_response_budget_safe_limit_and_evidence():
    # Boolean limit must fall back to default, not convert True -> 1
    assert _safe_limit(True, 1200) == 1200
    assert _safe_limit(False, 1200) == 1200

    # _bounded_string with boolean or negative max_chars
    assert _bounded_string("sample text", max_chars=True) == ""  # type: ignore
    assert _bounded_string("sample text", max_chars=-5) == ""

    # is_valid_evidence_id
    assert is_valid_evidence_id("E0123456789abcdef0123") is True
    assert is_valid_evidence_id("E0123456789ABCDEF0123") is True
    assert is_valid_evidence_id(None) is False
    assert is_valid_evidence_id(True) is False
    assert is_valid_evidence_id("E0123") is False
    assert is_valid_evidence_id("E0123456789abcdef0123\x00") is False
    assert is_valid_evidence_id("invalid_id") is False
