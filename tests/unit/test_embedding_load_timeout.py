from concurrent.futures import Future
from threading import BoundedSemaphore
from types import SimpleNamespace

from local_ai_hub.services import LocalAIServices
from local_ai_hub import service_repository


def test_completed_embedding_worker_timeout_does_not_poll(monkeypatch):
    class CountingFuture(Future):
        calls = 0

        def result(self, *args, **kwargs):
            self.calls += 1
            return super().result(*args, **kwargs)

    future = CountingFuture()
    future.set_exception(TimeoutError("worker timeout"))
    monkeypatch.setattr(service_repository, "_EMBEDDING_LOADS", {})
    monkeypatch.setattr(service_repository, "_EMBEDDING_LOAD_CAPACITY", BoundedSemaphore(1))
    monkeypatch.setattr(service_repository, "_EMBEDDING_LOAD_EXECUTOR", SimpleNamespace(submit=lambda *a, **k: future))
    service = LocalAIServices.__new__(LocalAIServices)
    service.embeddings = SimpleNamespace(encode=lambda *a, **k: None)

    result = service._encode_embedding_bounded(["text"], model="local", query=True, priority=1, wait_timeout=2)

    assert result["error_code"] == "embedding_execution_timeout"
    assert result["retryable"] is False and result["outcome_unknown"] is True
    assert future.calls == 2
