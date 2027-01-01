import json

import pytest

from test_shared_training_service import job
from tools.model_training.preprocessing_training_inputs import preprocessing_training_pins
from tools.model_training.train import train_from_manifest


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
