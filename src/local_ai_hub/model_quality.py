"""Deterministic quality scoring and in-memory model candidate registry."""

from __future__ import annotations

import math
import numbers
import re
from collections.abc import Iterable, Mapping
from copy import deepcopy
from typing import Any


CANDIDATE = "candidate"
CHAMPION = "champion"
REJECTED = "rejected"

DEFAULT_QUALITY_FLOOR = {
    "grounded_rate": 0.90,
    "schema_pass_rate": 0.95,
    "abstention_accuracy": 0.90,
    "hallucinated_path_rate": 0.0,
    "false_positive_rate": 0.05,
}

_CONTROL_KEYS = {"abstain", "should_abstain", "valid", "is_valid"}
_BOOLEAN_RESPONSE_CONTROLS = _CONTROL_KEYS | {"abstained", "positive", "is_positive"}
_NO_EXPECTED_VALUE = object()
_ABSTENTION_LABELS = {"abstain", "abstained", "unknown", "insufficient_evidence"}
_PATH_KEYS = {
    "file",
    "files",
    "path",
    "paths",
    "reference",
    "references",
    "source",
    "sources",
    "evidence_path",
    "evidence_paths",
    "referenced_path",
    "referenced_paths",
}
_PATH_TOKEN = re.compile(r"(?<![\w.-])(?:[A-Za-z]:[\\/])?[\w.-]+(?:[\\/][\w .-]+)+")


def _clean_str(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return ""
    return str(value).replace("\x00", "")


def _safe_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(parsed):
        return None
    return parsed


def _normalise_path(path: str) -> str:
    if not isinstance(path, str):
        return ""
    value = path.replace("\x00", "").strip().replace("\\", "/")
    while value.startswith("./"):
        value = value[2:]
    return value.casefold()


def _extract_paths(value: Any, key_hint: str | None = None) -> list[str]:
    found: list[str] = []
    if isinstance(value, Mapping):
        for key, item in value.items():
            key_name = str(key).casefold()
            found.extend(_extract_paths(item, key_name))
    elif isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            found.extend(_extract_paths(item, key_hint))
    elif isinstance(value, str):
        cleaned = value.replace("\x00", "")
        if key_hint in _PATH_KEYS:
            if cleaned.strip():
                found.append(cleaned.strip())
        else:
            found.extend(match.group(0) for match in _PATH_TOKEN.finditer(cleaned))
    return found


def _is_abstention(value: Mapping[str, Any]) -> bool:
    if value.get("abstain", value.get("abstained", False)) is True:
        return True
    label = value.get("label", value.get("status"))
    return isinstance(label, str) and label.casefold() in _ABSTENTION_LABELS


def _expected_matches(output: Mapping[str, Any], expected: Mapping[str, Any]) -> bool:
    for key, expected_value in expected.items():
        if str(key).casefold() in _CONTROL_KEYS:
            continue
        if key not in output or output[key] != expected_value:
            return False
    return True


def _schema_pass(output: Any, expected: Mapping[str, Any]) -> bool:
    pending = [(output, expected)]
    while pending:
        actual, schema = pending.pop()
        if isinstance(schema, Mapping):
            if not isinstance(actual, Mapping):
                return False
            for key, expected_value in schema.items():
                if str(key).casefold() in _CONTROL_KEYS:
                    continue
                if key not in actual:
                    return False
                pending.append((actual[key], expected_value))
        elif isinstance(schema, list):
            if not isinstance(actual, list):
                return False
            if schema:
                if len(actual) < len(schema):
                    return False
                pending.extend(
                    (item, schema[min(index, len(schema) - 1)])
                    for index, item in enumerate(actual)
                )
        elif schema is not None:
            if isinstance(schema, int) and not isinstance(schema, bool):
                if isinstance(actual, bool) or not isinstance(actual, int):
                    return False
            elif not isinstance(actual, type(schema)):
                return False
    return True


def _has_response_content(value: Any, expected: Any = _NO_EXPECTED_VALUE) -> bool:
    if value is None:
        return False
    if isinstance(value, (str, bytes)):
        return bool(value.strip())
    if isinstance(value, Mapping):
        items = [
            (key, item)
            for key, item in value.items()
            if str(key).casefold() not in _CONTROL_KEYS
        ]
        if not items:
            return isinstance(expected, Mapping) and not expected
        expected_map = expected if isinstance(expected, Mapping) else {}
        return any(
            _has_response_content(item, expected_map.get(key, _NO_EXPECTED_VALUE))
            for key, item in items
        )
    if isinstance(value, (list, tuple, set, frozenset)):
        if not value:
            return isinstance(expected, list) and not expected
        return any(_has_response_content(item) for item in value)
    return True


def _response_issue(output: Any, expected: Mapping[str, Any]) -> str | None:
    """Reject empty, malformed, unrelated, or unevaluable model output."""
    if output is None or isinstance(output, (str, bytes)) and not output.strip():
        return "empty_output"
    if isinstance(output, (Mapping, list, tuple, set, frozenset)) and not output:
        return "empty_output"
    if not isinstance(output, Mapping):
        return "malformed_format"
    # Optional decision flags carry evidence only when explicitly boolean.
    if any(key in output and type(output[key]) is not bool for key in _BOOLEAN_RESPONSE_CONTROLS):
        return "malformed_format"
    content_values = [
        item for key, item in output.items() if str(key).casefold() not in _CONTROL_KEYS
    ]
    if not content_values:
        return "unusable_output"
    expected_keys = {
        str(key).casefold()
        for key in expected
        if str(key).casefold() not in _CONTROL_KEYS
    }
    if not expected_keys:
        return "unusable_output"
    output_keys = {str(key).casefold() for key in output}
    if not expected_keys.intersection(output_keys):
        if not any(_has_response_content(item) for item in content_values):
            return "unusable_output"
        return "unrelated_output"
    if not _schema_pass(output, expected):
        return "malformed_format"
    expected_map = expected if isinstance(expected, Mapping) else {}
    if not any(
        _has_response_content(item, expected_map.get(key, _NO_EXPECTED_VALUE))
        for key, item in output.items()
        if str(key).casefold() not in _CONTROL_KEYS
    ):
        return "empty_output"
    return None


def _actual_positive(output: Mapping[str, Any]) -> bool:
    for key in ("valid", "is_valid", "positive", "is_positive"):
        if type(output.get(key)) is bool:
            return output[key]
    label = output.get("label", output.get("status"))
    return not (isinstance(label, str) and label.casefold() in _ABSTENTION_LABELS | {"invalid", "none"})


def evaluate_case(
    task: str,
    evidence_paths: Iterable[str] | None,
    output: Any,
    expected: Mapping[str, Any],
    transport_success: bool | None = None,
) -> dict[str, Any]:
    """Score one synthetic case without using model self-ratings or text heuristics."""
    del task  # Task identity is caller metadata; scoring uses structured values only.
    if transport_success is not None and type(transport_success) is not bool:
        raise TypeError("transport_success must be bool or None")
    expected_map = expected if isinstance(expected, Mapping) else {}
    output_map = output if isinstance(output, Mapping) else {}
    response_issue = _response_issue(output, expected_map)
    response_valid = response_issue is None
    if evidence_paths is None or isinstance(evidence_paths, bool):
        clean_paths: list[str] = []
    elif isinstance(evidence_paths, (str, bytes)):
        clean_paths = [evidence_paths.decode("utf-8", errors="replace") if isinstance(evidence_paths, bytes) else evidence_paths]
    elif hasattr(evidence_paths, "__iter__"):
        clean_paths = [str(p) for p in evidence_paths if p and not isinstance(p, bool)]
    else:
        clean_paths = []
    evidence = {_normalise_path(path) for path in clean_paths}
    hallucinated = sorted(
        {_normalise_path(path) for path in _extract_paths(output) if _normalise_path(path) not in evidence}
    )
    expected_abstention = bool(
        expected_map.get("abstain", expected_map.get("should_abstain", False))
    )
    actual_abstention = _is_abstention(output_map)
    abstention_correct = response_valid and actual_abstention == expected_abstention
    schema_pass = response_valid and _schema_pass(output, expected_map)
    grounded = (
        response_valid
        and schema_pass
        and _expected_matches(output_map, expected_map)
        and not hallucinated
    )
    expected_valid = expected_map.get("valid", expected_map.get("is_valid"))
    false_positive = (
        isinstance(expected_valid, bool) and not expected_valid and _actual_positive(output_map)
    )
    return {
        "grounded": grounded,
        "grounded_relevance": 1.0 if grounded else 0.0,
        "schema_pass": schema_pass,
        "response_valid": response_valid,
        "response_issue": response_issue,
        "transport_success": transport_success,
        "abstention": actual_abstention,
        "abstention_correct": abstention_correct,
        "hallucinated_paths": hallucinated,
        "false_positive": false_positive,
    }


def _rate(results: list[Mapping[str, Any]], key: str) -> float:
    return sum(bool(result.get(key, False)) for result in results) / len(results) if results else 0.0


def _percentile(values: list[float], percentile: float) -> float:
    values = sorted(values)
    if not values:
        return 0.0
    index = max(0, min(len(values) - 1, round((percentile / 100) * (len(values) - 1))))
    return values[index]


def aggregate_metrics(results: Iterable[Mapping[str, Any]] | None) -> dict[str, Any]:
    """Aggregate case receipts into stable rates and optional resource metrics."""
    if not isinstance(results, Iterable) or isinstance(results, (str, bytes)):
        rows: list[Mapping[str, Any]] = []
    else:
        rows = [row for row in results if isinstance(row, Mapping)]
    metrics: dict[str, Any] = {
        "case_count": len(rows),
        "grounded_rate": _rate(rows, "grounded"),
        "schema_pass_rate": _rate(rows, "schema_pass"),
        "abstention_accuracy": _rate(rows, "abstention_correct"),
        "hallucinated_path_rate": sum(bool(row.get("hallucinated_paths")) for row in rows) / len(rows)
        if rows
        else 0.0,
        "false_positive_rate": _rate(rows, "false_positive"),
    }
    valid_rows = [row for row in rows if type(row.get("response_valid")) is bool]
    if valid_rows:
        metrics["response_valid_rate"] = _rate(valid_rows, "response_valid")
    transport_rows = [row for row in rows if type(row.get("transport_success")) is bool]
    if transport_rows:
        metrics["transport_success_rate"] = _rate(transport_rows, "transport_success")
    latencies = [
        val for row in rows if "latency_ms" in row and (val := _safe_float(row.get("latency_ms"))) is not None
    ]
    if latencies:
        metrics.update(p50_latency_ms=_percentile(latencies, 50), p95_latency_ms=_percentile(latencies, 95))
    timeouts = [row for row in rows if "timeout" in row]
    if timeouts:
        metrics["timeout_rate"] = _rate(timeouts, "timeout")
    for source_key, metric_key in (("input_tokens", "input_tokens"), ("output_tokens", "output_tokens")):
        values = [
            val for row in rows if source_key in row and (val := _safe_float(row.get(source_key))) is not None
        ]
        if values:
            metrics[metric_key] = sum(values) / len(values)
    return metrics


def quality_floor_failures(
    metrics: Mapping[str, Any], quality_floor: Mapping[str, float] | None = None
) -> list[str]:
    floor = (
        quality_floor
        if isinstance(quality_floor, Mapping) and quality_floor
        else DEFAULT_QUALITY_FLOOR
    )
    if not isinstance(metrics, Mapping):
        return list(floor.keys())
    failures: list[str] = []
    for key, threshold in floor.items():
        raw_val = metrics.get(key)
        val = _safe_float(raw_val)
        threshold_value = _safe_float(threshold) if isinstance(threshold, numbers.Real) else None
        if val is None or threshold_value is None:
            failures.append(key)
        elif key.endswith("_rate") and key in {"hallucinated_path_rate", "false_positive_rate"}:
            if val > threshold_value:
                failures.append(key)
        elif val < threshold_value:
            failures.append(key)
    return failures


def _receipt_id(receipt: Mapping[str, Any]) -> str | None:
    value = receipt.get("receipt_id", receipt.get("id"))
    return str(value) if value else None


def _reproducible_receipt(receipt: Any, candidate: Mapping[str, Any] | None = None) -> bool:
    if not isinstance(receipt, Mapping) or not _receipt_id(receipt):
        return False
    required_fields = ("model_digest", "suite_version", "dataset_hash", "run_id", "evaluator_id")
    if any(not isinstance(receipt.get(field), str) or not receipt[field].strip() for field in required_fields):
        return False
    metadata = candidate.get("metadata") if isinstance(candidate, Mapping) else None
    expected_digest = candidate.get("model_digest") if isinstance(candidate, Mapping) else None
    if not expected_digest and isinstance(metadata, Mapping):
        expected_digest = metadata.get("model_digest")
    if isinstance(expected_digest, str) and expected_digest.strip():
        if receipt["model_digest"].strip() != expected_digest.strip():
            return False
    return True


def promote_candidate(
    candidate: Mapping[str, Any],
    receipt: Mapping[str, Any] | None = None,
    quality_floor: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """Return a promotion decision; quality floor is checked before receipt gate."""
    if not isinstance(candidate, Mapping):
        return {"status": REJECTED, "reason": "invalid_candidate"}
    payload = dict(candidate)
    metrics = payload.get("metrics", payload)
    failures = quality_floor_failures(metrics, quality_floor)
    if failures:
        return {
            "status": REJECTED,
            "reason": "quality_floor_not_met",
            "failed_metrics": failures,
            "metrics": dict(metrics) if isinstance(metrics, Mapping) else {},
        }
    receipt = receipt or payload.get("receipt")
    if not isinstance(receipt, Mapping) or not _reproducible_receipt(receipt, payload):
        return {
            "status": REJECTED,
            "reason": "evaluation_receipt_required",
            "metrics": dict(metrics) if isinstance(metrics, Mapping) else {},
        }
    result = {"status": CHAMPION, "metrics": dict(metrics) if isinstance(metrics, Mapping) else {}, "receipt_id": _receipt_id(receipt)}
    if payload.get("candidate_id", payload.get("id")) is not None:
        result["candidate_id"] = payload.get("candidate_id", payload.get("id"))
    return result


class CandidateRegistry:
    """Small process-local registry for candidate lifecycle decisions."""

    def __init__(self, quality_floor: Mapping[str, float] | None = None) -> None:
        self.quality_floor = (
            dict(quality_floor)
            if isinstance(quality_floor, Mapping) and quality_floor
            else dict(DEFAULT_QUALITY_FLOOR)
        )
        self._candidates: dict[str, dict[str, Any]] = {}

    def count(self) -> int:
        return len(self._candidates)

    def clear(self) -> None:
        self._candidates.clear()

    def list_candidates(self) -> list[dict[str, Any]]:
        return [deepcopy(v) for v in self._candidates.values()]

    def register_candidate(
        self,
        candidate_id: str,
        metrics: Mapping[str, Any] | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        cid = _clean_str(candidate_id).strip()
        if not cid:
            raise ValueError("candidate_id must not be empty")
        if cid in self._candidates:
            raise ValueError(f"candidate already registered: {cid}")
        record = {
            "candidate_id": cid,
            "status": CANDIDATE,
            "metrics": dict(metrics or {}),
            "metadata": dict(metadata or {}),
        }
        self._candidates[cid] = record
        return deepcopy(record)

    def promote_candidate(
        self,
        candidate_id: str,
        metrics: Mapping[str, Any] | None = None,
        receipt: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        cid = _clean_str(candidate_id).strip()
        record = self._candidates.get(cid)
        if record is None:
            return {"status": REJECTED, "reason": "candidate_not_found", "candidate_id": cid}
        if metrics is not None:
            record["metrics"] = dict(metrics)
        decision = promote_candidate(record, receipt=receipt, quality_floor=self.quality_floor)
        record.update(decision)
        return deepcopy(record)

    def get(self, candidate_id: str) -> dict[str, Any] | None:
        cid = _clean_str(candidate_id).strip()
        record = self._candidates.get(cid)
        return deepcopy(record) if record is not None else None
