"""Review paired Nomic measurements against operator-supplied quality limits.

This is a screening result only. Native placement, memory and independent
qualification evidence remain separate gates.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import statistics

_SHA = re.compile(r"[0-9a-f]{64}\Z")
_METRICS = {"recall_at_5", "recall_at_10", "mrr", "ndcg_at_10"}


def _read(raw):
    if type(raw) is not bytes or not 1 <= len(raw) <= 2_000_000:
        raise ValueError("review input size invalid")

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate review key")
            result[key] = value
        return result

    def invalid(value):
        raise ValueError("nonfinite review value")

    result = json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid)
    if type(result) is not dict:
        raise ValueError("review input must be an object")
    return result


def _number(value, low, high):
    return type(value) in (int, float) and low <= value <= high and math.isfinite(value)


def review_nomic_export(report_raw: bytes, policy_raw: bytes) -> dict:
    report, policy = _read(report_raw), _read(policy_raw)
    report_sha = hashlib.sha256(report_raw).hexdigest()
    if (set(policy) != {"schema", "report_sha256", "bindings", "languages", "max_batch_p95_ms"}
            or policy["schema"] != "nomic_export_quality_policy.v2" or policy["report_sha256"] != report_sha):
        raise ValueError("policy must bind the exact measurement report")
    if (report.get("schema") != "nomic_export_paired_measurement.v2"
            or report.get("candidate_only") is not True or report.get("qualification_receipt_issued") is not False
            or report.get("activation_allowed") is not False or report.get("deployment_dimension") != 256):
        raise ValueError("invalid candidate-only measurement")
    isolation = report.get("holdout_isolation", {})
    if (type(isolation) is not dict or isolation.get("schema") != "nomic_holdout_isolation.v1"
            or isolation.get("dataset_sha256") != report.get("dataset_sha256")
            or isolation.get("exact_and_near_text_disjoint") is not True
            or isolation.get("group_and_source_disjoint") is not True):
        raise ValueError("holdout isolation evidence missing")
    bindings = policy["bindings"]
    keys = {"dataset_sha256", "export_manifest_sha256", "checkpoint_tree_sha256",
            "baseline_sha256", "candidate_sha256", "runtime_sha256", "hardware_sha256", "device"}
    if (type(bindings) is not dict or set(bindings) != keys
            or any(type(bindings[key]) is not str or not _SHA.fullmatch(bindings[key]) for key in keys - {"device"})
            or bindings["device"] not in ("cpu", "cuda:0")
            or any(bindings[key] != report.get(key) for key in
                   ("dataset_sha256", "export_manifest_sha256", "checkpoint_tree_sha256"))):
        raise ValueError("measurement bindings invalid")
    counts = report.get("query_counts_by_language")
    languages = policy["languages"]
    limits = policy["max_batch_p95_ms"]
    if (type(counts) is not dict or not {"cs", "en"} <= counts.keys()
            or any(type(key) is not str or not re.fullmatch(r"[a-z][a-z0-9-]{0,62}", key)
                   or type(value) is not int or not 1 <= value <= 80 for key, value in counts.items())
            or sum(counts.values()) > 80
            or type(languages) is not dict or languages.keys() != counts.keys()
            or type(limits) is not dict or set(limits) != {"query", "document"}
            or any(not _number(value, 0.000001, 3_600_000) for value in limits.values())
            or type(report.get("document_count")) is not int or report["document_count"] < 2):
        raise ValueError("complete language and latency policy required")
    reasons = []
    for role, digest_key in (("baseline", "baseline_sha256"), ("candidate", "candidate_sha256")):
        result = report.get(role)
        if type(result) is not dict or result.get("judgment_scope") != "full_relevance":
            raise ValueError("complete relevance judgments required")
        identity = result.get("identity")
        if (type(identity) is not dict or identity.get("artifact_sha256") != bindings[digest_key]
                or identity.get("runtime_sha256") != bindings["runtime_sha256"]
                or identity.get("hardware_sha256") != bindings["hardware_sha256"]
                or identity.get("device") != bindings["device"] or identity.get("dimension") not in (256, 768)):
            raise ValueError("runtime identity differs from policy")
        metrics = result.get("metrics_by_language")
        if type(metrics) is not dict or metrics.keys() != counts.keys():
            raise ValueError("language metrics incomplete")
        for values in metrics.values():
            if type(values) is not dict or set(values) != _METRICS or any(
                    not _number(value, 0, 1) for value in values.values()):
                raise ValueError("invalid retrieval metrics")
        timings = result.get("batch_timings")
        if type(timings) is not list or not timings:
            raise ValueError("batch timing evidence missing")
        samples = {"query": [], "document": []}
        totals = {"query": 0, "document": 0}
        for row in timings:
            if (type(row) is not dict or type(row.get("role")) is not str or row["role"] not in samples
                    or type(row.get("count")) is not int or not 1 <= row["count"] <= 16
                    or not _number(row.get("elapsed_ms"), 0, 3_600_000)):
                raise ValueError("invalid batch timing evidence")
            samples[row["role"]].append(row["elapsed_ms"])
            totals[row["role"]] += row["count"]
        if totals != {"query": sum(counts.values()), "document": report["document_count"]}:
            raise ValueError("batch counts do not match dataset")
        for kind, values in samples.items():
            if not values:
                raise ValueError("missing batch role")
            p95 = sorted(values)[math.ceil(0.95 * len(values)) - 1]
            latency = result.get("latency_by_role")
            declared = latency.get(kind) if type(latency) is dict else None
            if (type(declared) is not dict or declared.get("batch_count") != len(values) or declared.get("p95_ms") != p95
                    or declared.get("p50_ms") != statistics.median(values)):
                raise ValueError("batch latency summary mismatch")
            if role == "candidate" and p95 > limits[kind]:
                reasons.append(f"{kind}_batch_p95_exceeded")
    if report["baseline"]["identity"]["dimension"] != report["candidate"]["identity"]["dimension"]:
        raise ValueError("paired encoder dimensions differ")
    for language, count in counts.items():
        rule = languages[language]
        if (type(count) is not int or count < 1 or type(rule) is not dict
                or set(rule) != {"min_queries", "minimums", "max_regression"}
                or type(rule["min_queries"]) is not int or rule["min_queries"] < 1
                or any(type(rule[key]) is not dict or set(rule[key]) != _METRICS
                       or any(not _number(value, 0, 1) for value in rule[key].values())
                       for key in ("minimums", "max_regression"))):
            raise ValueError("invalid language quality policy")
        if count < rule["min_queries"]:
            reasons.append(f"{language}_insufficient_queries")
        for metric in sorted(_METRICS):
            baseline = report["baseline"]["metrics_by_language"][language][metric]
            candidate = report["candidate"]["metrics_by_language"][language][metric]
            if candidate < rule["minimums"][metric]:
                reasons.append(f"{language}_{metric}_below_minimum")
            if baseline - candidate > rule["max_regression"][metric] + 1e-12:
                reasons.append(f"{language}_{metric}_regression")
    return {"schema": "nomic_export_quality_review.v2", "report_sha256": report_sha,
            "policy_sha256": hashlib.sha256(policy_raw).hexdigest(),
            "status": "rejected" if reasons else "eligible_for_native_review",
            "reasons": sorted(set(reasons)), "qualification_receipt_issued": False,
            "activation_allowed": False, "native_resource_evidence_verified": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--policy", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(review_nomic_export(args.report.read_bytes(), args.policy.read_bytes()),
                     sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
