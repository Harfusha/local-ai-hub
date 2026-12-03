"""One server-owned, durable execution allowance for an inference call tree.

This accounts for request work; it neither grants task permissions nor proves
model qualification.  Reserve before handing work to a backend.  A failed or
uncertain attempt keeps its reservation unless complete usage is established.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import math
import threading
import time
from typing import Any
import uuid

from .monotonic_deadline import MonotonicDeadline, current_deadline, deadline_scope


# Initial automatic interactive ceilings.  They are limits, not qualification
# evidence or targets to fill.  Explicit jobs may ask for more within operator
# limits; merely choosing async delivery does not change these defaults.
PROFILE_LIMITS = {
    "cpu": (15, 1, 2048, 256), "integrated": (15, 1, 2048, 384),
    "low": (20, 1, 4096, 512), "balanced": (30, 2, 8192, 1024),
    "medium": (45, 2, 8192, 1536), "high": (60, 3, 16384, 2048),
    "max": (60, 3, 16384, 3072),
}
LIMIT_FIELDS = frozenset({
    "timeout_seconds", "max_model_calls", "max_input_tokens_per_call",
    "max_input_tokens", "max_output_tokens", "max_retries",
    "max_model_switches", "max_auxiliary_calls", "max_auxiliary_input_tokens",
})
_USAGE_FIELDS = (
    "model_calls", "input_tokens", "output_tokens", "retries", "model_switches",
    "auxiliary_calls", "auxiliary_input_tokens", "physical_calls",
    "physical_input_tokens", "physical_output_tokens", "shared_logical_calls",
)
_CURRENT: ContextVar[ExecutionBudget | None] = ContextVar("execution_budget", default=None)


def _number(value: Any, name: str, *, integer: bool = True, positive: bool = False) -> int | float:
    valid = type(value) is int if integer else type(value) in (int, float)
    try:
        finite = valid and math.isfinite(value)
    except (OverflowError, TypeError, ValueError):
        finite = False
    if not finite or (value <= 0 if positive else value < 0):
        raise ValueError(f"{name} must be a {'positive' if positive else 'nonnegative'} finite {'integer' if integer else 'number'}")
    return int(value) if integer else float(value)


def _validated_limits(value: Mapping[str, Any], *, complete: bool = True) -> dict[str, int | float]:
    if not isinstance(value, Mapping) or set(value) - LIMIT_FIELDS or (complete and set(value) != LIMIT_FIELDS):
        raise ValueError("execution_budget contains unsupported or missing limit fields")
    return {
        name: _number(item, name, integer=name != "timeout_seconds", positive=name == "timeout_seconds")
        for name, item in value.items()
    }


class BudgetExceededError(RuntimeError):
    """Admission stopped before additional work can spend an exhausted budget."""

    def __init__(self, reason: str, budget: ExecutionBudget | None = None):
        super().__init__(f"execution budget exhausted: {reason}")
        self.reason, self.budget = reason, budget

    def result(self) -> dict[str, Any]:
        return {"success": False, "incomplete": True, "error": str(self),
                "error_code": "execution_budget_exceeded", "budget_reason": self.reason,
                "terminal": True, "retryable": False,
                **({"execution_budget": self.budget.snapshot()} if self.budget is not None else {})}


@dataclass
class BudgetReservation:
    budget: ExecutionBudget
    input_tokens: int
    output_tokens: int
    kind: str
    physical: bool
    shared_work_id: str = ""
    _settled: bool = False

    def complete(self, *, input_tokens: int | None = None, output_tokens: int | None = None,
                 confirmed: bool = False) -> None:
        """Settle once; absent/uncertain usage retains the conservative charge."""
        self.budget._settle(self, input_tokens, output_tokens, confirmed)


class ExecutionBudget:
    def __init__(self, limits: Mapping[str, Any], *, expires_at: float | None = None,
                 budget_id: str = "", persist: Callable[..., None] | None = None):
        self.limits = _validated_limits(limits)
        self.budget_id = budget_id or uuid.uuid4().hex
        self._lock = threading.RLock()
        self._persist = persist
        self._usage = dict.fromkeys(_USAGE_FIELDS, 0)
        self._last_model = ""
        self._cancelled = False
        now = time.time()
        self.expires_at = float(_number(expires_at, "expires_at", integer=False)) if expires_at is not None else now + self.limits["timeout_seconds"]
        self.deadline = MonotonicDeadline.from_timeout(max(0.0, min(float(self.limits["timeout_seconds"]), self.expires_at - now)))

    @classmethod
    def from_request(cls, config: Mapping[str, Any], payload: Mapping[str, Any] | None = None,
                     *, started_at: float | None = None) -> ExecutionBudget:
        payload = payload or {}
        request = payload.get("execution_budget", {})
        if not isinstance(request, Mapping):
            raise ValueError("execution_budget must be an object")
        requested = _validated_limits(request, complete=False)
        hardware = config.get("hardware", {})
        detected = config.get("_hardware", {})
        hardware = hardware if isinstance(hardware, Mapping) else {}
        detected = detected if isinstance(detected, Mapping) else {}
        profile = detected.get("profile", hardware.get("profile", "cpu"))
        seconds, calls, per_input, output = PROFILE_LIMITS.get(str(profile), PROFILE_LIMITS["cpu"])
        server = config.get("server", {})
        server = server if isinstance(server, Mapping) else {}
        configured = config.get("execution_budget", {})
        if not isinstance(configured, Mapping):
            raise ValueError("execution_budget configuration must be an object")
        hard = {
            "timeout_seconds": _number(server.get("request_timeout_seconds", 300), "server.request_timeout_seconds", integer=False, positive=True),
            "max_model_calls": 32, "max_input_tokens_per_call": 65536,
            "max_input_tokens": 262144, "max_output_tokens": 32768,
            "max_retries": 4, "max_model_switches": 4,
            "max_auxiliary_calls": 64, "max_auxiliary_input_tokens": 262144,
        }
        overrides = configured.get("limits", {})
        hard.update(_validated_limits(overrides, complete=False))
        # A caller cannot override the server's whole-request timeout.
        hard["timeout_seconds"] = min(hard["timeout_seconds"], _number(server.get("request_timeout_seconds", 300), "server.request_timeout_seconds", integer=False, positive=True))
        limits = {
            "timeout_seconds": seconds, "max_model_calls": calls,
            "max_input_tokens_per_call": per_input, "max_input_tokens": calls * per_input,
            "max_output_tokens": output, "max_retries": max(0, calls - 1),
            "max_model_switches": max(0, calls - 1), "max_auxiliary_calls": 8,
            "max_auxiliary_input_tokens": calls * per_input,
        }
        for name, value in requested.items():
            if value > hard[name]:
                raise ValueError(f"execution_budget.{name} exceeds the server limit")
            limits[name] = value
        limits = {name: min(value, hard[name]) for name, value in limits.items()}
        started = time.time() if started_at is None else float(_number(started_at, "started_at", integer=False))
        budget = cls(limits, expires_at=started + limits["timeout_seconds"])
        parent_deadline = current_deadline()
        if parent_deadline is not None and parent_deadline.deadline < budget.deadline.deadline:
            budget.deadline = parent_deadline
            budget.expires_at = min(budget.expires_at, time.time() + parent_deadline.remaining_seconds)
        return budget

    def _snapshot(self) -> dict[str, Any]:
        return {"schema_version": 1, "budget_id": self.budget_id,
                "limits": dict(self.limits), "usage": dict(self._usage),
                "expires_at": self.expires_at, "recorded_at": time.time(),
                "remaining_seconds": self.deadline.remaining_seconds,
                "last_model": self._last_model, "cancelled": self._cancelled}

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._snapshot()

    @classmethod
    def from_snapshot(cls, snapshot: Mapping[str, Any], *,
                      persist: Callable[[dict[str, Any]], None] | None = None) -> ExecutionBudget:
        """Restore trusted server storage only. Never accept this from a client."""
        if not isinstance(snapshot, Mapping) or type(snapshot.get("schema_version")) is not int or snapshot["schema_version"] != 1:
            raise ValueError("unsupported execution budget snapshot")
        identity = snapshot.get("budget_id")
        if type(identity) is not str or not identity or len(identity) > 128:
            raise ValueError("invalid execution budget identity")
        usage = snapshot.get("usage")
        if not isinstance(usage, Mapping) or set(usage) != set(_USAGE_FIELDS):
            raise ValueError("invalid execution budget usage")
        usage = {name: int(_number(value, name)) for name, value in usage.items()}
        recorded = float(_number(snapshot.get("recorded_at"), "recorded_at", integer=False))
        remaining = float(_number(snapshot.get("remaining_seconds"), "remaining_seconds", integer=False))
        cancelled, last_model = snapshot.get("cancelled"), snapshot.get("last_model")
        if type(cancelled) is not bool or type(last_model) is not str or len(last_model) > 512:
            raise ValueError("invalid execution budget state")
        expires_at = _number(snapshot.get("expires_at"), "expires_at", integer=False)
        budget = cls(snapshot.get("limits", {}), expires_at=expires_at, budget_id=identity, persist=persist)
        # A restart or a backwards wall-clock change cannot extend the saved
        # allowance.  Normal elapsed downtime consumes the absolute deadline.
        remaining = 0.0 if time.time() < recorded else min(remaining, budget.deadline.remaining_seconds)
        budget.deadline = MonotonicDeadline.from_timeout(remaining)
        budget._usage, budget._cancelled, budget._last_model = usage, cancelled, last_model
        return budget

    def _save(self, transaction: Any = None) -> None:
        if self._persist is not None:
            snapshot = self._snapshot()
            if transaction is None:
                self._persist(snapshot)
            else:
                self._persist(snapshot, transaction)

    def persist(self, transaction: Any = None) -> None:
        with self._lock:
            self._save(transaction)

    @contextmanager
    def reserve_child(self, requested_limits: Mapping[str, Any]) -> Iterator[ExecutionBudget]:
        """Reserve a bounded child allowance until its durable handoff commits."""
        requested = _validated_limits(requested_limits)
        with self._lock:
            self._check("nested async submission")
            remaining_seconds = self.deadline.remaining_seconds
            if remaining_seconds <= 0:
                raise BudgetExceededError("deadline:nested async submission", self)
            child_limits = dict(requested)
            child_limits["timeout_seconds"] = min(float(requested["timeout_seconds"]), remaining_seconds)
            for name in ("model_calls", "input_tokens", "output_tokens", "retries", "model_switches",
                         "auxiliary_calls", "auxiliary_input_tokens"):
                limit_name = f"max_{name}"
                remaining = max(0, int(self.limits[limit_name]) - self._usage[name])
                child_limits[limit_name] = min(int(requested[limit_name]), remaining)
            child_limits["max_retries"] = min(
                int(child_limits["max_retries"]), max(0, int(child_limits["max_model_calls"]) - 1),
            )
            boundary_switch = int(bool(self._last_model) and int(child_limits["max_model_calls"]) > 0)
            child_limits["max_model_switches"] = min(
                int(requested["max_model_switches"]) + boundary_switch,
                max(0, int(self.limits["max_model_switches"]) - self._usage["model_switches"]),
            )
            child_limits["max_input_tokens_per_call"] = min(
                int(requested["max_input_tokens_per_call"]),
                int(self.limits["max_input_tokens_per_call"]),
                int(child_limits["max_input_tokens"]),
            )
            increments = {
                "model_calls": int(child_limits["max_model_calls"]),
                "input_tokens": int(child_limits["max_input_tokens"]),
                "output_tokens": int(child_limits["max_output_tokens"]),
                "retries": int(child_limits["max_retries"]),
                "model_switches": int(child_limits["max_model_switches"]),
                "auxiliary_calls": int(child_limits["max_auxiliary_calls"]),
                "auxiliary_input_tokens": int(child_limits["max_auxiliary_input_tokens"]),
            }
            previous_usage = dict(self._usage)
            for name, value in increments.items():
                self._usage[name] += value
            child = ExecutionBudget(
                child_limits,
                expires_at=min(self.expires_at, time.time() + float(child_limits["timeout_seconds"])),
            )
            child._last_model = self._last_model
            try:
                yield child
            except BaseException:
                self._usage = previous_usage
                raise

    def _check(self, stage: str) -> None:
        if self._cancelled:
            raise BudgetExceededError("cancelled", self)
        if self.deadline.is_expired:
            raise BudgetExceededError(f"deadline:{stage}", self)
        for name in ("model_calls", "input_tokens", "output_tokens", "retries", "model_switches", "auxiliary_calls", "auxiliary_input_tokens"):
            if self._usage[name] > self.limits[f"max_{name}"]:
                raise BudgetExceededError(name, self)

    def check(self, stage: str = "execution") -> None:
        with self._lock:
            self._check(stage)

    def reserve(self, model: str, input_tokens: int, output_tokens: int, *, kind: str = "generation",
                retry: bool = False, physical: bool = True, shared_work_id: str = "") -> BudgetReservation:
        """Atomically reserve final packed input and bounded generated output."""
        input_tokens = int(_number(input_tokens, "input_tokens"))
        output_tokens = int(_number(output_tokens, "output_tokens"))
        if kind not in {"generation", "embedding", "rerank", "laya", "auxiliary", "vision", "audio"}:
            raise ValueError("unsupported execution budget call kind")
        if type(retry) is not bool or type(physical) is not bool:
            raise ValueError("retry and physical must be booleans")
        if type(model) is not str or not model.strip() or len(model) > 512:
            raise ValueError("model must be a bounded nonempty identity")
        if type(shared_work_id) is not str or len(shared_work_id) > 128:
            raise ValueError("shared_work_id must be a bounded string")
        generative = kind in {"generation", "vision", "audio"}
        if not generative and output_tokens:
            raise ValueError("auxiliary calls do not reserve generated tokens")
        with self._lock:
            self._check("model admission")
            if generative and input_tokens > self.limits["max_input_tokens_per_call"]:
                raise BudgetExceededError("input_tokens_per_call", self)
            increment = {
                "model_calls" if generative else "auxiliary_calls": 1,
                "input_tokens" if generative else "auxiliary_input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "retries": int(retry),
                "model_switches": int(generative and bool(self._last_model) and model != self._last_model),
                "physical_calls": int(physical), "physical_input_tokens": input_tokens if physical else 0,
                "physical_output_tokens": output_tokens if physical else 0,
                "shared_logical_calls": int(not physical),
            }
            for name, value in increment.items():
                if f"max_{name}" in self.limits and self._usage[name] + value > self.limits[f"max_{name}"]:
                    raise BudgetExceededError(name, self)
            old_usage, old_model = dict(self._usage), self._last_model
            for name, value in increment.items():
                self._usage[name] += value
            if generative:
                self._last_model = model
            try:
                self._save()  # Durable reservation commits before backend handoff.
            except Exception:
                self._usage, self._last_model = old_usage, old_model
                raise
            return BudgetReservation(self, input_tokens, output_tokens, kind, physical, shared_work_id)

    def _settle(self, ticket: BudgetReservation, input_tokens: int | None,
                output_tokens: int | None, confirmed: bool) -> None:
        if type(confirmed) is not bool:
            raise ValueError("confirmed must be a boolean")
        for name, value in (("input_tokens", input_tokens), ("output_tokens", output_tokens)):
            if value is not None:
                _number(value, name)
        with self._lock:
            if ticket._settled:
                return
            old_usage = dict(self._usage)
            generative = ticket.kind in {"generation", "vision", "audio"}
            for name, observed, reserved in (("input_tokens", input_tokens, ticket.input_tokens),
                                             ("output_tokens", output_tokens, ticket.output_tokens)):
                # Known excess is always charged; unknown/partial work never
                # refunds allowance, even if a partial response reported less.
                actual = reserved if observed is None else observed if confirmed else max(reserved, observed)
                delta = actual - reserved
                key = "auxiliary_input_tokens" if name == "input_tokens" and not generative else name
                self._usage[key] += delta
                if ticket.physical:
                    self._usage[f"physical_{name}"] += delta
            try:
                self._save()
            except Exception:
                # The durable reservation remains conservative after failure.
                self._usage = old_usage
                raise
            ticket._settled = True
            # Settlement must not replace an expired/cancelled backend's actual
            # outcome_unknown or drain status with a generic budget response.
            for name in ("input_tokens", "output_tokens", "auxiliary_input_tokens"):
                if confirmed and self._usage[name] > self.limits[f"max_{name}"]:
                    raise BudgetExceededError(name, self)

    def reserve_auxiliary_batches(self, model: str, inputs: list[int], *, kind: str,
                                  shared_work_id: str) -> list[BudgetReservation]:
        """Atomically admit one subscriber's complete bounded auxiliary plan."""
        if kind not in {"embedding", "rerank", "laya", "auxiliary"}:
            raise ValueError("unsupported auxiliary call kind")
        if type(model) is not str or not model.strip() or len(model) > 512:
            raise ValueError("model must be a bounded nonempty identity")
        if type(shared_work_id) is not str or len(shared_work_id) > 128:
            raise ValueError("shared_work_id must be a bounded string")
        inputs = [int(_number(value, "input_tokens")) for value in inputs]
        with self._lock:
            self._check("auxiliary subscription")
            increments = {"auxiliary_calls": len(inputs), "auxiliary_input_tokens": sum(inputs),
                          "shared_logical_calls": len(inputs)}
            for name in ("auxiliary_calls", "auxiliary_input_tokens"):
                if self._usage[name] + increments[name] > self.limits["max_" + name]:
                    raise BudgetExceededError(name, self)
            old_usage = dict(self._usage)
            for name, value in increments.items():
                self._usage[name] += value
            try:
                self._save()
            except Exception:
                self._usage = old_usage
                raise
            return [BudgetReservation(self, value, 0, kind, False, shared_work_id) for value in inputs]

    def cancel(self) -> None:
        with self._lock:
            self._cancelled = True
            self._save()

    def narrow(self, limits: Mapping[str, Any]) -> None:
        """Policy changes may only shrink a running request's remaining work."""
        validated = _validated_limits(limits, complete=False)
        with self._lock:
            for name, value in validated.items():
                self.limits[name] = min(self.limits[name], value)
            if "timeout_seconds" in validated:
                remaining = min(self.deadline.remaining_seconds, float(validated["timeout_seconds"]))
                self.deadline = MonotonicDeadline.from_timeout(remaining)
                self.expires_at = min(self.expires_at, time.time() + remaining)
            self._save()
            self._check("policy change")

    def clone_for_compute(self) -> ExecutionBudget:
        """Independent physical lifetime capped by this admission's remainder."""
        with self._lock:
            self._check("shared computation")
            limits = dict(self.limits)
            for name in ("model_calls", "input_tokens", "output_tokens", "retries", "model_switches", "auxiliary_calls", "auxiliary_input_tokens"):
                limits[f"max_{name}"] = max(0, int(limits[f"max_{name}"]) - self._usage[name])
            clone = ExecutionBudget(limits, expires_at=self.expires_at)
            clone.deadline = MonotonicDeadline.from_deadline(self.deadline.deadline)
            return clone


def current_execution_budget() -> ExecutionBudget | None:
    return _CURRENT.get()


@contextmanager
def execution_budget_scope(budget: ExecutionBudget, *, independent: bool = False) -> Iterator[ExecutionBudget]:
    """Nested stages share their caller's ledger; shared physical work opts out."""
    parent = current_execution_budget()
    effective = budget if independent or parent is None else parent
    token = _CURRENT.set(effective)
    try:
        with deadline_scope(effective.deadline):
            effective.check("request start")
            yield effective
    finally:
        _CURRENT.reset(token)
