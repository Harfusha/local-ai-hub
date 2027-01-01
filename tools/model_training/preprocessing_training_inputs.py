"""Verify the exact approved source of preprocessing training files."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Mapping

from local_ai_hub.pipeline_manifest_validation import validate_pipeline_manifest
from .artifact_identity import read_pinned_json, sha256_file
from .pipeline_export import export_preprocessing_sft_rows, validate_preprocessing_data_class


def preprocessing_training_pins(config: Mapping, approved_path: Path | str | None) -> dict[str, str]:
    if approved_path is None:
        raise ValueError("preprocessing training requires an approved manifest path")
    approved = read_pinned_json(Path(approved_path), config.get("approved_manifest_sha256", ""))
    validate_pipeline_manifest(approved, task_type="preprocessing")
    training = config.get("training") or {}
    if not isinstance(training, Mapping):
        raise ValueError("preprocessing training settings must be an object")
    data_class = training.get("data_class", config.get("data_class"))
    if ("data_class" in config and config["data_class"] != data_class):
        raise ValueError("conflicting preprocessing data classes")
    validate_preprocessing_data_class(approved, data_class)
    rows = export_preprocessing_sft_rows(approved)
    pins = {}
    for key, split, field in (("train", "train", "train_file"), ("evaluation", "dev", "evaluation_file")):
        raw = "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows[split])
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        if sha256_file(Path(config[field])) != digest:
            raise ValueError(f"{field} differs from approved {split} split")
        pins[key] = digest
    return pins
