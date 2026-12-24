import local_ai_hub.external_gpu_reservation as gpu_reservation_module
from local_ai_hub.rag import RAGStore
import local_ai_hub.reranker as reranker_module
from local_ai_hub.reranker_evaluation import OfflineEvaluationReranker


class _Embeddings:
    space_id = "direct-cpu-bypass-test"
    model = space_id
    backend = "test"
    device = "cpu"
    model_digest = "a" * 64

    def embed(self, texts, **kwargs):
        return {
            "success": True,
            "embeddings": [[1.0, 0.0] for _ in texts],
            "embedding_space_id": self.space_id,
            "model": self.model,
            "backend": self.backend,
            "device": self.device,
            "model_digest": self.model_digest,
        }


class _RerankerSpy:
    def __init__(self, active_device):
        self.active_device = active_device
        self.device = active_device
        self.calls = 0

    def rerank(self, query, texts, top_k, priority, allow_cpu_fallback=True, qualification=None):
        self.calls += 1
        return {
            "success": True,
            "results": [
                {"index": index, "score": float(len(texts) - index)}
                for index in reversed(range(len(texts)))
            ][:top_k],
        }


def _store_with_two_chunks(tmp_path):
    store = RAGStore(
        {
            "server": {"state_dir": str(tmp_path)},
            "features": {"reranker": True},
            "models": {"embedding_dimension": 2},
        },
        _Embeddings(),
    )
    # These tests cover retrieval/fallback behavior; capability admission is
    # covered separately by the capability-matrix tests.
    def qualified_embedding_route(operation, *, language=None):
        if language != "en":
            return None
        digest = _Embeddings.model_digest
        return {
            "purpose": f"embedding_retrieval.{operation}.v1",
            "model": _Embeddings.model,
            "backend": _Embeddings.backend,
            "device": _Embeddings.device,
            "language": language,
            "model_digest": digest,
            "receipt_id": "synthetic-test-receipt",
            "host_fingerprint": "synthetic-test-host",
            "runtime_fingerprint": "synthetic-test-runtime",
            "artifact_attestation": {
                "artifact_digest": digest,
                "pin_mode": "immutable_digest",
                "attestation_id": "synthetic-test-attestation",
            },
        }

    store._embedding_retrieval_route = qualified_embedding_route
    root = tmp_path / "workspace-a-root"
    root.mkdir(exist_ok=True)
    paths = []
    for index in range(2):
        name = f"doc-{index}.txt"
        (root / name).write_text(f"candidate {index}", encoding="utf-8")
        paths.append(name)
    indexed = store.index_paths_step(
        str(root), workspace="workspace-a", paths=paths,
        document_languages={path: "en" for path in paths},
    )
    assert indexed["success"], indexed
    return store


class _StubPredictor:
    def __init__(self, device, fail=False, cpu_predictions=None):
        self.device = device
        self.fail = fail
        self.cpu_predictions = cpu_predictions

    def predict(self, pairs, **kwargs):
        if self.fail:
            raise RuntimeError("stub accelerator prediction failure")
        if self.device == "cpu" and self.cpu_predictions is not None:
            self.cpu_predictions.append(len(pairs))
        return [0.25 for _ in pairs]


def _stub_openvino_reranker(tmp_path, monkeypatch, *, fail_gpu_load, fail_gpu_predict):
    reranker = OfflineEvaluationReranker(
        {
            "server": {"state_dir": str(tmp_path)},
            "features": {"reranker": True},
            "models": {"reranker_backend": "openvino", "reranker_device": "GPU"},
            "openvino": {"cpu_fallback": True},
        }
    )
    monkeypatch.setattr(gpu_reservation_module, "conservative_gpu_capacity_budget_bytes", lambda: 2 * 1024**3)
    monkeypatch.setattr(reranker_module, "openvino_device_candidates", lambda config, device: ["GPU"])
    attempts = []
    cpu_predictions = []

    def load_candidate(index, *, qualification=None):
        candidates = reranker._candidate_specs()
        backend, device = candidates[index]
        attempts.append((backend, device))
        reranker._candidates = candidates
        reranker._candidate_index = index
        if backend == "openvino" and fail_gpu_load:
            reranker._model = None
            reranker.active_backend = None
            reranker.active_device = None
            return False
        reranker._model = _StubPredictor(
            device,
            fail=backend == "openvino" and fail_gpu_predict,
            cpu_predictions=cpu_predictions,
        )
        reranker.active_backend = backend
        reranker.active_device = device
        reranker._load_error = None
        return True

    monkeypatch.setattr(reranker, "_load_candidate", load_candidate)
    # This unit test exercises device fallback with a synthetic predictor.
    monkeypatch.setattr(reranker, "_admit_pairs", lambda pairs, **_kwargs: {})
    return reranker, attempts, cpu_predictions


def test_direct_rag_route_uses_cpu_candidate_after_cold_gpu_load_failure(tmp_path, monkeypatch):
    store = _store_with_two_chunks(tmp_path / "rag")
    reranker, attempts, cpu_predictions = _stub_openvino_reranker(
        tmp_path / "reranker", monkeypatch, fail_gpu_load=True, fail_gpu_predict=False
    )
    store.reranker = reranker

    result = store._search_uncached("candidate", "workspace-a", top_k=2, use_reranker=True, embedding_language="en")

    assert attempts == [("openvino", "GPU"), ("torch", "cpu")]
    assert cpu_predictions == [2]
    assert result["reranked"] is True


def test_direct_rag_route_uses_cpu_candidate_after_gpu_prediction_failure(tmp_path, monkeypatch):
    store = _store_with_two_chunks(tmp_path / "rag")
    reranker, attempts, cpu_predictions = _stub_openvino_reranker(
        tmp_path / "reranker", monkeypatch, fail_gpu_load=False, fail_gpu_predict=True
    )
    store.reranker = reranker

    result = store._search_uncached("candidate", "workspace-a", top_k=2, use_reranker=True, embedding_language="en")

    assert attempts == [("openvino", "GPU"), ("torch", "cpu")]
    assert cpu_predictions == [2, 2]
    assert result["reranked"] is True


def test_openvino_gpu_route_runs_without_qualification_when_cpu_fallback_disabled(tmp_path, monkeypatch):
    reranker, attempts, cpu_predictions = _stub_openvino_reranker(
        tmp_path / "reranker", monkeypatch, fail_gpu_load=False, fail_gpu_predict=False
    )
    reranker.config["openvino"]["cpu_fallback"] = False

    result = reranker.rerank("candidate", ["first", "second"], top_k=2)

    assert result["success"] is True
    assert reranker.active_device == "GPU"
    assert attempts == [("openvino", "GPU")]
    assert cpu_predictions == []


def test_non_rag_reranker_call_keeps_cpu_fallback_by_default(tmp_path, monkeypatch):
    reranker, attempts, cpu_predictions = _stub_openvino_reranker(
        tmp_path, monkeypatch, fail_gpu_load=True, fail_gpu_predict=False
    )

    result = reranker.rerank("candidate", ["first", "second"], top_k=2)

    assert result["success"] is True
    assert attempts == [("openvino", "GPU"), ("torch", "cpu")]
    assert cpu_predictions == [2]


def test_non_rag_reranker_runtime_failure_keeps_cpu_fallback_by_default(tmp_path, monkeypatch):
    reranker, attempts, cpu_predictions = _stub_openvino_reranker(
        tmp_path, monkeypatch, fail_gpu_load=False, fail_gpu_predict=True
    )

    result = reranker.rerank("candidate", ["first", "second"], top_k=2)

    assert result["success"] is True
    assert attempts == [("openvino", "GPU"), ("torch", "cpu")]
    assert cpu_predictions == [2, 2]


def test_direct_search_uses_active_cpu_reranker(tmp_path):
    store = _store_with_two_chunks(tmp_path)
    reranker = _RerankerSpy("cpu")
    store.reranker = reranker

    baseline = store._search_uncached("candidate", "workspace-a", top_k=2, use_reranker=False, embedding_language="en")
    result = store._search_uncached("candidate", "workspace-a", top_k=2, use_reranker=True, embedding_language="en")

    assert reranker.calls == 1
    assert [item["path"] for item in result["results"]] == list(reversed([item["path"] for item in baseline["results"]]))


def test_direct_search_still_uses_active_gpu_reranker(tmp_path):
    store = _store_with_two_chunks(tmp_path)
    reranker = _RerankerSpy("cuda:0")
    store.reranker = reranker

    baseline = store._search_uncached("candidate", "workspace-a", top_k=2, use_reranker=False, embedding_language="en")
    result = store._search_uncached("candidate", "workspace-a", top_k=2, use_reranker=True, embedding_language="en")

    assert reranker.calls == 1
    assert [item["path"] for item in result["results"]] == list(reversed([item["path"] for item in baseline["results"]]))


def test_direct_search_lazily_loads_cold_cpu_reranker(tmp_path):
    store = _store_with_two_chunks(tmp_path)
    reranker = _RerankerSpy(None)
    reranker.device = "cpu"
    store.reranker = reranker

    store._search_uncached("candidate", "workspace-a", top_k=2, use_reranker=True, embedding_language="en")

    assert reranker.calls == 1


def test_direct_search_keeps_lazy_gpu_reranking(tmp_path):
    store = _store_with_two_chunks(tmp_path)
    reranker = _RerankerSpy(None)
    reranker.device = "cuda:0"
    store.reranker = reranker

    baseline = store._search_uncached("candidate", "workspace-a", top_k=2, use_reranker=False, embedding_language="en")
    result = store._search_uncached("candidate", "workspace-a", top_k=2, use_reranker=True, embedding_language="en")

    assert reranker.calls == 1
    assert [item["path"] for item in result["results"]] == list(reversed([item["path"] for item in baseline["results"]]))


def test_direct_rag_route_preserves_candidates_when_gpu_reservation_is_denied(tmp_path, monkeypatch):
    store = _store_with_two_chunks(tmp_path / "rag")
    reranker, attempts, cpu_predictions = _stub_openvino_reranker(
        tmp_path / "reranker", monkeypatch, fail_gpu_load=False, fail_gpu_predict=False
    )
    reranker.active_device = "cuda:0"
    monkeypatch.setattr(reranker, "_needs_gpu_admission", lambda: True)
    monkeypatch.setattr(reranker, "_claim_gpu_reservation", lambda: False)
    store.reranker = reranker

    baseline = store._search_uncached("candidate", "workspace-a", top_k=2, use_reranker=False, embedding_language="en")
    result = store._search_uncached("candidate", "workspace-a", top_k=2, use_reranker=True, embedding_language="en")

    assert result["success"] is True
    assert {item["path"] for item in result["results"]} == {item["path"] for item in baseline["results"]}
    assert attempts == [("torch", "cpu")]
    assert cpu_predictions == [2]


def test_rag_embedding_gpu_reservation_denial_uses_lexical_candidates(tmp_path, monkeypatch):
    store = _store_with_two_chunks(tmp_path / "rag")
    calls = []

    def deny_gpu_admission(texts, priority=3, query=False, **_kwargs):
        calls.append((texts, priority, query))
        return {
            "success": False,
            "error_code": "gpu_reserved",
            "error": "GPU admission is unavailable",
            "retryable": True,
                "operation_not_started": True,
                "request_not_sent": True,
        }

    monkeypatch.setattr(store.services, "embed", deny_gpu_admission)
    baseline = store._search_uncached(
        "candidate", "workspace-a", top_k=2, use_reranker=False, lexical_only=True
    )
    result = store._search_uncached("candidate", "workspace-a", top_k=2, use_reranker=False, embedding_language="en")

    assert calls == [(["candidate"], 3, True)]
    assert result["success"] is True
    assert result["fallback"] == "bm25_fts"
    assert result["retrieval_mode"] == "lexical_fallback"
    assert result["reason"] == "gpu_reserved"
    assert {item["path"] for item in result["results"]} == {item["path"] for item in baseline["results"]}
