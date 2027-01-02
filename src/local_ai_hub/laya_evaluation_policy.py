"""Explicit, snapshot-bound Laya evaluation thresholds."""
from __future__ import annotations

import json
import math
import re
from fractions import Fraction
from typing import Any

from .laya_decisions import DecisionCategory


def validate_evaluation_policy(value: Any) -> dict[str, Any]:
    fields = {"min_test_groups", "min_pair_coverage", "min_accuracy_delta"}
    if (type(value) is not dict or not fields <= set(value)
            or set(value) - fields - {"required_languages", "required_categories"}):
        raise ValueError("evaluation_policy fields invalid")
    groups = value["min_test_groups"]
    coverage = value["min_pair_coverage"]
    delta = value["min_accuracy_delta"]
    if type(groups) is not int or not 1 <= groups <= 20000:
        raise ValueError("evaluation_policy min_test_groups invalid")
    if (type(coverage) not in (int, float) or not 0 <= coverage <= 1 or not math.isfinite(coverage)
            or type(delta) not in (int, float) or not -1 <= delta <= 1 or not math.isfinite(delta)):
        raise ValueError("evaluation_policy thresholds invalid")
    result = {"min_test_groups": groups, "min_pair_coverage": coverage, "min_accuracy_delta": delta}
    if "required_languages" in value:
        languages = value["required_languages"]
        if (type(languages) is not list or not 1 <= len(languages) <= 32
                or any(type(lang) is not str or lang == "und"
                       or not re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]{2,8})*", lang) for lang in languages)
                or len(set(languages)) != len(languages)):
            raise ValueError("evaluation_policy required_languages invalid")
        result["required_languages"] = sorted(languages)
    if "required_categories" in value:
        categories = value["required_categories"]
        supported = {category.value for category in DecisionCategory}
        if (type(categories) is not list or not 1 <= len(categories) <= len(supported)
                or any(type(category) is not str or category not in supported for category in categories)
                or len(set(categories)) != len(categories)):
            raise ValueError("evaluation_policy required_categories invalid")
        result["required_categories"] = sorted(categories)
    return result


def _valid_evaluation_row(row: Any) -> bool:
    return (isinstance(row, dict) and type(row.get("language")) is str and bool(row["language"])
            and type(row.get("group_id")) is str and bool(row["group_id"])
            and "runtime_identity" in row)


def assess_evaluation_policy(policy: dict[str, Any], coverage: dict[str, Any],
                             rows_by_category: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Assess each category/language separately. This cannot authorize promotion."""
    results = {}
    for category, languages in coverage.items():
        results[category] = {}
        for language in sorted(set(languages) | set(policy.get("required_languages", []))):
            metrics = languages.get(language)
            if metrics is None:
                results[category][language] = {"reasons": ["missing_required_language"], "accuracy_delta": None}
                continue
            category_rows = rows_by_category.get(category, [])
            malformed_evidence = any(not _valid_evaluation_row(row) for row in category_rows)
            rows = [row for row in category_rows
                    if _valid_evaluation_row(row) and row["language"] == language]
            identities = {json.dumps(row["runtime_identity"], sort_keys=True, separators=(",", ":")) for row in rows
                          if isinstance(row["runtime_identity"], dict)}
            reasons = []
            if malformed_evidence:
                reasons.append("malformed_evaluation_evidence")
            if language == "und":
                reasons.append("unknown_language")
            if len({row["group_id"] for row in rows}) < policy["min_test_groups"]:
                reasons.append("insufficient_independent_groups")
            if not rows or any(row["runtime_identity"] is None for row in rows) or len(identities) != 1:
                reasons.append("runtime_identity_unresolved_or_mixed")
            observed = len(rows)
            total = metrics.get("test_rows")
            paired = metrics.get("paired_rows")
            counts = metrics.get("paired_correctness")
            counts_valid = (type(paired) is int and paired == observed
                            and isinstance(counts, dict)
                            and set(counts) == {"both_correct", "laya_only_correct",
                                                "baseline_only_correct", "neither_correct"}
                            and all(type(value) is int and value >= 0 for value in counts.values())
                            and sum(counts.values()) == observed)
            # Bind reported counts to the actual paired predictions and labels.
            if counts_valid:
                actual = dict.fromkeys(("both_correct", "laya_only_correct", "baseline_only_correct", "neither_correct"), 0)
                for row in rows:
                    if any(type(row.get(field)) is not str or not row[field] for field in ("target", "laya", "baseline")):
                        counts_valid = False
                        break
                    laya_correct = row["laya"] == row["target"]
                    baseline_correct = row["baseline"] == row["target"]
                    key = ("both_correct" if laya_correct and baseline_correct else
                           "laya_only_correct" if laya_correct else
                           "baseline_only_correct" if baseline_correct else "neither_correct")
                    actual[key] += 1
                counts_valid = counts_valid and actual == counts
            if not counts_valid:
                reasons.append("paired_count_mismatch")
            if (type(total) is not int or total <= 0 or observed > total
                    or observed / total < policy["min_pair_coverage"]):
                reasons.append("pair_coverage_below_threshold")
            delta = None
            if rows and counts_valid:
                # Compare exact paired counts at threshold boundaries.
                delta = Fraction(counts["laya_only_correct"] - counts["baseline_only_correct"], observed)
            if delta is not None and delta < Fraction(str(policy["min_accuracy_delta"])):
                reasons.append("accuracy_delta_below_threshold")
            results[category][language] = {"reasons": reasons, "accuracy_delta": float(delta) if delta is not None else None}
    required = set(policy.get("required_categories", []))
    missing = sorted(category for category in required if not coverage.get(category))
    passed = (bool(results) and not missing and all(bool(languages) for languages in results.values())
              and all(not item["reasons"] for languages in results.values() for item in languages.values()))
    malformed_evidence = any(not _valid_evaluation_row(row)
                              for group in rows_by_category.values() for row in group)
    rows = [row for group in rows_by_category.values() for row in group
            if _valid_evaluation_row(row)]
    review_reasons = []
    if malformed_evidence:
        review_reasons.append("malformed_evaluation_evidence")
    if not passed:
        review_reasons.append("thresholds_not_met")
    if not required:
        review_reasons.append("required_categories_not_predeclared")
    if not policy.get("required_languages"):
        review_reasons.append("required_languages_not_predeclared")
    if not rows:
        review_reasons.append("no_paired_runtime_evidence")
    if any(row.get("split_name") != "test" for row in rows):
        review_reasons.append("held_out_test_unverified")
    if any(row["language"] not in coverage.get(category, {})
           for category, group in rows_by_category.items() for row in group
           if _valid_evaluation_row(row)):
        review_reasons.append("unreported_paired_rows")
    if any(not isinstance(row.get("runtime_identity"), dict)
             or row["runtime_identity"].get("execution_verification") != "VERIFIED" for row in rows):
        review_reasons.append("runtime_execution_not_verified")
    identities = {json.dumps(row["runtime_identity"], sort_keys=True, separators=(",", ":"))
                  for row in rows if isinstance(row.get("runtime_identity"), dict)}
    if len(identities) > 1:
        review_reasons.append("runtime_identity_mixed_across_scope")
    return {"status": "THRESHOLDS_MET" if passed else "THRESHOLDS_NOT_MET", "groups": results,
            "category_scope": "declared_and_observed" if required else "observed_only",
            "missing_required_categories": missing,
            "promotion_review": {"status": "NOT_READY" if review_reasons else "REVIEW_REQUIRED",
                                 "reasons": review_reasons}}
