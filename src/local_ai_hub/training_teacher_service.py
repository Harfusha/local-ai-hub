"""Admission-gated background dispatch for the persistent local teacher queue."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from .training_teacher_worker import OllamaTeacherGenerator, TeacherQueueWorker


def schedule_teacher_queue_item(app: Any, queue_id: str) -> dict[str, Any]:
    """Schedule one exact queue item through Hub's low-priority model scheduler.

    The worker runs only inside the scheduler callback. The scheduler owns mode,
    foreground-priority, capacity, and dispatch admission. Configuration must
    explicitly enable a teacher model and pin its revision; no model is pulled.
    """
    if not isinstance(queue_id, str) or not queue_id.strip() or len(queue_id) > 160:
        raise ValueError("queue_id must be a non-empty exact queue identifier")
    store = getattr(app, "model_pipeline", None)
    scheduler = getattr(app, "scheduler", None)
    runtime = getattr(app, "runtime", None)
    config = getattr(app, "config", {})
    capture = config.get("training_capture", {}) if isinstance(config, Mapping) else {}
    capture = capture if isinstance(capture, Mapping) else {}
    teacher = capture.get("teacher", {})
    teacher = teacher if isinstance(teacher, Mapping) else {}
    if teacher.get("enabled") is not True:
        raise PermissionError("local training teacher is disabled by configuration")
    model_id, revision = teacher.get("model"), teacher.get("revision")
    if not isinstance(model_id, str) or not model_id.strip() or not isinstance(revision, str) or not revision.strip():
        raise ValueError("enabled teacher needs exact model and revision")
    num_predict = teacher.get("num_predict", 1024)
    if type(num_predict) is not int or not 128 <= num_predict <= 8192:
        raise ValueError("teacher.num_predict must be an integer from 128 through 8192")
    lease_seconds = teacher.get("lease_seconds", 300)
    if type(lease_seconds) is not int or not 10 <= lease_seconds <= 3600:
        raise ValueError("teacher.lease_seconds must be an integer from 10 through 3600")
    max_repairs = teacher.get("max_repairs", 2)
    if type(max_repairs) is not int or not 0 <= max_repairs <= 5:
        raise ValueError("teacher.max_repairs must be an integer from 0 through 5")
    if store is None or not callable(getattr(store, "get_teacher_job", None)):
        raise RuntimeError("shared model pipeline store is unavailable")
    if scheduler is None or not callable(getattr(scheduler, "enqueue", None)):
        raise RuntimeError("Hub scheduler is unavailable")
    if not callable(getattr(runtime, "chat", None)):
        raise RuntimeError("configured local chat runtime is unavailable")
    queued = store.get_teacher_job(queue_id, retrieval_authorized=True)
    if queued is None:
        raise KeyError(queue_id)
    if queued.get("status") not in {"queued", "paused"}:
        raise ValueError("teacher queue item is not available for background dispatch")

    worker_id = f"hub-teacher-{uuid.uuid4().hex}"
    generator = OllamaTeacherGenerator(runtime, model_id, revision, num_predict=num_predict)

    def execute() -> dict[str, Any]:
        worker = TeacherQueueWorker(
            store, worker_id, generator, model_id=model_id, model_revision=revision,
            # This callback is reached only after scheduler dispatch admission.
            admit=lambda _task: True,
            lease_seconds=lease_seconds,
            max_repairs=max_repairs,
        )
        return worker.run_one(queue_id)

    job = scheduler.enqueue(
        model_id, source="model_training_teacher", execute=execute,
        priority=0, background=True,
    )
    return {
        "success": True,
        "status": "scheduled",
        "queue_id": queue_id,
        "scheduler_job_id": getattr(job, "id", None),
        "background": True,
    }
