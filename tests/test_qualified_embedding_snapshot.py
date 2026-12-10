from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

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


def test_retrieval_route_waits_for_embedding_execution_evidence(tmp_path, monkeypatch):
    route = {
        "model": "owner/bge", "model_digest": "a" * 64, "language": "en",
        "backend": "sentence-transformers", "device": "cpu", "runtime_fingerprint": "b" * 64,
    }
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda *_args, **_kwargs: route,
    )
    service = object.__new__(ServiceRepositoryMixin)
    service.config = {
        "_capability_evidence_path": str(tmp_path / "model-capability-evidence.json"),
        "server": {"state_dir": str(tmp_path)},
        "models": {"embedding": route["model"], "embedding_backend": route["backend"]},
    }
    service.embeddings = SimpleNamespace(runtime_fingerprint=lambda *_args: route["runtime_fingerprint"])

    result = service.embed(["text"], query=False, _embedding_operation="document", language="en")

    assert result["success"] is False
    assert result["dependency_wait"] == "embedding_execution_qualification"
    assert result["request_not_sent"] is True


@pytest.mark.parametrize("runtime_matches", [True, False])
@pytest.mark.parametrize(("backend", "device"), [("sentence-transformers", "cuda"), ("openvino", "NPU")])
def test_auto_embedding_passes_only_the_admitted_runtime_to_the_loader(monkeypatch, runtime_matches, backend, device):
    route = {
        "model": "owner/bge", "model_digest": "a" * 64,
        "backend": backend, "device": device,
        "runtime_fingerprint": "b" * 64, "language": "cs",
    }
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda *_args, **_kwargs: route,
    )
    calls = []

    def encode(texts, **kwargs):
        calls.append((texts, kwargs))
        return {**route, "success": True, "embeddings": [[1.0]]}

    service = object.__new__(ServiceRepositoryMixin)
    service.config = {"models": {"embedding": "owner/bge", "embedding_backend": "auto"}}
    service.embeddings = SimpleNamespace(
        encode_qualified=encode,
        runtime_fingerprint=lambda *_args: ("b" if runtime_matches else "c") * 64,
    )

    result = service.embed(["text"], _embedding_operation="document", language="cs")
    if not runtime_matches:
        assert result["error_code"] == "embedding_runtime_fingerprint_mismatch"
        assert result["request_not_sent"] is True
        assert not calls
        return
    assert result["success"] is True, result
    assert calls[0][1]["expected_backend"] == backend
    assert calls[0][1]["expected_device"] == device
    assert calls[0][1]["expected_model_digest"] == "a" * 64
    assert calls[0][1]["language"] == "cs"
