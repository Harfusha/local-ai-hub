"""Paired source-grounded preprocessing measurements through a runtime owner."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from local_ai_hub.preprocessing_paired_benchmark import run_paired_preprocessing
from .qualification import validate_splits


def run_preprocessing_holdout(*, splits: dict, **measurement) -> dict:
    """Measure only the pinned test split after checking train/dev isolation."""
    manifest = validate_splits(splits)
    test_cases = []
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
        if split == "test":
            test_cases = rows
    result = run_paired_preprocessing(cases=test_cases, **measurement)
    return {**result, "split_manifest": manifest}
