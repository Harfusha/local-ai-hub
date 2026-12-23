"""Bounded offline comparisons of supplied, paired calling-agent outcomes.

This module never invokes a model, reads an evidence reference, certifies a
qualification, or changes routing. The declarations in input records still
need review against their raw evidence; validation cannot authenticate them.
"""
from __future__ import annotations

from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import re
from statistics import mean, median
from typing import Any

RECORD_SCHEMA = "local-ai-hub.caller-outcome-records.v1"
REPORT_SCHEMA = "local-ai-hub.caller-outcome-comparison.v1"
RECEIPT_SCHEMA = "local-ai-hub.caller-run-receipt.v1"
MAX_RECORDS = 4096
MAX_PAIRS = 512
MAX_VARIANTS = 8
MAX_INPUT_BYTES = 16 * 1024 * 1024
PREFERENCES = frozenset({"adaptive", "fast", "quality", "exact"})
SCOPE_HASHES = (
    "goal_sha256", "input_sha256", "permissions_sha256", "cache_state_sha256",
    "host_fingerprint", "caller_fingerprint", "rubric_sha256", "harness_sha256",
    "resource_scope_sha256",
)
STRATUM_FIELDS = (
    "host_id", "host_fingerprint", "caller_fingerprint", "permissions_sha256",
    "rubric_sha256", "harness_sha256", "resource_scope_sha256", "cache_state",
)
OUTCOME_FIELDS = (
    "final_correctness", "coverage", "interventions", "wall_time_ms",
    "downstream_corrections", "failures",
)
CLOUD_FIELDS = (
    "input_tokens", "output_tokens", "cached_input_tokens",
    "cache_write_input_tokens", "cost_usd",
)
LOCAL_FIELDS = (
    "model_calls", "input_tokens", "output_tokens", "cpu_time_ms", "gpu_time_ms",
    "peak_ram_bytes", "peak_vram_bytes", "energy_joules",
)
METRICS = tuple((section, field) for section, fields in (
    ("outcome", OUTCOME_FIELDS), ("cloud_usage", CLOUD_FIELDS), ("local_usage", LOCAL_FIELDS),
) for field in fields)
QUALITY_FIELDS = ("final_correctness", "coverage", "downstream_corrections", "failures")
_SHA256 = re.compile(r"[0-9a-f]{64}\Z")
_DIGEST = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?\Z")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+\-]{0,127}\Z")
_EXECUTION_FIELDS = (
    "qualification_id", "model_digest", "provider", "device", "runtime_version",
)


def _object(value: Any, allowed: set[str], required: set[str], where: str) -> dict:
    if type(value) is not dict or not required <= value.keys() or value.keys() - allowed:
        raise ValueError(f"{where}: required fields missing or unknown fields present")
    return value


def _text(value: Any, where: str, *, identifier: bool = False) -> str:
    if (type(value) is not str or not value or len(value) > 512
            or any(ord(char) < 32 or ord(char) == 127 for char in value)
            or identifier and not _ID.fullmatch(value)):
        raise ValueError(f"{where}: bounded nonempty {'identifier' if identifier else 'text'} required")
    return value


def _hash(value: Any, where: str, *, model: bool = False) -> str:
    if type(value) is not str or not (_DIGEST if model else _SHA256).fullmatch(value):
        raise ValueError(f"{where}: lower-case {'immutable model digest' if model else 'SHA-256'} required")
    return value


def _number(value: Any, where: str, *, integer: bool = False, maximum: float = 1e15) -> None:
    if value is None:
        return
    types = (int,) if integer else (int, float)
    if type(value) not in types or not 0 <= value <= maximum or not math.isfinite(value):
        raise ValueError(f"{where}: finite nonnegative {'integer' if integer else 'number'} required")


def _usage(value: Any, section: str, fields: tuple[str, ...]) -> None:
    provider = section == "cloud_usage"
    measured = "provider_reported" if provider else "measured"
    allowed = {"source", "measurement_ref", *fields} | ({"provider", "model"} if provider else set())
    _object(value, allowed, {"source"}, section)
    if value["source"] not in (measured, "unavailable"):
        raise ValueError(f"{section}: {measured} or unavailable source required; estimates are unsupported")
    numeric = any(value.get(field) is not None for field in fields)
    if numeric and value["source"] != measured:
        raise ValueError(f"{section}: unavailable measurements cannot contain numeric values")
    if numeric:
        _text(value.get("measurement_ref"), f"{section}.measurement_ref")
        if provider:
            _text(value.get("provider"), "cloud_usage.provider")
            _text(value.get("model"), "cloud_usage.model")
    for field in ("measurement_ref", "provider", "model"):
        if field in value and value[field] is not None:
            _text(value[field], f"{section}.{field}")
    for field in fields:
        _number(value.get(field), f"{section}.{field}", integer=field.endswith("tokens") or field.endswith("bytes") or field == "model_calls")
    total = value.get("input_tokens")
    if provider and total is not None:
        for field in ("cached_input_tokens", "cache_write_input_tokens"):
            if value.get(field) is not None and value[field] > total:
                raise ValueError(f"cloud_usage.{field} exceeds normalized total input_tokens")


def _record(value: Any) -> dict:
    required = {
        "run_id", "pair_id", "case_id", "arm", "variant", "preference",
        "measurement_kind", "scope", "raw_evidence", "review", "outcome", "cloud_usage", "local_usage",
    }
    row = _object(value, required | {"hub"}, required, "record")
    for field in ("run_id", "pair_id", "case_id", "variant"):
        _text(row[field], field, identifier=True)
    if row["arm"] not in ("agent_only", "hub_assisted") or type(row["preference"]) is not str or row["preference"] not in PREFERENCES:
        raise ValueError("record: supported arm and preference required")
    if row["measurement_kind"] != "live":
        raise ValueError("record: only supplied live outcomes are comparable; simulations are unsupported")
    if (row["variant"] == "agent_only") != (row["arm"] == "agent_only"):
        raise ValueError("record: agent_only is reserved for the baseline arm")
    scope = _object(row["scope"], {*SCOPE_HASHES, "host_id", "cache_state"}, {*SCOPE_HASHES, "host_id", "cache_state"}, "scope")
    for field in SCOPE_HASHES:
        _hash(scope[field], f"scope.{field}")
    _text(scope["host_id"], "scope.host_id", identifier=True)
    if scope["cache_state"] not in ("cold", "warm"):
        raise ValueError("scope.cache_state: explicit cold or warm starting state required")
    raw = _object(row["raw_evidence"], {"ref", "sha256"}, {"ref", "sha256"}, "raw_evidence")
    _text(raw["ref"], "raw_evidence.ref")
    _hash(raw["sha256"], "raw_evidence.sha256")
    review = _object(row["review"], {"method", "reviewer_ref", "evidence_ref"}, {"method"}, "review")
    if review["method"] not in ("independent_review", "deterministic_oracle", "unreviewed"):
        raise ValueError("review.method: independent_review, deterministic_oracle or unreviewed required")
    for field in ("reviewer_ref", "evidence_ref"):
        if field in review:
            _text(review[field], f"review.{field}")
    outcome = _object(row["outcome"], set(OUTCOME_FIELDS), set(), "outcome")
    correctness = outcome.get("final_correctness")
    if correctness is not None and type(correctness) is not bool:
        raise ValueError("outcome.final_correctness: boolean or unknown required")
    _number(outcome.get("coverage"), "outcome.coverage", maximum=1)
    for field in ("interventions", "wall_time_ms", "downstream_corrections", "failures"):
        _number(outcome.get(field), f"outcome.{field}", integer=field != "wall_time_ms")
    if correctness is not None or outcome.get("coverage") is not None:
        if review["method"] == "unreviewed" or not all(review.get(field) for field in ("reviewer_ref", "evidence_ref")):
            raise ValueError("outcome: correctness and coverage require independent review or an explicit deterministic oracle")
    _usage(row["cloud_usage"], "cloud_usage", CLOUD_FIELDS)
    _usage(row["local_usage"], "local_usage", LOCAL_FIELDS)
    if row["arm"] == "agent_only" and "hub" in row:
        raise ValueError("agent_only cannot carry Hub execution references")
    if "hub" in row:
        hub = _object(row["hub"], {"capability_generation", "executions"}, {"capability_generation", "executions"}, "hub")
        _hash(hub["capability_generation"], "hub.capability_generation")
        executions = hub["executions"]
        if type(executions) is not list or len(executions) > 32:
            raise ValueError("hub.executions: at most 32 exact execution identities required")
        seen = set()
        for item in executions:
            _object(item, {*_EXECUTION_FIELDS, "call_count"}, {*_EXECUTION_FIELDS, "call_count"}, "hub.execution")
            _hash(item["qualification_id"], "hub.qualification_id")
            _hash(item["model_digest"], "hub.model_digest", model=True)
            for field in ("provider", "device", "runtime_version"):
                _text(item[field], f"hub.{field}")
            _number(item["call_count"], "hub.call_count", integer=True)
            if not item["call_count"]:
                raise ValueError("hub.call_count: positive measured count required")
            key = tuple(item[field] for field in _EXECUTION_FIELDS)
            if key in seen:
                raise ValueError("hub.executions: duplicate execution identity")
            seen.add(key)
        calls = row["local_usage"].get("model_calls")
        if calls is not None and calls != sum(item["call_count"] for item in executions):
            raise ValueError("hub.executions must account for every reported local model call")
    return row


def _manifest_routes(manifest: Any) -> set[tuple]:
    if type(manifest) is not dict or type(manifest.get("schema_version")) is not int or manifest["schema_version"] != 2:
        raise ValueError("manifest: resolved schema_version 2 snapshot required")
    _hash(manifest.get("generation_id"), "manifest.generation_id")
    _text(manifest.get("host_id"), "manifest.host_id", identifier=True)
    tasks = manifest.get("tasks")
    if type(tasks) is not dict or len(tasks) > 64:
        raise ValueError("manifest.tasks: bounded resolved task cells required")
    keys = set()
    count = 0
    for cell in tasks.values():
        if type(cell) is not dict or cell.get("state") not in ("green", "amber", "red", "grey") or type(cell.get("routes")) is not list:
            raise ValueError("manifest: malformed task cell")
        count += len(cell["routes"])
        if count > MAX_RECORDS:
            raise ValueError("manifest: too many routes")
        for route in cell["routes"]:
            if type(route) is not dict:
                raise ValueError("manifest: malformed route")
            _hash(route.get("qualification_id"), "manifest.qualification_id")
            _hash(route.get("model_digest"), "manifest.model_digest", model=True)
            for field in ("provider", "device", "runtime_version"):
                _text(route.get(field), f"manifest.{field}")
            if cell["state"] == "green" and route.get("host_id") == manifest["host_id"]:
                keys.add(tuple(route[field] for field in _EXECUTION_FIELDS))
    return keys


def _qualification_status(row: dict, manifest: dict | None, routes: set[tuple]) -> str:
    if row["local_usage"].get("model_calls") == 0:
        return "no_local_model_calls_reported"
    hub = row.get("hub")
    if not hub or row["local_usage"].get("model_calls") is None:
        return "execution_references_incomplete"
    if manifest is None:
        return "manifest_snapshot_not_supplied"
    if hub["capability_generation"] != manifest["generation_id"] or row["scope"]["host_id"] != manifest["host_id"]:
        return "manifest_generation_or_host_mismatch"
    if any(tuple(item[field] for field in _EXECUTION_FIELDS) not in routes for item in hub["executions"]):
        return "execution_not_in_green_snapshot"
    return "all_reported_model_calls_match_snapshot"


def _metric_summary(pairs: list[tuple[dict, dict]], section: str, field: str) -> dict:
    per_case: dict[str, list[tuple[float, float]]] = defaultdict(list)
    before, after = [], []
    missing_before = missing_after = 0
    for baseline, candidate in pairs:
        left, right = baseline[section].get(field), candidate[section].get(field)
        missing_before += left is None
        missing_after += right is None
        if left is not None and right is not None:
            left, right = float(left), float(right)
            per_case[baseline["case_id"]].append((left, right))
            before.append(left)
            after.append(right)
    left_means = [mean(item[0] for item in case) for case in per_case.values()]
    right_means = [mean(item[1] for item in case) for case in per_case.values()]
    result = {
        "paired_observations": len(before), "unique_cases": len(per_case),
        "missing_baseline": missing_before, "missing_candidate": missing_after,
        "baseline_case_mean": mean(left_means) if left_means else None,
        "candidate_case_mean": mean(right_means) if right_means else None,
        "candidate_minus_baseline": mean(right - left for left, right in zip(left_means, right_means)) if left_means else None,
        "higher_is_better": None if field in ("cached_input_tokens", "cache_write_input_tokens") else field in ("final_correctness", "coverage"),
    }
    if section != "outcome":
        result.update({"baseline_measured_total": sum(before) if before else None,
                       "candidate_measured_total": sum(after) if after else None})
    if field == "wall_time_ms":
        result["baseline_p50"] = median(before) if before else None
        result["candidate_p50"] = median(after) if after else None
        result["baseline_p95"] = sorted(before)[math.ceil(.95 * len(before)) - 1] if len(before) >= 20 else None
        result["candidate_p95"] = sorted(after)[math.ceil(.95 * len(after)) - 1] if len(after) >= 20 else None
        result["percentile_scope"] = "supplied_paired_run_observations; p95 requires 20 observations"
    if field.startswith("peak_"):
        # Peaks are not additive resource consumption.
        result.pop("baseline_measured_total", None)
        result.pop("candidate_measured_total", None)
        result["baseline_max"] = max(before) if before else None
        result["candidate_max"] = max(after) if after else None
    return result


def _comparison(pairs: list[tuple[dict, dict]]) -> dict:
    metrics = {f"{section}.{field}": _metric_summary(pairs, section, field) for section, field in METRICS}
    regressions, improvements, missing = set(), set(), 0
    for baseline, candidate in pairs:
        for field in QUALITY_FIELDS:
            left, right = baseline["outcome"].get(field), candidate["outcome"].get(field)
            if left is None or right is None:
                missing += 1
                continue
            delta = float(right) - float(left)
            sign = 1 if field in ("final_correctness", "coverage") else -1
            if delta * sign < 0:
                regressions.add(baseline["case_id"])
            elif delta * sign > 0:
                improvements.add(baseline["case_id"])
    status = "observed_regression" if regressions else "incomplete" if missing else "observed_improvement" if improvements else "observed_non_regression"
    return {
        "paired_observations": len(pairs), "unique_cases": len({row[0]["case_id"] for row in pairs}),
        "metrics": metrics,
        "quality": {"status": status, "missing_paired_fields": missing,
                    "cases_with_regression": sorted(regressions), "cases_with_improvement": sorted(improvements),
                    "statistical_superiority_established": False, "automatic_promotion": False},
    }


def evaluate_caller_outcomes(bundle: Any, *, manifest: dict | None = None, evidence_root: Path | None = None) -> dict:
    """Validate and compare supplied live runs without executing any workload."""
    _object(bundle, {"schema", "records"}, {"schema", "records"}, "bundle")
    if bundle["schema"] != RECORD_SCHEMA or type(bundle["records"]) is not list or not 2 <= len(bundle["records"]) <= MAX_RECORDS:
        raise ValueError(f"bundle: {RECORD_SCHEMA} with 2..{MAX_RECORDS} records required")
    routes = _manifest_routes(manifest) if manifest is not None else set()
    records = [_record(row) for row in bundle["records"]]
    receipt_verification = verify_local_run_receipts(records, evidence_root) if evidence_root is not None else None
    runs, evidence_refs, case_scopes, scope_cases = set(), set(), {}, {}
    paired: dict[tuple, dict[str, dict]] = defaultdict(dict)
    for row in records:
        raw_key = (row["raw_evidence"]["ref"], row["raw_evidence"]["sha256"])
        if row["run_id"] in runs or raw_key in evidence_refs:
            raise ValueError("duplicate run or raw evidence reference; repeated observations must be distinct")
        runs.add(row["run_id"])
        evidence_refs.add(raw_key)
        case_key = (row["scope"]["goal_sha256"], row["scope"]["input_sha256"])
        if case_scopes.setdefault(row["case_id"], case_key) != case_key or scope_cases.setdefault(case_key, row["case_id"]) != row["case_id"]:
            raise ValueError("case identity aliases or changes its goal/input snapshot")
        key = (row["preference"], row["pair_id"])
        if row["variant"] in paired[key]:
            raise ValueError("duplicate pair/variant observation")
        paired[key][row["variant"]] = row
    if len(paired) > MAX_PAIRS:
        raise ValueError(f"at most {MAX_PAIRS} pairs are supported")
    strata: dict[tuple, list[dict[str, dict]]] = defaultdict(list)
    for (preference, _pair_id), variants in sorted(paired.items()):
        baseline = variants.get("agent_only")
        if baseline is None or not 2 <= len(variants) <= MAX_VARIANTS + 1:
            raise ValueError(f"each pair requires one agent_only and 1..{MAX_VARIANTS} Hub variants")
        for row in variants.values():
            if row["case_id"] != baseline["case_id"] or row["scope"] != baseline["scope"]:
                raise ValueError("incomparable pair: case, goal, input, permissions, cache, host, caller or evaluation protocol differs")
        for field in ("provider", "model"):
            supplied = {row["cloud_usage"][field] for row in variants.values() if row["cloud_usage"].get(field) is not None}
            if len(supplied) > 1:
                raise ValueError("incomparable pair: calling cloud provider/model differs")
        key = (preference, *(baseline["scope"][field] for field in STRATUM_FIELDS))
        strata[key].append(variants)
    groups = []
    for stratum, observations in sorted(strata.items()):
        variants = sorted(set(observations[0]) - {"agent_only"})
        if any(set(rows) != set(observations[0]) for rows in observations):
            raise ValueError("incomparable alternatives: every variant in a stratum must cover the same paired observations")
        for field in ("provider", "model"):
            supplied = {row["cloud_usage"][field] for rows in observations for row in rows.values() if row["cloud_usage"].get(field) is not None}
            if len(supplied) > 1:
                raise ValueError("incomparable stratum: same caller fingerprint has different provider/model identities")
        comparisons, matched = [], []
        for variant in variants:
            pairs = [(rows["agent_only"], rows[variant]) for rows in observations]
            statuses = [_qualification_status(candidate, manifest, routes) for _baseline, candidate in pairs]
            comparison = {
                "variant": variant, **_comparison(pairs),
                "qualification_reference_status_counts": {status: statuses.count(status) for status in sorted(set(statuses))},
                "pairs": [{"pair_id": left["pair_id"], "case_id": left["case_id"],
                           "baseline_run_id": left["run_id"], "candidate_run_id": right["run_id"],
                           "scope": left["scope"],
                           "baseline": {key: left[key] for key in ("raw_evidence", "review", "outcome", "cloud_usage", "local_usage")},
                           "candidate": {key: right[key] for key in ("raw_evidence", "review", "outcome", "cloud_usage", "local_usage")}}
                          for left, right in pairs],
            }
            comparisons.append(comparison)
            if all(status == "all_reported_model_calls_match_snapshot" for status in statuses):
                matched.append(variant)
        alternatives = [
            {"baseline_variant": left, "candidate_variant": right,
             **_comparison([(rows[left], rows[right]) for rows in observations])}
            for i, left in enumerate(matched) for right in matched[i + 1:]
        ]
        groups.append({
            "preference": stratum[0], "scope": dict(zip(STRATUM_FIELDS, stratum[1:])),
            "comparisons_to_agent_only": comparisons,
            "qualified_alternative_comparisons": alternatives,
            "qualification_scope": "supplied_manifest_snapshot_only; live backend and evidence references are not rechecked",
        })
    canonical = json.dumps(bundle, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return {
        "schema": REPORT_SCHEMA, "status": "descriptive_paired_comparison",
        "input_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        "record_count": len(records), "paired_observation_count": len(paired), "unique_case_count": len(case_scopes),
        "measurement_kind": "supplied_live_records", "evidence_verification": (
            "local_receipt_hashes_and_fields_match_authenticity_not_verified" if receipt_verification
            else "references_not_replayed_or_authenticated"),
        **({"local_receipt_verification": receipt_verification} if receipt_verification else {}),
        "inference_performed": False, "qualification_created": False, "automatic_promotion": False,
        "timing_is_quality_evidence": False, "aggregation": "equal case weight; repeated runs are observations, not extra cases",
        "delta_convention": "candidate minus baseline; missing values are never replaced by zero",
        "cost_scope": "provider-reported normalized token/cache/USD fields and separately measured local resources; no estimated prices",
        "manifest_generation": manifest["generation_id"] if manifest is not None else None,
        "groups": groups,
    }


def load_bounded_json(path: str | Path, *, max_bytes: int = MAX_INPUT_BYTES) -> Any:
    """Read one bounded JSON document; duplicate keys and non-finite values fail."""
    with Path(path).open("rb") as handle:
        raw = handle.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(f"input exceeds {max_bytes} bytes")
    return _decode_bounded_json(raw)


def _decode_bounded_json(raw: bytes) -> Any:

    def unique_keys(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"duplicate JSON key: {key}")
            result[key] = value
        return result

    def reject_constant(value):
        raise ValueError(f"non-finite JSON constant: {value}")

    try:
        return json.loads(raw, object_pairs_hook=unique_keys, parse_constant=reject_constant)
    except (RecursionError, UnicodeDecodeError) as exc:
        raise ValueError("malformed or excessively nested JSON") from exc


def verify_local_run_receipts(records: list[dict], root: Path) -> dict:
    """Check local normalized receipts against the supplied records and hashes.

    This verifies file integrity and field binding, without authenticating the
    origin of provider measurements or executing the recorded workload.
    """
    from .evidence import _evidence_path_under_root

    root = Path(root).resolve(strict=True)
    total = 0
    for row in records:
        ref = row["raw_evidence"]["ref"]
        if (len(ref) > 1024 or any(char in ref for char in ("\\", ":"))
                or any(part in {"", ".", ".."} for part in ref.split("/"))):
            raise ValueError("local receipt reference must be a relative path under evidence root")
        path = _evidence_path_under_root(str(root), ref, strict=True)
        if path is None or not path.is_file():
            raise ValueError(f"local receipt missing or linked: {ref}")
        with path.open("rb") as handle:
            raw = handle.read(1024 * 1024 + 1)
        total += len(raw)
        if len(raw) > 1024 * 1024 or total > 64 * 1024 * 1024:
            raise ValueError("local receipt size budget exceeded")
        if hashlib.sha256(raw).hexdigest() != row["raw_evidence"]["sha256"]:
            raise ValueError(f"local receipt hash mismatch: {ref}")
        receipt = _decode_bounded_json(raw)
        _object(receipt, {"schema", "record"}, {"schema", "record"}, "local receipt")
        expected = {key: value for key, value in row.items() if key != "raw_evidence"}
        canonical = lambda value: json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
        if receipt["schema"] != RECEIPT_SCHEMA or canonical(receipt["record"]) != canonical(expected):
            raise ValueError(f"local receipt record mismatch: {ref}")
    return {"status": "hashes_and_record_fields_match", "receipt_count": len(records),
            "bytes_checked": total, "origin_authenticated": False}
