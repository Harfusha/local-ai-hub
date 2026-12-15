from __future__ import annotations

import time
from types import SimpleNamespace

from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope
from local_ai_hub.services import ServiceRepositoryMixin


def test_openvino_embedding_cannot_return_success_after_request_deadline():
    from local_ai_hub.service_repository import _EMBEDDING_LOAD_CAPACITY

    def encode(*_args, **_kwargs):
        time.sleep(0.08)
        return {"success": True, "embeddings": [[1.0]]}

    service = object.__new__(ServiceRepositoryMixin)
    service.embeddings = SimpleNamespace(encode=encode)

    with deadline_scope(MonotonicDeadline(0.03)):
        result = service._encode_openvino_bounded(
            ["text"], model="embed", query=False, priority=3, wait_timeout=2.0,
        )

    assert result["success"] is False
    assert result["error_code"] == "embedding_warming"
    assert result["timed_out"] is True
    assert result["outcome_unknown"] is True
    assert "embeddings" not in result
    assert _EMBEDDING_LOAD_CAPACITY.acquire(timeout=2)
    _EMBEDDING_LOAD_CAPACITY.release()


def test_configured_embedding_route_uses_live_encoder_without_evaluation_receipt(tmp_path):
    calls = []

    def encode(texts, **kwargs):
        calls.append((texts, kwargs))
        return {
            "success": True, "model": "owner/bge", "backend": "sentence-transformers",
            "device": "cpu", "model_revision": "7bdcdf89c776fadc557b189c42b754d89d7832d1",
            "embeddings": [[1.0, 0.0] for _ in texts],
        }

    service = object.__new__(ServiceRepositoryMixin)
    service.config = {
        "server": {"state_dir": str(tmp_path)},
        "features": {"rag": True, "local_models": True},
        "models": {"embedding": "owner/bge", "embedding_backend": "auto", "embedding_device": "cpu"},
    }
    service.embeddings = SimpleNamespace(encode=encode)

    result = service.embed(["text"], query=False, _embedding_operation="document", language="en")

    assert result["success"] is True, result
    assert calls == [(["text"], {"query": False, "priority": 3})]
