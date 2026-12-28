"""Post-load validation must retain ownership until the fake worker is closed."""

import pytest

from local_ai_hub import gpu_sharing, model_lifecycle
from local_ai_hub import reranker as module


class _OwnedWorker:
    owned_process = True

    def __init__(self, fail_close):
        self.fail_close = fail_close
        self.closed = False

    def close(self):
        if self.fail_close:
            raise RuntimeError("model process cleanup unconfirmed")
        self.closed = True


@pytest.mark.parametrize("fail_close", [False, True])
def test_failed_reranker_validation_preserves_owned_worker_until_closed(monkeypatch, fail_close):
    worker = _OwnedWorker(fail_close)
    reranker = module.Reranker({"models": {"reranker": "fixture", "reranker_device": "cuda"},
                               "cache": {"reranker": False}})
    monkeypatch.setattr(reranker, "_candidate_specs", lambda: [("torch", "cuda")])
    monkeypatch.setattr(gpu_sharing, "ordinary_cuda_route_allowed", lambda *_a, **_k: True)
    monkeypatch.setattr(module, "load_model", lambda owner, **kw: model_lifecycle.load_model(
        owner, uses_cuda=kw["uses_cuda"], factory=lambda: worker))

    def reject_fingerprint(*_args):
        raise ValueError("synthetic identity mismatch")

    monkeypatch.setattr(reranker, "_runtime_fingerprint", reject_fingerprint)
    monkeypatch.setattr(reranker, "_queue_deferred_release", lambda: setattr(reranker, "_release_pending", True))
    assert not reranker._load_candidate(0)
    if fail_close:
        assert reranker._model is worker and reranker._release_is_pending()
        assert model_lifecycle._CUDA_PROCESS_MODELS[reranker] is worker
        assert reranker._load_failure_result()["cleanup_unconfirmed"] is True
        worker.fail_close = False
        assert reranker.release()
    assert worker.closed and reranker._model is None
    assert reranker not in model_lifecycle._CUDA_PROCESS_MODELS
