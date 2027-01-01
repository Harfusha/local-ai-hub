"""Evaluate saved teacher proposals against separately reviewed holdout labels."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any

from .training_teacher import validate_teacher_proposal

VERSION = "teacher-holdout-v1"


def _digest(value: Any) -> str:
    data = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def reference_sha256(reference: Mapping[str, Any]) -> str:
    """Canonical identity to record when the reference is reviewed."""
    return _digest(dict(reference))


def evaluate_teacher_holdout(
    rows: Sequence[Mapping[str, Any]], *, teacher: Mapping[str, str],
    training_groups: set[str],
) -> dict[str, Any]:
    """Score supplied reviewed references; never grant qualification or expose text.

    Review provenance and training groups are caller-supplied attestations.
    Invalid predictions count as failures. Invalid references or identities
    invalidate the run, including references overlapping training groups.
    """
    if (set(teacher) != {"model", "revision"} or
            any(type(v) is not str or not v.strip() for v in teacher.values())):
        raise ValueError("pinned teacher identity required")
    if not isinstance(training_groups, set) or any(type(g) is not str or not g.strip() for g in training_groups):
        raise ValueError("explicit training groups required")
    if not rows:
        raise ValueError("nonempty reviewed holdout required")
    seen: set[str] = set()
    groups: set[str] = set()
    fingerprints = []
    counts: dict[str, dict[str, int | float]] = {}
    for row in rows:
        if not isinstance(row, Mapping):
            raise ValueError("invalid holdout row")
        reference, prediction, review = row.get("reference"), row.get("prediction"), row.get("review")
        if not all(isinstance(v, Mapping) for v in (reference, prediction, review)):
            raise ValueError("reference, prediction and review required")
        group = review.get("group_id")
        reviewer = review.get("reviewer_id")
        if (review.get("split") != "holdout" or review.get("status") != "human_approved"
                or type(group) is not str or not group.strip() or group in training_groups
                or type(reviewer) is not str or not reviewer.strip()
                or review.get("reference_sha256") != reference_sha256(reference)):
            raise ValueError("independent human-reviewed holdout required")
        example = reference.get("example_id")
        task = reference.get("task")
        if (type(example) is not str or not example or example in seen
                or task not in ("decision", "embedding", "preprocessing")):
            raise ValueError("invalid or duplicate reference")
        if (prediction.get("example_id") != example or prediction.get("task") != task
                or prediction.get("input") != reference.get("input") or prediction.get("teacher") != teacher):
            raise ValueError("prediction identity mismatch")
        source = row.get("source_text")
        if source is not None and type(source) is not str:
            raise ValueError("invalid source text")
        checked = validate_teacher_proposal(reference, source_text=source)
        if not checked.verified:
            raise ValueError("invalid reviewed reference")
        valid = validate_teacher_proposal(prediction, source_text=source).verified
        if valid and task == "embedding":
            exact = all(set(prediction["label"][key]) == set(reference["label"][key])
                        for key in ("positive_ids", "negative_ids"))
        else:
            exact = valid and prediction["label"] == reference["label"]
        metrics = counts.setdefault(task, {"total": 0, "valid": 0, "exact": 0,
                                          "reference_abstentions": 0, "predicted_abstentions": 0})
        metrics["total"] += 1
        metrics["valid"] += int(valid)
        metrics["exact"] += int(exact)
        if task == "decision":
            metrics["reference_abstentions"] += int(reference["label"]["abstain"])
            metrics["predicted_abstentions"] += int(valid and prediction["label"]["abstain"])
        seen.add(example)
        groups.add(group)
        fingerprints.append(_digest(dict(row)))
    for metrics in counts.values():
        metrics["exact_accuracy"] = metrics["exact"] / metrics["total"]
        metrics["valid_rate"] = metrics["valid"] / metrics["total"]
    return {
        "version": VERSION, "teacher": dict(teacher), "qualification": "not_assessed",
        "holdout_sha256": _digest(sorted(fingerprints)), "groups": len(groups),
        "training_groups_sha256": _digest(sorted(training_groups)), "tasks": counts,
        "provenance": "caller_attested_human_review",
    }


def main() -> int:
    """Read an explicit local holdout bundle and print aggregate metrics only."""
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    args = parser.parse_args()
    try:
        with args.bundle.open("rb") as stream:
            data = stream.read(16 * 1024 * 1024 + 1)
        if len(data) > 16 * 1024 * 1024:
            raise ValueError("bundle too large")
        bundle = json.loads(data)
        if (not isinstance(bundle, dict) or set(bundle) != {"teacher", "training_groups", "rows"}
                or not isinstance(bundle["training_groups"], list)
                or any(type(g) is not str for g in bundle["training_groups"])
                or not isinstance(bundle["rows"], list) or not isinstance(bundle["teacher"], dict)):
            raise ValueError("invalid bundle")
        report = evaluate_teacher_holdout(
            bundle["rows"], teacher=bundle["teacher"], training_groups=set(bundle["training_groups"]),
        )
        print(json.dumps(report, ensure_ascii=False, allow_nan=False, sort_keys=True))
    except (OSError, ValueError, TypeError, KeyError):
        # Do not echo source text or file paths from a private bundle.
        parser.exit(2, "Invalid or unreadable holdout bundle.\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
