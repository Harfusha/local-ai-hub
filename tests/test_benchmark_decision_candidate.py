import pytest

from test_decision_teacher_training import _synthetic_manifest
from tools.model_training.benchmark_decision_candidate import benchmark_candidate
from tools.model_training.train_decision_classical import train_manifest, write_artifact
from tools.model_training.train_decision_tfidf import train as train_tfidf


def test_candidate_benchmark_binds_receipt_without_activation(tmp_path):
    manifest = _synthetic_manifest(tmp_path)
    artifact, receipt = train_manifest(manifest, role="context_budget")
    path = tmp_path / "candidate.json"
    write_artifact(path, artifact)
    result = benchmark_candidate(manifest, "context_budget", path, receipt, iterations=10)
    assert result["inference"]["samples"] == 10
    assert result["inference"]["device"] == "cpu"
    assert result["qualification"] == "not_assessed"
    assert result["activation"] == "not_performed"
    assert result["cold_construct_predict_ms"] >= 0
    with pytest.raises(ValueError, match="receipt"):
        benchmark_candidate(manifest, "context_budget", path, {**receipt, "artifact_sha256": "0" * 64})
    with pytest.raises(ValueError, match="iterations"):
        benchmark_candidate(manifest, "context_budget", path, receipt, iterations=True)


def test_text_candidate_benchmark_uses_text_features(tmp_path):
    manifest = _synthetic_manifest(tmp_path, include_text=True)
    artifact, receipt = train_tfidf(manifest, "context_budget")
    path = tmp_path / "text-candidate.json"
    receipt["artifact_sha256"] = write_artifact(path, artifact)
    result = benchmark_candidate(manifest, "context_budget", path, receipt, split="test", iterations=8)
    assert result["inference"]["samples"] == 8
    assert result["split"] == "test"
    assert result["activation"] == "not_performed"
