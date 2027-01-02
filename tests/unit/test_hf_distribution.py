"""Unit tests for automated Hugging Face publishing and download pipeline."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch
import hashlib

import pytest

from tools.download_hf_model import download_model, update_config_file
from tools.model_training.publish_hf import (
    FORBIDDEN_UPLOAD_PATTERNS,
    generate_model_card,
    publish_matrix_to_hf,
    publish_run_to_hf,
    resolve_hf_token,
    PUBLISH_ARTIFACT_ALLOWLIST,
)
from tools.model_training.artifact_identity import artifact_sha256_map
from tools.model_training.qualification import (
    bind_artifact_identity,
    main as qualification_main,
    validate_splits,
)


def test_model_card_requires_exact_training_task_identity(tmp_path: Path) -> None:
    (tmp_path / "training_run.json").write_text(
        json.dumps({"task_type": "", "base_model": "org/base"}), encoding="utf-8"
    )

    with pytest.raises(ValueError, match="model card needs exact task_type"):
        generate_model_card(tmp_path, "org/candidate", license_id="MIT", base_model_id="org/base")


@pytest.mark.parametrize(
    ("is_laya", "task_type"),
    [(True, "embedding"), (False, "decision_model")],
)
def test_model_card_rejects_retired_neural_decision_identity(
    tmp_path: Path, is_laya: bool, task_type: str,
) -> None:
    (tmp_path / "training_run.json").write_text(
        json.dumps({"task_type": task_type, "base_model": "org/base"}), encoding="utf-8"
    )

    with pytest.raises(ValueError, match="retired neural Decision"):
        generate_model_card(
            tmp_path, "org/candidate", is_laya=is_laya,
            license_id="MIT", base_model_id="org/base",
        )


def _write_publish_approval(
    run_dir: Path, artifact_dir: Path, *, repo_id: str = "myuser/my-model", private: bool = True,
    task_type: str = "preprocessing_sft",
    evidence_class: str = "unverified",
) -> None:
    revision = "a" * 40
    (artifact_dir / "training_run.json").write_text(json.dumps({
        "schema": "local-ai-hub-finetune-run-v1",
        "name": "fixture-run",
        "task_type": task_type,
        "base_model": "Qwen/Qwen3.5-4B",
        "resolved_model_revision": revision,
        "adapter_path": str(artifact_dir.resolve()),
        "train_file": "C:/private/train.jsonl",
        "train_sha256": "b" * 64,
        "evaluation_sha256": "c" * 64,
        "runtime": {"model_path": "C:/private/models/base", "device": "cuda"},
        "gpu": "C:/private/machine-details.txt",
    }), encoding="utf-8")
    training_run_sha256 = hashlib.sha256((artifact_dir / "training_run.json").read_bytes()).hexdigest()
    artifact_sha256 = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in artifact_dir.iterdir()
        if path.is_file() and path.name in PUBLISH_ARTIFACT_ALLOWLIST
    }
    qualification = bind_artifact_identity({
        "schema_version": 2,
        "recommendation": "shadow_candidate",
        "activation": "not_performed",
        "candidate_artifacts": artifact_sha256,
        "dataset": {"sha256": "d" * 64},
        "thresholds": {"accuracy": 0.8},
        "checks": {"accuracy": True},
        "provenance": {
            "baseline_report_sha256": "e" * 64,
            "candidate_report_sha256": "f" * 64,
        },
        "baseline": {"metrics": {"accuracy": 0.5}},
        "candidate": {"model": {
            "name": "fixture-candidate",
            "revision": "candidate-rev-1",
            "artifact_sha256": artifact_sha256["adapter_model.safetensors"],
        }, "metrics": {"accuracy": 0.9}},
    }, artifact_dir, artifact_dir / "training_run.json", evidence_class=evidence_class)
    qualification_path = run_dir / "qualification.json"
    qualification_path.write_text(json.dumps(qualification, sort_keys=True), encoding="utf-8")
    (run_dir / "publish_approval.json").write_text(json.dumps({
        "schema_version": 1,
        "approved": True,
        "qualification_id": qualification["qualification_id"],
        "qualification_sha256": hashlib.sha256(qualification_path.read_bytes()).hexdigest(),
        "repo_id": repo_id,
        "visibility": "private" if private else "public",
        "base_model": "Qwen/Qwen3.5-4B",
        "public_base_model": "Qwen/Qwen3.5-4B",
        "base_revision": revision,
        "license": "Apache-2.0",
        "training_run_sha256": training_run_sha256,
        "artifact_sha256": artifact_sha256,
    }), encoding="utf-8")


def test_resolve_hf_token_explicit() -> None:
    assert resolve_hf_token("hf_test123") == "hf_test123"


def test_resolve_hf_token_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HF_TOKEN", "hf_env_token_456")
    assert resolve_hf_token() == "hf_env_token_456"


def test_resolve_hf_token_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.delenv("HUGGING_FACE_HUB_TOKEN", raising=False)
    with patch("huggingface_hub.get_token", return_value=None):
        with pytest.raises(RuntimeError, match="Hugging Face token not found"):
            resolve_hf_token()


def test_generate_model_card_for_lora(tmp_path: Path) -> None:
    run_dir = tmp_path / "qwen-run"
    run_dir.mkdir()
    adapter_dir = run_dir / "adapter"
    adapter_dir.mkdir()

    training_run = {
        "base_model": "Qwen/Qwen2.5-Coder-1.5B-Instruct",
        "task_type": "embedding",
        "epochs": 3,
        "quantization": "4bit",
        "gpu": "NVIDIA GeForce RTX 5070 Ti",
        "elapsed_seconds": 120.5,
    }
    (adapter_dir / "training_run.json").write_text(json.dumps(training_run), encoding="utf-8")

    before = {"summary": {"base": {"schema_pass_rate": 0.5, "fact_recall": 0.2}}}
    after = {"summary": {"schema_pass_rate": 1.0, "fact_recall": 0.6}}
    (run_dir / "benchmark-before.json").write_text(json.dumps(before), encoding="utf-8")
    (run_dir / "benchmark-after.json").write_text(json.dumps(after), encoding="utf-8")

    card = generate_model_card(run_dir, "testuser/test-qwen-lora", is_laya=False, license_id="MIT")

    assert "license: MIT" in card
    assert "- **License:** MIT" in card
    assert "- **License:** Apache 2.0" not in card
    assert "C:/private/machine-details.txt" not in card
    assert "base_model: Qwen/Qwen2.5-Coder-1.5B-Instruct" in card
    assert "pipeline_tag: text-generation" in card
    assert "schema_pass_rate" in card
    assert "| `schema_pass_rate` | 0.5000 | 1.0000 | +0.5000 |" in card
    assert "python tools/download_hf_model.py --repo testuser/test-qwen-lora" in card
    assert "preprocessing_adapter" not in card


def test_generate_model_card_for_laya(tmp_path: Path) -> None:
    run_dir = tmp_path / "laya-run"
    run_dir.mkdir()
    ckpt_dir = run_dir / "checkpoint"
    ckpt_dir.mkdir()

    training_run = {
        "base_model": "convaiinnovations/laya-multilingual",
        "task_type": "decision_model",
        "epochs": 4,
    }
    (run_dir / "training-run.json").write_text(json.dumps(training_run), encoding="utf-8")

    with pytest.raises(ValueError, match="retired neural Decision"):
        generate_model_card(run_dir, "testuser/laya-decision", is_laya=True, license_id="Apache-2.0")
    assert not (run_dir / "README.md").exists()


def test_publish_run_to_hf_validates_and_uploads(tmp_path: Path) -> None:
    run_dir = tmp_path / "test-model"
    run_dir.mkdir()
    adapter_dir = run_dir / "adapter"
    adapter_dir.mkdir()
    (adapter_dir / "adapter_model.safetensors").write_text("fake weights", encoding="utf-8")
    (adapter_dir / "adapter_config.json").write_text(json.dumps({"base_model_name_or_path": "C:/private/base"}), encoding="utf-8")
    _write_publish_approval(run_dir, adapter_dir, evidence_class="operator-reviewed-local")

    mock_api = MagicMock()
    with patch("huggingface_hub.HfApi", return_value=mock_api):
        res = publish_run_to_hf(run_dir, "myuser/my-model", token="hf_mock_token")

    assert res["success"] is True
    assert res["repo_id"] == "myuser/my-model"
    mock_api.create_repo.assert_called_once_with(repo_id="myuser/my-model", private=True, exist_ok=True, repo_type="model")
    mock_api.upload_folder.assert_called_once()
    _, kwargs = mock_api.upload_folder.call_args
    assert kwargs["ignore_patterns"] == FORBIDDEN_UPLOAD_PATTERNS
    assert kwargs["repo_id"] == "myuser/my-model"


def test_publish_accepts_public_only_with_matching_explicit_approval(tmp_path: Path) -> None:
    run_dir = tmp_path / "approved-public-run"
    artifact_dir = run_dir / "adapter"
    artifact_dir.mkdir(parents=True)
    (artifact_dir / "adapter_model.safetensors").write_text("fake weights", encoding="utf-8")
    (artifact_dir / "adapter_config.json").write_text("{}", encoding="utf-8")
    _write_publish_approval(
        run_dir, artifact_dir, repo_id="myuser/public-model", private=False,
    )

    result = publish_run_to_hf(
        run_dir, "myuser/public-model", private=False, dry_run=True,
    )

    assert result["success"] is True
    assert result["private"] is False
    assert result["dry_run"] is True
    assert result["publish_eligible"] is False


def test_publish_rejects_public_visibility_without_matching_approval(tmp_path: Path) -> None:
    run_dir = tmp_path / "private-approval"
    artifact_dir = run_dir / "adapter"
    artifact_dir.mkdir(parents=True)
    (artifact_dir / "adapter_model.safetensors").write_text("fake weights", encoding="utf-8")
    _write_publish_approval(run_dir, artifact_dir, repo_id="myuser/private-model")

    mock_api = MagicMock()
    with patch("huggingface_hub.HfApi", return_value=mock_api), pytest.raises(
        ValueError, match="publication approval visibility must be public",
    ):
        publish_run_to_hf(
            run_dir, "myuser/private-model", token="hf_mock_token", private=False,
        )

    mock_api.create_repo.assert_not_called()


def test_publish_uses_redacted_allowlisted_temporary_export(tmp_path: Path) -> None:
    run_dir = tmp_path / "private-run"
    run_dir.mkdir()
    adapter_dir = run_dir / "adapter"
    adapter_dir.mkdir()
    (adapter_dir / "adapter_model.safetensors").write_text("fake weights", encoding="utf-8")
    (adapter_dir / "adapter_config.json").write_text(json.dumps({"base_model_name_or_path": "C:/private/base"}), encoding="utf-8")
    (adapter_dir / "private-notes.txt").write_text("must not upload", encoding="utf-8")
    (run_dir / "benchmark-after.json").write_text(json.dumps({"summary": {"accuracy": 1.0}, "private_path": "C:/private/eval.jsonl"}), encoding="utf-8")
    _write_publish_approval(
        run_dir, adapter_dir, repo_id="myuser/private-model", evidence_class="operator-reviewed-local",
    )

    uploaded: dict[str, str] = {}
    uploaded_bytes: dict[str, bytes] = {}
    mock_api = MagicMock()
    def capture_upload(*, folder_path: str, **kwargs: object) -> str:
        for path in Path(folder_path).iterdir():
            if path.is_file():
                uploaded_bytes[path.name] = path.read_bytes()
                uploaded[path.name] = path.read_text(encoding="utf-8", errors="replace") if path.suffix != ".safetensors" else "weights"
        return "stub-commit"
    mock_api.upload_folder.side_effect = capture_upload
    with patch("huggingface_hub.HfApi", return_value=mock_api):
        publish_run_to_hf(run_dir, "myuser/private-model", token="hf_mock_token")

    assert "adapter_model.safetensors" in uploaded
    assert "adapter_config.json" in uploaded
    assert "C:/private/base" not in uploaded["adapter_config.json"]
    assert "private-notes.txt" not in uploaded
    assert "benchmark-after.json" not in uploaded
    public_receipt = json.loads(uploaded["training_run.public.json"])
    assert "C:/private/train.jsonl" not in uploaded["training_run.public.json"]
    assert "adapter_path" not in public_receipt
    assert "train_sha256" in public_receipt
    assert "training_run_sha256" in public_receipt
    assert "runtime" not in public_receipt
    assert "C:/private/models/base" not in uploaded["training_run.public.json"]
    assert public_receipt["candidate_metrics"]["accuracy"] == 0.9
    assert public_receipt["qualified_artifact_sha256"]["adapter_config.json"] != public_receipt["artifact_sha256"]["adapter_config.json"]
    exported_hashes = {
        name: hashlib.sha256(uploaded_bytes[name]).hexdigest()
        for name in public_receipt["artifact_sha256"]
    }
    assert public_receipt["artifact_sha256"] == exported_hashes
    assert "1.0" not in uploaded["README.md"]
    assert "C:/private/eval.jsonl" not in uploaded["README.md"]


def test_publish_rejects_missing_approval_before_hf_call(tmp_path: Path) -> None:
    run_dir = tmp_path / "unapproved-run"
    adapter_dir = run_dir / "adapter"
    adapter_dir.mkdir(parents=True)
    (adapter_dir / "adapter_model.safetensors").write_text("fake weights", encoding="utf-8")
    mock_api = MagicMock()
    with patch("huggingface_hub.HfApi", return_value=mock_api), pytest.raises(ValueError, match="operator-authored publish_approval"):
        publish_run_to_hf(run_dir, "myuser/unapproved", token="hf_mock_token")
    mock_api.create_repo.assert_not_called()


def test_publish_dry_run_validates_export_without_hub_or_token(tmp_path: Path) -> None:
    run_dir = tmp_path / "dry-run"
    adapter_dir = run_dir / "adapter"
    adapter_dir.mkdir(parents=True)
    (adapter_dir / "adapter_model.safetensors").write_text("fake weights", encoding="utf-8")
    (adapter_dir / "adapter_config.json").write_text("{}", encoding="utf-8")
    _write_publish_approval(run_dir, adapter_dir, repo_id="myuser/dry-run")

    with patch("huggingface_hub.HfApi", side_effect=AssertionError("Hub call in dry-run")), patch(
        "tools.model_training.publish_hf.resolve_hf_token", side_effect=AssertionError("token lookup in dry-run")
    ):
        result = publish_run_to_hf(run_dir, "myuser/dry-run", dry_run=True)

    assert result["success"] is True
    assert result["dry_run"] is True
    assert result["private"] is True
    assert "training_run.public.json" in result["files"]


def test_synthetic_qualification_to_private_export_dry_run(tmp_path: Path, capsys) -> None:
    run_dir = tmp_path / "qualified-synthetic-run"
    artifact_dir = run_dir / "adapter"
    artifact_dir.mkdir(parents=True)
    weights = artifact_dir / "adapter_model.safetensors"
    weights.write_bytes(b"synthetic qualified weights")
    (artifact_dir / "adapter_config.json").write_text(json.dumps({
        "base_model_name_or_path": "C:/private/base",
    }), encoding="utf-8")
    training_run = artifact_dir / "training_run.json"
    training_run.write_text(json.dumps({
        "base_model": "Qwen/Qwen3.5-4B",
        "resolved_model_revision": "a" * 40,
        "task_type": "synthetic_role",
        "train_file": "C:/private/train.jsonl",
        "runtime": {"model_path": "C:/private/base"},
    }), encoding="utf-8")
    split_paths = {}
    for split in ("train", "dev", "test"):
        path = tmp_path / f"{split}.jsonl"
        path.write_text(json.dumps({
            "id": "heldout-1" if split == "test" else f"{split}-1",
            "label": "yes",
            "group_id": f"{split}-group",
            "source_sha256": hashlib.sha256(split.encode()).hexdigest(),
        }) + "\n", encoding="utf-8")
        split_paths[split] = path
    dataset_sha256 = validate_splits(split_paths)["sha256"]
    candidate_sha256 = hashlib.sha256(weights.read_bytes()).hexdigest()
    baseline_report = {
        "model": {"name": "baseline", "revision": "baseline-r1", "artifact_sha256": "b" * 64},
        "dataset_sha256": dataset_sha256,
        "cases": [{"id": "heldout-1", "expected": "yes", "prediction": "no", "confidence": 0.6}],
    }
    candidate_report = {
        "model": {"name": "candidate", "revision": "candidate-r1", "artifact_sha256": candidate_sha256},
        "dataset_sha256": dataset_sha256,
        "cases": [{"id": "heldout-1", "expected": "yes", "prediction": "yes", "confidence": 0.9}],
    }
    qualification_input = tmp_path / "qualification-input.json"
    qualification_input.write_text(json.dumps({
        "role": "synthetic_role",
        "splits": {key: value.name for key, value in split_paths.items()},
        "baseline": baseline_report,
        "candidate": candidate_report,
        "thresholds": {"accuracy_delta_min": 1.0, "coverage": 1.0, "false_accepts": 0},
        "candidate_artifact_dir": "qualified-synthetic-run/adapter",
        "training_run": "qualified-synthetic-run/adapter/training_run.json",
    }), encoding="utf-8")
    qualification_path = run_dir / "qualification.json"
    assert qualification_main(["--input", str(qualification_input), "--output", str(qualification_path)]) == 0
    capsys.readouterr()
    qualification = json.loads(qualification_path.read_text(encoding="utf-8"))
    artifact_hashes = artifact_sha256_map(artifact_dir)
    (run_dir / "publish_approval.json").write_text(json.dumps({
        "schema_version": 1,
        "approved": True,
        "qualification_id": qualification["qualification_id"],
        "qualification_sha256": hashlib.sha256(qualification_path.read_bytes()).hexdigest(),
        "training_run_sha256": hashlib.sha256(training_run.read_bytes()).hexdigest(),
        "repo_id": "fixture/synthetic-model",
        "visibility": "private",
        "base_model": "Qwen/Qwen3.5-4B",
        "public_base_model": "Qwen/Qwen3.5-4B",
        "base_revision": "a" * 40,
        "license": "MIT",
        "artifact_sha256": artifact_hashes,
    }), encoding="utf-8")

    with patch("huggingface_hub.HfApi", side_effect=AssertionError("dry-run must not contact Hugging Face")), patch(
        "tools.model_training.publish_hf.resolve_hf_token", side_effect=AssertionError("dry-run must not resolve tokens")
    ):
        result = publish_run_to_hf(run_dir, "fixture/synthetic-model", dry_run=True)

    assert result["success"] is True
    assert result["private"] is True
    assert result["publish_eligible"] is False
    assert result["qualification_id"] == qualification["qualification_id"]
    assert "qualification.json" not in result["files"]
    assert result["files"] == ["README.md", "adapter_config.json", "adapter_model.safetensors", "training_run.public.json"]


def test_publish_rejects_approval_for_different_base_revision(tmp_path: Path) -> None:
    run_dir = tmp_path / "wrong-base"
    adapter_dir = run_dir / "adapter"
    adapter_dir.mkdir(parents=True)
    (adapter_dir / "adapter_model.safetensors").write_text("fake weights", encoding="utf-8")
    _write_publish_approval(run_dir, adapter_dir, repo_id="myuser/wrong-base")
    approval_path = run_dir / "publish_approval.json"
    approval = json.loads(approval_path.read_text(encoding="utf-8"))
    approval["base_revision"] = "d" * 40
    approval_path.write_text(json.dumps(approval), encoding="utf-8")

    with pytest.raises(ValueError, match="base identity"):
        publish_run_to_hf(run_dir, "myuser/wrong-base", dry_run=True)


def test_publish_rejects_approval_for_different_destination_repo(tmp_path: Path) -> None:
    run_dir = tmp_path / "wrong-destination"
    artifact_dir = run_dir / "adapter"
    artifact_dir.mkdir(parents=True)
    (artifact_dir / "adapter_model.safetensors").write_text("fake weights", encoding="utf-8")
    _write_publish_approval(run_dir, artifact_dir, repo_id="myuser/approved-target")

    mock_api = MagicMock()
    with patch("huggingface_hub.HfApi", return_value=mock_api), pytest.raises(ValueError, match="exact destination repository"):
        publish_run_to_hf(run_dir, "myuser/other-target", token="hf_mock_token")
    mock_api.create_repo.assert_not_called()


def test_publish_rejects_approval_for_changed_training_receipt(tmp_path: Path) -> None:
    run_dir = tmp_path / "changed-training"
    adapter_dir = run_dir / "adapter"
    adapter_dir.mkdir(parents=True)
    (adapter_dir / "adapter_model.safetensors").write_text("fake weights", encoding="utf-8")
    _write_publish_approval(run_dir, adapter_dir, repo_id="myuser/changed-training")
    receipt = adapter_dir / "training_run.json"
    value = json.loads(receipt.read_text(encoding="utf-8"))
    value["task_type"] = "changed-after-approval"
    receipt.write_text(json.dumps(value), encoding="utf-8")

    with pytest.raises(ValueError, match="training_run_sha256"):
        publish_run_to_hf(run_dir, "myuser/changed-training", dry_run=True)


def test_publish_rejects_changed_qualification_manifest(tmp_path: Path) -> None:
    run_dir = tmp_path / "changed-qualification"
    artifact_dir = run_dir / "adapter"
    artifact_dir.mkdir(parents=True)
    (artifact_dir / "adapter_model.safetensors").write_text("fake weights", encoding="utf-8")
    _write_publish_approval(run_dir, artifact_dir, repo_id="myuser/changed-qualification")
    qualification_path = run_dir / "qualification.json"
    qualification = json.loads(qualification_path.read_text(encoding="utf-8"))
    qualification["recommendation"] = "retain_baseline"
    qualification_path.write_text(json.dumps(qualification), encoding="utf-8")

    with pytest.raises(ValueError, match="qualification_sha256"):
        publish_run_to_hf(run_dir, "myuser/changed-qualification", dry_run=True)


def test_model_training_cli_defaults_all_hf_publishing_to_private(monkeypatch, tmp_path: Path) -> None:
    import sys

    from tools.model_training import cli

    calls = []
    monkeypatch.setattr(cli, "run_matrix", lambda *_args, **kwargs: calls.append(("matrix", kwargs)) or [])
    monkeypatch.setattr(cli, "publish_run_to_hf", lambda *_args, **kwargs: calls.append(("publish", kwargs)) or {"success": True})
    monkeypatch.setattr(sys, "argv", [
        "model-training", "run-matrix", "--manifest", str(tmp_path / "matrix.json"), "--publish-hf", "owner",
    ])
    assert cli.main() == 0
    assert calls[-1][0] == "matrix"
    assert calls[-1][1]["private"] is True

    monkeypatch.setattr(sys, "argv", [
        "model-training", "publish", "--run-dir", str(tmp_path / "run"), "--repo-id", "owner/model",
    ])
    assert cli.main() == 0
    assert calls[-1][0] == "publish"
    assert calls[-1][1]["private"] is True


def test_model_training_cli_requires_public_as_explicit_visibility_choice(monkeypatch, tmp_path: Path) -> None:
    import sys

    from tools.model_training import cli

    calls = []
    monkeypatch.setattr(cli, "publish_run_to_hf", lambda *_args, **kwargs: calls.append(kwargs) or {"success": True})
    monkeypatch.setattr(sys, "argv", [
        "model-training", "publish", "--run-dir", str(tmp_path / "run"), "--repo-id", "owner/model", "--public",
    ])
    assert cli.main() == 0
    assert calls[0]["private"] is False


def test_model_training_cli_dry_run_passes_without_external_publish(monkeypatch, tmp_path: Path) -> None:
    import sys

    from tools.model_training import cli

    calls = []
    monkeypatch.setattr(cli, "publish_run_to_hf", lambda *args, **kwargs: calls.append(kwargs) or {
        "success": True, "dry_run": kwargs["dry_run"],
    })
    monkeypatch.setattr(sys, "argv", [
        "model-training", "publish", "--run-dir", str(tmp_path / "run"),
        "--repo-id", "owner/model", "--dry-run",
    ])

    assert cli.main() == 0
    assert calls == [{"token": None, "private": True, "dry_run": True}]


def test_run_matrix_auto_publish_defaults_to_private_without_training(monkeypatch) -> None:
    from tools.model_training import laya_backend, publish_hf, run_matrix as run_matrix_module

    calls = []
    monkeypatch.setattr(run_matrix_module, "load_matrix_manifest", lambda _path: {"backend": "laya"})
    monkeypatch.setattr(laya_backend, "run_laya_matrix", lambda *_args, **_kwargs: [{
        "model": "synthetic-model", "run_dir": "synthetic-run",
    }])
    monkeypatch.setattr(publish_hf, "publish_run_to_hf", lambda *args, **kwargs: calls.append((args, kwargs)) or {
        "private": kwargs["private"], "artifact_dir": "synthetic-run/checkpoint",
    })

    result = run_matrix_module.run_matrix("synthetic-manifest.json", publish_hf="owner")

    assert calls[0][1]["private"] is True
    assert result[0]["published_hf"]["private"] is True


def test_publish_matrix_to_hf(tmp_path: Path) -> None:
    matrix_dir = tmp_path / "matrix"
    matrix_dir.mkdir()
    m1 = matrix_dir / "qwen-0.5b"
    m1.mkdir()
    (m1 / "adapter").mkdir()
    (m1 / "adapter" / "adapter_model.safetensors").write_text("fake 0.5b", encoding="utf-8")
    _write_publish_approval(
        m1, m1 / "adapter", repo_id="myuser/qwen-0.5b", evidence_class="operator-reviewed-local",
    )

    m2 = matrix_dir / "qwen-1.5b"
    m2.mkdir()
    (m2 / "adapter").mkdir()
    (m2 / "adapter" / "adapter_model.safetensors").write_text("fake 1.5b", encoding="utf-8")
    _write_publish_approval(
        m2, m2 / "adapter", repo_id="myuser/qwen-1.5b", evidence_class="operator-reviewed-local",
    )

    mock_api = MagicMock()
    with patch("huggingface_hub.HfApi", return_value=mock_api):
        results = publish_matrix_to_hf(matrix_dir, "myuser", token="hf_mock_token")

    assert len(results) == 2
    repo_ids = {r["repo_id"] for r in results}
    assert "myuser/qwen-0.5b" in repo_ids
    assert "myuser/qwen-1.5b" in repo_ids


def test_download_model_and_update_config(tmp_path: Path) -> None:
    mock_api = MagicMock()
    mock_info = MagicMock()
    mock_info.sha = "1234567890abcdef"
    mock_api.repo_info.return_value = mock_info

    def fake_snapshot_download(repo_id, local_dir, **kwargs):
        dest = Path(local_dir)
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "adapter_config.json").write_text("{}", encoding="utf-8")
        (dest / "adapter_model.safetensors").write_text("weights", encoding="utf-8")
        return str(dest)

    with patch("huggingface_hub.HfApi", return_value=mock_api):
        with patch("huggingface_hub.snapshot_download", side_effect=fake_snapshot_download):
            dest_dir = tmp_path / "models" / "downloaded-model"
            res = download_model("myuser/my-lora", destination=dest_dir, token="hf_mock")

    assert res["success"] is True
    assert res["model_type"] == "lora"
    assert res["commit_sha"] == "1234567890abcdef"

    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text("[server]\nport = 11435\n", encoding="utf-8")
    original = cfg_file.read_bytes()
    assert update_config_file(cfg_file, res) is False
    assert cfg_file.read_bytes() == original
    assert not (tmp_path / "new-config.toml").exists()
    assert update_config_file(tmp_path / "new-config.toml", res) is False
    assert not (tmp_path / "new-config.toml").exists()


def test_retired_preprocessing_adapter_cannot_be_published(tmp_path: Path) -> None:
    adapter = tmp_path / "adapter"
    adapter.mkdir()
    (adapter / "adapter_model.safetensors").write_bytes(b"mock weights")
    (adapter / "training_run.json").write_text(json.dumps({"task_type": "preprocess_card"}), encoding="utf-8")
    with patch("huggingface_hub.HfApi") as api:
        with pytest.raises(ValueError, match="retired preprocessing"):
            publish_run_to_hf(tmp_path, "myuser/retired", token="mock")
        api.assert_not_called()
    assert not (adapter / "README.md").exists()


@pytest.mark.parametrize(("model_type", "gguf_files", "expected"), [
    ("laya", [], "checkpoint_path ="),
    ("gguf", ["model.gguf"], "local_model_path ="),
    ("standard", [], "downloaded_model_path ="),
])
def test_supported_explicit_download_config_routes_remain(tmp_path: Path, model_type: str, gguf_files: list[str], expected: str) -> None:
    target = tmp_path / "config.toml"
    target.write_text("[server]\nport = 11435\n", encoding="utf-8")
    assert update_config_file(target, {"model_type": model_type, "local_path": str(tmp_path / "model"), "gguf_files": gguf_files}) is True
    assert expected in target.read_text(encoding="utf-8")
    assert "preprocessing_adapter" not in target.read_text(encoding="utf-8")


def test_publish_rejects_unrecognized_absolute_path_in_allowlisted_sidecar(tmp_path: Path) -> None:
    run_dir = tmp_path / "private-sidecar-path"
    adapter_dir = run_dir / "adapter"
    adapter_dir.mkdir(parents=True)
    (adapter_dir / "adapter_model.safetensors").write_text("synthetic fixture bytes", encoding="utf-8")
    (adapter_dir / "adapter_config.json").write_text(json.dumps({
        "base_model_name_or_path": "C:/private/base",
        "cache_dir": "C:/private/cache/weights",
    }), encoding="utf-8")
    _write_publish_approval(run_dir, adapter_dir, repo_id="fixture/private-sidecar-path")

    with pytest.raises(ValueError, match="private local path remains in staged export"):
        publish_run_to_hf(run_dir, "fixture/private-sidecar-path", dry_run=True)


@pytest.mark.parametrize(("artifact_name", "task_type"), [
    ("adapter", "decision_model"),
    ("checkpoint", "synthetic_role"),
])
def test_retired_neural_decision_artifact_cannot_be_published(
    tmp_path: Path, artifact_name: str, task_type: str,
) -> None:
    run_dir = tmp_path / f"retired-neural-decision-{artifact_name}"
    artifact_dir = run_dir / artifact_name
    artifact_dir.mkdir(parents=True)
    (artifact_dir / "adapter_model.safetensors").write_bytes(b"synthetic-only fixture")
    _write_publish_approval(
        run_dir, artifact_dir, repo_id=f"fixture/retired-neural-decision-{artifact_name}", task_type=task_type,
    )

    with patch("huggingface_hub.HfApi") as api:
        with pytest.raises(ValueError, match="retired neural Decision"):
            publish_run_to_hf(run_dir, f"fixture/retired-neural-decision-{artifact_name}", dry_run=True)
        api.assert_not_called()
    assert not (run_dir / "README.md").exists()


def test_publish_rejects_symlinked_operator_approval(tmp_path: Path) -> None:
    run_dir = tmp_path / "symlinked-approval"
    artifact_dir = run_dir / "adapter"
    artifact_dir.mkdir(parents=True)
    (artifact_dir / "adapter_model.safetensors").write_bytes(b"synthetic-only fixture")
    _write_publish_approval(run_dir, artifact_dir, repo_id="fixture/symlinked-approval")
    is_symlink = Path.is_symlink

    def approval_is_symlink(path: Path) -> bool:
        return path.name == "publish_approval.json" or is_symlink(path)

    with patch.object(Path, "is_symlink", approval_is_symlink):
        with pytest.raises(ValueError, match="regular local files"):
            publish_run_to_hf(run_dir, "fixture/symlinked-approval", dry_run=True)


def test_publish_blocks_unreviewed_evidence_before_token_lookup(tmp_path: Path) -> None:
    run_dir = tmp_path / "unreviewed-evidence"
    artifact_dir = run_dir / "adapter"
    artifact_dir.mkdir(parents=True)
    (artifact_dir / "adapter_model.safetensors").write_bytes(b"synthetic-only fixture")
    _write_publish_approval(run_dir, artifact_dir, repo_id="fixture/unreviewed-evidence")

    with patch(
        "tools.model_training.publish_hf.resolve_hf_token",
        side_effect=AssertionError("unreviewed evidence must be rejected before token lookup"),
    ), patch("huggingface_hub.HfApi", side_effect=AssertionError("unreviewed evidence must not reach Hub")):
        with pytest.raises(ValueError, match="publication requires operator-reviewed local qualification evidence"):
            publish_run_to_hf(run_dir, "fixture/unreviewed-evidence")
