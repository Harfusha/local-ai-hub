"""Explicit offline-only reranker for source-anchored evaluation tools.

This separate type forces local-only model loading and disables every
configured download path. The server's configured reranker also runs without
an evaluation receipt; it uses the normal runtime and resource checks.
"""
from __future__ import annotations

from typing import Any

from .reranker import Reranker


class OfflineEvaluationReranker(Reranker):
    """Reranker scoped to explicit offline evaluation; never downloads models."""

    def __init__(self, config: dict[str, Any] | None = None, *, training_collector: Any = None):
        scoped = dict(config) if isinstance(config, dict) else {}
        models = scoped.get("models", {})
        models = dict(models) if isinstance(models, dict) else {}
        models["allow_hf_downloads"] = False
        scoped["models"] = models
        super().__init__(scoped, training_collector=training_collector)
