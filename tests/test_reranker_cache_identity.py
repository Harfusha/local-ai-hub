from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import threading
import time
from types import SimpleNamespace

import pytest

from local_ai_hub.reranker_evaluation import OfflineEvaluationReranker

pytestmark = pytest.mark.usefixtures("synthetic_torch_distribution")


class _RevisionedCrossEncoder:
    def __init__(self, revision: str | None, score: float):
        self.model = SimpleNamespace(config=SimpleNamespace(_commit_hash=revision))
        self.score = score
        self.predict_calls = 0

    def predict(self, pairs, **_kwargs):
        self.predict_calls += 1
        return [self.score for _ in pairs]


def _reranker(state_dir, model: _RevisionedCrossEncoder) -> OfflineEvaluationReranker:
    instance = OfflineEvaluationReranker({
        "server": {"state_dir": str(state_dir)},
        "models": {"reranker": "same-model", "reranker_backend": "torch", "reranker_device": "cpu"},
        "features": {"reranker": True},
        "cache": {"reranker": True},
    })
    instance._model = model
    instance.active_backend = "torch"
    instance.active_device = "cpu"
    instance._snapshot_digest_value = "d" * 64
    instance._runtime_fingerprint_value = "e" * 64
    return instance


def test_reranker_cache_separates_same_name_backend_device_by_loaded_revision(tmp_path):
    old_model = _RevisionedCrossEncoder("a" * 40, 0.15)
    new_model = _RevisionedCrossEncoder("b" * 40, 0.91)
    old = _reranker(tmp_path, old_model)
    new = _reranker(tmp_path, new_model)

    assert old.rerank("query", ["document"])["results"][0]["score"] == pytest.approx(0.15)
    result = new.rerank("query", ["document"])

    assert result["results"][0]["score"] == pytest.approx(0.91)
    assert result["cache_hits"] == 0
    assert new_model.predict_calls == 1


def test_reranker_bypasses_cache_when_loaded_revision_is_unknown(tmp_path):
    first_model = _RevisionedCrossEncoder(None, 0.2)
    second_model = _RevisionedCrossEncoder(None, 0.8)
    first = _reranker(tmp_path, first_model)
    second = _reranker(tmp_path, second_model)

    first.rerank("query", ["document"])
    result = second.rerank("query", ["document"])

    assert result["results"][0]["score"] == pytest.approx(0.8)
    assert result["cache_hits"] == 0
    assert second_model.predict_calls == 1


def test_reranker_cache_identity_separates_snapshot_and_runtime_fingerprint(tmp_path):
    model = _RevisionedCrossEncoder("f" * 40, 0.25)
    reranker = _reranker(tmp_path, model)

    first = reranker.rerank("query", ["document"])
    assert first["results"][0]["score"] == pytest.approx(0.25)
    assert model.predict_calls == 1

    reranker._runtime_fingerprint_value = hashlib.sha256(b"torch:new-version").hexdigest()
    second = reranker.rerank("query", ["document"])
    assert second["results"][0]["score"] == pytest.approx(0.25)
    assert model.predict_calls == 2

    reranker._snapshot_digest_value = hashlib.sha256(b"different-snapshot-bytes").hexdigest()
    third = reranker.rerank("query", ["document"])
    assert third["results"][0]["score"] == pytest.approx(0.25)
    assert model.predict_calls == 3


@pytest.mark.parametrize(
    "scores",
    [
        [0.1, 0.2],
        [float("nan")],
        [True],
    ],
    ids=["extra-score", "nan-score", "boolean-score"],
)
def test_reranker_rejects_invalid_prediction_scores(tmp_path, scores):
    model = _RevisionedCrossEncoder("c" * 40, 0.5)
    def predict(_pairs, **_kwargs):
        model.predict_calls += 1
        return scores

    model.predict = predict
    reranker = _reranker(tmp_path, model)

    result = reranker.rerank("query", ["document"])

    assert result["success"] is False
    assert result["results"] == []
    assert result["error"]
    assert model.predict_calls == 1


def test_identical_concurrent_rerank_calls_share_execution_and_copy_results(tmp_path):
    model = _RevisionedCrossEncoder("d" * 40, 0.5)
    reranker = _reranker(tmp_path, model)
    prediction_started = threading.Event()
    release_prediction = threading.Event()
    prediction_calls = 0

    def predict(pairs, **_kwargs):
        nonlocal prediction_calls
        prediction_calls += 1
        prediction_started.set()
        assert release_prediction.wait(timeout=2)
        return [0.5 for _ in pairs]

    model.predict = predict
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(reranker.rerank, "query", ["document"])
        assert prediction_started.wait(timeout=1)
        second = pool.submit(reranker.rerank, "query", ["document"])
        deadline = time.monotonic() + 1
        try:
            while reranker.flight_group.coalesced_calls == 0 and time.monotonic() < deadline:
                time.sleep(0.001)
            assert reranker.flight_group.coalesced_calls == 1
        finally:
            release_prediction.set()
        first_result = first.result(timeout=2)
        second_result = second.result(timeout=2)

    assert prediction_calls == 1
    assert first_result["success"] is True
    assert second_result["success"] is True
    second_result["results"][0]["score"] = 0.9
    assert first_result["results"][0]["score"] == pytest.approx(0.5)


def test_reranker_batches_cache_reads_and_writes(tmp_path, monkeypatch):
    model = _RevisionedCrossEncoder("e" * 40, 0.5)
    reranker = _reranker(tmp_path, model)
    original_get = reranker.cache.get
    original_get_many = reranker.cache.get_many
    original_set = reranker.cache.set
    original_set_many = reranker.cache.set_many
    calls = {"get": 0, "get_many": 0, "set": 0, "set_many": 0}

    def get(key):
        calls["get"] += 1
        return original_get(key)

    def get_many(keys):
        calls["get_many"] += 1
        return original_get_many(keys)

    def set(key, value):
        calls["set"] += 1
        return original_set(key, value)

    def set_many(values):
        calls["set_many"] += 1
        return original_set_many(values)

    monkeypatch.setattr(reranker.cache, "get", get)
    monkeypatch.setattr(reranker.cache, "get_many", get_many)
    monkeypatch.setattr(reranker.cache, "set", set)
    monkeypatch.setattr(reranker.cache, "set_many", set_many)

    documents = [f"document-{index}" for index in range(4)]
    first = reranker.rerank("query", documents)
    assert first["success"] is True
    assert model.predict_calls == 2
    assert calls == {"get": 0, "get_many": 1, "set": 0, "set_many": 1}

    second = reranker.rerank("query", documents)
    assert second["success"] is True
    assert second["cache_hits"] == len(documents)
    assert model.predict_calls == 2
    assert calls == {"get": 0, "get_many": 2, "set": 0, "set_many": 1}

def test_runtime_cache_uses_loaded_revision_without_evaluation_digest(tmp_path):
    from local_ai_hub.reranker import Reranker

    first_model = _RevisionedCrossEncoder("a" * 40, 0.2)
    same_model = _RevisionedCrossEncoder("a" * 40, 0.7)
    changed_model = _RevisionedCrossEncoder("b" * 40, 0.9)
    def runtime(model):
        instance = Reranker({
            "server": {"state_dir": str(tmp_path)},
            "models": {"reranker": "same-model", "reranker_backend": "torch", "reranker_device": "cpu"},
            "features": {"reranker": True},
            "cache": {"reranker": True},
        })
        instance._model = model
        instance.active_backend = "torch"
        instance.active_device = "cpu"
        instance._runtime_fingerprint_value = "e" * 64
        return instance

    first = runtime(first_model).rerank("query", ["document"])
    same = runtime(same_model).rerank("query", ["document"])
    changed = runtime(changed_model).rerank("query", ["document"])
    assert first["cache_enabled"] is True
    assert same["cache_hits"] == 1
    assert same["results"][0]["score"] == pytest.approx(0.2)
    assert same_model.predict_calls == 0
    assert changed["cache_hits"] == 0
    assert changed["results"][0]["score"] == pytest.approx(0.9)
    assert changed_model.predict_calls == 1
    disabled = runtime(_RevisionedCrossEncoder("a" * 40, 0.4))
    disabled.cache_enabled = False
    bypass = disabled.rerank("query", ["document"])
    assert bypass["cache_bypass_reason"] == "cache_disabled"
    assert bypass["cache_hits"] == 0
