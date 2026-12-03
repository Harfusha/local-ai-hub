from __future__ import annotations

import math
import threading
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, asdict, field
from typing import Any, Callable, Iterator

from .budget import estimate_tokens


@dataclass
class RequestBudgetBinding:
    snapshot: dict[str, Any]
    reserve: Callable[[int, int], dict[str, Any]] | None = None
    reserve_child: Callable[[int, int, int, Any], dict[str, Any]] | None = None
    lock: Any = field(default_factory=threading.RLock)


_CURRENT_REQUEST_BUDGET: ContextVar[RequestBudgetBinding | None] = ContextVar(
    "current_request_budget", default=None,
)


@dataclass
class RequestBudget:
    """Durable reservation ledger for one async request and its retries."""

    budget_id: str
    deadline_at: float
    completion_reserve_seconds: float
    input_tokens_per_attempt: int
    output_tokens_per_attempt: int
    calls_per_attempt: int
    input_tokens_limit: int
    output_tokens_limit: int
    calls_limit: int
    retries_limit: int
    input_tokens_reserved: int = 0
    output_tokens_reserved: int = 0
    calls_reserved: int = 0
    retries_reserved: int = 0
    provider_input_reserved: int = 0
    provider_output_reserved: int = 0
    provider_calls_reserved: int = 0

    @classmethod
    def create(
        cls, action: str, payload: dict[str, Any], *, max_attempts: int,
        deadline_seconds: float, completion_reserve_seconds: float,
        fallback_calls: int = 3, review_segments: int = 32,
    ) -> "RequestBudget":
        attempts = max(1, int(max_attempts))
        tasks = payload.get("tasks") if action == "batch" else None
        nested_calls = max(1, len(tasks)) if isinstance(tasks, list) else 1
        fallbacks = max(1, min(16, int(fallback_calls)))
        segments = max(1, min(64, int(review_segments)))
        calls = nested_calls * fallbacks
        if action == "review_diff":
            calls = (segments + 1) * fallbacks
        if isinstance(tasks, list):
            output_tokens = sum(
                max(64, _positive_int(item.get("max_tokens"), 4096)) if isinstance(item, dict) else 4096
                for item in tasks
            ) * fallbacks
        else:
            defaults = {
                "delegate": 4096, "reason": 4096, "review": 8192, "review_diff": 8192,
                "second_opinion": 4096, "compress": 650,
            }
            output_tokens = max(64, _positive_int(payload.get("max_tokens"), defaults.get(action, 1200)))
            output_tokens *= calls
        task_context_tokens = (
            min(128_000, max(1, _positive_int(payload.get("max_tokens"), 4000)))
            if str(payload.get("task_id") or "").strip() else 0
        )
        input_tokens = (estimate_tokens(str(payload)) + 2048 * nested_calls + task_context_tokens) * fallbacks
        if action == "review_diff":
            input_tokens = (estimate_tokens(str(payload)) + 8192 * segments) * fallbacks
        return cls(
            budget_id=uuid.uuid4().hex,
            deadline_at=time.time() + max(1.0, float(deadline_seconds)),
            completion_reserve_seconds=max(0.0, float(completion_reserve_seconds)),
            input_tokens_per_attempt=input_tokens,
            output_tokens_per_attempt=output_tokens,
            calls_per_attempt=calls,
            input_tokens_limit=input_tokens * attempts,
            output_tokens_limit=output_tokens * attempts,
            calls_limit=calls * attempts,
            retries_limit=attempts - 1,
        )

    @classmethod
    def from_snapshot(cls, value: Any) -> "RequestBudget | None":
        if not isinstance(value, dict):
            return None
        try:
            budget = cls(**value)
        except (TypeError, ValueError):
            return None
        if (
            not isinstance(budget.budget_id, str) or not budget.budget_id
            or not math.isfinite(budget.deadline_at)
            or not math.isfinite(budget.completion_reserve_seconds)
            or any(type(getattr(budget, name)) is not int or getattr(budget, name) < 0 for name in (
                "input_tokens_per_attempt", "output_tokens_per_attempt", "calls_per_attempt",
                "input_tokens_limit", "output_tokens_limit", "calls_limit", "retries_limit",
                "input_tokens_reserved", "output_tokens_reserved", "calls_reserved", "retries_reserved",
                "provider_input_reserved", "provider_output_reserved", "provider_calls_reserved",
            ))
            or budget.completion_reserve_seconds < 0
        ):
            return None
        return budget

    def reserve_attempt(self, *, now: float | None = None) -> dict[str, Any]:
        tick = time.time() if now is None else float(now)
        if tick + self.completion_reserve_seconds >= self.deadline_at:
            return {"accepted": False, "reason": "deadline_completion_reserve_exhausted"}
        retry = self.calls_reserved > 0
        if retry and self.retries_reserved >= self.retries_limit:
            return {"accepted": False, "reason": "retry_budget_exhausted"}
        if (
            self.input_tokens_reserved + self.input_tokens_per_attempt > self.input_tokens_limit
            or self.output_tokens_reserved + self.output_tokens_per_attempt > self.output_tokens_limit
            or self.calls_reserved + self.calls_per_attempt > self.calls_limit
        ):
            return {"accepted": False, "reason": "execution_budget_exhausted"}
        self.input_tokens_reserved += self.input_tokens_per_attempt
        self.output_tokens_reserved += self.output_tokens_per_attempt
        self.calls_reserved += self.calls_per_attempt
        if retry:
            self.retries_reserved += 1
        return {"accepted": True, "retry": retry, "budget_id": self.budget_id}

    def reserve_provider_call(
        self, input_tokens: int, output_tokens: int, *, now: float | None = None,
    ) -> dict[str, Any]:
        tick = time.time() if now is None else float(now)
        input_count = max(0, int(input_tokens))
        output_count = max(0, int(output_tokens))
        if tick + self.completion_reserve_seconds >= self.deadline_at:
            return {"accepted": False, "reason": "deadline_completion_reserve_exhausted"}
        if (
            self.provider_calls_reserved + 1 > self.calls_reserved
            or self.provider_input_reserved + input_count > self.input_tokens_reserved
            or self.provider_output_reserved + output_count > self.output_tokens_reserved
        ):
            return {"accepted": False, "reason": "provider_call_budget_exhausted"}
        self.provider_calls_reserved += 1
        self.provider_input_reserved += input_count
        self.provider_output_reserved += output_count
        return {"accepted": True, "budget_id": self.budget_id}

    def reserve_child(self, input_tokens: int, output_tokens: int, calls: int) -> dict[str, Any]:
        if time.time() + self.completion_reserve_seconds >= self.deadline_at:
            return {"accepted": False, "reason": "deadline_completion_reserve_exhausted"}
        input_count, output_count, call_count = max(0, int(input_tokens)), max(0, int(output_tokens)), max(0, int(calls))
        if (
            self.provider_calls_reserved + call_count > self.calls_reserved
            or self.provider_input_reserved + input_count > self.input_tokens_reserved
            or self.provider_output_reserved + output_count > self.output_tokens_reserved
        ):
            return {"accepted": False, "reason": "nested_job_budget_exhausted"}
        self.provider_calls_reserved += call_count
        self.provider_input_reserved += input_count
        self.provider_output_reserved += output_count
        return {"accepted": True, "budget_id": self.budget_id}

    def snapshot(self) -> dict[str, Any]:
        return asdict(self)


def _positive_int(value: Any, default: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return parsed if parsed > 0 else default


@contextmanager
def bind_request_budget(
    snapshot: dict[str, Any], reserve: Callable[[int, int], dict[str, Any]] | None = None,
    reserve_child: Callable[[int, int, int, Any], dict[str, Any]] | None = None,
) -> Iterator[None]:
    token = _CURRENT_REQUEST_BUDGET.set(RequestBudgetBinding(dict(snapshot), reserve, reserve_child))
    try:
        yield
    finally:
        _CURRENT_REQUEST_BUDGET.reset(token)


def current_request_budget() -> dict[str, Any] | None:
    binding = _CURRENT_REQUEST_BUDGET.get()
    if binding is None:
        return None
    with binding.lock:
        return dict(binding.snapshot)


def remaining_request_seconds() -> float | None:
    binding = _CURRENT_REQUEST_BUDGET.get()
    if binding is None:
        return None
    with binding.lock:
        return float(binding.snapshot["deadline_at"]) - time.time() - float(binding.snapshot["completion_reserve_seconds"])


def reserve_request_call(input_tokens: int, output_tokens: int) -> dict[str, Any]:
    binding = _CURRENT_REQUEST_BUDGET.get()
    if binding is None or binding.reserve is None:
        return {"accepted": True, "untracked": True}
    result = binding.reserve(input_tokens, output_tokens)
    if isinstance(result, dict) and isinstance(result.get("snapshot"), dict):
        with binding.lock:
            binding.snapshot = dict(result["snapshot"])
    return result if isinstance(result, dict) else {"accepted": False, "reason": "provider_budget_unavailable"}


def reserve_child_request_budget(
    input_tokens: int, output_tokens: int, calls: int, transaction: Any,
) -> dict[str, Any] | None:
    binding = _CURRENT_REQUEST_BUDGET.get()
    if binding is None:
        return None
    if binding.reserve_child is None:
        return {"accepted": False, "reason": "nested_job_budget_unavailable"}
    result = binding.reserve_child(input_tokens, output_tokens, calls, transaction)
    if isinstance(result, dict) and isinstance(result.get("snapshot"), dict):
        with binding.lock:
            binding.snapshot = dict(result["snapshot"])
    return result if isinstance(result, dict) else {"accepted": False, "reason": "nested_job_budget_unavailable"}
