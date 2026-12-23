import time

from local_ai_hub.reranker import Reranker, _reranker_load_retry_seconds


def test_exhausted_reranker_candidates_retry_only_after_cooldown(monkeypatch):
    reranker = Reranker({
        "models": {"reranker": "local-test", "reranker_device": "cpu"},
        "cache": {"reranker": False},
    })
    candidates = [("torch", "cpu")]
    reranker._candidates = candidates
    reranker._candidate_index = 0
    reranker._load_error = "torch/cpu: insufficient memory"
    reranker._load_error_time = time.time()
    attempts = []
    monkeypatch.setattr(reranker, "_candidate_specs", lambda: candidates)
    monkeypatch.setattr(reranker, "_load_candidate", lambda index, **kwargs: attempts.append(index) or True)

    assert not reranker._ensure_model()
    assert attempts == []

    reranker._load_error_time = time.time() - 16
    assert reranker._ensure_model()
    assert attempts == [0]


def test_memory_pressure_uses_longer_load_cooldown():
    assert _reranker_load_retry_seconds(MemoryError()) == 300
    assert _reranker_load_retry_seconds(OSError("paging file (os error 1455)")) == 300
    assert _reranker_load_retry_seconds(RuntimeError("CUDA out of memory")) == 300
    assert _reranker_load_retry_seconds(ValueError("invalid model")) == 15


def test_excluded_cpu_fallback_does_not_prevent_primary_retry(monkeypatch):
    reranker = Reranker({
        "models": {"reranker": "local-test", "reranker_device": "cuda"},
        "cache": {"reranker": False},
    })
    candidates = [("torch", "cuda"), ("torch", "cpu")]
    reranker._candidates = candidates
    reranker._candidate_index = 0
    reranker._load_error = "torch/cuda: out of memory"
    reranker._load_retry_seconds = _reranker_load_retry_seconds(MemoryError())
    reranker._load_error_time = time.time() - 20
    attempts = []
    monkeypatch.setattr(reranker, "_candidate_specs", lambda: candidates)
    monkeypatch.setattr(reranker, "_load_candidate", lambda index, **kwargs: attempts.append(index) or True)

    assert not reranker._ensure_model(allow_cpu_fallback=False)
    assert attempts == []
    reranker._load_error_time = time.time() - 301
    assert reranker._ensure_model(allow_cpu_fallback=False)
    assert attempts == [0]


def test_qualified_cpu_route_cannot_bypass_disabled_fallback(monkeypatch):
    reranker = Reranker({"models": {"reranker": "local-test"}, "cache": {"reranker": False}})
    candidates = [("torch", "cuda"), ("torch", "cpu")]
    reranker._candidates = candidates
    reranker._candidate_index = 0
    reranker._load_error = "torch/cuda: unavailable"
    reranker._load_error_time = time.time() - 301
    attempts = []
    monkeypatch.setattr(reranker, "_candidate_specs", lambda: candidates)
    monkeypatch.setattr(reranker, "_load_candidate", lambda index, **kwargs: attempts.append(index) or True)

    qualification = {"backend": "torch", "device": "cpu", "model_digest": "a" * 64}
    assert not reranker._ensure_model(allow_cpu_fallback=False, qualification=qualification)
    assert attempts == []
