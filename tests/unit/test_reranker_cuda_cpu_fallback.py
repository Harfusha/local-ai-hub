from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock
import pytest

from local_ai_hub.reranker import Reranker
from local_ai_hub.rag import RAGStore


class _Embeddings:
    space_id = "reranker-cuda-fallback-test"

    def embed(self, texts, **kwargs):
        return {
            "success": True,
            "embeddings": [[1.0, 0.0] for _ in texts],
            "embedding_space_id": self.space_id,
            "model": "fixture-embedder",
            "backend": "fixture",
            "device": "cpu",
            "model_digest": "b" * 64,
        }


def _synthetic_route(rr: Reranker, device: str) -> dict[str, object]:
    """Explicit fake evidence for isolated candidate-dispatch tests only."""
    return {
        "generation_id": "synthetic-test-generation",
        "model": rr.model_name,
        "model_digest": "a" * 64,
        "receipt_id": "synthetic-test-receipt",
        "host_fingerprint": "synthetic-test-host",
        "runtime_fingerprint": rr._runtime_fingerprint("torch", device),
        "backend": "torch",
        "device": device,
        "max_candidates": 8,
        "max_length": rr.max_length,
    }


def test_reranker_cuda_includes_cpu_candidate_spec() -> None:
    rr = Reranker({"models": {"reranker_device": "cuda", "reranker_backend": "torch"}})
    specs = rr._candidate_specs()
    assert specs == [("torch", "cuda"), ("torch", "cpu")]


def test_explicit_cpu_primary_device_is_allowed_without_cpu_fallback() -> None:
    rr = Reranker({"models": {"reranker_device": "cpu", "reranker_backend": "torch"}})
    loaded: list[tuple[int, tuple[str, str]]] = []
    qualification = _synthetic_route(rr, "cpu")
    rr._load_candidate = lambda index, **_kwargs: loaded.append(index) or True

    assert rr._ensure_model(allow_cpu_fallback=False, qualification=qualification) is True
    assert loaded == [0]


def test_cuda_route_does_not_load_cpu_candidate_when_fallback_is_disabled() -> None:
    rr = Reranker({"models": {"reranker_device": "cuda", "reranker_backend": "torch"}})
    loaded: list[int] = []
    qualification = _synthetic_route(rr, "cuda")
    rr._load_candidate = lambda index, **_kwargs: loaded.append(index) and False

    assert rr._ensure_model(allow_cpu_fallback=False, qualification=qualification) is False
    assert loaded == [0]


def test_reranker_cuda_prediction_failure_falls_back_to_cpu(synthetic_torch_distribution) -> None:
    """Exercise prediction fallback with an explicit synthetic dispatch grant."""
    rr = Reranker({"models": {"reranker_device": "cuda", "reranker_backend": "torch"}})
    
    cuda_model = MagicMock()
    cuda_model.predict.side_effect = RuntimeError("CUDA illegal instruction in matmul")
    
    cpu_model = MagicMock()
    cpu_model.predict.return_value = [0.95, 0.12]

    models = [cuda_model, cpu_model]
    candidates = [("torch", "cuda"), ("torch", "cpu")]
    qualification = {"synthetic_dispatch_grant": True}
    rr._qualification_is_live = lambda supplied: supplied is qualification
    
    def fake_load_candidate(index: int) -> bool:
        if index < len(models):
            rr._model = models[index]
            rr.active_backend = "torch"
            rr.active_device = "cuda" if index == 0 else "cpu"
            rr._candidates = candidates
            rr._candidate_index = index
            return True
        return False

    rr._candidate_specs = lambda: candidates
    def fake_ensure_model(*, allow_cpu_fallback=True, qualification=None):
        if rr._model is not None:
            return True
        if not allow_cpu_fallback:
            return False
        return fake_load_candidate(1)

    rr._ensure_model = fake_ensure_model

    pairs = [("query", "doc1"), ("query", "doc2")]
    rr._model = cuda_model
    rr.active_backend = "torch"
    rr.active_device = "cuda"
    rr._candidates = candidates
    rr._candidate_index = 0
    scores = rr._predict(pairs, priority=1, allow_cpu_fallback=True, qualification=qualification)

    assert scores == [0.95, 0.12]
    assert rr.active_device == "cpu"


def test_rag_store_uses_reranker_on_cpu(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mock_reranker = MagicMock()
    mock_reranker.active_device = "cpu"
    mock_reranker.device = "cpu"
    mock_reranker.rerank.return_value = {
        "success": True,
        "results": [{"index": 1, "score": 0.88}, {"index": 0, "score": 0.22}],
    }

    config = {
        "server": {"state_dir": str(tmp_path)},
        "features": {"reranker": True, "rag": True},
        "models": {"reranker_device": "cpu"},
    }
    rag = RAGStore(config, _Embeddings(), reranker=mock_reranker)
    monkeypatch.setattr(
        rag, "_embedding_retrieval_route",
        lambda operation, *, language=None: {
            "purpose": f"embedding_retrieval.{operation}.v1",
            "language": language or "python",
            "model": "fixture-embedder",
            "backend": "fixture",
            "device": "cpu",
            "model_digest": "b" * 64,
            "receipt_id": f"fixture-{operation}-receipt",
            "host_fingerprint": "fixture-host",
            "runtime_fingerprint": "fixture-runtime",
            "artifact_attestation": {
                "artifact_digest": "b" * 64,
                "pin_mode": "immutable_digest",
                "attestation_id": f"fixture-{operation}-attestation",
            },
        },
    )
    root = tmp_path / "workspace-root"
    root.mkdir()
    for index in range(2):
        (root / f"doc{index}.py").write_text(f"text {index}", encoding="utf-8")
    indexed = rag.index_paths_step(
        str(root), workspace="test_workspace", paths=["doc0.py", "doc1.py"],
        document_languages={"doc0.py": "python", "doc1.py": "python"},
    )
    assert indexed["success"], indexed

    res = rag._search_uncached("test query", "test_workspace", top_k=2, use_reranker=True)

    assert mock_reranker.rerank.called, res
    args, kwargs = mock_reranker.rerank.call_args
    assert kwargs.get("allow_cpu_fallback") is True
    assert res["results"][0]["path"] == "doc1.py"
    assert res["results"][0]["rerank_score"] == 0.88
    assert res["results"][1]["path"] == "doc0.py"
    assert res["results"][1]["rerank_score"] == 0.22


def test_auto_reranker_uses_cpu_when_gpu_reservation_is_unavailable(tmp_path: Path) -> None:
    rr = Reranker({
        "server": {"state_dir": str(tmp_path)},
        "models": {"reranker": "fixture-reranker", "reranker_backend": "auto", "reranker_device": "auto"},
    })
    candidates = [("torch", "cuda"), ("torch", "cpu")]
    loaded: list[int] = []

    def candidate_specs() -> list[tuple[str, str]]:
        override = getattr(rr._execution_local, "candidate_specs_override", None)
        return list(override) if isinstance(override, list) else candidates

    rr._candidate_specs = candidate_specs
    rr._needs_gpu_admission = lambda: True
    rr._claim_gpu_reservation = lambda: False

    def load_candidate(index: int, **_kwargs: Any) -> bool:
        candidate = rr._candidate_specs()[index]
        loaded.append((index, candidate))
        rr._model = MagicMock()
        rr.active_backend, rr.active_device = candidate
        rr._candidates = rr._candidate_specs()
        rr._candidate_index = index
        return True

    rr._load_candidate = load_candidate
    rr._predict = lambda pairs, **_kwargs: [0.8] * len(pairs)

    result = rr._rerank_owned("query", ["candidate"], allow_cpu_fallback=True)

    assert result["success"] is True
    assert result["results"]
    assert loaded == [(0, ("torch", "cpu"))]
    assert rr.active_device == "cpu"
    assert result["fallback_reason"] == "GPU admission unavailable; used CPU fallback"


def test_explicit_reranker_route_stays_strict_when_gpu_reservation_is_unavailable(tmp_path: Path) -> None:
    rr = Reranker({
        "server": {"state_dir": str(tmp_path)},
        "models": {"reranker": "fixture-reranker", "reranker_backend": "torch", "reranker_device": "cuda"},
    })
    loaded: list[int] = []
    rr._needs_gpu_admission = lambda: True
    rr._claim_gpu_reservation = lambda: False
    rr._load_candidate = lambda index, **_kwargs: loaded.append(index) or True

    result = rr._rerank_owned("query", ["candidate"], allow_cpu_fallback=False)

    assert result["success"] is False
    assert result["error_code"] == "gpu_reserved"
    assert loaded == []
