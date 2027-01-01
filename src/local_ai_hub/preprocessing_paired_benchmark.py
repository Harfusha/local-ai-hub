"""Paired source-grounded preprocessing measurements through a runtime owner."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
import re
import statistics
from typing import Any, Callable

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

_SHA = re.compile(r"[0-9a-f]{64}\Z")
_IDENTITY = {"artifact_sha256", "runtime_sha256", "hardware_sha256", "generation_sha256"}


def _digest(value: Any) -> str:
    data = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def _number(value: Any, name: str) -> float:
    if type(value) not in (int, float):
        raise ValueError(f"invalid {name}")
    try:
        number = float(value)
    except OverflowError as exc:
        raise ValueError(f"invalid {name}") from exc
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"invalid {name}")
    return number


def _byte_count(value: Any, name: str) -> int:
    """Retain exact integral memory counts instead of converting them to timings."""
    number = _number(value, name)
    if not number.is_integer():
        raise ValueError(f"{name} must be an integer byte count")
    return value if type(value) is int else int(number)


def _field(value: Any, path: str) -> Any:
    for key in path.split("."):
        if type(value) is not dict or key not in value:
            raise ValueError("evidence field absent from expected output")
        value = value[key]
    return value


def _strict_json(raw: str) -> Any:
    def reject_constant(value):
        raise ValueError(f"invalid JSON constant {value}")

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    def finite_float(value):
        parsed = float(value)
        if not math.isfinite(parsed):
            raise ValueError("nonfinite JSON number")
        return parsed

    return json.loads(raw, parse_constant=reject_constant, parse_float=finite_float, object_pairs_hook=unique)


def validate_grounded_output_schema(schema: dict) -> None:
    """Reject references that could retrieve external schemas or recurse."""
    pending = [(schema, 0)]
    count = 0
    while pending:
        value, depth = pending.pop()
        count += 1
        if depth > 32 or count > 4096:
            raise ValueError("output schema exceeds structural limits")
        if type(value) is dict:
            if any(key in value for key in ("$ref", "$dynamicRef", "$recursiveRef", "$id", "$schema")):
                raise ValueError("output schema references are not allowed")
            pending.extend((child, depth + 1) for child in value.values())
        elif type(value) is list:
            pending.extend((child, depth + 1) for child in value)


def validate_grounded_cases(cases: list[dict], output_schema: dict) -> tuple[list[dict], dict]:
    if type(cases) is not list or not cases or type(output_schema) is not dict:
        raise ValueError("cases and output schema required")
    cases, output_schema = deepcopy(cases), deepcopy(output_schema)
    validate_grounded_output_schema(output_schema)
    try:
        Draft202012Validator.check_schema(output_schema)
    except SchemaError as exc:
        raise ValueError("invalid output schema") from exc
    validator = Draft202012Validator(output_schema)
    seen = set()
    for case in cases:
        if (type(case) is not dict or type(case.get("id")) is not str or not case["id"].strip()
                or case["id"] in seen or type(case.get("language")) is not str or not case["language"].strip()
                or type(case.get("source")) is not str or not case["source"]
                or case.get("phase") not in ("cold", "warm")
                or type(case.get("messages")) is not list or not case["messages"]
                or type(case.get("expected")) is not dict or type(case.get("evidence")) is not list
                or not case["evidence"]):
            raise ValueError("invalid grounded case")
        seen.add(case["id"])
        if not any(type(m) is dict and type(m.get("content")) is str and case["source"] in m["content"]
                   for m in case["messages"]):
            raise ValueError("source must occur in the evaluated prompt")
        if list(validator.iter_errors(case["expected"])):
            raise ValueError("expected output violates schema")
        for evidence in case["evidence"]:
            if type(evidence) is not dict:
                raise ValueError("invalid source evidence")
            start, end, quote, field = (evidence.get(k) for k in ("start", "end", "quote", "field"))
            if (type(start) is not int or type(end) is not int or not 0 <= start < end <= len(case["source"])
                    or type(quote) is not str or case["source"][start:end] != quote
                    or type(field) is not str or not field):
                raise ValueError("invalid source evidence span")
            _field(case["expected"], field)
    return cases, output_schema


def run_paired_preprocessing(*, cases: list[dict], output_schema: dict, identities: dict,
                             admitted: Callable[[dict, str], bool],
                             execute: Callable[[dict, str], dict],
                             evidence_class: str = "unverified", require_baseline_pass: bool = False,
                             _cached_baseline=None, _baseline_ready=None) -> dict:
    """Measure two exact runtimes on identical prompts. Never activates an artifact.

    Each evidence item binds an expected output field to an exact source span.
    Runtime callbacks receive only the prompt, never expected answers or spans.
    """
    if evidence_class not in ("unverified", "synthetic-fixture", "operator-reviewed-local"):
        raise ValueError("invalid evidence class")
    if type(identities) is not dict or set(identities) != {"baseline", "candidate"}:
        raise ValueError("paired identities required")
    for identity in identities.values():
        if (type(identity) is not dict or set(identity) != _IDENTITY or
                any(type(v) is not str or not _SHA.fullmatch(v) for v in identity.values())):
            raise ValueError("exact artifact, runtime, hardware and generation identities required")
    if identities["baseline"]["hardware_sha256"] != identities["candidate"]["hardware_sha256"]:
        raise ValueError("paired runs require identical hardware")
    cases, output_schema = validate_grounded_cases(cases, output_schema)
    validator = Draft202012Validator(output_schema)
    identities = deepcopy(identities)

    dataset_hash, schema_hash = _digest(cases), _digest(output_schema)
    results = {"baseline": [], "candidate": []}
    for arm in ("baseline", "candidate"):
        if arm == "baseline" and _cached_baseline is not None:
            from .recipe_preprocessing_baselines import verified_baseline_rows
            results[arm] = verified_baseline_rows(
                _cached_baseline, identity=identities[arm], dataset_sha256=dataset_hash,
                schema_sha256=schema_hash,
            )
            continue
        for case in cases:
            prompt = {key: case[key] for key in ("id", "language", "messages", "phase")}
            input_hash = _digest(prompt)
            if admitted(deepcopy(identities[arm]), arm) is not True:
                raise RuntimeError("runtime admission denied")
            response = execute(deepcopy(prompt), arm)
            if (type(response) is not dict or response.get("identity") != identities[arm]
                    or response.get("input_sha256") != input_hash or type(response.get("text")) is not str
                    or type(response.get("complete")) is not bool):
                raise ValueError("runtime response identity or format mismatch")
            timing = {key: _number(response.get(key), key) for key in
                      ("elapsed_ms", "output_tokens")}
            for key in ("ram_bytes", "vram_bytes"):
                timing[key] = _byte_count(response.get(key), key)
            for key in ("ttft_ms", "prefill_ms", "cold_start_ms", "energy_j"):
                timing[key] = None if response.get(key) is None else _number(response[key], key)
            if timing["cold_start_ms"] is not None and (
                case["phase"] != "cold" or timing["cold_start_ms"] > timing["elapsed_ms"]
            ):
                raise ValueError("inconsistent runtime startup timing")
            if any(timing[key] is not None and timing[key] > timing["elapsed_ms"] for key in ("ttft_ms", "prefill_ms")):
                raise ValueError("inconsistent runtime timing")
            if not timing["output_tokens"].is_integer():
                raise ValueError("output_tokens must be an integer")
            try:
                parsed = _strict_json(response["text"])
                valid = not list(validator.iter_errors(parsed))
            except (ValueError, TypeError):
                parsed, valid = None, False
            hits = 0
            if valid:
                for evidence in case["evidence"]:
                    try:
                        hits += int(_digest(_field(parsed, evidence["field"])) ==
                                    _digest(_field(case["expected"], evidence["field"])))
                    except ValueError:
                        pass
            results[arm].append({"id": case["id"], "language": case["language"], "phase": case["phase"], "input_sha256": input_hash,
                "output_sha256": _digest(response["text"]), "complete": response["complete"],
                "schema_pass": valid, "exact_match": valid and _digest(parsed) == _digest(case["expected"]),
                "required_fact_hits": hits, "required_fact_count": len(case["evidence"]), **timing})
        if require_baseline_pass and arm == "baseline" and not all(
            row["complete"] and row["schema_pass"] and row["exact_match"] for row in results[arm]
        ):
            raise RuntimeError("baseline_quality_gate_failed")
        if arm == "baseline" and _baseline_ready is not None:
            _baseline_ready({"cases": {"baseline": deepcopy(results[arm])}, "identities": identities,
                             "dataset_sha256": dataset_hash, "output_schema_sha256": schema_hash})
    metrics = {}
    for arm, rows in results.items():
        elapsed = sorted(row["elapsed_ms"] for row in rows)
        metrics[arm] = {"cases": len(rows), "schema_rate": sum(r["schema_pass"] for r in rows) / len(rows),
            "exact_rate": sum(r["exact_match"] and r["complete"] for r in rows) / len(rows),
            "completion_rate": sum(r["complete"] for r in rows) / len(rows),
            "required_fact_recall": sum(r["required_fact_hits"] for r in rows if r["complete"]) /
                                    sum(r["required_fact_count"] for r in rows),
            "elapsed_p50_ms": statistics.median(elapsed),
            "elapsed_p95_ms": elapsed[math.ceil(0.95 * len(elapsed)) - 1],
            "ttft_p50_ms": statistics.median(values) if (values := [r["ttft_ms"] for r in rows if r["ttft_ms"] is not None]) else None,
            "prefill_p50_ms": statistics.median(values) if (values := [r["prefill_ms"] for r in rows if r["prefill_ms"] is not None]) else None,
            "energy_j": sum(r["energy_j"] for r in rows) if all(r.get("energy_j") is not None for r in rows) else None,
            "cold_start_ms": statistics.median(values) if (values := [
                r["cold_start_ms"] for r in rows if r.get("cold_start_ms") is not None
            ]) and len(values) == sum(r["phase"] == "cold" for r in rows) else None,
            "peak_ram_bytes": max(r["ram_bytes"] for r in rows),
            "peak_vram_bytes": max(r["vram_bytes"] for r in rows),
            "output_tokens_per_second": (sum(r["output_tokens"] for r in rows) * 1000 /
                sum(r["elapsed_ms"] for r in rows) if sum(r["elapsed_ms"] for r in rows) else None),
            "by_language": {language: {"cases": len(subset),
                "exact_rate": sum(r["exact_match"] and r["complete"] for r in subset) / len(subset)}
                for language in sorted({r["language"] for r in rows})
                if (subset := [r for r in rows if r["language"] == language])},
            "by_phase": {phase: {"cases": len(subset),
                "elapsed_p50_ms": statistics.median(r["elapsed_ms"] for r in subset)}
                for phase in ("cold", "warm") if (subset := [r for r in rows if r["phase"] == phase])}}
    return {"schema": "local-ai-hub-preprocessing-paired-v1", "evidence_class": evidence_class,
            "dataset_sha256": dataset_hash, "output_schema_sha256": schema_hash, "identities": identities,
            "metrics": metrics, "cases": results, "activation": "not_performed", "activation_eligible": False}
