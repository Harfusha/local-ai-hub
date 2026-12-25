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


def test_cold_timeout_and_backoff_are_distinct_with_attempt_age(tmp_path, monkeypatch):
    import local_ai_hub.reranker as module
    from local_ai_hub.auxiliary_execution import auxiliary_timeout

    reranker = Reranker({"_execution_manifest": {}, "server": {"state_dir": str(tmp_path)},
                         "models": {"reranker": "local-test", "reranker_backend": "auto", "reranker_device": "cuda"},
                         "cache": {"reranker": False}})
    monkeypatch.setattr(reranker, "_needs_gpu_admission", lambda: False)
    attempts = []

    def fail(*_args, **_kwargs):
        attempts.append(auxiliary_timeout(120.0))
        raise TimeoutError("synthetic model operation timed out")

    monkeypatch.setattr(module, "load_model", fail)
    result = reranker.rerank("synthetic", ["a", "b"], deadline=time.perf_counter() + 25)
    assert result["success"] is False and result["error_code"] == "reranker_load_timeout"
    assert len(attempts) == 1 and 20 < attempts[0] <= 25
    attempt = reranker.status()["last_load_attempt"]
    assert attempt["outcome"] == "reranker_load_timeout"
    assert 20 < attempt["deadline_remaining_at_start_seconds"] <= 25
    assert attempt["duration_ms"] >= 0 and attempt["age_seconds"] >= 0
    assert "synthetic model operation" not in str(attempt)

    second = reranker.rerank("another", ["a", "b"], deadline=time.perf_counter() + 25)
    assert second["error_code"] == "reranker_load_backoff" and len(attempts) == 1
    assert reranker.status()["last_load_attempt"]["outcome"] == "reranker_load_timeout"
    reranker._load_error_time -= 16
    third = reranker.rerank("after cooldown", ["a", "b"], deadline=time.perf_counter() + 25)
    assert third["error_code"] == "reranker_load_timeout" and len(attempts) == 2


def test_cold_load_never_started_is_not_a_stale_timeout(tmp_path, monkeypatch):
    reranker = Reranker({"server": {"state_dir": str(tmp_path)},
                         "models": {"reranker": "local-test", "reranker_device": "cuda"}})
    monkeypatch.setattr(reranker, "_needs_gpu_admission", lambda: False)
    monkeypatch.setattr(reranker, "_release_is_pending", lambda: True)
    reranker._load_error = "old timeout"
    result = reranker.rerank("synthetic", ["a"])
    assert result["error_code"] == "reranker_load_unavailable"
    assert reranker.status()["last_load_attempt"] is None


def test_last_load_attempt_success_is_not_updated_by_reusing_the_model(tmp_path, monkeypatch):
    import local_ai_hub.reranker as module

    reranker = Reranker({"server": {"state_dir": str(tmp_path)},
                         "models": {"reranker": "local-test", "reranker_device": "cuda"}})
    loads = []
    monkeypatch.setattr(reranker, "_needs_gpu_admission", lambda: False)
    monkeypatch.setattr(reranker, "_runtime_fingerprint", lambda *_args: "synthetic-runtime")
    monkeypatch.setattr(module, "load_model", lambda *_args, **_kwargs: loads.append(1) or object())
    assert reranker.prewarm()
    snapshot = reranker._last_load_attempt
    assert reranker.status()["last_load_attempt"]["outcome"] == "ready"
    assert reranker.prewarm()
    assert loads == [1] and reranker._last_load_attempt == snapshot
