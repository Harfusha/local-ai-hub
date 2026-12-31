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

    def checkpoint_running_job(
        self, job_id: str, checkpoint: Mapping[str, Any], *, expected_revision: int
    ) -> dict[str, Any]:
        """Persist a cooperative pause checkpoint against the running revision."""
        if not isinstance(checkpoint, Mapping):
            raise ValueError("training checkpoint must be an object")
        current = self.store.get_job(job_id)
        if current is None:
            raise KeyError(job_id)
        if current["revision"] != expected_revision:
            raise ValueError("job revision changed; reload before checkpointing")
        if current["state"] != "running":
            raise ValueError("checkpoint requires a running job")
        revision = self.store.save_job(
            job_id, current["recipe"], current["manifest_sha256"], "paused",
            checkpoint, expected_revision=expected_revision,
        )
        return {
            "job_id": job_id, "state": "paused", "revision": revision,
            "checkpoint": dict(checkpoint),
        }

    def run(self, job_id: str, *, admit: Callable[[Mapping[str, Any]], bool] | None = None) -> dict[str, Any]:
        current = self.store.get_job(job_id)
        if current is None:
            raise KeyError(job_id)
        if current["state"] == "complete":
            return {**current["checkpoint"], "job_id": job_id, "state": "complete",
                    "revision": current["revision"], "reused": True}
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
        active_revision = revision

        def checkpoint_writer(checkpoint: Mapping[str, Any], *, expected_revision: int) -> dict[str, Any]:
            nonlocal active_revision
            saved = self.checkpoint_running_job(
                job_id, checkpoint, expected_revision=expected_revision
            )
            active_revision = saved["revision"]
            running["revision"] = active_revision
            running["state"] = "paused"
            running["checkpoint"] = dict(checkpoint)
            return saved

        running = {
            **current,
            "state": "running",
            "revision": revision,
            "checkpoint_writer": checkpoint_writer,
        }
        try:
            checkpoint = trainer(running)
            if not isinstance(checkpoint, Mapping):
                raise ValueError("trainer adapter must return a checkpoint object")
            latest = self.store.get_job(job_id)
            if latest is None:
                raise KeyError(job_id)
            if latest["state"] == "paused":
                if latest["revision"] != active_revision:
                    raise ValueError("job changed while trainer was running")
                return {
                    **latest["checkpoint"],
                    "job_id": job_id, "state": "paused", "revision": latest["revision"],
                    "reused": False,
                }
            if latest["state"] != "running" or latest["revision"] != revision:
                raise ValueError("job changed while trainer was running")
            revision = self.store.save_job(job_id, current["recipe"], current["manifest_sha256"],
                                           "complete", checkpoint, expected_revision=revision)
        except Exception as exc:
            latest = self.store.get_job(job_id)
            if (latest is not None and latest["state"] in {"running", "paused"}
                    and latest["revision"] == active_revision):
                failed_checkpoint = latest["checkpoint"] or {"error_type": type(exc).__name__}
                failure_revision = latest["revision"]
                if latest["state"] == "paused":
                    failure_revision = self.store.save_job(
                        job_id, latest["recipe"], latest["manifest_sha256"], "running",
                        failed_checkpoint, expected_revision=failure_revision,
                    )
                self.store.save_job(
                    job_id, latest["recipe"], latest["manifest_sha256"], "failed",
                    failed_checkpoint, expected_revision=failure_revision,
                )
            raise
        return {**dict(checkpoint), "job_id": job_id, "state": "complete",
                "revision": revision, "reused": False}
