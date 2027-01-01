"""Paired source-grounded preprocessing measurements through a runtime owner."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from local_ai_hub.preprocessing_paired_benchmark import run_paired_preprocessing
from local_ai_hub.pipeline_manifest_validation import validate_pipeline_manifest
from .qualification import validate_splits


def run_preprocessing_holdout(*, splits: dict, **measurement) -> dict:
    """Measure only the pinned test split after checking train/dev isolation."""
    manifest = validate_splits(splits)
    test_cases = []
    examples = []
    for split in ("train", "dev", "test"):
        raw = Path(splits[split]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != manifest["splits"][split]["sha256"]:
            raise ValueError("split changed during qualification")
        rows = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
        for row in rows:
            source = row.get("source")
            if (type(source) is not str or not source or row.get("source_sha256") !=
                    hashlib.sha256(source.encode("utf-8")).hexdigest()):
                raise ValueError("split source identity mismatch")
            examples.append({"record_id": row["id"], "group_id": row["group_id"], "split": split,
                             "sample": {"input": {"source": source}}})
        if split == "test":
            test_cases = rows
    # Reuse the bounded cross-split source checks used by pipeline exports.
    # This source-only projection carries no approval or qualification authority.
    projection = {"schema_version": 1, "task_type": "preprocessing", "examples": examples}
    canonical = json.dumps(projection, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    projection["sha256"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    validate_pipeline_manifest(projection, task_type="preprocessing")
    result = run_paired_preprocessing(cases=test_cases, **measurement)
    return {**result, "split_manifest": manifest}
