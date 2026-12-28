"""Deterministic fixture vectors for the isolated pipeline probe.

These vectors encode fixture symbol numbers. They measure storage and retrieval
plumbing and provide no evidence about a real embedding model's quality.
"""
from __future__ import annotations

import copy
import math
import re
from contextlib import closing
from typing import Any, Callable

from local_ai_hub.rag import RAGStore


_SYMBOL = re.compile(r"\bsymbol_(\d{1,6})\b")
_DIMENSION = 8 * 16
_SPACE = "pipeline-fixture-symbol-nibbles-v1"
_ROUTE = {"model": "pipeline-fixture-v1", "backend": "sentence-transformers",
          "device": "cpu", "model_digest": "a" * 64}


class SyntheticSymbolEmbeddings:
    """Fixed-width fixture encoder. Unknown input fails closed."""

    space_id = _SPACE
    dimension = _DIMENSION

    def __init__(self) -> None:
        self.calls = 0
        self.texts_embedded = 0

    def embed(self, texts: list[str], **_options: Any) -> dict[str, Any]:
        vectors = []
        for text in texts:
            matches = _SYMBOL.findall(text)
            if len(set(matches)) != 1:
                return {"success": False, "error_code": "invalid_fixture_symbol", "retryable": False}
            number = int(matches[0])
            vector = [0.0] * _DIMENSION
            for group in range(8):
                vector[group * 16 + ((number >> (group * 4)) & 15)] = 1.0 / math.sqrt(8)
            vectors.append(vector)
        self.calls += 1
        self.texts_embedded += len(texts)
        return {"success": True, "embeddings": vectors, "embedding_space_id": _SPACE, **_ROUTE}


def make_vector_store(config: dict[str, Any]) -> tuple[RAGStore, SyntheticSymbolEmbeddings]:
    isolated = copy.deepcopy(config)
    isolated.setdefault("features", {}).update(rag=True, local_models=True, reranker=False)
    encoder = SyntheticSymbolEmbeddings()
    store = RAGStore(isolated, encoder)
    # This route identifies the fixture adapter only; no provider is contacted.
    store._embedding_retrieval_route = lambda operation, language=None: {
        **_ROUTE, "operation": operation, "language": language or "python",
        "purpose": f"embedding_retrieval.{operation}.v1",
    }
    return store, encoder


def verify_vectors(store: RAGStore, encoder: SyntheticSymbolEmbeddings, workspace: str, files: int,
                   check_budget: Callable[[], None] = lambda: None) -> dict[str, Any]:
    """Check persisted coverage and bounded, known-symbol semantic retrieval."""
    if type(files) is not int or not 1 <= files <= 100_000:
        raise ValueError("files must be 1..100000")
    check_budget()
    with closing(store._connect()) as con:
        row = con.execute(
            "SELECT count(*), count(DISTINCT path), "
            "sum(CASE WHEN embedding_space=? AND length(embedding)>0 THEN 1 ELSE 0 END) "
            "FROM chunks WHERE workspace=?", (_SPACE, workspace),
        ).fetchone()
    chunks, paths, embedded = int(row[0]), int(row[1]), int(row[2] or 0)
    if paths != files or embedded != chunks or not chunks:
        raise RuntimeError(f"synthetic vector coverage incomplete: {chunks=}, {paths=}, {embedded=}")
    samples = sorted({0, files // 2, files - 1})
    hits = []
    for index in samples:
        check_budget()
        result = store.search(f"symbol_{index}", workspace=workspace, top_k=1,
                              use_reranker=False, semantic_only=True)
        matches = result.get("results") or []
        if not result.get("success") or not matches or matches[0].get("path") != f"module_{index}.py":
            raise RuntimeError(f"synthetic vector retrieval failed for fixture {index}: {result.get('error_code')}")
        hits.append(index)
    return {"scope": "synthetic_fixture_vectors", "dimension": encoder.dimension,
            "chunks": chunks, "embedded_chunks": embedded, "indexed_paths": paths,
            "sampled_queries": len(samples), "top1_hits": len(hits),
            "embedding_calls": encoder.calls, "texts_embedded": encoder.texts_embedded}
