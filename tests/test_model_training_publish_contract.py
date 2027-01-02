from __future__ import annotations

import json
import hashlib
import sys
from pathlib import Path
from types import ModuleType

import pytest

from tools.model_training import publish_hf
from tools.model_training.artifact_identity import artifact_bundle_sha256, artifact_sha256_map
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


@pytest.mark.parametrize("linked_probe", ["symlink", "junction"])
def test_publisher_rejects_linked_artifact_directory_before_approval(tmp_path, monkeypatch, linked_probe):
    run_dir = tmp_path / "run"
    artifact_dir = run_dir / "adapter"
    artifact_dir.mkdir(parents=True)

    monkeypatch.setattr(Path, "is_symlink", lambda path: linked_probe == "symlink" and path == artifact_dir)
    monkeypatch.setattr(
        Path, "is_junction", lambda path: linked_probe == "junction" and path == artifact_dir, raising=False,
    )

    with pytest.raises(ValueError, match="model artifact directory must not be a symlink or junction"):
        publish_run_to_hf(run_dir, "org/candidate")


def test_qualified_private_publish_stages_only_redacted_allowlisted_files(tmp_path, monkeypatch):
    run_dir = tmp_path / "private-run"
    artifact_dir = run_dir / "adapter"
    artifact_dir.mkdir(parents=True)
    local_base = str(tmp_path / "local-base-model")
    (artifact_dir / "adapter_model.safetensors").write_bytes(b"synthetic weights")
    (artifact_dir / "adapter_config.json").write_text(
        json.dumps({"base_model_name_or_path": local_base}), encoding="utf-8"
    )
    training = {
        "task_type": "embedding",
        "base_model": local_base,
        "resolved_model_revision": "a" * 40,
        "dataset": "private local dataset name",
    }
    training_path = artifact_dir / "training_run.json"
    training_path.write_text(json.dumps(training), encoding="utf-8")
    (artifact_dir / "benchmark-after.json").write_text(
        json.dumps({"prompt": "private benchmark input"}), encoding="utf-8"
    )
    files = artifact_sha256_map(artifact_dir)
    training_sha = hashlib.sha256(training_path.read_bytes()).hexdigest()
    qualification = {
        "schema_version": 2,
        "recommendation": "shadow_candidate",
        "activation": "not_performed",
        "provenance": {
            "training_run_sha256": training_sha,
            "candidate_artifact_bundle_sha256": artifact_bundle_sha256(files),
            "baseline_report_sha256": "c" * 64,
            "candidate_report_sha256": "e" * 64,
            "base_model": local_base,
            "base_revision": "a" * 40,
            "evidence_class": "operator-reviewed-local",
        },
        "dataset": {"sha256": "d" * 64},
        "baseline": {"metrics": {"accuracy": 0.5}},
        "candidate": {
            "metrics": {"accuracy": 0.75},
            "model": {"artifact_sha256": files["adapter_model.safetensors"]},
        },
        "thresholds": {"accuracy_delta_min": 0.1},
        "checks": {"accuracy_delta_min": True},
        "candidate_artifacts": files,
        "candidate_artifact_bundle_sha256": artifact_bundle_sha256(files),
        "training_run_sha256": training_sha,
        "base_model": local_base,
        "base_revision": "a" * 40,
    }
    unsigned = {key: value for key, value in qualification.items() if key != "qualification_id"}
    qualification["qualification_id"] = hashlib.sha256(
        json.dumps(unsigned, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    qualification_path = run_dir / "qualification.json"
    qualification_path.write_text(json.dumps(qualification, ensure_ascii=False) + "\n", encoding="utf-8")
    approval = {
        "schema_version": 1,
        "approved": True,
        "training_run_sha256": training_sha,
        "qualification_sha256": hashlib.sha256(qualification_path.read_bytes()).hexdigest(),
        "qualification_id": qualification["qualification_id"],
        "visibility": "private",
        "repo_id": "org/candidate",
        "base_model": local_base,
        "base_revision": "a" * 40,
        "public_base_model": "org/base-model",
        "license": "Apache-2.0",
        "artifact_sha256": files,
    }
    (run_dir / "publish_approval.json").write_text(json.dumps(approval), encoding="utf-8")

    captured = {}

    class StubHfApi:
        def __init__(self, *, token):
            captured["token"] = token

        def create_repo(self, **kwargs):
            captured["create_repo"] = kwargs

        def upload_folder(self, **kwargs):
            captured["upload"] = kwargs
            captured["files"] = {
                path.name: path.read_bytes() for path in Path(kwargs["folder_path"]).iterdir()
            }
            return "stub-commit"

    hf_module = ModuleType("huggingface_hub")
    hf_module.HfApi = StubHfApi
    monkeypatch.setitem(sys.modules, "huggingface_hub", hf_module)
    monkeypatch.setattr(publish_hf, "resolve_hf_token", lambda token: "stub-token")

    approval_path = run_dir / "publish_approval.json"

    def rebind_qualification(evidence_class):
        qualification["provenance"]["evidence_class"] = evidence_class
        unsigned = {key: value for key, value in qualification.items() if key != "qualification_id"}
        qualification["qualification_id"] = hashlib.sha256(
            json.dumps(unsigned, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        qualification_path.write_text(json.dumps(qualification, ensure_ascii=False) + "\n", encoding="utf-8")
        approval["qualification_sha256"] = hashlib.sha256(qualification_path.read_bytes()).hexdigest()
        approval["qualification_id"] = qualification["qualification_id"]
        approval_path.write_text(json.dumps(approval), encoding="utf-8")

    for evidence_class in ("synthetic-fixture", "unverified"):
        rebind_qualification(evidence_class)
        with pytest.raises(ValueError, match="publication requires operator-reviewed local qualification evidence"):
            publish_run_to_hf(run_dir, "org/candidate")
        assert captured == {}
    rebind_qualification("operator-reviewed-local")
    approval["unreviewed_extra"] = "reject"
    approval_path.write_text(json.dumps(approval), encoding="utf-8")
    with pytest.raises(ValueError, match="fields do not match"):
        publish_run_to_hf(run_dir, "org/candidate", dry_run=True)
    assert captured == {}
    approval.pop("unreviewed_extra")
    approval_path.write_text(json.dumps(approval), encoding="utf-8")

    with pytest.raises(ValueError, match="publication approval visibility must be public"):
        publish_run_to_hf(run_dir, "org/candidate", private=False, dry_run=True)
    assert captured == {}

    original_card = publish_hf.generate_model_card
    original_weights = (artifact_dir / "adapter_model.safetensors").read_bytes()

    def mutate_after_review(*args, **kwargs):
        (artifact_dir / "adapter_model.safetensors").write_bytes(b"changed after approval")
        return original_card(*args, **kwargs)

    monkeypatch.setattr(publish_hf, "generate_model_card", mutate_after_review)
    with pytest.raises(ValueError, match="changed after approval"):
        publish_run_to_hf(run_dir, "org/candidate")
    assert captured == {}
    (artifact_dir / "adapter_model.safetensors").write_bytes(original_weights)
    monkeypatch.setattr(publish_hf, "generate_model_card", original_card)

    result = publish_run_to_hf(run_dir, "org/candidate")

    assert result["success"] is True
    assert captured["create_repo"]["private"] is True
    assert set(captured["files"]) == {
        "adapter_model.safetensors", "adapter_config.json", "README.md", "training_run.public.json",
    }
    public_config = json.loads(captured["files"]["adapter_config.json"])
    assert public_config["base_model_name_or_path"] == "org/base-model"
    public_receipt = captured["files"]["training_run.public.json"].decode("utf-8")
    assert local_base not in public_receipt
    assert "private local dataset name" not in public_receipt
    assert "private benchmark input" not in captured["files"]["README.md"].decode("utf-8")
    assert captured["upload"]["repo_id"] == "org/candidate"
