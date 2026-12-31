"""Score independently mapped business-logic claims against reviewed labels."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
import sys
from typing import Any


def score_business_logic_cases(cases: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Score reviewed one-to-one claim mappings. Missing review stays unscored."""
    if not cases:
        raise ValueError("evaluation requires cases")
    seen: set[str] = set()
    totals: dict[str, dict[str, int]] = {}
    unscored = 0
    for case in cases:
        case_id, language = case.get("case_id"), case.get("language")
        if not isinstance(case_id, str) or not case_id or case_id in seen or not isinstance(language, str) or not language:
            raise ValueError("unique case identity and language required")
        seen.add(case_id)
        # Coverage belongs to every supplied language, even when review is pending.
        row = totals.setdefault(language, dict(cases=0, unscored_cases=0, no_match_cases=0,
                                               true_positive=0, false_positive=0, false_negative=0,
                                               correct_no_match=0))
        if case.get("label_reviewed") is not True or case.get("mapping_reviewed") is not True:
            unscored += 1
            row["unscored_cases"] += 1
            continue
        gold, predictions, matches = (case.get(key) for key in ("gold_ids", "prediction_ids", "matches"))
        def ids(value: Any) -> set[str]:
            if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value):
                raise ValueError("claim IDs must be nonempty strings")
            if len(set(value)) != len(value):
                raise ValueError("duplicate claim ID")
            return set(value)
        gold_ids, prediction_ids = ids(gold), ids(predictions)
        if not isinstance(matches, list):
            raise ValueError("reviewed mappings required")
        matched_gold, matched_predictions = set(), set()
        for pair in matches:
            if not isinstance(pair, Mapping):
                raise ValueError("invalid claim mapping")
            g, p = pair.get("gold_id"), pair.get("prediction_id")
            if (not isinstance(g, str) or not isinstance(p, str) or g not in gold_ids or p not in prediction_ids
                    or g in matched_gold or p in matched_predictions):
                raise ValueError("claim mappings must be one-to-one and reference known IDs")
            matched_gold.add(g)
            matched_predictions.add(p)
        row["cases"] += 1
        row["no_match_cases"] += int(not gold_ids)
        row["correct_no_match"] += int(not gold_ids and not prediction_ids)
        row["true_positive"] += len(matched_gold)
        row["false_positive"] += len(prediction_ids - matched_predictions)
        row["false_negative"] += len(gold_ids - matched_gold)
    def metrics(row: dict[str, int]) -> dict[str, Any]:
        tp, fp, fn = (row[key] for key in ("true_positive", "false_positive", "false_negative"))
        return {**row, "precision": tp / (tp + fp) if tp + fp else None,
                "recall": tp / (tp + fn) if tp + fn else None}
    overall = {key: sum(row[key] for row in totals.values()) for key in
               ("cases", "no_match_cases", "true_positive", "false_positive", "false_negative", "correct_no_match")}
    return {"status": "partial" if unscored else "scored", "unscored_cases": unscored,
            "overall": metrics(overall), "by_language": {key: metrics(row) for key, row in sorted(totals.items())}}


def main() -> int:
    """Read reviewed mappings as JSON from stdin and emit a descriptive score."""
    try:
        cases = json.load(sys.stdin)
        if not isinstance(cases, list) or not all(isinstance(case, Mapping) for case in cases):
            raise ValueError("input must be a list of cases")
        result = score_business_logic_cases(cases)
    except (ValueError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2, separators=(",", ": ")))
    return 0 if result["status"] == "scored" else 1


if __name__ == "__main__":
    raise SystemExit(main())
