"""Cancellation-aware waits for RAG indexing ownership."""
from __future__ import annotations

from contextlib import contextmanager
import time
from typing import Any, Iterator

from .async_jobs import capture_job_cancellation
from .client import CURRENT_REQUEST_CANCEL_EVENT
from .monotonic_deadline import current_deadline
from .request_budget import current_execution_budget


class RAGIndexWait:
    def __init__(self, should_yield: Any, timeout_seconds: float) -> None:
        self.should_yield = should_yield
        self.cancel = CURRENT_REQUEST_CANCEL_EVENT.get()
        self.job_cancel = capture_job_cancellation()
        self.deadline = current_deadline()
        self.budget = current_execution_budget()
        self.until = time.monotonic() + max(0.0, timeout_seconds)
        if self.deadline is not None:
            self.until = min(self.until, self.deadline.deadline)
        if self.budget is not None:
            self.until = min(self.until, self.budget.deadline.deadline)

    def scope_key(self) -> tuple[int, ...]:
        return tuple(map(id, (self.should_yield, self.cancel, self.job_cancel, self.deadline, self.budget)))

    def stopped(self, *, coalesced: bool, check_wait_limit: bool = True) -> dict[str, Any] | None:
        if (self.cancel is not None and self.cancel.is_set()) or (self.job_cancel is not None and self.job_cancel()):
            return {"success": False, "cancelled": True, "coalesced": coalesced,
                    "terminal": True, "retryable": False}
        if callable(self.should_yield) and self.should_yield():
            return {"success": True, "preempted": True, "coalesced": coalesced, "processed_paths": []}
        caller_expired = ((self.deadline is not None and self.deadline.is_expired)
                          or (self.budget is not None and self.budget.deadline.is_expired))
        if caller_expired or (check_wait_limit and time.monotonic() >= self.until):
            if coalesced:
                return {"success": False, "error": "shared RAG indexing is still running",
                        "coalesced": True, "in_progress": True, "outcome_unknown": True,
                        "terminal": True, "retryable": False}
            return {"success": False, "error": "timed out waiting for the RAG workspace",
                    "operation_not_started": True, "terminal": caller_expired, "retryable": not caller_expired}
        return None

    @contextmanager
    def workspace_lock(self, lock: Any) -> Iterator[dict[str, Any] | None]:
        acquired = False
        try:
            while True:
                stopped = self.stopped(coalesced=False, check_wait_limit=False)
                if stopped is not None:
                    yield stopped
                    return
                if lock.acquire(blocking=False):
                    acquired = True
                    break
                stopped = self.stopped(coalesced=False)
                if stopped is not None:
                    yield stopped
                    return
                if lock.acquire(timeout=min(0.05, max(0.0, self.until - time.monotonic()))):
                    acquired = True
                    break
            yield self.stopped(coalesced=False, check_wait_limit=False)
        finally:
            if acquired:
                lock.release()


class RAGIndexStopped(RuntimeError):
    def __init__(self, result: dict[str, Any]) -> None:
        super().__init__("RAG indexing stopped before publication")
        self.result = result


def check_rag_index_active() -> None:
    cancel = CURRENT_REQUEST_CANCEL_EVENT.get()
    job_cancel = capture_job_cancellation()
    if (cancel is not None and cancel.is_set()) or (job_cancel is not None and job_cancel()):
        raise RAGIndexStopped({"success": False, "cancelled": True,
                               "terminal": True, "retryable": False})
    deadline = current_deadline()
    if deadline is not None and deadline.is_expired:
        raise RAGIndexStopped({"success": False, "timed_out": True, "error_code": "rag_deadline_exceeded",
                               "terminal": True, "retryable": False})
    budget = current_execution_budget()
    if budget is not None:
        from .request_budget import BudgetExceededError
        try:
            budget.check("RAG publication")
        except BudgetExceededError as error:
            raise RAGIndexStopped(error.result()) from error
