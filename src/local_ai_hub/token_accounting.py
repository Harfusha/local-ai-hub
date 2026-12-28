from __future__ import annotations

"""Conservative token-efficiency accounting.

The module deliberately separates *measured protocol overhead* from *estimated
cloud-context avoidance*.  It never stores prompts/source/model output; callers
pass only already-computed token counts or bounded result metadata.

Accounting rules:
- Tool request/output costs are estimated from the exact JSON visible at the MCP
  boundary. These are subtracted from gross cloud-context savings.
- Savings signals that can describe the same transformation are not summed. The
  largest measured source-context baseline is selected. Response compaction is
  tracked independently and becomes the headline baseline only when no stronger
  input-side baseline exists. This prevents raw->packed->projected double counting.
- Tool schema exposure is reported separately because hosts differ in whether/how
  often schemas are injected. It is not subtracted from the default net metric.
"""

import hashlib
import importlib
import json
import math
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Protocol, cast

from .budget import estimate_tokens

class _Orjson(Protocol):
    OPT_NON_STR_KEYS: int
    JSONEncodeError: type[Exception]

    def dumps(self, value: Any, *, option: int = 0, default: Callable[[Any], Any] | None = None) -> bytes: ...


try:
    _orjson: _Orjson | None = cast(_Orjson, importlib.import_module("orjson"))
except ImportError:  # pragma: no cover
    _orjson = None


_PRIVATE_KEY = "_token_accounting"
_TOKEN_EFFICIENCY_FIELDS = (
    "root_family", "task_id", "parent_task", "phase", "activity", "revision", "context_digest",
    "output_tokens_est", "raw_input_tokens_est", "reused_input_tokens_est",
    "generated_output_tokens_est", "avoided_payload_tokens_est", "reuse_state", "cache_state",
    "queue_wait_ms", "bypass_reason", "fanout_count",
)


def context_digest(value: Any) -> str:
    """Return an opaque digest without retaining the context that produced it."""
    try:
        canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    except Exception:
        canonical = repr(value)
    return hashlib.sha256(canonical.encode("utf-8", errors="replace")).hexdigest()[:32]


def _safe_metadata_text(value: Any, *, limit: int = 160) -> str:
    if value is None or isinstance(value, (dict, list, tuple, set)):
        return ""
    text = str(value).replace("\x00", "").replace("\r", " ").replace("\n", " ")
    text = re.sub(r"(?i)\bbearer\s+[^\s,;]+", "Bearer [redacted]", text)
    text = re.sub(r"(?i)\b(api[_-]?key|token|password|secret|authorization)\s*([=:])\s*[^&\s,;]+", r"\1\2[redacted]", text)
    text = re.sub(r"\b[A-Za-z]:[\\/][^\s<>|\"']+", "<path>", text)
    text = re.sub(r"(?<![\w:])/(?:[^/\s]+/)+[^/\s]*", "<path>", text)
    return " ".join(text.split())[:limit]


def _safe_metadata_float(value: Any) -> float:
    try:
        number = float(value or 0)
        return round(number, 1) if math.isfinite(number) and number >= 0 else 0.0
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _safe_context_digest(value: Any) -> str:
    text = _safe_metadata_text(value, limit=64)
    if not text:
        return ""
    if len(text) in {16, 32, 64} and all(char in "0123456789abcdefABCDEF" for char in text):
        return text.lower()
    return context_digest(text)


def token_efficiency_metadata(metadata: Mapping[str, Any] | None = None, **fields: Any) -> dict[str, Any]:
    """Normalize future token metadata while excluding payload-bearing fields."""
    source = dict(metadata) if isinstance(metadata, Mapping) else {}
    source.update(fields)

    raw_input = max(
        _nonneg_int(source.get("raw_input_tokens_est", source.get("input_tokens_est", 0))),
        _nonneg_int(source.get("reused_input_tokens_est", 0)),
    )
    reused_input = min(raw_input, _nonneg_int(source.get("reused_input_tokens_est", 0)))
    generated_output = _nonneg_int(source.get("generated_output_tokens_est", source.get("output_tokens_est", 0)))
    output_tokens = _nonneg_int(source.get("output_tokens_est", generated_output))
    avoided = max(0, reused_input + max(0, generated_output - output_tokens))
    explicit_avoided = source.get("avoided_payload_tokens_est")
    if explicit_avoided is not None:
        avoided = max(avoided, _nonneg_int(explicit_avoided))

    result = {
        "root_family": _safe_metadata_text(source.get("root_family")),
        "task_id": _safe_metadata_text(source.get("task_id")),
        "parent_task": _safe_metadata_text(source.get("parent_task")),
        "phase": _safe_metadata_text(source.get("phase"), limit=64),
        "activity": _safe_metadata_text(source.get("activity"), limit=96),
        "revision": _safe_metadata_text(source.get("revision"), limit=200),
        "context_digest": _safe_context_digest(source.get("context_digest")),
        "output_tokens_est": output_tokens,
        "raw_input_tokens_est": raw_input,
        "reused_input_tokens_est": reused_input,
        "generated_output_tokens_est": generated_output,
        "avoided_payload_tokens_est": avoided,
        "reuse_state": _safe_metadata_text(source.get("reuse_state"), limit=32),
        "cache_state": _safe_metadata_text(source.get("cache_state"), limit=32),
        "queue_wait_ms": _safe_metadata_float(source.get("queue_wait_ms", 0)),
        "bypass_reason": _safe_metadata_text(source.get("bypass_reason"), limit=160),
        "fanout_count": _nonneg_int(source.get("fanout_count", 0)),
    }
    return {key: result[key] for key in _TOKEN_EFFICIENCY_FIELDS}


def replay_accounting(
    *,
    raw_input_tokens_est: int = 0,
    reused_input_tokens_est: int = 0,
    generated_output_tokens_est: int = 0,
    output_tokens_est: int = 0,
    reuse_state: str = "",
    cache_state: str = "",
    fanout_count: int = 0,
) -> dict[str, Any]:
    """Return additive replay metrics; cached tokens remain raw usage, not cost."""
    return token_efficiency_metadata(
        raw_input_tokens_est=raw_input_tokens_est,
        reused_input_tokens_est=reused_input_tokens_est,
        generated_output_tokens_est=generated_output_tokens_est,
        output_tokens_est=output_tokens_est,
        reuse_state=reuse_state,
        cache_state=cache_state,
        fanout_count=fanout_count,
    )


def _has_nonfinite_float(value: Any, *, max_depth: int = 128) -> bool:
    """Return True if any float value in the structure is NaN or infinite."""
    seen: set[int] = set()

    def _walk(curr: Any, depth: int) -> bool:
        if depth >= max_depth:
            return False
        if isinstance(curr, float):
            return math.isnan(curr) or math.isinf(curr)
        if isinstance(curr, dict):
            ident = id(curr)
            if ident in seen:
                return False
            seen.add(ident)
            try:
                return any(_walk(v, depth + 1) for v in curr.values())
            finally:
                seen.remove(ident)
        if isinstance(curr, (list, tuple)):
            ident = id(curr)
            if ident in seen:
                return False
            seen.add(ident)
            try:
                return any(_walk(item, depth + 1) for item in curr)
            finally:
                seen.remove(ident)
        return False

    return _walk(value, 0)


def _orjson_matches_canonical(value: Any, *, max_depth: int = 128) -> bool:
    """Admit only built-in JSON values whose float spelling matches stdlib."""
    if _orjson is None:
        return False
    seen: set[int] = set()
    serializer = _orjson
    if serializer is None:
        return False

    def _walk(current: Any, depth: int) -> bool:
        if depth >= max_depth:
            return False
        kind = type(current)
        if current is None or kind in (bool, int, str):
            return True
        if kind is float:
            try:
                return serializer.dumps(current) == repr(current).encode("ascii")
            except (TypeError, ValueError, OverflowError):
                return False
        if kind not in (dict, list, tuple):
            return False
        identity = id(current)
        if identity in seen:
            return False
        seen.add(identity)
        try:
            if kind is dict:
                return all(type(key) is str and _walk(item, depth + 1) for key, item in current.items())
            return all(_walk(item, depth + 1) for item in current)
        finally:
            seen.remove(identity)

    try:
        return _walk(value, 0)
    except (RecursionError, TypeError, ValueError):
        return False


def _streaming_json_tokens(value: Any) -> int:
    try:
        encoder = json.JSONEncoder(ensure_ascii=False, separators=(",", ":"), default=str)
        byte_count = 0
        for chunk in encoder.iterencode(value):
            byte_count += len(chunk.encode("utf-8"))
        if byte_count <= 0:
            return 0
        # Keep this exactly aligned with budget.estimate_tokens (ceil(bytes / 3.4))
        # without allocating the complete serialized JSON string.
        return max(1, (byte_count * 10 + 33) // 34)
    except Exception:
        return max(0, estimate_tokens(str(value)))


def json_tokens(value: Any) -> int:
    """Estimate tokens for the exact compact JSON representation of ``value``.

    Fast path uses orjson only for built-in values with compatible float spelling.
    Other inputs fall back to streaming iterencode to preserve canonical estimates.
    """
    if _orjson is not None:
        try:
            raw = _orjson.dumps(value, option=_orjson.OPT_NON_STR_KEYS, default=str)
            if (b"null" in raw and _has_nonfinite_float(value)) or not _orjson_matches_canonical(value):
                return _streaming_json_tokens(value)
            byte_count = len(raw)
            if byte_count <= 0:
                return 0
            return max(1, (byte_count * 10 + 33) // 34)
        except (TypeError, OverflowError, ValueError, UnicodeEncodeError, _orjson.JSONEncodeError):
            return _streaming_json_tokens(value)
        except Exception:
            return max(0, estimate_tokens(str(value)))
    return _streaming_json_tokens(value)


def tool_request_tokens(tool_name: str, arguments: Mapping[str, Any]) -> int:
    # This mirrors the semantic payload a tool-capable model emits: tool name + args.
    clean_args = dict(arguments) if isinstance(arguments, Mapping) else {}
    return json_tokens({"name": str(tool_name), "arguments": clean_args})


def tool_response_tokens(value: Any) -> int:
    return json_tokens(value)




_ACCOUNTING_NOISE_KEYS = {
    _PRIVATE_KEY, "token_saving", "prompt_budget", "semantic_similarity", "coalesced",
    "load_duration_ns", "eval_count", "prompt_eval_count", "prompt_eval_duration_ns",
    "eval_duration_ns", "total_duration_ns", "workspace_cache",
}

def _strip_accounting_noise(value: Any, *, depth: int = 0) -> Any:
    """Remove Hub-internal diagnostics before measuring response compaction.

    Counting bytes that were never intended for the agent would inflate savings.
    Keep the transformation bounded because this runs on the MCP foreground path.
    """
    if depth > 5:
        return value
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, child in list(value.items())[:128]:
            if str(key) in _ACCOUNTING_NOISE_KEYS or str(key).startswith("_lah_"):
                continue
            out[str(key)] = _strip_accounting_noise(child, depth=depth + 1)
        return out
    if isinstance(value, list):
        return [_strip_accounting_noise(v, depth=depth + 1) for v in value[:128]]
    return value


def _nonneg_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


@dataclass
class SavingsSignals:
    input_candidates: dict[str, int] = field(default_factory=dict)
    output_candidates: dict[str, int] = field(default_factory=dict)
    local_compute_candidates: dict[str, int] = field(default_factory=dict)

    def add_input(self, source: str, tokens: int) -> None:
        tokens = _nonneg_int(tokens)
        if tokens:
            self.input_candidates[source] = max(tokens, self.input_candidates.get(source, 0))

    def add_output(self, source: str, tokens: int) -> None:
        tokens = _nonneg_int(tokens)
        if tokens:
            self.output_candidates[source] = max(tokens, self.output_candidates.get(source, 0))

    def add_local(self, source: str, tokens: int) -> None:
        tokens = _nonneg_int(tokens)
        if tokens:
            self.local_compute_candidates[source] = max(tokens, self.local_compute_candidates.get(source, 0))

    def has_signals(self) -> bool:
        return bool(self.input_candidates or self.output_candidates or self.local_compute_candidates)

    def clear(self) -> None:
        self.input_candidates.clear()
        self.output_candidates.clear()
        self.local_compute_candidates.clear()

    def summary(self) -> dict[str, Any]:
        input_source, input_saved = max(self.input_candidates.items(), key=lambda kv: kv[1], default=("", 0))
        output_source, output_saved = max(self.output_candidates.items(), key=lambda kv: kv[1], default=("", 0))
        local_source, local_saved = max(self.local_compute_candidates.items(), key=lambda kv: kv[1], default=("", 0))

        # End-to-end baseline selection is deliberately conservative. A packed tool
        # response is commonly derived from the same repository/source context as an
        # input-side saving signal. Adding raw->packed and packed->projected deltas
        # would count one context chain twice. Prefer the strongest source-context
        # baseline; use response compaction as the baseline only when no independent
        # input baseline exists. The visible response is charged exactly once later.
        gross = input_saved if input_saved else output_saved
        selected_source = input_source if input_saved else output_source
        breakdown: dict[str, int] = {selected_source: gross} if gross and selected_source else {}
        return {
            "gross_cloud_tokens_avoided_est": gross,
            "gross_input_tokens_avoided_est": input_saved,
            "gross_output_tokens_avoided_est": output_saved,
            "local_compute_tokens_avoided_est": local_saved,
            "savings_breakdown": breakdown,
            "input_savings_source": input_source,
            "output_savings_source": output_source,
            "local_compute_source": local_source,
        }


def _scan(value: Any, signals: SavingsSignals, *, depth: int = 0, seen: set[int] | None = None) -> None:
    if depth > 6:
        return
    if seen is None:
        seen = set()
    if isinstance(value, (dict, list)):
        ident = id(value)
        if ident in seen:
            return
        seen.add(ident)
    if isinstance(value, list):
        for item in value[:64]:
            _scan(item, signals, depth=depth + 1, seen=seen)
        return
    if not isinstance(value, dict):
        return

    saving = value.get("token_saving")
    if isinstance(saving, dict):
        signals.add_input("delegated_context", saving.get("delegated_cloud_context_tokens_avoided_est", 0))
        signals.add_output("response_compaction", saving.get("compact_output_tokens_avoided_est", 0))
        signals.add_local("cache_or_local_reuse", saving.get("local_compute_tokens_avoided_est", 0))

    # Structural/counterfactual sizes describe work the local engine considered;
    # they do not prove that a cloud agent would have received that full payload.
    # In particular, a full git diff may be millions of tokens while the agent only
    # sees a bounded RG-like projection. Only explicit `token_saving` or private
    # measured metadata may claim cloud avoidance.

    # `raw_tokens`/`outline_tokens` are useful diagnostics, but a deterministic
    # result does not prove that a cloud agent would have read the raw file. The
    # agent may have used RG or another narrow tool instead, so do not monetize
    # this counterfactual unless the producer supplies explicit private evidence.

    # Explicit private metadata lets deterministic/retrieval layers report a measured
    # baseline without exposing accounting chatter to the agent.
    private = value.get(_PRIVATE_KEY)
    if isinstance(private, dict):
        explicit_breakdown = private.get("savings_breakdown")
        if isinstance(explicit_breakdown, dict):
            for source, tokens in explicit_breakdown.items():
                signals.add_input(str(source)[:64], tokens)
        signals.add_input("measured_context", private.get("gross_input_tokens_avoided_est", 0))
        signals.add_output("response_compaction", private.get("gross_output_tokens_avoided_est", 0))
        signals.add_local("local_compute", private.get("local_compute_tokens_avoided_est", 0))

    for key, child in list(value.items())[:96]:
        if key == _PRIVATE_KEY:
            continue
        if isinstance(child, (dict, list)):
            _scan(child, signals, depth=depth + 1, seen=seen)


def measure_savings(value: Any) -> dict[str, Any]:
    signals = SavingsSignals()
    _scan(value, signals)
    return signals.summary()


def attach_accounting(value: Any) -> Any:
    """Attach private measured savings metadata before agent-facing projection."""
    if not isinstance(value, dict):
        return value
    measured = measure_savings(value)
    if measured.get("gross_cloud_tokens_avoided_est") or measured.get("local_compute_tokens_avoided_est"):
        value = dict(value)
        value[_PRIVATE_KEY] = measured
    return value


def pop_accounting(value: Any) -> tuple[Any, dict[str, Any]]:
    """Remove private metadata from a tool response and return it separately.

    When private accounting metadata is present it is already the authoritative
    pre-projection measurement. Avoid rescanning the whole response a second time;
    large evidence/diff payloads otherwise paid avoidable foreground CPU cost.
    """
    if not isinstance(value, dict):
        return value, measure_savings(value)
    clean = dict(value)
    private = clean.pop(_PRIVATE_KEY, None)
    if isinstance(private, dict):
        measured = {
            "gross_cloud_tokens_avoided_est": _nonneg_int(private.get("gross_cloud_tokens_avoided_est")),
            "gross_input_tokens_avoided_est": _nonneg_int(private.get("gross_input_tokens_avoided_est")),
            "gross_output_tokens_avoided_est": _nonneg_int(private.get("gross_output_tokens_avoided_est")),
            "local_compute_tokens_avoided_est": _nonneg_int(private.get("local_compute_tokens_avoided_est")),
            "savings_breakdown": dict(private.get("savings_breakdown", {})) if isinstance(private.get("savings_breakdown"), dict) else {},
            "input_savings_source": str(private.get("input_savings_source", ""))[:64],
            "output_savings_source": str(private.get("output_savings_source", ""))[:64],
            "local_compute_source": str(private.get("local_compute_source", ""))[:64],
            "raw_response_tokens_est": _nonneg_int(private.get("raw_response_tokens_est")),
            "projected_response_tokens_est": _nonneg_int(private.get("projected_response_tokens_est")),
        }
        return clean, measured
    return clean, measure_savings(clean)


def _projection_raw_tokens(raw_value: Any) -> int | None:
    """Measure one request-local immutable raw result for a prefix fit."""
    try:
        return json_tokens(_strip_accounting_noise(raw_value))
    except Exception:
        # Preserve the ordinary accounting failure behavior on malformed data.
        return None


def account_projection(raw_value: Any, projected_value: Any, *, _raw_tokens: int | None = None) -> Any:
    """Account for last-mile tool-output projection without exposing metadata.

    The raw service result is the output a cloud agent could otherwise have had to
    inspect. The projected MCP result is what the agent actually sees. The measured
    delta is output-side savings and competes (max, not sum) with any existing
    response-compaction signal so the same reduction is never double counted.
    """
    if not isinstance(projected_value, dict):
        return projected_value
    try:
        raw_tokens = (_raw_tokens if type(_raw_tokens) is int and _raw_tokens >= 0
                      else json_tokens(_strip_accounting_noise(raw_value)))
        clean, measured = pop_accounting(projected_value)
        visible_tokens = json_tokens(clean)
        measured["raw_response_tokens_est"] = raw_tokens
        measured["projected_response_tokens_est"] = visible_tokens
        projected_saved = max(0, raw_tokens - visible_tokens)
        previous_output = _nonneg_int(measured.get("gross_output_tokens_avoided_est"))
        output_saved = max(previous_output, projected_saved)
        input_saved = _nonneg_int(measured.get("gross_input_tokens_avoided_est"))
        if output_saved:
            measured["gross_output_tokens_avoided_est"] = output_saved
            measured["output_savings_source"] = "response_compaction"
            sb = measured.get("savings_breakdown")
            breakdown = dict(sb) if isinstance(sb, dict) else {}
            breakdown["response_compaction"] = max(_nonneg_int(breakdown.get("response_compaction")), output_saved)
            measured["savings_breakdown"] = breakdown
        measured["gross_cloud_tokens_avoided_est"] = input_saved if input_saved else output_saved
        # Keep the attribution breakdown additive-safe as well. Output compaction
        # remains visible through gross_output_tokens_avoided_est but is not added
        # on top of an upstream source-context baseline.
        selected_source = str(measured.get("input_savings_source", "")) if input_saved else str(measured.get("output_savings_source", ""))
        if selected_source and measured["gross_cloud_tokens_avoided_est"]:
            measured["savings_breakdown"] = {selected_source: measured["gross_cloud_tokens_avoided_est"]}
        if measured.get("gross_cloud_tokens_avoided_est") or measured.get("local_compute_tokens_avoided_est") or raw_tokens or visible_tokens:
            clean[_PRIVATE_KEY] = measured
        return clean
    except Exception:
        return projected_value


def finalize_tool_accounting(
    *,
    tool_name: str,
    arguments: Mapping[str, Any],
    response: Any,
    measured: Mapping[str, Any] | None = None,
    schema_tokens_est: int = 0,
    metadata: Mapping[str, Any] | None = None,
    _wire_response_receipt: tuple[Any, int] | None = None,
) -> dict[str, Any]:
    measured = dict(measured or {})
    clean_args = dict(arguments) if isinstance(arguments, Mapping) else {}
    request_tokens = tool_request_tokens(tool_name, clean_args)
    # The SDK owns the final wire and measures it after all response-budget
    # mutations. Reuse that synchronous receipt only for the same object;
    # direct Python callers and any different response retain normal estimation.
    if (isinstance(_wire_response_receipt, tuple) and len(_wire_response_receipt) == 2
            and _wire_response_receipt[0] is response
            and type(_wire_response_receipt[1]) is int and _wire_response_receipt[1] >= 0):
        response_tokens = _wire_response_receipt[1]
    else:
        response_tokens = tool_response_tokens(response)
    gross = _nonneg_int(measured.get("gross_cloud_tokens_avoided_est"))
    protocol = request_tokens + response_tokens
    schema = _nonneg_int(schema_tokens_est)

    # Signed delta is the source of truth — a tool call that saves no context
    # but costs 120 protocol tokens shows -120, not an artificial 0.
    net_delta = gross - protocol
    schema_adjusted_delta = net_delta - schema
    gross_in = _nonneg_int(measured.get("gross_input_tokens_avoided_est"))
    gross_out = _nonneg_int(measured.get("gross_output_tokens_avoided_est"))

    action = str(clean_args.get("action", "")).strip().lower()
    if tool_name == "local_ai_repo":
        category = "search" if action in {"search", "code_index", "deterministic", "map", "symbols", "callers", "dead_code"} else "edit" if action in {"ast_refactor", "batch_replace", "validate_patch"} else "validation" if action in {"verify", "affected_tests", "review_diff", "security_audit", "impact"} else "repo"
    elif tool_name == "local_ai_artifact":
        category = "artifact"
    elif tool_name == "local_ai_coord":
        category = "coordination"
    elif tool_name == "local_ai_task":
        category = "task"
    elif tool_name == "local_ai_status":
        category = "status"
    elif tool_name == "local_ai_work":
        category = "work"
    elif tool_name == "local_ai_rag":
        category = "search"
    else:
        category = "other"
    budget = response.get("response_budget") if isinstance(response, dict) else {}
    if not isinstance(budget, dict):
        budget = {}
    cache_outcome = "reused" if isinstance(response, dict) and response.get("reused") else "cache_hit" if isinstance(response, dict) and response.get("cache_hit") else "coalesced" if isinstance(response, dict) and response.get("coalesced") else "in_progress" if isinstance(response, dict) and response.get("in_progress") else "miss"

    if metadata is None:
        try:
            from .trace_context import efficiency_metadata
            metadata = efficiency_metadata()
        except Exception:
            metadata = None
    metadata_values = dict(metadata or {})
    for key in (
        "input_tokens_est", "output_tokens_est", "raw_input_tokens_est", "reused_input_tokens_est",
        "generated_output_tokens_est", "avoided_payload_tokens_est",
    ):
        if key in measured:
            metadata_values[key] = measured[key]
    efficiency = token_efficiency_metadata(metadata_values)
    if not efficiency["reuse_state"]:
        efficiency["reuse_state"] = cache_outcome
    if not efficiency["cache_state"]:
        efficiency["cache_state"] = cache_outcome
    if not efficiency["raw_input_tokens_est"]:
        efficiency["raw_input_tokens_est"] = _nonneg_int(measured.get("raw_input_tokens_est"))
    if not efficiency["generated_output_tokens_est"]:
        efficiency["generated_output_tokens_est"] = _nonneg_int(measured.get("generated_output_tokens_est"))
    if not efficiency["output_tokens_est"]:
        efficiency["output_tokens_est"] = _nonneg_int(measured.get("output_tokens_est")) or response_tokens
    efficiency["avoided_payload_tokens_est"] = max(
        _nonneg_int(efficiency.get("avoided_payload_tokens_est")),
        _nonneg_int(measured.get("avoided_payload_tokens_est")),
    )

    event = {
        "tool": str(tool_name)[:80],
        "gross_cloud_tokens_avoided_est": gross,
        "gross_input_tokens_avoided_est": gross_in,
        "gross_output_tokens_avoided_est": gross_out,
        "input_savings_source": str(measured.get("input_savings_source", ""))[:64],
        "output_savings_source": str(measured.get("output_savings_source", ""))[:64],
        "agent_tool_request_tokens_est": request_tokens,
        "agent_tool_response_tokens_est": response_tokens,
        "agent_protocol_tokens_est": protocol,
        "tool_schema_tokens_est": schema,
        "net_cloud_token_delta_est": net_delta,
        "cloud_token_overhead_est": max(0, -net_delta),
        "net_after_schema_token_delta_est": schema_adjusted_delta,
        "schema_adjusted_overhead_est": max(0, -schema_adjusted_delta),
        "operation_category": category,
        "raw_response_tokens_est": _nonneg_int(measured.get("raw_response_tokens_est")),
        "projected_response_tokens_est": _nonneg_int(measured.get("projected_response_tokens_est")) or response_tokens,
        "projected_response_saved_tokens_est": max(0, _nonneg_int(measured.get("raw_response_tokens_est")) - (_nonneg_int(measured.get("projected_response_tokens_est")) or response_tokens)),
        "response_budget_requested_tokens": _nonneg_int(budget.get("requested_tokens")),
        "response_budget_truncated": bool(budget.get("truncated", False)),
        "cache_outcome": cache_outcome,
        "projection_reason": "aggregate_budget" if budget.get("truncated") else "semantic_projection",
        "local_compute_tokens_avoided_est": _nonneg_int(measured.get("local_compute_tokens_avoided_est")),
        "savings_breakdown": measured.get("savings_breakdown", {}) if isinstance(measured.get("savings_breakdown"), dict) else {},
    }
    event["token_efficiency"] = efficiency
    return event


class GlobalQuotaEnforcer:
    """Enforces installation-wide token and duration quotas over a rolling window."""

    def __init__(self) -> None:
        self._quota: dict[str, Any] | None = None
        self._usage: list[tuple[float, int, float]] = []
        self._lock = threading.Lock()

    def set_quota(
        self,
        *,
        max_tokens: int | None = None,
        max_duration_ms: float | None = None,
        window_seconds: float = 3600.0,
    ) -> dict[str, Any]:
        with self._lock:
            self._quota = {
                "max_tokens": max_tokens,
                "max_duration_ms": max_duration_ms,
                "window_seconds": max(1.0, float(window_seconds)),
            }
            return {"success": True, **self._quota}

    def record_usage(self, *, tokens: int = 0, duration_ms: float = 0.0) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            self._usage.append((now, max(0, int(tokens)), max(0.0, float(duration_ms))))
            return self._check_unlocked(now)

    def check_quota(self) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            return self._check_unlocked(now)

    def _check_unlocked(self, now: float) -> dict[str, Any]:
        quota = self._quota
        if not quota:
            return {
                "allowed": True,
                "quota_configured": False,
                "exceeded": False,
            }

        window = quota["window_seconds"]
        cutoff = now - window

        raw_items = self._usage
        valid_items = [item for item in raw_items if item[0] >= cutoff]
        self._usage = valid_items

        total_tokens = sum(item[1] for item in valid_items)
        total_duration = sum(item[2] for item in valid_items)

        max_tokens = quota.get("max_tokens")
        max_duration = quota.get("max_duration_ms")

        token_exceeded = bool(max_tokens is not None and total_tokens > max_tokens)
        duration_exceeded = bool(max_duration is not None and total_duration > max_duration)
        exceeded = token_exceeded or duration_exceeded

        return {
            "allowed": not exceeded,
            "quota_configured": True,
            "exceeded": exceeded,
            "tokens_used": total_tokens,
            "max_tokens": max_tokens,
            "token_exceeded": token_exceeded,
            "duration_ms_used": round(total_duration, 1),
            "max_duration_ms": max_duration,
            "duration_exceeded": duration_exceeded,
            "window_seconds": window,
        }


GLOBAL_QUOTA_ENFORCER = GlobalQuotaEnforcer()

