"""Shared durable dispatch for task-specific model-training adapters."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from .model_pipeline import ModelPipelineStore


class TrainingYield(Exception):
    """A worker stopped at a durable checkpoint after a control request."""

    def __init__(self, checkpoint: Mapping[str, Any]) -> None:
        super().__init__("training yielded at checkpoint")
        self.checkpoint = dict(checkpoint)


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
        """Persist a checkpoint and acknowledge a cooperative pause request."""
        if not isinstance(checkpoint, Mapping):
            raise ValueError("training checkpoint must be an object")
        current = self.store.get_job(job_id)
        if current is None:
            raise KeyError(job_id)
        if current["revision"] != expected_revision:
            raise ValueError("job revision changed; reload before checkpointing")
        if current["state"] != "running":
            raise ValueError("checkpoint requires a running job")
        if current.get("control_request") == "cancel":
            raise ValueError("job cancellation is requested; return from the trainer")
        return self.store.checkpoint_job(job_id, checkpoint, expected_revision=expected_revision)

    def request_control(self, job_id: str, operation: str, *, expected_revision: int) -> dict[str, Any]:
        """Persist a fenced control request; this never starts or interrupts a trainer."""
        return self.store.request_job_control(job_id, operation, expected_revision=expected_revision)

    def resume(self, job_id: str, *, expected_revision: int) -> dict[str, Any]:
        """Requeue a paused or failed job without starting its trainer."""
        return self.request_control(job_id, "resume", expected_revision=expected_revision)

    def _finish_worker(self, job_id: str, checkpoint: Mapping[str, Any], *, error: Exception | None = None) -> dict[str, Any]:
        for _ in range(8):
            current = self.store.get_job(job_id)
            if current is None:
                raise KeyError(job_id)
            state = current["state"]
            if state == "complete" or state == "cancelled" or (state == "paused" and error is None):
                return {**current["checkpoint"], "job_id": job_id, "state": state,
                        "revision": current["revision"], "reused": False}
            if state not in {"running", "paused"}:
                raise ValueError(f"job changed while trainer was running: {state}")
            request = current.get("control_request") if state == "running" else None
            if error is not None:
                target = "cancelled" if request == "cancel" else "failed"
                saved_checkpoint = current["checkpoint"] or {"error_type": type(error).__name__}
            else:
                target = "cancelled" if request == "cancel" else "paused" if request == "pause" or state == "paused" else "complete"
                saved_checkpoint = (
                    current["checkpoint"] if target in {"paused", "cancelled"}
                    and current.get("checkpoint_acknowledged") else dict(checkpoint)
                )
            try:
                revision = self.store.save_job(
                    job_id, current["recipe"], current["manifest_sha256"], target,
                    saved_checkpoint, expected_revision=current["revision"],
                )
            except ValueError:
                latest = self.store.get_job(job_id)
                if latest is not None and latest["revision"] != current["revision"]:
                    continue
                raise
            return {**saved_checkpoint, "job_id": job_id, "state": target,
                    "revision": revision, "reused": False}
        raise ValueError("job changed repeatedly while trainer was returning")

    def run(self, job_id: str, *, admit: Callable[[Mapping[str, Any]], bool] | None = None) -> dict[str, Any]:
        current = self.store.get_job(job_id)
        if current is None:
            raise KeyError(job_id)
        if current["state"] == "complete":
            return {**current["checkpoint"], "job_id": job_id, "state": "complete",
                    "revision": current["revision"], "reused": True}
        if current["state"] == "running":
            raise ValueError("job is already running; inspect its receipt before retrying")
        if current["state"] != "queued":
            if current["state"] in {"paused", "failed"}:
                raise ValueError("resume must requeue a paused or failed job before run")
            raise ValueError(f"job cannot run from state {current['state']}")
        trainer_id = current["recipe"].get("trainer")
        trainer = self._trainers.get(trainer_id) if isinstance(trainer_id, str) else None
        if trainer is None:
            raise ValueError(f"no trainer adapter registered for {trainer_id!r}")
        if not callable(admit):
            raise ValueError("an explicit resource admission callback is required")
        if admit(current["recipe"]) is not True:
            raise ValueError("training resource admission denied")
        revision = self.store.save_job(job_id, current["recipe"], current["manifest_sha256"],
                                       "running", current["checkpoint"], expected_revision=current["revision"])

        def checkpoint_writer(checkpoint: Mapping[str, Any], *, expected_revision: int) -> dict[str, Any]:
            saved = self.checkpoint_running_job(
                job_id, checkpoint, expected_revision=expected_revision
            )
            running["revision"] = saved["revision"]
            running["state"] = "running"
            running["checkpoint"] = dict(checkpoint)
            running["control_request"] = saved["control_request"]
            running["checkpoint_acknowledged"] = True
            return saved

        def control_status() -> dict[str, Any]:
            latest = self.store.get_job(job_id)
            if latest is None:
                raise KeyError(job_id)
            return {"state": latest["state"], "revision": latest["revision"],
                    "control_request": latest.get("control_request"),
                    "checkpoint_acknowledged": latest.get("checkpoint_acknowledged", False)}

        running = {
            **current,
            "state": "running",
            "revision": revision,
            "checkpoint_writer": checkpoint_writer,
            "control_status": control_status,
        }
        try:
            checkpoint = trainer(running)
            if not isinstance(checkpoint, Mapping):
                raise ValueError("trainer adapter must return a checkpoint object")
        except TrainingYield as yielded:
            return self._finish_worker(job_id, yielded.checkpoint)
        except Exception as exc:
            finished = self._finish_worker(job_id, {}, error=exc)
            if finished["state"] == "cancelled":
                return finished
            raise
        return self._finish_worker(job_id, checkpoint)
