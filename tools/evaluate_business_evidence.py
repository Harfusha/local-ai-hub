"""Evaluate source evidence against reviewed line-range labels. No model calls.

Manifest schema: business_evidence_labels.v1, files: [{path, sha256,
positive: [[start, end]], negative: [[start, end]], complete: bool}].
Only complete files treat unlabelled observations as negatives.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from local_ai_hub.source_business_guards import BUSINESS_SOURCE_MAX_BYTES, BUSINESS_SOURCE_SUFFIXES, source_business_rule_evidence


def _ranges(value: Any, lines: int) -> set[tuple[int, int]]:
    if not isinstance(value, list):
        raise ValueError("label ranges must be lists")
    result = set()
    for pair in value:
        if (not isinstance(pair, list) or len(pair) != 2 or any(type(n) is not int for n in pair)
                or not 1 <= pair[0] <= pair[1] <= lines):
            raise ValueError("invalid label range")
        result.add(tuple(pair))
    return result


def evaluate(root: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    root = root.resolve(strict=True)
    files = manifest.get("files")
    if manifest.get("schema") != "business_evidence_labels.v1" or not isinstance(files, list) or not 1 <= len(files) <= 1000:
        raise ValueError("invalid label manifest")
    totals = dict(true_positive=0, false_positive=0, false_negative=0, unadjudicated=0)
    seen: set[Path] = set()
    unavailable = []
    labels_complete = True
    evaluated_files = 0
    for entry in files:
        if not isinstance(entry, dict) or type(entry.get("complete")) is not bool:
            raise ValueError("each file requires an explicit completeness decision")
        labels_complete = labels_complete and entry["complete"]
        relative = entry.get("path")
        if not isinstance(relative, str) or not relative or Path(relative).is_absolute():
            raise ValueError("invalid source path")
        source = (root / relative).resolve(strict=True)
        if not source.is_relative_to(root) or source in seen or not source.is_file():
            raise ValueError("duplicate or out-of-root source")
        seen.add(source)
        if source.stat().st_size > 8_388_608:
            raise ValueError("source exceeds evidence limit")
        with source.open("rb") as stream:
            data = stream.read(8_388_609)
        if len(data) > 8_388_608:
            raise ValueError("source exceeds evidence limit")
        digest = hashlib.sha256(data).hexdigest()
        if entry.get("sha256") != digest:
            raise ValueError("source digest differs from reviewed labels")
        lines = len(data.splitlines())
        positive = _ranges(entry.get("positive"), lines)
        negative = _ranges(entry.get("negative"), lines)
        if positive & negative:
            raise ValueError("contradictory labels")
        if source.suffix.lower() not in BUSINESS_SOURCE_SUFFIXES:
            unavailable.append({"path": relative, "error_class": "UnsupportedSourceType"})
            continue
        try:
            observations = source_business_rule_evidence(source, digest, strict=True, observation_limit=None)
        except Exception as exc:
            unavailable.append({"path": relative, "error_class": type(exc).__name__})
            continue
        with source.open("rb") as stream:
            verified = stream.read(BUSINESS_SOURCE_MAX_BYTES + 1)
        if len(verified) > BUSINESS_SOURCE_MAX_BYTES or hashlib.sha256(verified).hexdigest() != digest:
            raise ValueError("source changed during evaluation")
        evaluated_files += 1
        predicted = {(item["line_start"], item.get("line_end", item["line_start"] + len(item["quote"].splitlines()) - 1))
                     for item in observations}
        totals["true_positive"] += len(predicted & positive)
        totals["false_negative"] += len(positive - predicted)
        remaining = predicted - positive
        totals["false_positive"] += len(remaining if entry["complete"] else remaining & negative)
        if not entry["complete"]:
            totals["unadjudicated"] += len(remaining - negative)
    tp, fp, fn = (totals[k] for k in ("true_positive", "false_positive", "false_negative"))
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    return {"schema": "business_evidence_evaluation.v1", **totals,
            "evaluated_file_count": evaluated_files,
            "evaluated_file_metrics": {"precision_adjudicated": precision, "recall_observed": recall},
            "precision_adjudicated": precision if not unavailable else None,
            "recall_observed": recall if not unavailable else None,
            "labels_complete": labels_complete,
            "complete": labels_complete and not unavailable and totals["unadjudicated"] == 0,
            "unavailable_files": unavailable}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    if args.manifest.stat().st_size > 1_048_576:
        parser.error("manifest exceeds 1 MiB")
    result = evaluate(args.root, json.loads(args.manifest.read_text(encoding="utf-8")))
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
