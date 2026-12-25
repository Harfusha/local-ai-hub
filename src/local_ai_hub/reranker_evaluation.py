"""Explicit offline-only reranker for source-anchored evaluation tools.

This separate type forces local-only model loading and disables every
configured download path. The server's configured reranker also runs without
an evaluation receipt; it uses the normal runtime and resource checks.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .reranker import Reranker
from .reranker_contracts import BGE_RERANKER, BGE_REVISION, BGE_WEIGHT_SHA256


# The exact stock model alone exceeds 2 GiB. Keep the larger bound confined to
# the opt-in CPU qualification benchmark, never the ordinary/runtime reranker.
_OFFLINE_STOCK_SNAPSHOT_MAX_BYTES = 3 * 1024 * 1024 * 1024


def _pinned_stock_cpu(models: dict[str, Any]) -> bool:
    return (models.get("reranker") == BGE_RERANKER
            and models.get("reranker_revision") == BGE_REVISION
            and models.get("reranker_sha256") == BGE_WEIGHT_SHA256
            and models.get("reranker_backend") == "torch"
            and models.get("reranker_device") == "cpu")


class OfflineEvaluationReranker(Reranker):
    """Reranker scoped to explicit offline evaluation; never downloads models."""

    def __init__(self, config: dict[str, Any] | None = None, *, training_collector: Any = None,
                 capture_stock_identity: bool = False):
        if type(capture_stock_identity) is not bool:
            raise ValueError("capture_stock_identity must be a boolean")
        scoped = dict(config) if isinstance(config, dict) else {}
        models = scoped.get("models", {})
        models = dict(models) if isinstance(models, dict) else {}
        models["allow_hf_downloads"] = False
        scoped["models"] = models
        if capture_stock_identity:
            if not _pinned_stock_cpu(models):
                raise ValueError("offline identity capture requires the exact pinned stock CPU reranker")
            scoped["_capture_reranker_digest"] = True
        self._capture_stock_identity = capture_stock_identity
        super().__init__(scoped, training_collector=training_collector)

    def _capture_snapshot_max_bytes(self, snapshot: Path) -> int:
        if not self._capture_stock_identity:
            return super()._capture_snapshot_max_bytes(snapshot)
        models = self.config.get("models", {})
        if (not isinstance(models, dict) or not _pinned_stock_cpu(models)
                or models.get("allow_hf_downloads") is not False
                or self.model_name != BGE_RERANKER or self.backend != "torch" or self.device != "cpu"
                or snapshot.name != BGE_REVISION or snapshot.parent.name != "snapshots"
                or snapshot.parent.parent.name != f"models--{BGE_RERANKER.replace('/', '--')}"):
            raise ValueError("offline identity capture requires the exact pinned stock CPU snapshot")
        return _OFFLINE_STOCK_SNAPSHOT_MAX_BYTES
