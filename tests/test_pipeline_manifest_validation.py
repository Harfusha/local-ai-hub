import hashlib
import json

import pytest

from local_ai_hub.pipeline_manifest_validation import validate_pipeline_manifest


def seal(manifest):
    manifest.pop("sha256", None)
    raw = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    manifest["sha256"] = hashlib.sha256(raw).hexdigest()
    return manifest


def manifest():
    return seal({"schema_version": 1, "task_type": "preprocessing", "examples": [
        {"record_id": str(i), "group_id": str(i), "split": split, "sample": {"input": {"source": source}}}
        for i, (split, source) in enumerate((
            ("train", "def add(a, b): return a + b"),
            ("dev", "class Garden: flowers = []"),
            ("test", "SELECT id FROM invoices WHERE paid = 0"),
        ))
    ]})


def test_seal_and_group_isolation():
    data = manifest()
    validate_pipeline_manifest(data, task_type="preprocessing")
    data["examples"][1]["group_id"] = "0"
    with pytest.raises(ValueError, match="seal mismatch"):
        validate_pipeline_manifest(data, task_type="preprocessing")
    with pytest.raises(ValueError, match="group leaks"):
        validate_pipeline_manifest(seal(data), task_type="preprocessing")


def test_resealed_near_duplicate_and_duplicate_record_are_rejected():
    data = manifest()
    data["examples"][1]["sample"]["input"]["source"] = "def add(a, b): return a + b "
    # Exact content differs while normalized shingles are identical.
    with pytest.raises(ValueError, match="near-duplicate"):
        validate_pipeline_manifest(seal(data), task_type="preprocessing")
    data = manifest()
    data["examples"][1]["record_id"] = "0"
    with pytest.raises(ValueError, match="duplicate pipeline record"):
        validate_pipeline_manifest(seal(data), task_type="preprocessing")
