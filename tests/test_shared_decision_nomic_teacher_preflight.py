"""Synthetic-only tests for shared Decision and Nomic teacher guards."""

import hashlib
import json

import pytest

from tools.model_training import shared_training_service as service


def decision(source):
    body = {"schema_version": 1, "task_type": "context_budget", "examples": [
        {"sample": {"provenance": {"source": source}}}]}
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return {**body, "sha256": hashlib.sha256(raw).hexdigest()}


def test_decision_requires_review_for_nonfixture_and_binds_job(monkeypatch):
    manifest = decision("authorized-local")
    job = {"manifest_sha256": manifest["sha256"]}
    calls = []
    monkeypatch.setattr(service, "_require_teacher_quality", lambda m, a, **kw: calls.append((m, a, kw)))
    service._decision_teacher_preflight(job, manifest, "context_budget", {"fixture": True})
    assert calls[0][1] is manifest and calls[0][2]["task"] == "decision"
    with pytest.raises(ValueError, match="identity changed"):
        service._decision_teacher_preflight({"manifest_sha256": "bad"}, manifest, "context_budget", None)
    with pytest.raises(ValueError, match="mixed or missing"):
        mixed = decision("synthetic-other")
        service._decision_teacher_preflight({"manifest_sha256": mixed["sha256"]}, mixed, "context_budget", None)


def test_registered_decision_cannot_run_without_review(tmp_path):
    manifest = decision("authorized-local")
    spec = {"manifest": manifest, "role": "context_budget", "artifact_path": tmp_path / "a.json",
            "report_path": tmp_path / "r.json"}
    instance = service.SharedTrainingService(tmp_path / "state.sqlite", admit=lambda _: True,
                                             decision_specs=(spec,), model_store=tmp_path)
    with pytest.raises(ValueError, match="requires pinned"):
        instance.orchestrator._trainers["decision_classical:context_budget"](
            {"manifest_sha256": manifest["sha256"]})
    assert not (tmp_path / "a.json").exists()


def test_nomic_binds_approved_manifest_and_requires_review(tmp_path, monkeypatch):
    from tools.model_training import pipeline_nomic_export

    approved = {"sha256": "a" * 64}
    path = tmp_path / "approved.json"
    path.write_text(json.dumps(approved), encoding="utf-8")
    monkeypatch.setattr(service, "read_pinned_json", lambda *args: {
        "data_class": "operator-reviewed-local", "approved_pipeline_sha256": approved["sha256"]})
    monkeypatch.setattr(pipeline_nomic_export, "validate_nomic_training_approval", lambda *args: path)
    monkeypatch.setattr(service, "validate_pipeline_manifest", lambda *args, **kwargs: None)
    calls = []
    monkeypatch.setattr(service, "_require_teacher_quality", lambda m, a, **kw: calls.append((m, a, kw)))
    service._nomic_teacher_preflight({"recipe": {"run_manifest_path": "fixture",
        "approved_manifest_path": str(path), "teacher_quality": {"fixture": True}}, "manifest_sha256": "fixture"})
    assert calls[0][1] == approved and calls[0][2]["task"] == "embedding"


def test_review_attestation_must_bind_exact_evidence(tmp_path, monkeypatch):
    from test_shared_teacher_preflight import fixture
    from tools.model_training import evaluate_teacher_holdout as evaluator

    manifest, evaluation = fixture(tmp_path)
    monkeypatch.setattr(evaluator, "evaluate_teacher_training_admission", lambda *a, **k: {
        "status": "review_required", "data_class": "operator-reviewed-local", "evaluation": evaluation})
    quality = manifest["training"]["teacher_quality"]
    from pathlib import Path
    review_path = Path(quality["review_path"])
    review = json.loads(review_path.read_text(encoding="utf-8"))
    review["teacher"]["revision"] = "different"
    raw = json.dumps(review).encode()
    review_path.write_bytes(raw)
    quality["review_sha256"] = hashlib.sha256(raw).hexdigest()
    with pytest.raises(ValueError, match="review identity"):
        service._require_teacher_quality(manifest, {"sha256": "fixture-approved"})
