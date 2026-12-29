"""Bounded advisory detection of checkpoint repetition and churn.

No checkpoint is proof of completed work. The trace records only hashes,
not free text or source, and cannot affect the canonical completion gate.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

PROGRESS_STATE_KEY = "_verified_execution_progress"
TRACE_VERSION = 2
MAX_CHECKPOINT_SAMPLES = 8
WINDOW_SECONDS = 900
CHECKPOINT_CHURN_THRESHOLD = 6
CHECKPOINT_CHURN_MIN_UNIQUE = 4
MAX_COMPLETION_ATTEMPT_EVENTS = 128
COMPLETION_ATTEMPT_KIND = "task.completion_attempted"
REPEATED_COMPLETION_ATTEMPT_THRESHOLD = 3


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True,
                                     separators=(",", ":")).encode("ascii")).hexdigest()


def progress_epoch(task: Any) -> str:
    state_data = task.checkpoint.state_data
    return _digest({
        "owner": task.owner,
        "revision": state_data.get("contract_revision", 1),
        "repository_revision": state_data.get("repository_revision", ""),
        "mutation_generation": state_data.get("mutation_generation", 0),
        "receipts": dict(task.verification_receipts),
    })


def completion_attempt_epoch(task: Any, repository_revision: str) -> str:
    return _digest({
        "progress_epoch": progress_epoch(task),
        "repository_revision": repository_revision,
    })


def record_completion_attempt(
    state_store: Any, task: Any, *, repository_revision: str, actor: str,
    idempotency_key: str = "", now: float | None = None,
) -> Any:
    """Persist a metadata-only attempt in the existing task event stream."""
    from .agent_events import AgentEvent

    task_id = getattr(task, "task_id", "")
    if type(task_id) is not str or not task_id.strip() or not callable(getattr(state_store, "append", None)):
        raise ValueError("completion attempt audit is unavailable")
    key = ""
    if idempotency_key:
        digest = hashlib.sha256(f"{task_id}\0{idempotency_key}".encode("utf-8")).hexdigest()
        key = f"completion_attempt_{digest}"
    event = AgentEvent.create(
        stream_id=f"task:{task_id}", kind=COMPLETION_ATTEMPT_KIND,
        payload={"epoch": completion_attempt_epoch(task, repository_revision)},
        idempotency_key=key, actor=actor, created_at=now,
    )
    return state_store.append(event, strict_idempotency=True)


def repeated_completion_attempt_count(
    state_store: Any, task: Any, *, repository_revision: str, now: float,
) -> int | None:
    """Count recent attempts for the same evidence epoch; None means history is incomplete."""
    event_page = getattr(state_store, "event_page", None)
    if not callable(event_page):
        return None
    stream_id = f"task:{getattr(task, 'task_id', '')}"
    try:
        latest = event_page(stream_id, after_seq=0, limit=1)
        if not isinstance(latest, Mapping) or latest.get("success") is not True:
            return None
        last_seq = latest.get("last_seq")
        if type(last_seq) is not int or last_seq < 0:
            return None
        if last_seq == 0:
            return 0
        after_seq = max(0, last_seq - MAX_COMPLETION_ATTEMPT_EVENTS)
        page = event_page(
            stream_id, after_seq=after_seq, limit=MAX_COMPLETION_ATTEMPT_EVENTS,
            through_seq=last_seq,
        )
        if (not isinstance(page, Mapping) or page.get("success") is not True or page.get("has_more") is True
                or page.get("cursor_reset") is True or page.get("gap_ranges")):
            return None
        epoch = completion_attempt_epoch(task, repository_revision)
        return sum(
            1 for event in page.get("events", [])
            if (isinstance(event, Mapping) and event.get("kind") == COMPLETION_ATTEMPT_KIND
                and isinstance(event.get("payload"), Mapping)
                and event["payload"].get("epoch") == epoch
                and type(event.get("created_at")) in (int, float)
                and now - WINDOW_SECONDS <= event["created_at"] <= now)
        )
    except (OSError, RuntimeError, TypeError, ValueError):
        return None


def _valid_trace(raw: Any, epoch: str, now: float) -> list[dict[str, Any]]:
    if (not isinstance(raw, Mapping) or raw.get("version") != TRACE_VERSION
            or raw.get("epoch") != epoch):
        return []
    samples = raw.get("samples")
    if type(samples) is not list or len(samples) > MAX_CHECKPOINT_SAMPLES:
        return []
    result = []
    for sample in samples:
        if (type(sample) is not dict or set(sample) != {"digest", "time", "request"}
                or type(sample["digest"]) is not str or len(sample["digest"]) != 64
                or type(sample["request"]) is not str or len(sample["request"]) not in (0, 64)
                or type(sample["time"]) not in (int, float)):
            return []
        if now - WINDOW_SECONDS <= sample["time"] <= now:
            result.append(sample)
    return result


def observe_checkpoint(task: Any, checkpoint: Any, *, now: float,
                       idempotency_key: str = "") -> dict[str, Any]:
    epoch = progress_epoch(task)
    samples = _valid_trace(task.checkpoint.state_data.get(PROGRESS_STATE_KEY), epoch, now)
    request = _digest(idempotency_key) if idempotency_key else ""
    if request and any(sample["request"] == request for sample in samples):
        return {"version": TRACE_VERSION, "epoch": epoch, "samples": samples}
    digest = _digest({
        "phase": checkpoint.phase,
        "next_action": checkpoint.next_action,
        "paths": sorted(set(checkpoint.affected_paths)),
        "blockers": sorted(set(checkpoint.blockers)),
    })
    return {"version": TRACE_VERSION, "epoch": epoch, "samples": [*samples, {
        "digest": digest, "time": now, "request": request,
    }][-MAX_CHECKPOINT_SAMPLES:]}


def repeated_checkpoint_count(task: Any, *, now: float) -> int:
    """Count repetitions of the latest pattern in the current evidence epoch."""
    samples = _valid_trace(task.checkpoint.state_data.get(PROGRESS_STATE_KEY),
                           progress_epoch(task), now)
    if not samples:
        return 0
    latest = samples[-1]["digest"]
    return sum(sample["digest"] == latest for sample in samples)


def checkpoint_churn_count(task: Any, *, now: float) -> int:
    """Flag varied checkpoint churn without a receipt in the current evidence epoch."""
    samples = _valid_trace(task.checkpoint.state_data.get(PROGRESS_STATE_KEY),
                           progress_epoch(task), now)
    digests = {sample["digest"] for sample in samples}
    return len(samples) if (len(samples) >= CHECKPOINT_CHURN_THRESHOLD
                            and len(digests) >= CHECKPOINT_CHURN_MIN_UNIQUE) else 0


def repeated_checkpoint_cycle_count(task: Any, *, now: float) -> int:
    """Count a recent alternating checkpoint cycle without treating new evidence as repetition."""
    samples = _valid_trace(task.checkpoint.state_data.get(PROGRESS_STATE_KEY),
                           progress_epoch(task), now)
    digests = [sample["digest"] for sample in samples]
    repeated = 0
    for period in range(2, min(4, len(digests) // 2) + 1):
        start = len(digests) - 1
        while start >= period and digests[start] == digests[start - period]:
            start -= 1
        matched = len(digests) - 1 - start
        # A constant suffix is a stalled step, not an alternating cycle.
        if matched >= period and len(set(digests[-period:])) > 1:
            repeated = max(repeated, period + matched)
    return repeated
