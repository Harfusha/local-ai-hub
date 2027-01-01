"""Exercise the actual CPU Decision trainer through the shared service."""

import json

import pytest

from tools.model_training.orchestrator_adapters import enqueue_classical_decision
from tools.model_training.shared_training_service import SharedTrainingService
from tools.model_training.synthetic_decision_benchmark import synthetic_manifest


def test_shared_service_trains_and_revalidates_synthetic_decision(tmp_path):
    role = "context_budget"
    manifest = synthetic_manifest(tmp_path, role=role)
    artifact = tmp_path / "decision.json"
    report = tmp_path / "training.json"
    model_store = tmp_path / "model_store"
    model_store.mkdir()
    spec = {"manifest": manifest, "role": role, "artifact_path": artifact,
            "report_path": report, "output_root": tmp_path}
    database = tmp_path / "jobs.sqlite3"
    service = SharedTrainingService(database, admit=lambda _: True, decision_specs=(spec,), model_store=model_store)
    stored_artifact = service.decision_outputs["decision_classical:context_budget"][0]
    enqueue_classical_decision(service.orchestrator, "synthetic", manifest, role=role)
    assert service.run("synthetic")["state"] == "complete"
    receipt = json.loads(report.read_text(encoding="utf-8"))
    assert receipt["qualification"] == "training_only_not_qualified"
    assert receipt["activation"] == "not_performed"
    assert receipt["dataset_manifest_sha256"] == manifest["sha256"]
    restarted = SharedTrainingService(database, admit=lambda _: False, decision_specs=(spec,), model_store=model_store)
    assert restarted.run("synthetic")["reused"] is True
    assert stored_artifact.is_relative_to(model_store)
    assert not artifact.exists()
    stored_artifact.write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="artifact identity changed"):
        restarted.run("synthetic")
