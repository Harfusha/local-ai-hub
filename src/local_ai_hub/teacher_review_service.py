"""Schedule independent teacher review through the Hub resource scheduler."""
from __future__ import annotations

from collections.abc import Mapping

from .teacher_review_queue import prepare_review, review_status, run_review
from .training_teacher_worker import OllamaTeacherGenerator


def get_teacher_review_status(app, queue_id: str) -> dict:
    store = getattr(app, "model_pipeline", None)
    if store is None or not callable(getattr(store, "get_teacher_job", None)):
        raise RuntimeError("shared model pipeline store is unavailable")
    reviews = review_status(store, queue_id)
    if store.get_teacher_job(queue_id, retrieval_authorized=True) is None:
        raise KeyError(queue_id)
    return {"success": True, "queue_id": queue_id, "reviews": reviews}


def schedule_teacher_review(app, queue_id: str) -> dict:
    config = getattr(app, "config", {})
    capture = config.get("training_capture", {}) if isinstance(config, Mapping) else {}
    teacher = capture.get("teacher", {}) if isinstance(capture, Mapping) else {}
    if not isinstance(teacher, Mapping) or teacher.get("enabled") is not True:
        raise PermissionError("local training teacher is disabled")
    review = teacher.get("review", {})
    if not isinstance(review, Mapping) or review.get("enabled") is not True:
        raise PermissionError("independent teacher review is disabled")
    if type(queue_id) is not str or len(queue_id) != 32 or any(c not in "0123456789abcdef" for c in queue_id):
        raise ValueError("invalid teacher queue identity")
    model, revision = review.get("model"), review.get("revision")
    tokens, lease = review.get("num_predict", 1024), review.get("lease_seconds", 300)
    if type(tokens) is not int or not 128 <= tokens <= 8192 or type(lease) is not int or not 10 <= lease <= 3600:
        raise ValueError("invalid independent review limits")
    store, scheduler, runtime = (getattr(app, key, None) for key in ("model_pipeline", "scheduler", "runtime"))
    if store is None or not callable(getattr(scheduler, "enqueue", None)) or not callable(getattr(runtime, "chat", None)):
        raise RuntimeError("local review resources unavailable")
    generator = OllamaTeacherGenerator(runtime, model, revision, num_predict=tokens)
    handle = prepare_review(store, queue_id, model, revision)
    if handle["status"] in ("agreement", "disagreement", "invalid"):
        return {"success": True, "status": handle["status"], "queue_id": queue_id}

    from .training_teacher_service import _enqueue_once

    def execute():
        return run_review(store, handle, generator, lease_seconds=lease)

    key = "review:" + handle["primary_sha256"] + ":" + model + ":" + revision
    job = _enqueue_once(scheduler, store, key, model, execute)
    return {"success": True, "status": "scheduled", "queue_id": queue_id,
            "scheduler_job_id": getattr(job, "id", None), "background": True}
