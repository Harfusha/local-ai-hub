"""Paired preprocessing measurement through an admitted native runtime owner.

No server is started here. Results remain unqualified until operator review.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
import re
import statistics
from typing import Any, Callable

from .scoring import score_prediction

_SHA = re.compile(r"[0-9a-f]{64}\Z")


def _fingerprint(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()


def _number(value: Any, label: str, *, integer: bool = False, positive: bool = False) -> float:
    if type(value) not in ((int,) if integer else (int, float)):
        raise ValueError(f"invalid {label}")
    try:
        value = float(value)
    except OverflowError as exc:
        raise ValueError(f"invalid {label}") from exc
    if not math.isfinite(value) or value < 0 or (positive and value == 0):
        raise ValueError(f"invalid {label}")
    return value


def _percentile(values: list[float], percentile: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * percentile) - 1)]


def run_paired_speculation(*, cases: list[dict], output_schema: dict, identity: dict,
                           admitted: Callable[[dict, str], bool],
                           execute: Callable[[dict, str], dict], evidence_class: str = "unverified") -> dict:
    """Run identical prompts with and without draft through an external owner.

    execute returns owner identity, input_sha256, response, elapsed_ms and optional
    ttft_ms. response is the native non-streaming llama.cpp completion object.
    """
    if (type(identity) is not dict or set(identity) != {"target_sha256", "draft_sha256", "runtime_sha256", "hardware_sha256", "generation_sha256"}
            or any(type(value) is not str or not _SHA.fullmatch(value) for value in identity.values())):
        raise ValueError("exact target, draft, runtime and hardware identities are required")
    if evidence_class not in ("unverified", "synthetic-fixture", "operator-reviewed-local"):
        raise ValueError("invalid evidence class")
    if type(cases) is not list or not cases or type(output_schema) is not dict:
        raise ValueError("cases and output schema are required")
    cases, identity, output_schema = deepcopy(cases), deepcopy(identity), deepcopy(output_schema)
    ids = set()
    for case in cases:
        if (type(case) is not dict or type(case.get("id")) is not str or not case["id"]
                or case["id"] in ids or type(case.get("messages")) is not list or not case["messages"]
                or type(case.get("language")) is not str or not case["language"]
                or ("expected" not in case and not case.get("required_facts"))):
            raise ValueError("each case needs a unique identity, language, messages and grounded judgment")
        ids.add(case["id"])
    dataset_hash, schema_hash = _fingerprint(cases), _fingerprint(output_schema)
    rows = []
    for case in cases:
        input_hash = _fingerprint(case["messages"])
        pair = {"case_id": case["id"], "language": case["language"], "input_sha256": input_hash}
        for mode in ("target_only", "with_draft"):
            if admitted(deepcopy(identity), mode) is not True:
                raise RuntimeError("native runtime admission denied")
            # Judgments stay with the evaluator and never enter the prompt owner.
            result = execute(deepcopy({key: case[key] for key in ("id", "messages", "language")}), mode)
            expected_owner = {**identity, "draft_sha256": identity["draft_sha256"] if mode == "with_draft" else None}
            if (type(result) is not dict or result.get("identity") != expected_owner
                    or result.get("input_sha256") != input_hash):
                raise ValueError("runtime response identity mismatch")
            response = result.get("response")
            if type(response) is not dict:
                raise ValueError("missing native response")
            try:
                content = response["choices"][0]["message"]["content"]
                finish = response["choices"][0]["finish_reason"]
                timing = response["timings"]
            except (KeyError, IndexError, TypeError) as exc:
                raise ValueError("incomplete native response") from exc
            if type(content) is not str or finish not in ("stop", "length") or type(timing) is not dict:
                raise ValueError("invalid native completion")
            if mode == "with_draft" and not {"draft_n", "draft_n_accepted"} <= set(timing):
                raise ValueError("native draft counters are missing")
            draft = _number(timing.get("draft_n", 0), "draft_n", integer=True)
            accepted = _number(timing.get("draft_n_accepted", 0), "draft_n_accepted", integer=True)
            if accepted > draft or (mode == "target_only" and draft != 0) or (mode == "with_draft" and draft == 0):
                raise ValueError("speculative counters do not match the requested mode")
            predicted = _number(timing.get("predicted_n"), "predicted_n", integer=True, positive=True)
            predicted_ms = _number(timing.get("predicted_ms"), "predicted_ms", positive=True)
            prompt_ms = _number(timing.get("prompt_ms"), "prompt_ms")
            elapsed = _number(result.get("elapsed_ms"), "elapsed_ms", positive=True)
            ttft = result.get("ttft_ms")
            if ttft is not None:
                ttft = _number(ttft, "ttft_ms")
                if ttft > elapsed:
                    raise ValueError("TTFT exceeds request latency")
            resources = {key: _number(result[key], key, integer=True) if result.get(key) is not None else None
                         for key in ("peak_ram_bytes", "peak_vram_bytes")}
            score = score_prediction(content, case, output_schema)
            try:
                def unique_object(pairs: list) -> dict:
                    result = {}
                    for key, value in pairs:
                        if key in result:
                            raise ValueError("duplicate JSON key")
                        result[key] = value
                    return result

                json.loads(content, object_pairs_hook=unique_object,
                           parse_constant=lambda value: (_ for _ in ()).throw(ValueError(value)))
            except (ValueError, json.JSONDecodeError):
                score["schema_pass"] = False
                if score["exact_match"] is not None:
                    score["exact_match"] = False
                if score["required_fact_recall"] is not None:
                    score["required_fact_recall"] = 0.0
                score["required_fact_hits"] = 0
            score.pop("forbidden_claim_hits", None)
            pair[mode] = {"output_sha256": _fingerprint(content), "finish_reason": finish,
                          "score": score, "draft_n": int(draft), "accepted_n": int(accepted),
                          "predicted_n": int(predicted), "predicted_ms": predicted_ms,
                          "prompt_ms": prompt_ms, "elapsed_ms": elapsed, "ttft_ms": ttft, **resources}
        rows.append(pair)

    def summarize(selected: list[dict], mode: str) -> dict:
        values = [row[mode] for row in selected]
        draft = sum(v["draft_n"] for v in values)
        ttfts = [v["ttft_ms"] for v in values if v["ttft_ms"] is not None]
        recall = [v["score"]["required_fact_recall"] for v in values if v["score"]["required_fact_recall"] is not None]
        exact = [v["score"]["exact_match"] for v in values if v["score"]["exact_match"] is not None]
        peaks = {key: max(v[key] for v in values) if all(v[key] is not None for v in values) else None
                 for key in ("peak_ram_bytes", "peak_vram_bytes")}
        return {"cases": len(values), "schema_pass_rate": statistics.mean(v["score"]["schema_pass"] for v in values),
                "exact_match_rate": statistics.mean(exact) if exact else None,
                "required_fact_recall": statistics.mean(recall) if recall else None,
                "forbidden_claim_count": sum(v["score"]["forbidden_claim_count"] for v in values),
                "truncated_count": sum(v["finish_reason"] == "length" for v in values),
                "elapsed_p50_ms": _percentile([v["elapsed_ms"] for v in values], .5),
                "elapsed_p95_ms": _percentile([v["elapsed_ms"] for v in values], .95),
                "ttft_p95_ms": _percentile(ttfts, .95) if len(ttfts) == len(values) else None,
                "prompt_mean_ms": statistics.mean(v["prompt_ms"] for v in values),
                "predicted_tokens_per_second": 1000 * sum(v["predicted_n"] for v in values) / sum(v["predicted_ms"] for v in values),
                "draft_n": draft, "accepted_n": sum(v["accepted_n"] for v in values),
                "acceptance_rate": sum(v["accepted_n"] for v in values) / draft if draft else None, **peaks}

    def summary(selected: list[dict]) -> dict:
        return {mode: summarize(selected, mode) for mode in ("target_only", "with_draft")}

    report = {"schema": "qwen_speculative_paired_measurement.v1", "identity": identity,
              "dataset_sha256": dataset_hash, "output_schema_sha256": schema_hash,
              "evidence_class": evidence_class, "overall": summary(rows),
              "by_language": {language: summary([r for r in rows if r["language"] == language])
                              for language in sorted({r["language"] for r in rows})},
              "rows": rows, "qualified": False, "activated": False}
    json.dumps(report, allow_nan=False)
    return report
