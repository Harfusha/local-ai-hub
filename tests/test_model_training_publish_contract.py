from __future__ import annotations

import json

import pytest

from tools.model_training.artifact_identity import artifact_sha256_map
from tools.model_training.publish_hf import publish_run_to_hf


def test_distribution_artifact_allowlist_excludes_receipts_and_reports(tmp_path):
    artifact_dir = tmp_path / "adapter"
    artifact_dir.mkdir()
    (artifact_dir / "adapter_model.safetensors").write_bytes(b"synthetic weights")
    (artifact_dir / "adapter_config.json").write_text("{}", encoding="utf-8")
    (artifact_dir / "training_run.json").write_text(
        json.dumps({"local_path": str(tmp_path), "dataset": "private"}), encoding="utf-8"
    )
    (artifact_dir / "benchmark-after.json").write_text(
        json.dumps({"local_path": str(tmp_path), "cases": ["private input"]}), encoding="utf-8"
    )
    (artifact_dir / "README.private.txt").write_text(str(tmp_path), encoding="utf-8")

    files = artifact_sha256_map(artifact_dir)

    assert set(files) == {"adapter_model.safetensors", "adapter_config.json"}


def test_publisher_defaults_to_private_and_requires_operator_approval_before_upload(tmp_path):
    run_dir = tmp_path / "run"
    artifact_dir = run_dir / "adapter"
    artifact_dir.mkdir(parents=True)
    (artifact_dir / "adapter_model.safetensors").write_bytes(b"synthetic weights")
    (artifact_dir / "training_run.json").write_text(
        json.dumps({
            "task_type": "embedding",
            "base_model": "org/base-model",
            "resolved_model_revision": "a" * 40,
        }),
        encoding="utf-8",
    )

    assert publish_run_to_hf.__kwdefaults__["private"] is True
    with pytest.raises(ValueError, match="operator-authored publish_approval.json"):
        publish_run_to_hf(run_dir, "org/candidate")
