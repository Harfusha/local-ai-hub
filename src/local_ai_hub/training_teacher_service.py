"""Admission-gated background dispatch for the persistent local teacher queue."""

from __future__ import annotations

import math
import threading
import time
import uuid
import weakref
from collections.abc import Mapping
from typing import Any

from .training_teacher_worker import OllamaTeacherGenerator, TeacherQueueWorker

# Scheduler jobs remain queued before the persistent worker claims them.
# Reuse their live handles to avoid duplicate admission requests in this host.
_scheduled_lock = threading.Lock()
_scheduled: dict[tuple[int, str], tuple[Any, Any, Any]] = {}


def _store_reference(store: Any) -> Any:
    try:
        return weakref.ref(store)
    except TypeError:
        # Some extension-backed stores do not support weak references. Holding
        # those objects is bounded by the same scheduler tracking cap.
        return lambda: store


def _enqueue_once(scheduler: Any, store: Any, queue_id: str, model_id: str, execute: Any) -> Any:
    key = (id(store), queue_id)
    with _scheduled_lock:
        for old_key, (store_ref, _, job) in list(_scheduled.items()):
            if store_ref() is None or job.done.is_set():
                del _scheduled[old_key]
        existing = _scheduled.get(key)
        if existing is not None:
            store_ref, _, old_job = existing
            if store_ref() is store:
                return old_job
            # Object IDs can be reused after a store is collected. Do not let a
            # stale handle for the prior store suppress the new store's work.
            del _scheduled[key]
        if len(_scheduled) >= 1024:
            raise RuntimeError("teacher scheduler tracking capacity reached")
        job = scheduler.enqueue(model_id, source="model_training_teacher", execute=execute,
                                priority=0, background=True)
        if callable(getattr(getattr(job, "done", None), "is_set", None)):
            _scheduled[key] = (_store_reference(store), scheduler, job)
        return job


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
    by_task_configured = "by_task" in teacher
    by_task = teacher.get("by_task")
    if by_task_configured:
        allowed_tasks = {"decision", "embedding", "preprocessing"}
        if (not isinstance(by_task, Mapping) or not by_task
                or any(type(key) is not str or key not in allowed_tasks for key in by_task)):
            raise ValueError("teacher.by_task must map supported tasks to pinned routes")
        for route in by_task.values():
            if (not isinstance(route, Mapping) or len(route) != 2
                    or any(key not in ("model", "revision") for key in route)):
                raise ValueError("each teacher.by_task route needs only model and revision")
            if any(type(route.get(key)) is not str or not route[key].strip()
                   for key in ("model", "revision")):
                raise ValueError("each teacher.by_task route needs nonblank model and revision")
    num_predict = teacher.get("num_predict", 1024)
    if type(num_predict) is not int or not 128 <= num_predict <= 8192:
        raise ValueError("teacher.num_predict must be an integer from 128 through 8192")
    lease_seconds = teacher.get("lease_seconds", 300)
    if type(lease_seconds) is not int or not 10 <= lease_seconds <= 3600:
        raise ValueError("teacher.lease_seconds must be an integer from 10 through 3600")
    max_repairs = teacher.get("max_repairs", 2)
    if type(max_repairs) is not int or not 0 <= max_repairs <= 3:
        raise ValueError("teacher.max_repairs must be an integer from 0 through 3")
    if store is None or not callable(getattr(store, "get_teacher_job", None)):
        raise RuntimeError("shared model pipeline store is unavailable")
    if scheduler is None or not callable(getattr(scheduler, "enqueue", None)):
        raise RuntimeError("Hub scheduler is unavailable")
    if not callable(getattr(runtime, "chat", None)):
        raise RuntimeError("configured local chat runtime is unavailable")
    queued = store.get_teacher_job(queue_id, retrieval_authorized=True)
    if queued is None:
        raise KeyError(queue_id)
    expiry = queued.get("lease_expires")
    expired = (queued.get("status") == "running" and type(expiry) in (int, float)
               and math.isfinite(expiry) and expiry <= time.time())
    if queued.get("status") not in {"queued", "paused"} and not expired:
        raise ValueError("teacher queue item is not available for background dispatch")
    # The worker must still atomically claim the job after scheduler admission.
    # An expired lease observed here does not authorize replacing a renewed claim.
    queued_task = queued.get("task")
    if type(queued_task) is not str or queued_task not in {"decision", "embedding", "preprocessing"}:
        raise ValueError("teacher queue item has invalid task metadata")
    if by_task_configured:
        route = by_task.get(queued_task)
        if route is None:
            raise ValueError("teacher.by_task has no route for queued task")
        model_id, revision = route["model"], route["revision"]
    else:
        model_id, revision = teacher.get("model"), teacher.get("revision")
        if (type(model_id) is not str or not model_id.strip()
                or type(revision) is not str or not revision.strip()):
            raise ValueError("enabled teacher needs exact model and revision")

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
        result = worker.run_one(queue_id)
        review = teacher.get("review", {})
        if result.get("status") == "verified" and isinstance(review, Mapping) and review.get("enabled") is True:
            from .teacher_review_service import schedule_teacher_review

            try:
                result["independent_review"] = schedule_teacher_review(app, queue_id)
            except (ValueError, KeyError, RuntimeError, PermissionError) as exc:
                # The primary result is already durable. Review can be scheduled explicitly later.
                result["independent_review"] = {"status": "not_scheduled", "error_type": type(exc).__name__}
        return result

    job = _enqueue_once(scheduler, store, queue_id, model_id, execute)
    return {
        "success": True,
        "status": "scheduled",
        "queue_id": queue_id,
        "scheduler_job_id": getattr(job, "id", None),
        "background": True,
    }


def schedule_teacher_queue_batch(app: Any, queue_ids: list[str]) -> dict[str, Any]:
    """Schedule an explicit bounded set through the same per-item admission path."""
    if (type(queue_ids) is not list or not 1 <= len(queue_ids) <= 16
            or any(type(item) is not str or len(item) != 32
                   or any(char not in "0123456789abcdef" for char in item) for item in queue_ids)
            or len(set(queue_ids)) != len(queue_ids)):
        raise ValueError("queue_ids must contain 1 through 16 distinct exact queue identifiers")
    results = []
    for queue_id in queue_ids:
        try:
            results.append(schedule_teacher_queue_item(app, queue_id))
        except PermissionError:
            raise
        except KeyError:
            results.append({"success": False, "queue_id": queue_id, "status": "not_found"})
        except ValueError:
            results.append({"success": False, "queue_id": queue_id, "status": "unavailable"})
        except RuntimeError:
            results.append({"success": False, "queue_id": queue_id, "status": "scheduler_unavailable"})
    count = sum(item["success"] for item in results)
    return {"success": count > 0, "scheduled_count": count, "results": results, "background": True}


def schedule_teacher_next_batch(app: Any, *, limit: int = 8, offset: int = 0,
                                task: str | None = None) -> dict[str, Any]:
    """Select a bounded queued window using observed signals, then request admission."""
    from .teacher_active_selection import select_teacher_candidates

    config = getattr(app, "config", {})
    capture = config.get("training_capture", {}) if isinstance(config, Mapping) else {}
    teacher = capture.get("teacher", {}) if isinstance(capture, Mapping) else {}
    if not isinstance(teacher, Mapping) or teacher.get("enabled") is not True:
        raise PermissionError("local training teacher is disabled by configuration")
    if (type(limit) is not int or not 1 <= limit <= 16 or type(offset) is not int
            or not 0 <= offset <= 1_000_000 or task not in (None, "decision", "embedding", "preprocessing")):
        raise ValueError("invalid active-learning selection bounds")
    store = getattr(app, "model_pipeline", None)
    if not callable(getattr(store, "list_teacher_queue", None)) or not callable(getattr(store, "get_record", None)):
        raise RuntimeError("shared model pipeline store is unavailable")
    rows = []
    scanned = 0
    cursor = offset
    # Offsets refer to the unfiltered queue. Only load matching samples.
    scan_limit = 1024 if task is not None else 128
    with _scheduled_lock:
        pending = {qid for (store_id, qid), (store_ref, _, job) in _scheduled.items()
                   if store_id == id(store) and store_ref() is store and not job.done.is_set()}
    while scanned < scan_limit and len(rows) < 128 and cursor <= 1_000_000:
        take = min(128, scan_limit - scanned)
        page = store.list_teacher_queue(status="queued", limit=take, offset=cursor)
        for job in page:
            scanned += 1
            cursor += 1
            if job["queue_id"] in pending or (task is not None and job["task"] != task):
                continue
            record = store.get_record(job["record_id"], retrieval_authorized=True)
            if record is not None:
                rows.append({**job, "sample": record["sample"], "group_id": record.get("group_id")})
            if len(rows) == 128:
                break
        if len(page) < take:
            break
    selected = select_teacher_candidates(rows, limit=limit, now=time.time())
    if not selected:
        return {"success": True, "status": "empty", "scheduled_count": 0, "selection": [], "results": [],
                "window_count": scanned, "next_offset": cursor}
    result = schedule_teacher_queue_batch(app, [item["queue_id"] for item in selected])
    return {**result, "selection": selected, "window_count": scanned, "next_offset": cursor}


def schedule_expired_teacher_batch(app: Any, *, limit: int = 8, offset: int = 0,
                                   task: str | None = None, confirm: bool = False) -> dict[str, Any]:
    """Explicitly request recovery of expired claims through normal admission.

    Expiry permits a new fenced claim. It does not prove a remote worker stopped.
    The operator must confirm recovery after checking the previous worker.
    """
    if confirm is not True:
        raise PermissionError("expired teacher recovery requires explicit confirmation")
    config = getattr(app, "config", {})
    capture = config.get("training_capture", {}) if isinstance(config, Mapping) else {}
    teacher = capture.get("teacher", {}) if isinstance(capture, Mapping) else {}
    if not isinstance(teacher, Mapping) or teacher.get("enabled") is not True:
        raise PermissionError("local training teacher is disabled by configuration")
    if (type(limit) is not int or not 1 <= limit <= 16 or type(offset) is not int
            or not 0 <= offset <= 1_000_000 or task not in (None, "decision", "embedding", "preprocessing")):
        raise ValueError("invalid expired teacher recovery bounds")
    store = getattr(app, "model_pipeline", None)
    if not callable(getattr(store, "list_teacher_queue", None)):
        raise RuntimeError("shared model pipeline store is unavailable")
    now = time.time()
    with _scheduled_lock:
        pending = {qid for (store_id, qid), (store_ref, _, job) in _scheduled.items()
                   if store_id == id(store) and store_ref() is store and not job.done.is_set()}
    page = store.list_teacher_queue(status="running", limit=min(128, 1_000_001 - offset), offset=offset)
    selected = []
    scanned = 0
    for job in page:
        scanned += 1
        expiry = job.get("lease_expires")
        if (job["queue_id"] in pending or (task is not None and job["task"] != task)
                or type(expiry) not in (int, float) or not math.isfinite(expiry) or expiry > now):
            continue
        selected.append(job["queue_id"])
        if len(selected) == limit:
            break
    result = (schedule_teacher_queue_batch(app, selected) if selected else
              {"success": True, "scheduled_count": 0, "results": [], "background": True})
    next_offset = offset + scanned
    return {**result, "window_count": scanned,
            "next_offset": next_offset if next_offset <= 1_000_000 else None,
            "recovery": "expired_claims_only"}
