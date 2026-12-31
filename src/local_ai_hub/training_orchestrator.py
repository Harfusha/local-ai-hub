"""Shared durable dispatch for task-specific model-training adapters."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from .model_pipeline import ModelPipelineStore


Trainer = Callable[[Mapping[str, Any]], Mapping[str, Any]]


class TrainingOrchestrator:
    """Run registered role trainers through the shared revisioned job store.

    Dataset and recipe identity stay fixed per job ID. A role-specific worker
    owns model, hardware, and checkpoint details; this layer owns durable state,
    admission, idempotency, and failure recording.
    """

    def __init__(self, store: ModelPipelineStore) -> None:
        self.store = store
        self._trainers: dict[str, Trainer] = {}

    def register(self, trainer_id: str, trainer: Trainer) -> None:
        if not isinstance(trainer_id, str) or not trainer_id or not callable(trainer):
            raise ValueError("trainer registration needs an ID and callable worker")
        if trainer_id in self._trainers:
            raise ValueError("trainer ID is already registered")
        self._trainers[trainer_id] = trainer

    def enqueue(self, job_id: str, recipe: Mapping[str, Any], manifest_sha256: str) -> dict[str, Any]:
        current = self.store.get_job(job_id)
        if current is None:
            revision = self.store.save_job(job_id, recipe, manifest_sha256, "queued")
            return {"job_id": job_id, "state": "queued", "revision": revision, "reused": False}
        if current["recipe"] != dict(recipe) or current["manifest_sha256"] != manifest_sha256:
            raise ValueError("job recipe and manifest are immutable; create a new job ID")
        return {"job_id": job_id, "state": current["state"], "revision": current["revision"], "reused": True}

    def run(self, job_id: str, *, admit: Callable[[Mapping[str, Any]], bool] | None = None) -> dict[str, Any]:
        current = self.store.get_job(job_id)
        if current is None:
            raise KeyError(job_id)
        if current["state"] == "complete":
            return {"job_id": job_id, "state": "complete", "revision": current["revision"],
                    **current["checkpoint"], "reused": True}
        if current["state"] == "running":
            raise ValueError("job is already running; inspect its receipt before retrying")
        if current["state"] not in {"queued", "paused", "failed"}:
            raise ValueError(f"job cannot run from state {current['state']}")
        trainer_id = current["recipe"].get("trainer")
        trainer = self._trainers.get(trainer_id) if isinstance(trainer_id, str) else None
        if trainer is None:
            raise ValueError(f"no trainer adapter registered for {trainer_id!r}")
        if admit is not None and admit(current["recipe"]) is not True:
            raise ValueError("training resource admission denied")
        revision = current["revision"]
        if current["state"] == "failed":
            revision = self.store.save_job(job_id, current["recipe"], current["manifest_sha256"],
                                           "queued", current["checkpoint"], expected_revision=revision)
        elif current["state"] not in {"queued", "paused"}:
            raise ValueError(f"job cannot run from state {current['state']}")
        revision = self.store.save_job(job_id, current["recipe"], current["manifest_sha256"],
                                       "running", current["checkpoint"], expected_revision=revision)
        running = {**current, "state": "running", "revision": revision}
        try:
            checkpoint = trainer(running)
            if not isinstance(checkpoint, Mapping):
                raise ValueError("trainer adapter must return a checkpoint object")
            revision = self.store.save_job(job_id, current["recipe"], current["manifest_sha256"],
                                           "complete", checkpoint, expected_revision=revision)
        except Exception as exc:
            self.store.save_job(job_id, current["recipe"], current["manifest_sha256"],
                                "failed", {"error_type": type(exc).__name__}, expected_revision=revision)
            raise
        return {"job_id": job_id, "state": "complete", "revision": revision,
                **dict(checkpoint), "reused": False}
