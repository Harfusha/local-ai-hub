"""Recompute optional qualification metrics from paired case receipts."""
import math
import statistics


def decision_promotion_ready(report):
    """Require paired quality, coverage and abstention evidence for activation."""
    try:
        baseline = report["baseline"]["metrics"]
        candidate = report["candidate"]["metrics"]
        thresholds = report["thresholds"]
        values = (baseline["macro_f1"], candidate["macro_f1"], candidate["coverage"],
                  baseline["false_accepts"], candidate["false_accepts"],
                  thresholds["coverage"], thresholds["macro_f1_delta_min"], thresholds["false_accepts"],
                  baseline["abstention_recall"], baseline["false_acceptance_rate"],
                  candidate["abstention_recall"], candidate["false_acceptance_rate"],
                  thresholds["abstention_recall"], thresholds["false_acceptance_rate"],
                  baseline["ece_10"], candidate["ece_10"], thresholds["ece_10"])
        if any(type(value) not in (int, float) or not math.isfinite(value) for value in values):
            return False
        rates = (baseline["macro_f1"], candidate["macro_f1"], baseline["abstention_recall"],
                 baseline["false_acceptance_rate"], candidate["abstention_recall"],
                 candidate["false_acceptance_rate"], baseline["ece_10"], candidate["ece_10"])
        if any(not 0 <= value <= 1 for value in rates):
            return False
        if not all(math.isclose(metrics["abstention_recall"] + metrics["false_acceptance_rate"], 1.0)
                   for metrics in (baseline, candidate)):
            return False
        return (0 < thresholds["coverage"] <= candidate["coverage"] <= 1
                and 0 <= thresholds["macro_f1_delta_min"] <= candidate["macro_f1"] - baseline["macro_f1"]
                and 0 <= candidate["false_accepts"] <= thresholds["false_accepts"]
                and candidate["false_accepts"] <= baseline["false_accepts"]
                and 0 < thresholds["abstention_recall"] <= candidate["abstention_recall"]
                and 0 <= candidate["false_acceptance_rate"] <= thresholds["false_acceptance_rate"] < 1
                and candidate["false_acceptance_rate"] <= baseline["false_acceptance_rate"]
                and 0 <= candidate["ece_10"] <= thresholds["ece_10"] < 1)
    except (KeyError, TypeError):
        return False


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
