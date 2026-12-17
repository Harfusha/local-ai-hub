"""Explicit offline-only reranker for source-anchored evaluation tools.

The server runtime uses configured routes. This type forces local-only model loading and disables configured downloads for evaluation.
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
