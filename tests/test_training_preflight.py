import hashlib
import json

import pytest

from test_decision_teacher_training import _synthetic_manifest
import test_shared_training_service
from test_pipeline_nomic_export import fixture_manifest
from tools.model_training.artifact_identity import sha256_file
from tools.model_training.pipeline_nomic_export import write_nomic_run
from tools.model_training.training_preflight import main, preflight


def test_decision_preflight_checks_seal_without_training(tmp_path):
    manifest = _synthetic_manifest(tmp_path)
    path = tmp_path / "decision.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    result = preflight("decision", path, sha256_file(path), role="context_budget")
    assert result["inputs"] == "validated"
    assert all(result["split_counts"][split] > 0 for split in ("train", "dev", "test"))
    assert result["training"] == "not_started"
    assert result["qualification"] == "not_assessed"
    with pytest.raises(ValueError, match="identity mismatch"):
        preflight("decision", path, "0" * 64, role="context_budget")
    with pytest.raises(ValueError):
        preflight("decision", path, sha256_file(path), role="model_route")


@pytest.fixture
def preprocessing_job(tmp_path):
    return test_shared_training_service.job.__wrapped__(tmp_path)


def test_qwen_preflight_checks_grounded_splits_without_queue(preprocessing_job):
    store, manifest, approved, splits = preprocessing_job
    result = preflight("qwen", manifest, sha256_file(manifest), approved=approved, model_store=store)
    assert result["split_counts"] == {"train": 1, "dev": 1, "test": 1}
    assert not (store / "output").exists()
    (splits / "train.jsonl").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="approved train split"):
        preflight("qwen", manifest, sha256_file(manifest), approved=approved, model_store=store)


def test_gemma_preflight_checks_target_and_settings(preprocessing_job):
    store, manifest, approved, _ = preprocessing_job
    config = json.loads(manifest.read_text(encoding="utf-8"))
    config["preprocessing_target"].update(model_family="gemma4-e2b", base_model="google/gemma-4-E2B-it",
                                         deployment_quantization="QAT-Q4_0")
    config["training"].update(rank=8, alpha=16, epochs=1, learning_rate=.001,
                              gradient_accumulation_steps=1, max_length=128, seed=17)
    manifest.write_text(json.dumps(config), encoding="utf-8")
    result = preflight("gemma", manifest, sha256_file(manifest), approved=approved, model_store=store)
    assert result["target"] == "gemma"
    assert not (store / "output").exists()


def test_cli_rejects_bad_pin_without_disclosing_paths(tmp_path, capsys):
    path = tmp_path / "private.json"
    path.write_text("{}", encoding="utf-8")
    assert main(["decision", "--manifest", str(path), "--manifest-sha256",
                 hashlib.sha256(b"wrong").hexdigest(), "--role", "context_budget"]) == 2
    output = capsys.readouterr().out
    assert json.loads(output)["inputs"] == "rejected"
    assert str(tmp_path) not in output


def test_nomic_preflight_rejects_synthetic_as_real_training(tmp_path):
    manifest = fixture_manifest(tmp_path)
    output = tmp_path / "synthetic-export"
    write_nomic_run(manifest, output, base_model_revision="a" * 40, synthetic_fixture=True)
    approved = tmp_path / "synthetic-approved.json"
    approved.write_text(json.dumps(manifest), encoding="utf-8")
    run = output / "run-manifest.json"
    with pytest.raises(ValueError, match="real Nomic training"):
        preflight("nomic", run, sha256_file(run), approved=approved, dataset=output / "triplets.jsonl")
