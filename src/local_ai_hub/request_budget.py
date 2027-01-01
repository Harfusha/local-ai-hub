"""One server-owned, durable execution allowance for an inference call tree.

This accounts for request work; it neither grants task permissions nor proves
model qualification.  Reserve before handing work to a backend.  A failed or
uncertain attempt keeps its reservation unless complete usage is established.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, asdict, field
import math
import threading
import time
from typing import Any, Literal, overload
import uuid

from .monotonic_deadline import MonotonicDeadline, current_deadline, deadline_scope
from .budget import estimate_tokens
from .model_fallback_policy import configured_model_fallback_limit


# Initial automatic interactive time, call and output ceilings. Input fit is
# determined by the selected model context and the operator's hard limit.
PROFILE_LIMITS = {
    "cpu": (15, 1, 256), "integrated": (15, 1, 384),
    "low": (20, 1, 512), "balanced": (30, 2, 1024),
    "medium": (45, 2, 1536), "high": (60, 3, 2048),
    "max": (60, 3, 3072),
}
DEFAULT_INPUT_PER_CALL_LIMIT = 65536
DEFAULT_INPUT_TOTAL_LIMIT = 262144
MANUAL_BENCHMARK_OUTPUT_TOKENS = 32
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


@overload
def _number(value: Any, name: str, *, integer: Literal[True] = True, positive: bool = False) -> int: ...

@overload
def _number(value: Any, name: str, *, integer: Literal[False], positive: bool = False) -> float: ...

@overload
def _number(value: Any, name: str, *, integer: bool, positive: bool = False) -> int | float: ...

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
    try:
        return {
            name: _number(item, name, integer=name != "timeout_seconds", positive=name == "timeout_seconds")
            for name, item in value.items()
        }
    except ValueError as error:
        raise ValueError(f"execution_budget: {error}") from error


def _compression_workflow_allowance(config: Mapping[str, Any], payload: Mapping[str, Any]) -> tuple[int, int]:
    """Estimate bounded map/reduce calls and one fallback per stage."""
    from .budget import chars_for_tokens

    saving = config.get("token_saving", {})
    saving = saving if isinstance(saving, Mapping) else {}
    chunk_tokens = saving.get("compression_chunk_tokens", 4800)
    chunk_tokens = chunk_tokens if type(chunk_tokens) is int and chunk_tokens > 0 else 4800
    text = payload.get("text", "")
    text = text if isinstance(text, str) else ""
    if payload.get("root") and payload.get("evidence_ids"):
        decision = config.get("decision_ml", {})
        if (isinstance(decision, Mapping) and decision.get("enabled", True) is True
                and estimate_tokens(text) > chunk_tokens):
            chunk_tokens = max(512, int(chunk_tokens * 0.75))
    chunk_chars = chars_for_tokens(chunk_tokens)
    chunks = max(1, (len(text) + chunk_chars - 1) // chunk_chars)
    target = payload.get("target_tokens", 900)
    target = min(32768, max(128, target)) if type(target) is int else 900
    per_chunk = max(180, min(700, target // chunks + 120))
    reduce_possible = chunks > 1 or per_chunk > target
    # A binary merge tree uses at most chunks - 1 intermediate calls,
    # followed by the final reduction. Each stage permits one fallback.
    merges = max(0, chunks - 1)
    merge_output = min(per_chunk, max(128, max(2048, chunk_tokens) // 4))
    return (2 * (chunks + merges + int(reduce_possible)),
            2 * (chunks * per_chunk + merges * merge_output + (target if reduce_possible else 0)))


def _batch_workflow_allowance(config: Mapping[str, Any], payload: Mapping[str, Any]) -> tuple[int, int]:
    """Bound the combined work by the submitted items and configured stages."""
    agents = config.get("ollama_subagents", {})
    agents = agents if isinstance(agents, Mapping) else {}
    profiles = agents.get("profiles", {})
    profiles = profiles if isinstance(profiles, Mapping) else {}
    tools = config.get("local_tools", {})
    tools = tools if isinstance(tools, Mapping) else {}
    steps = tools.get("max_steps", 3)
    steps = min(3, max(1, steps)) if type(steps) is int else 3
    fallbacks = configured_model_fallback_limit(config)
    items = payload.get("tasks", [])
    items = items[:16] if isinstance(items, list) else []
    calls = output = 0
    for item in items:
        item = item if isinstance(item, Mapping) else {}
        profile = profiles.get(item.get("profile"), {}) if isinstance(item.get("profile"), str) else {}
        profile = profile if isinstance(profile, Mapping) else {}
        rooted = bool(item.get("root") or item.get("cwd") or payload.get("root") or payload.get("cwd"))
        item_steps = steps if profile and rooted else 1 + fallbacks
        tokens = profile.get("max_tokens") if profile and rooted else item.get("max_tokens")
        tokens = min(tokens, 32768) if type(tokens) is int and tokens > 0 else 4096
        calls += item_steps
        output += item_steps * tokens
    return max(1, calls), output or 4096


class BudgetExceededError(RuntimeError):
    """Admission stopped before additional work can spend an exhausted budget."""

    def __init__(self, reason: str, budget: ExecutionBudget | None = None):
        super().__init__(f"execution budget exhausted: {reason}")
        self.reason, self.budget = reason, budget

    def result(self) -> dict[str, Any]:
        snapshot = self.budget.snapshot() if self.budget is not None else None
        usage = snapshot.get("usage", {}) if snapshot is not None else {}
        not_started = bool(snapshot is not None and all(
            usage.get(key) == 0 for key in ("model_calls", "auxiliary_calls", "physical_calls", "shared_logical_calls")
        ))
        return {"success": False, "incomplete": True, "error": str(self),
                "error_code": "execution_budget_exceeded", "budget_reason": self.reason,
                "terminal": True, "retryable": False,
                **({"operation_not_started": True, "request_not_sent": True} if not_started else {}),
                **({"execution_budget": snapshot} if snapshot is not None else {})}


@dataclass
class BudgetReservation:
    budget: ExecutionBudget
    input_tokens: int
    output_tokens: int
    kind: str
    physical: bool
    shared_work_id: str = ""
    _settled: bool = False
    _parent_ticket: BudgetReservation | None = field(default=None, init=False, repr=False, compare=False)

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
        # These private capabilities are never restored from durable snapshots or
        # supplied by a caller. The reservation still needs exact route evidence.
        self._ordinary_native_input_inherited = False
        self._ordinary_native_direct_ceiling = 0
        self._ordinary_native_scoped_limit: int | None = None
        now = time.time()
        self.expires_at = float(_number(expires_at, "expires_at", integer=False)) if expires_at is not None else now + self.limits["timeout_seconds"]
        self.deadline = MonotonicDeadline.from_timeout(max(0.0, min(float(self.limits["timeout_seconds"]), self.expires_at - now)))

    @classmethod
    def from_request(cls, config: Mapping[str, Any], payload: Mapping[str, Any] | None = None,
                     *, started_at: float | None = None, action: str | None = None,
                     durable: bool = False, _ordinary_native_direct: bool = False) -> ExecutionBudget:
        payload = payload or {}
        request = payload.get("execution_budget")
        if request is None:
            request = {}
        if not isinstance(request, Mapping):
            raise ValueError("execution_budget must be an object")
        requested = _validated_limits(request, complete=False)
        hardware = config.get("hardware", {})
        detected = config.get("_hardware", {})
        hardware = hardware if isinstance(hardware, Mapping) else {}
        detected = detected if isinstance(detected, Mapping) else {}
        profile = detected.get("profile", hardware.get("profile", "cpu"))
        profile_seconds, calls, output = PROFILE_LIMITS.get(str(profile), PROFILE_LIMITS["cpu"])
        seconds: float = profile_seconds
        server = config.get("server", {})
        server = server if isinstance(server, Mapping) else {}
        configured = config.get("execution_budget", {})
        if not isinstance(configured, Mapping):
            raise ValueError("execution_budget configuration must be an object")
        timeout_seconds = _number(server.get("request_timeout_seconds", 300), "server.request_timeout_seconds", integer=False, positive=True)
        hard = {
            "max_model_calls": 32, "max_input_tokens_per_call": DEFAULT_INPUT_PER_CALL_LIMIT,
            "max_input_tokens": DEFAULT_INPUT_TOTAL_LIMIT, "max_output_tokens": 32768,
            "max_retries": 4, "max_model_switches": 4,
            "max_auxiliary_calls": 64, "max_auxiliary_input_tokens": 262144,
        }
        if action == "compress":
            compression_calls, compression_output = _compression_workflow_allowance(config, payload)
            hard["max_model_calls"] = max(hard["max_model_calls"], compression_calls)
            hard["max_retries"] = max(hard["max_retries"], compression_calls - 1)
            hard["max_model_switches"] = max(hard["max_model_switches"], compression_calls - 1)
            hard["max_input_tokens"] = max(hard["max_input_tokens"], compression_calls * hard["max_input_tokens_per_call"])
            hard["max_output_tokens"] = max(hard["max_output_tokens"], compression_output)
        if action == "review_diff":
            from .service_review_diff import MAX_REVIEW_DIFF_CHUNKS

            review = config.get("review", {})
            review = review if isinstance(review, Mapping) else {}
            async_chunks = review.get("max_async_chunks", 32)
            chunks = (max(MAX_REVIEW_DIFF_CHUNKS, min(64, async_chunks))
                      if payload.get("_async_job") is True and type(async_chunks) is int
                      else MAX_REVIEW_DIFF_CHUNKS)
            review_calls = 2 * chunks + 1
            if payload.get("consensus") is True:
                review_calls += chunks + 1
            # The bounded review workflow can use a fallback per segment.
            # Size defaults to that workflow before applying operator limits.
            hard["max_model_calls"] = max(hard["max_model_calls"], review_calls)
            hard["max_retries"] = max(hard["max_retries"], review_calls - 1)
            hard["max_model_switches"] = max(hard["max_model_switches"], review_calls - 1)
            hard["max_input_tokens"] = max(hard["max_input_tokens"], review_calls * hard["max_input_tokens_per_call"])
            segment_output = payload.get("max_tokens")
            segment_output = min(32768, segment_output) if type(segment_output) is int and segment_output > 0 else 1800
            hard["max_output_tokens"] = max(hard["max_output_tokens"], review_calls * segment_output)
        if action == "batch_delegate":
            batch_calls, batch_output = _batch_workflow_allowance(config, payload)
            # Bound defaults by the accepted batch, then apply operator limits.
            hard["max_model_calls"] = max(hard["max_model_calls"], batch_calls)
            hard["max_retries"] = max(hard["max_retries"], batch_calls - 1)
            hard["max_model_switches"] = max(hard["max_model_switches"], batch_calls - 1)
            hard["max_input_tokens"] = max(hard["max_input_tokens"] * 4, batch_calls * hard["max_input_tokens_per_call"])
            hard["max_output_tokens"] = max(hard["max_output_tokens"] * 8, batch_output)
        if action == "solve_repo":
            # Explorer, worker and optional refinement can each run the bounded
            # tool loop and fall back to a plain generation. A critic and the
            # delegate fallback share this request's budget as well.
            pipeline = config.get("local_pipeline", {})
            pipeline = pipeline if isinstance(pipeline, Mapping) else {}
            tools = config.get("local_tools", {})
            tools = tools if isinstance(tools, Mapping) else {}
            steps = tools.get("max_steps", 3)
            steps = min(3, max(1, steps)) if type(steps) is int else 3
            def stage_tokens(key: str, default: int) -> int:
                value = pipeline.get(key, default)
                return value if type(value) is int and value > 0 else default

            explorer = stage_tokens("explorer_max_tokens", 650)
            worker = stage_tokens("worker_max_tokens", 32768)
            critic = stage_tokens("critic_max_tokens", 750)
            refinement = max(700, int(worker * 0.8))
            fallbacks = configured_model_fallback_limit(config)
            delegate_calls = max(steps if payload.get("profile") and payload.get("root") else 1 + fallbacks, 1)
            solve_calls = 4 * (steps + 1) + delegate_calls
            requested_solve_output = payload.get("max_tokens")
            solve_output = ((explorer + worker + refinement + critic) * (steps + 1)
                            + delegate_calls * (min(requested_solve_output, hard["max_output_tokens"]) if type(requested_solve_output) is int and requested_solve_output > 0 else 4096))
            hard["max_model_calls"] = max(hard["max_model_calls"], solve_calls)
            hard["max_retries"] = max(hard["max_retries"], solve_calls - 1)
            hard["max_model_switches"] = max(hard["max_model_switches"], solve_calls - 1)
            hard["max_input_tokens"] = max(hard["max_input_tokens"], solve_calls * hard["max_input_tokens_per_call"])
            hard["max_output_tokens"] = max(hard["max_output_tokens"], solve_output)
        overrides = configured.get("limits", {})
        for name, value in _validated_limits(overrides, complete=False).items():
            if name == "timeout_seconds":
                timeout_seconds = float(value)
            else:
                hard[name] = int(value)
        # A profile guess can reject a prompt that fits the selected model.
        # Keep the operator's ceiling; the runtime checks the actual context.
        per_input = hard["max_input_tokens_per_call"]
        index_limits = {}
        if action == "rag_index":
            # A durable index has its own execution deadline, independent of
            # HTTP response and interactive inference deadlines.
            async_jobs = config.get("async_jobs", {})
            async_jobs = async_jobs if isinstance(async_jobs, Mapping) else {}
            index_seconds = _number(async_jobs.get("rag_index_timeout_seconds", 3600),
                                    "async_jobs.rag_index_timeout_seconds", integer=False, positive=True)
            if index_seconds > 14400:
                raise ValueError("async_jobs.rag_index_timeout_seconds exceeds 14400")
            timeout_seconds = index_seconds
            seconds = index_seconds
            for name, default in (("max_auxiliary_calls", 8192),
                                  ("max_auxiliary_input_tokens", 134217728)):
                key = f"rag_index_{name}"
                value = _number(async_jobs.get(key, default), f"async_jobs.{key}",
                                integer=True, positive=True)
                index_limits[name] = value
                hard[name] = value
        # A caller cannot override the server's whole-request timeout.
        if action != "rag_index":
            timeout_seconds = min(timeout_seconds, _number(server.get("request_timeout_seconds", 300), "server.request_timeout_seconds", integer=False, positive=True))
        # A requested generation length is an output ceiling. Do not silently
        # replace it with the smaller hardware default; the operator's hard
        # limit and any explicit execution budget still apply.
        requested_output = payload.get("max_tokens")
        # MCP uses zero for an omitted output limit. The service substitutes
        # the workflow default for that sentinel before dispatch.
        if type(requested_output) is int and requested_output == 0:
            requested_output = None
        profile_name = payload.get("profile")
        profiles = config.get("ollama_subagents", {})
        profiles = profiles.get("profiles", {}) if isinstance(profiles, Mapping) else {}
        profile = profiles.get(profile_name, {}) if isinstance(profiles, Mapping) and isinstance(profile_name, str) else {}
        profile = profile if isinstance(profile, Mapping) else {}
        if action == "delegate" and profile_name and payload.get("root"):
            action = "tool_agent"
        if profile and action in {"delegate", "tool_agent"} and (
            requested_output is None or action == "tool_agent" and payload.get("root")
        ):
            requested_output = profile.get("max_tokens", 4096)
        if requested_output is None:
            requested_output = {
                "delegate": 4096, "reason": 4096, "review": 8192,
                "second_opinion": 4096, "task_scaffold": 4096, "vision": 1200, "hardware_benchmark": 40,
            }.get(action or "")
        if type(requested_output) is int and requested_output > 0:
            output = min(hard["max_output_tokens"], requested_output)
        if action in {"chat", "generate"}:
            # Native generation uses the selected model context at dispatch.
            # With no caller limit, permit the operator ceiling rather than
            # an unrelated hardware-profile guess of 256–3072 tokens.
            if requested_output is None:
                output = hard["max_output_tokens"]
            seconds = timeout_seconds
        text_workflows = {"delegate", "reason", "review", "second_opinion", "task_scaffold"}
        if action in text_workflows | {"context", "vision", "tool_agent", "hardware_benchmark", "solve_repo", "generate_tests", "compress", "assist", "speculative_draft", "complete_code", "batch_delegate", "continue_conversation", "resident_vision_prepare"}:
            # These workflows include model loading and inference. Their
            # stage-specific timeouts remain active under the server deadline.
            seconds = timeout_seconds
        if action in {"auxiliary_inference", "laya_advice"}:
            # Local encoders may wait up to 120s for their existing CPU gate.
            # Laya has a separate worker startup bound. Keep the operator
            # ceiling and explicit caller limits on the entire operation.
            phase_seconds = 300 if action == "laya_advice" else 120
            seconds = min(timeout_seconds, phase_seconds)
        if action == "hardware_benchmark":
            calls = min(1, hard["max_model_calls"])
        if action == "transcribe":
            from .whisper_execution import CHUNK_SECONDS, MAX_AUDIO_SECONDS

            # The decoder processes each bounded audio chunk separately. The
            # interactive model-call default must cover the whole recording.
            chunks = (MAX_AUDIO_SECONDS + CHUNK_SECONDS - 1) // CHUNK_SECONDS
            per_chunk = payload.get("max_tokens", 224)
            per_chunk = per_chunk if type(per_chunk) is int and 1 <= per_chunk <= 444 else 224
            calls = min(hard["max_model_calls"], chunks)
            output = min(hard["max_output_tokens"], per_chunk * chunks)
            seconds = timeout_seconds
        if action in text_workflows and not durable:
            # Synchronous workflows may use configured fallbacks. Durable jobs
            # keep their own attempt budget across dispatches and recovery.
            fallbacks = configured_model_fallback_limit(config)
            calls = min(hard["max_model_calls"], 1 + fallbacks)
            if payload.get("max_tokens") in (None, 0) and type(requested_output) is int:
                output = min(hard["max_output_tokens"], requested_output * calls)
        if action == "tool_agent":
            # The bounded tool loop can make multiple model steps. Its actual
            # implementation caps local_tools.max_steps at three.
            tools = config.get("local_tools", {})
            tools = tools if isinstance(tools, Mapping) else {}
            steps = tools.get("max_steps", 3)
            steps = min(3, max(1, steps)) if type(steps) is int else 3
            profile_steps = profile.get("max_steps", steps)
            if type(profile_steps) is int:
                steps = min(steps, max(1, profile_steps))
            calls = min(hard["max_model_calls"], steps)
            per_step = requested_output if type(requested_output) is int and requested_output > 0 else 4096
            output = min(hard["max_output_tokens"], per_step * calls)
        if action == "generate_tests":
            # Test generation can use the configured compatible model fallbacks.
            fallbacks = configured_model_fallback_limit(config)
            calls = min(hard["max_model_calls"], 1 + fallbacks)
            output = min(hard["max_output_tokens"], 1500 * calls)
        if action in {"assist", "complete_code"}:
            calls = min(hard["max_model_calls"], 1)
            default_output = 256 if action == "assist" else 80
            output = min(hard["max_output_tokens"],
                         requested_output if type(requested_output) is int and requested_output > 0 else default_output)
        if action == "speculative_draft":
            # A draft, direct generation and optional review share the ledger.
            draft_output = requested_output if type(requested_output) is int and requested_output > 0 else 2048
            calls = min(hard["max_model_calls"], 3)
            output = min(hard["max_output_tokens"], min(draft_output, 1024) + draft_output + 512)
        if action in {"batch_delegate", "continue_conversation"}:
            fallbacks = configured_model_fallback_limit(config)
            if action == "batch_delegate":
                calls = min(hard["max_model_calls"], batch_calls)
                output = min(hard["max_output_tokens"], batch_output)
            else:
                # The conversation owns its saved output setting. Admission
                # cannot infer it from the continuation request.
                calls = min(hard["max_model_calls"], 1 + fallbacks)
                output = hard["max_output_tokens"]
        if action == "compress":
            calls = min(hard["max_model_calls"], compression_calls)
            output = min(hard["max_output_tokens"], compression_output)
        if action == "solve_repo":
            calls = min(hard["max_model_calls"], solve_calls)
            output = min(hard["max_output_tokens"], solve_output)
        if action == "benchmark":
            # The manual benchmark sends one short, non-fallback request per
            # distinct configured model, matching the benchmark runner.
            from .router import benchmark_models
            selected = benchmark_models(dict(config))
            calls = min(hard["max_model_calls"], max(1, len(selected)))
            output = min(hard["max_output_tokens"], MANUAL_BENCHMARK_OUTPUT_TOKENS * calls)
            seconds = timeout_seconds
        if action == "review_diff":
            # A diff review can require several segment calls and a synthesis.
            # Budget the bounded workflow rather than applying the single-call
            # interactive profile to every segment combined.
            from .service_review_diff import MAX_REVIEW_DIFF_CHUNKS

            review = config.get("review", {})
            review = review if isinstance(review, Mapping) else {}
            async_chunks = review.get("max_async_chunks", 32)
            chunks = (max(MAX_REVIEW_DIFF_CHUNKS, min(64, async_chunks))
                      if payload.get("_async_job") is True and type(async_chunks) is int
                      else MAX_REVIEW_DIFF_CHUNKS)
            workflow_calls = 2 * chunks + 1
            if payload.get("consensus") is True:
                workflow_calls += chunks + 1
            calls = min(hard["max_model_calls"], workflow_calls)
            segment_output = requested_output if type(requested_output) is int and requested_output > 0 else 1800
            output = min(hard["max_output_tokens"], segment_output * calls)
            seconds = timeout_seconds
        limits: dict[str, int | float] = {
            "timeout_seconds": seconds, "max_model_calls": calls,
            "max_input_tokens_per_call": per_input,
            "max_input_tokens": min(hard["max_input_tokens"], calls * per_input),
            "max_output_tokens": output, "max_retries": max(0, calls - 1),
            "max_model_switches": max(0, calls - 1), "max_auxiliary_calls": 8,
            "max_auxiliary_input_tokens": calls * per_input,
        }
        if action == "auxiliary_inference":
            # Direct batches can contain more than eight physical batches.
            # The server ceilings still bound both calls and input, and
            # explicit caller limits are applied below.
            limits["max_auxiliary_calls"] = hard["max_auxiliary_calls"]
            limits["max_auxiliary_input_tokens"] = hard["max_auxiliary_input_tokens"]
        limits.update(index_limits)
        if action == "transcribe":
            limits["max_retries"] = 0
            limits["max_model_switches"] = 0
        for name, value in requested.items():
            if value > (timeout_seconds if name == "timeout_seconds" else hard[name]):
                raise ValueError(f"execution_budget.{name} exceeds the server limit")
            limits[name] = value
        limits = {name: min(value, timeout_seconds if name == "timeout_seconds" else hard[name]) for name, value in limits.items()}
        started = time.time() if started_at is None else float(_number(started_at, "started_at", integer=False))
        budget = cls(limits, expires_at=started + limits["timeout_seconds"])
        explicit = config.get("_explicit_execution_budget_limits")
        known_provenance = isinstance(explicit, (list, tuple)) and all(type(key) is str for key in explicit)
        if not durable and known_provenance and isinstance(explicit, (list, tuple)) and "max_input_tokens_per_call" not in explicit and "max_input_tokens_per_call" not in requested:
            budget._ordinary_native_input_inherited = True
            if (_ordinary_native_direct is True and "max_input_tokens" not in explicit
                    and "max_input_tokens" not in requested):
                # Only a standalone ordinary generation may grow its inherited
                # aggregate up to the existing server total after qualification.
                budget._ordinary_native_direct_ceiling = hard["max_input_tokens"]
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
                "last_model": self._last_model, "cancelled": self._cancelled,
                **({"qualified_ordinary_native_input_tokens_per_call": self._ordinary_native_scoped_limit}
                   if self._ordinary_native_scoped_limit is not None else {})}

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self._snapshot()

    @classmethod
    def from_snapshot(cls, snapshot: Mapping[str, Any], *,
                      persist: Callable[..., None] | None = None) -> ExecutionBudget:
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
            reserved_fields = (
                "model_calls", "input_tokens", "output_tokens", "retries", "model_switches",
                "auxiliary_calls", "auxiliary_input_tokens",
            )
            for name in reserved_fields:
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
            child = ExecutionBudget(
                child_limits,
                expires_at=min(self.expires_at, time.time() + float(child_limits["timeout_seconds"])),
            )
            child._last_model = self._last_model
            previous_usage = dict(self._usage)
            for name in reserved_fields:
                self._usage[name] += int(child_limits[f"max_{name}"])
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

    def _ordinary_native_per_call(self, context: int | None) -> int:
        ordinary = int(self.limits["max_input_tokens_per_call"])
        if (self._ordinary_native_input_inherited and type(context) is int
                and context in (131072, 262144)):
            return max(ordinary, context)
        return ordinary

    def _ordinary_native_total(self, context: int | None) -> int:
        total = int(self.limits["max_input_tokens"])
        if (self._ordinary_native_input_inherited and type(context) is int
                and context in (131072, 262144) and self._ordinary_native_direct_ceiling > 0):
            total = max(total, min(context, self._ordinary_native_direct_ceiling))
        return total

    def check_ordinary_native_input(self, input_tokens: int, context: int) -> None:
        """Preflight exact qualified ordinary input before scheduling or cache lookup.

        Existing enclosing aggregate limits remain real; only a standalone
        request with proven inherited defaults may increase its aggregate.
        No other call acquires the per-call exception.
        """
        input_tokens = int(_number(input_tokens, "input_tokens"))
        with self._lock:
            self._check("qualified ordinary input")
            if input_tokens > self._ordinary_native_per_call(context):
                raise BudgetExceededError("input_tokens_per_call", self)
            total = self._ordinary_native_total(context)
            if self._usage["input_tokens"] + input_tokens > total:
                raise BudgetExceededError("input_tokens", self)
            self.limits["max_input_tokens"] = total

    def reserve(self, model: str, input_tokens: int, output_tokens: int, *, kind: str = "generation",
                retry: bool = False, physical: bool = True, shared_work_id: str = "",
                _qualified_ordinary_native_context: int | None = None) -> BudgetReservation:
        """Atomically reserve final packed input and bounded generated output."""
        input_tokens = int(_number(input_tokens, "input_tokens"))
        output_tokens = int(_number(output_tokens, "output_tokens"))
        if kind not in {"generation", "embedding", "laya", "auxiliary", "vision", "audio"}:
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
            per_call = (self._ordinary_native_per_call(_qualified_ordinary_native_context)
                        if kind == "generation" else int(self.limits["max_input_tokens_per_call"]))
            if generative and input_tokens > per_call:
                raise BudgetExceededError("input_tokens_per_call", self)
            # The exact final candidate may differ from the first prepared route.
            # Admit its inherited direct aggregate atomically here, never from a
            # model-name guess or by weakening an enclosing/durable ledger.
            total = (self._ordinary_native_total(_qualified_ordinary_native_context)
                     if kind == "generation" else int(self.limits["max_input_tokens"]))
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
                ceiling = total if name == "input_tokens" else self.limits.get(f"max_{name}")
                if ceiling is not None and self._usage[name] + value > ceiling:
                    raise BudgetExceededError(name, self)
            old_usage, old_model = dict(self._usage), self._last_model
            old_total = self.limits["max_input_tokens"]
            self.limits["max_input_tokens"] = total
            for name, value in increment.items():
                self._usage[name] += value
            if generative:
                self._last_model = model
            try:
                self._save()  # Durable reservation commits before backend handoff.
            except Exception:
                self._usage, self._last_model = old_usage, old_model
                self.limits["max_input_tokens"] = old_total
                raise
            if kind == "generation" and input_tokens > self.limits["max_input_tokens_per_call"]:
                self._ordinary_native_scoped_limit = per_call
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
        if kind not in {"embedding", "laya", "auxiliary"}:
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
            # An explicit running policy change is no longer an inherited cap.
            # Never re-widen either input ceiling after such a narrowing.
            if "max_input_tokens_per_call" in validated:
                self._ordinary_native_input_inherited = False
                self._ordinary_native_direct_ceiling = 0
            if "max_input_tokens" in validated:
                self._ordinary_native_direct_ceiling = 0
            if "timeout_seconds" in validated:
                remaining = min(self.deadline.remaining_seconds, float(validated["timeout_seconds"]))
                self.deadline.shorten_to(MonotonicDeadline.from_timeout(remaining))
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


class _LinkedDeadline(MonotonicDeadline):
    """A local deadline that also observes subsequent parent shortening."""

    def __init__(self, parent: MonotonicDeadline, deadline: float) -> None:
        super().__init__(deadline=deadline)
        self._parent_deadline = parent

    @property
    def deadline(self) -> float:
        return min(super().deadline, self._parent_deadline.deadline)

    @property
    def remaining_seconds(self) -> float:
        return max(0.0, self.deadline - time.monotonic())

    @property
    def is_expired(self) -> bool:
        return time.monotonic() >= self.deadline


class ScopedExecutionBudget(ExecutionBudget):
    """Nested limits over the same synchronized usage ledger and durable identity.

    Scope-local ceilings and deadlines never modify the enclosing policy.
    Reservations and cancellation remain shared, including on exceptional exit.
    """

    def __init__(self, parent: ExecutionBudget, limits: Mapping[str, Any], *,
                 started_monotonic: float | None = None, started_wall: float | None = None) -> None:
        limits = _validated_limits(limits, complete=False)
        self._parent = parent
        self._scope_usage = dict.fromkeys(_USAGE_FIELDS, 0)
        self.budget_id = parent.budget_id
        self._lock = parent._lock
        with self._lock:
            if isinstance(parent, ScopedExecutionBudget):
                parent._refresh_parent_limits()
            self.limits = dict(parent.limits)
            timeout = float(limits.get("timeout_seconds", float("inf")))
            entry_monotonic = time.monotonic() if started_monotonic is None else started_monotonic
            entry_wall = time.time() if started_wall is None else started_wall
            self.deadline = _LinkedDeadline(
                parent.deadline, min(parent.deadline.deadline, entry_monotonic + timeout)
            )
            self.expires_at = min(parent.expires_at, entry_wall + timeout)
            self._ordinary_native_input_inherited = parent._ordinary_native_input_inherited
            self._ordinary_native_direct_ceiling = parent._ordinary_native_direct_ceiling
            self._ordinary_native_scoped_limit = parent._ordinary_native_scoped_limit
            self.narrow(limits)

    @property
    def _usage(self) -> dict[str, int]:
        return self._parent._usage

    @_usage.setter
    def _usage(self, value: dict[str, int]) -> None:
        self._parent._usage = value

    @property
    def _last_model(self) -> str:
        return self._parent._last_model

    @_last_model.setter
    def _last_model(self, value: str) -> None:
        self._parent._last_model = value

    @property
    def _cancelled(self) -> bool:
        return self._parent._cancelled

    @_cancelled.setter
    def _cancelled(self, value: bool) -> None:
        self._parent._cancelled = value

    def _refresh_parent_limits(self) -> None:
        parent = self._parent
        if isinstance(parent, ScopedExecutionBudget):
            parent._refresh_parent_limits()
        for name, value in parent.limits.items():
            self.limits[name] = min(self.limits[name], value)
        self.deadline.shorten_to(parent.deadline)
        self.expires_at = min(self.expires_at, parent.expires_at)
        if not parent._ordinary_native_input_inherited:
            self._ordinary_native_input_inherited = False
        self._ordinary_native_direct_ceiling = min(
            self._ordinary_native_direct_ceiling, parent._ordinary_native_direct_ceiling,
        )

    def _check(self, stage: str) -> None:
        self._refresh_parent_limits()
        self._parent._check(stage)
        if self.deadline.is_expired:
            raise BudgetExceededError(f"deadline:{stage}", self)
        for name in ("model_calls", "input_tokens", "output_tokens", "retries", "model_switches", "auxiliary_calls", "auxiliary_input_tokens"):
            if self._scope_usage[name] > self.limits[f"max_{name}"]:
                raise BudgetExceededError(name, self)

    def _check_increment(self, increments: Mapping[str, int], *, input_ceiling: int | None = None) -> None:
        for name, value in increments.items():
            ceiling = input_ceiling if name == "input_tokens" and input_ceiling is not None else self.limits.get(f"max_{name}")
            if ceiling is not None and self._scope_usage[name] + value > ceiling:
                raise BudgetExceededError(name, self)

    def _track_delta(self, before: Mapping[str, int]) -> None:
        for name in self._scope_usage:
            self._scope_usage[name] += self._usage[name] - before[name]

    def reserve(self, model: str, input_tokens: int, output_tokens: int, *, kind: str = "generation",
                retry: bool = False, physical: bool = True, shared_work_id: str = "",
                _qualified_ordinary_native_context: int | None = None) -> BudgetReservation:
        input_tokens = int(_number(input_tokens, "input_tokens"))
        output_tokens = int(_number(output_tokens, "output_tokens"))
        with self._lock:
            self._check("model admission")
            generative = kind in {"generation", "vision", "audio"}
            increments = {
                "model_calls" if generative else "auxiliary_calls": 1,
                "input_tokens" if generative else "auxiliary_input_tokens": input_tokens,
                "output_tokens": output_tokens, "retries": int(retry),
                "model_switches": int(generative and bool(self._last_model) and model != self._last_model),
                "physical_calls": int(physical), "physical_input_tokens": input_tokens if physical else 0,
                "physical_output_tokens": output_tokens if physical else 0, "shared_logical_calls": int(not physical),
            }
            total = self._ordinary_native_total(_qualified_ordinary_native_context) if kind == "generation" else None
            self._check_increment(increments, input_ceiling=total)
            before = dict(self._usage)
            ticket = self._parent.reserve(model, input_tokens, output_tokens, kind=kind, retry=retry,
                                         physical=physical, shared_work_id=shared_work_id,
                                         _qualified_ordinary_native_context=_qualified_ordinary_native_context)
            if total is not None:
                self.limits["max_input_tokens"] = max(self.limits["max_input_tokens"], total)
            self._track_delta(before)
            scoped = BudgetReservation(self, input_tokens, output_tokens, kind, physical, shared_work_id)
            scoped._parent_ticket = ticket
            return scoped

    def reserve_auxiliary_batches(self, model: str, inputs: list[int], *, kind: str,
                                  shared_work_id: str) -> list[BudgetReservation]:
        inputs = [int(_number(value, "input_tokens")) for value in inputs]
        with self._lock:
            self._check("auxiliary subscription")
            self._check_increment({"auxiliary_calls": len(inputs), "auxiliary_input_tokens": sum(inputs)})
            before = dict(self._usage)
            tickets = self._parent.reserve_auxiliary_batches(model, inputs, kind=kind, shared_work_id=shared_work_id)
            self._track_delta(before)
            result = []
            for ticket in tickets:
                scoped = BudgetReservation(self, ticket.input_tokens, ticket.output_tokens, ticket.kind,
                                           ticket.physical, ticket.shared_work_id)
                scoped._parent_ticket = ticket
                result.append(scoped)
            return result

    def check_ordinary_native_input(self, input_tokens: int, context: int) -> None:
        input_tokens = int(_number(input_tokens, "input_tokens"))
        with self._lock:
            self._check("qualified ordinary input")
            if input_tokens > self._ordinary_native_per_call(context):
                raise BudgetExceededError("input_tokens_per_call", self)
            total = self._ordinary_native_total(context)
            self._check_increment({"input_tokens": input_tokens}, input_ceiling=total)
            self._parent.check_ordinary_native_input(input_tokens, context)
            self.limits["max_input_tokens"] = max(self.limits["max_input_tokens"], total)

    @contextmanager
    def reserve_child(self, requested_limits: Mapping[str, Any]) -> Iterator[ExecutionBudget]:
        requested = _validated_limits(requested_limits)
        with self._lock:
            self._check("nested async submission")
            fields = ("model_calls", "input_tokens", "output_tokens", "retries", "model_switches",
                      "auxiliary_calls", "auxiliary_input_tokens")
            requested["timeout_seconds"] = min(float(requested["timeout_seconds"]), self.deadline.remaining_seconds)
            requested["max_input_tokens_per_call"] = min(
                int(requested["max_input_tokens_per_call"]), int(self.limits["max_input_tokens_per_call"])
            )
            for name in fields:
                key = f"max_{name}"
                remaining = max(0, int(self.limits[key]) - self._scope_usage[name])
                if name == "model_switches" and self._last_model and requested["max_model_calls"]:
                    remaining = max(0, remaining - 1)
                requested[key] = min(int(requested[key]), remaining)
            before, local_before = dict(self._usage), dict(self._scope_usage)
            with self._parent.reserve_child(requested) as child:
                increments = {name: self._usage[name] - before[name] for name in fields}
                self._check_increment(increments)
                self._track_delta(before)
                try:
                    yield child
                except BaseException:
                    self._scope_usage = local_before
                    raise

    def clone_for_compute(self) -> ExecutionBudget:
        with self._lock:
            self._check("shared computation")
            clone = self._parent.clone_for_compute()
            remaining = {
                f"max_{name}": max(0, int(self.limits[f"max_{name}"]) - self._scope_usage[name])
                for name in ("model_calls", "input_tokens", "output_tokens", "retries",
                             "model_switches", "auxiliary_calls", "auxiliary_input_tokens")
            }
            remaining["max_input_tokens_per_call"] = min(
                int(clone.limits["max_input_tokens_per_call"]), int(self.limits["max_input_tokens_per_call"])
            )
            clone.narrow(remaining)
            clone.deadline.shorten_to(self.deadline)
            clone.expires_at = min(clone.expires_at, self.expires_at)
            return clone

    def _snapshot(self) -> dict[str, Any]:
        self._refresh_parent_limits()
        return {**super()._snapshot(), "scope_usage": dict(self._scope_usage)}

    def _save(self, transaction: Any = None) -> None:
        # Persist the owning ledger's global policy, never a transient scope.
        self._parent._save(transaction)

    def _settle(self, ticket: BudgetReservation, input_tokens: int | None,
                output_tokens: int | None, confirmed: bool) -> None:
        with self._lock:
            if ticket._settled:
                return
            before = dict(self._usage)
            parent_ticket = ticket._parent_ticket
            if parent_ticket is None:
                raise RuntimeError("Scoped reservation has no parent ticket")
            try:
                self._parent._settle(parent_ticket, input_tokens, output_tokens, confirmed)
            finally:
                # A confirmed overrun can raise after the durable settlement.
                if parent_ticket._settled:
                    self._track_delta(before)
                    ticket._settled = True
            if confirmed:
                for name in ("input_tokens", "output_tokens", "auxiliary_input_tokens"):
                    if self._scope_usage[name] > self.limits[f"max_{name}"]:
                        raise BudgetExceededError(name, self)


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
                _positive_int(item.get("max_tokens"), 4096) if isinstance(item, dict) else 4096
                for item in tasks
            ) * fallbacks
        else:
            defaults = {
                "delegate": 4096, "reason": 4096, "review": 8192, "review_diff": 8192,
                "second_opinion": 4096, "compress": 650,
            }
            output_tokens = _positive_int(payload.get("max_tokens"), defaults.get(action, 1200))
            output_tokens *= calls
        task_context_tokens = (
            min(128_000, max(1, _positive_int(payload.get("max_tokens"), 4000)))
            if payload.get("include_task_context") is True
            and isinstance(payload.get("task_id"), str) and payload["task_id"].strip() else 0
        )
        input_tokens = (estimate_tokens(str(payload)) + 2048 * nested_calls + task_context_tokens) * fallbacks
        if action == "review_diff":
            input_tokens = (estimate_tokens(str(payload)) + 8192 * segments + task_context_tokens) * fallbacks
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
        except (TypeError, ValueError, OverflowError):
            return None
        if (
            type(budget.budget_id) is not str or not budget.budget_id or len(budget.budget_id) > 128
            or type(budget.deadline_at) not in (int, float) or not math.isfinite(budget.deadline_at)
            or type(budget.completion_reserve_seconds) not in (int, float)
            or not math.isfinite(budget.deadline_at)
            or not math.isfinite(budget.completion_reserve_seconds)
            or any(type(getattr(budget, name)) is not int or getattr(budget, name) < 0 for name in (
                "input_tokens_per_attempt", "output_tokens_per_attempt", "calls_per_attempt",
                "input_tokens_limit", "output_tokens_limit", "calls_limit", "retries_limit",
                "input_tokens_reserved", "output_tokens_reserved", "calls_reserved", "retries_reserved",
                "provider_input_reserved", "provider_output_reserved", "provider_calls_reserved",
            ))
            or budget.completion_reserve_seconds < 0
            or budget.input_tokens_per_attempt > budget.input_tokens_limit
            or budget.output_tokens_per_attempt > budget.output_tokens_limit
            or budget.calls_per_attempt > budget.calls_limit
            or budget.input_tokens_reserved > budget.input_tokens_limit
            or budget.output_tokens_reserved > budget.output_tokens_limit
            or budget.calls_reserved > budget.calls_limit
            or budget.retries_reserved > budget.retries_limit
            or budget.provider_calls_reserved > budget.calls_reserved
            or budget.provider_input_reserved > budget.input_tokens_reserved
            or budget.provider_output_reserved > budget.output_tokens_reserved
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
        if type(input_tokens) is not int or input_tokens < 0 or type(output_tokens) is not int or output_tokens < 0:
            return {"accepted": False, "reason": "invalid_provider_usage"}
        input_count, output_count = input_tokens, output_tokens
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


def synchronize_request_budget(snapshot: Any) -> None:
    binding = _CURRENT_REQUEST_BUDGET.get()
    if binding is not None and isinstance(snapshot, dict):
        with binding.lock:
            binding.snapshot = dict(snapshot)


def reserve_request_call(input_tokens: int, output_tokens: int) -> dict[str, Any]:
    binding = _CURRENT_REQUEST_BUDGET.get()
    if binding is None or binding.reserve is None:
        return {"accepted": True, "untracked": True}
    result = binding.reserve(input_tokens, output_tokens)
    if isinstance(result, dict):
        synchronize_request_budget(result.get("snapshot"))
        return result
    return {"accepted": False, "reason": "provider_budget_unavailable"}


def reserve_child_request_budget(
    input_tokens: int, output_tokens: int, calls: int, transaction: Any,
) -> dict[str, Any] | None:
    binding = _CURRENT_REQUEST_BUDGET.get()
    if binding is None:
        return None
    if binding.reserve_child is None:
        return {"accepted": False, "reason": "nested_job_budget_unavailable"}
    result = binding.reserve_child(input_tokens, output_tokens, calls, transaction)
    return result if isinstance(result, dict) else {"accepted": False, "reason": "nested_job_budget_unavailable"}
