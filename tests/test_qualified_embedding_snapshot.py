from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from local_ai_hub.services import ServiceRepositoryMixin


def test_embedding_cannot_return_success_after_request_deadline(monkeypatch):
    from local_ai_hub import service_repository
    from local_ai_hub.request_budget import BudgetExceededError

    original = service_repository.check_auxiliary_budget

    def expire_on_result(stage):
        if stage == "embedding worker result":
            raise BudgetExceededError("deadline")
        return original(stage)

    monkeypatch.setattr(service_repository, "check_auxiliary_budget", expire_on_result)
    service = object.__new__(ServiceRepositoryMixin)
    service.embeddings = SimpleNamespace(encode=lambda *_args, **_kwargs: {
        "success": True, "embeddings": [[1.0]],
    })
    result = service._encode_embedding_bounded(
        ["text"], model="embed", query=False, priority=3, wait_timeout=2.0,
    )
    assert result["success"] is False
    assert result["budget_reason"] == "deadline"
    assert result["timed_out"] is True
    assert result["outcome_unknown"] is False
    assert "embeddings" not in result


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


@pytest.mark.parametrize("backend", ["auto", "sentence-transformers"])
def test_configured_encoder_wait_is_bounded_during_cold_load(tmp_path, backend):
    from local_ai_hub.service_repository import _EMBEDDING_LOAD_CAPACITY

    started = threading.Event()
    release = threading.Event()

    def encode(*args, **kwargs):
        started.set()
        release.wait(5)
        return {"success": True, "embeddings": [[1.0]]}

    service = object.__new__(ServiceRepositoryMixin)
    service.config = {
        "server": {"state_dir": str(tmp_path)},
        "features": {"rag": True, "local_models": True},
        "models": {"embedding": "owner/bge", "embedding_backend": backend},
    }
    service.embeddings = SimpleNamespace(encode=encode)
    try:
        result = service.embed(["text"], wait_timeout=0.1)
        assert started.is_set()
        assert result["timed_out"] and result["outcome_unknown"]
        assert result["retryable"] is False
        assert "embeddings" not in result
    finally:
        release.set()
        assert _EMBEDDING_LOAD_CAPACITY.acquire(timeout=5)
        _EMBEDDING_LOAD_CAPACITY.release()


def test_configured_encoder_wait_observes_cancellation(tmp_path):
    from local_ai_hub.service_repository import _EMBEDDING_LOAD_CAPACITY

    started, release, cancelled = threading.Event(), threading.Event(), threading.Event()

    def encode(*args, **kwargs):
        started.set()
        release.wait(5)
        return {"success": True, "embeddings": [[1.0]]}

    def cancel_after_start():
        if started.wait(5):
            cancelled.set()

    service = object.__new__(ServiceRepositoryMixin)
    service.config = {
        "server": {"state_dir": str(tmp_path)},
        "features": {"rag": True, "local_models": True},
        "models": {"embedding": "owner/bge", "embedding_backend": "auto"},
    }
    service.embeddings = SimpleNamespace(encode=encode)
    signal = threading.Thread(target=cancel_after_start)
    signal.start()
    try:
        result = service.embed(["text"], wait_timeout=3, cancel_event=cancelled)
        assert result["cancelled"] and result["outcome_unknown"]
        assert result["retryable"] is False
        assert "embeddings" not in result
    finally:
        release.set()
        signal.join(timeout=5)
        assert _EMBEDDING_LOAD_CAPACITY.acquire(timeout=5)
        _EMBEDDING_LOAD_CAPACITY.release()


def test_openvino_respects_caller_wait_budget(monkeypatch, tmp_path):
    service = object.__new__(ServiceRepositoryMixin)
    service.config = {
        "server": {"state_dir": str(tmp_path)},
        "features": {"rag": True, "local_models": True},
        "models": {"embedding": "owner/bge", "embedding_backend": "openvino"},
    }
    waits = []

    def encode_bounded(_batch, **options):
        waits.append(options["wait_timeout"])
        return {"success": True, "embeddings": [[1.0]]}

    monkeypatch.setattr(service, "_encode_embedding_bounded", encode_bounded)
    result = service.embed(["text"], wait_timeout=12.0)
    assert result["success"] is True, result
    assert waits == [12.0]
