"""Recompute optional qualification metrics from paired case receipts."""
import math
import statistics


def optional_metrics(cases):
    result = {}
    abstentions = [case for case in cases if case.get("expected") == "ABSTAIN"]
    if abstentions:
        result["abstention_recall"] = sum(bool(case.get("abstained")) for case in abstentions) / len(abstentions)
        result["false_acceptance_rate"] = sum(not case.get("abstained", False) for case in abstentions) / len(abstentions)
    accepted = [case for case in cases if not case.get("abstained", False)]
    confidence = [case.get("confidence") for case in accepted]
    if confidence and all(type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1
                          for value in confidence):
        bins = [[] for _ in range(10)]
        for case, value in zip(accepted, confidence, strict=True):
            bins[min(9, int(value * 10))].append((value, case["prediction"] == case["expected"]))
        result["ece_10"] = sum(abs(sum(value for value, _ in bucket) - sum(correct for _, correct in bucket))
                               for bucket in bins) / len(confidence)
    latency = [case.get("latency_ms") for case in cases]
    if latency and all(type(value) in (int, float) and math.isfinite(value) and value >= 0 for value in latency):
        latency.sort()
        result["p50_latency_ms"] = statistics.median(latency)
        result["p95_latency_ms"] = latency[max(0, math.ceil(.95 * len(latency)) - 1)]
    return result
