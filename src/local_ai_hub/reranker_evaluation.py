"""Explicit offline-only reranker for source-anchored evaluation tools.

Server runtime must use :class:`Reranker`, which always requires a live
qualification. This separate type permits unqualified evaluation runs while
forcing local-only model loading and disabling every configured download path.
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

    def _qualification_required(self) -> bool:
        return False
