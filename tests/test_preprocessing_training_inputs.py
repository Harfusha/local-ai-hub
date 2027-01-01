import json

import pytest

import test_shared_training_service
from tools.model_training.preprocessing_training_inputs import preprocessing_training_pins
from tools.model_training.train import train_from_manifest

job = test_shared_training_service.job


def test_reviewed_preprocessing_requires_forward_splits(job):
    from test_shared_training_service import _seal
    from tools.model_training.pipeline_export import validate_preprocessing_data_class

    _, _, approved, _ = job
    manifest = json.loads(approved.read_text())
    manifest.pop("sha256")
    for row in manifest["examples"]:
        row["sample"]["provenance"]["source"] = "authorized-local-source"
    with pytest.raises(ValueError, match="forward-available splits"):
        validate_preprocessing_data_class(_seal(manifest), "operator-reviewed-local")

    # Simulate the timestamp contract only; this fixture remains synthetic.
    manifest["split_policy"] = "forward_available_v1"
    for index, row in enumerate(manifest["examples"], start=1):
        row["capture_time"] = index * 10
        row["events"][-1]["created_at"] = index * 10 + 1
    validate_preprocessing_data_class(_seal(manifest), "operator-reviewed-local")


def test_preprocessing_requires_approved_source_before_training(job):
    _, manifest, approved, splits = job
    config = json.loads(manifest.read_text())
    with pytest.raises(ValueError, match="approved manifest path"):
        train_from_manifest(manifest)
    pins = preprocessing_training_pins(config, approved)
    assert set(pins) == {"train", "evaluation"}
    (splits / "train.jsonl").write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="differs from approved train"):
        train_from_manifest(manifest, approved_manifest_path=approved)


def test_repinning_arbitrary_training_files_cannot_bypass_approval(job):
    import hashlib

    _, manifest, approved, splits = job
    (splits / "dev.jsonl").write_text("changed", encoding="utf-8")
    forged = {"manifest": hashlib.sha256(manifest.read_bytes()).hexdigest(),
              "train": "a" * 64, "evaluation": hashlib.sha256((splits / "dev.jsonl").read_bytes()).hexdigest()}
    with pytest.raises(ValueError, match="differs from approved dev"):
        train_from_manifest(manifest, approved_manifest_path=approved, input_pins=forged)
