import hashlib
import json

import pytest

from test_decision_teacher_training import _synthetic_manifest
from tools.model_training import selected_decision_adapter as adapter
from tools.model_training.shared_training_service import SharedTrainingService


def test_selected_job_survives_restart_and_reuses_verified_output(tmp_path, monkeypatch):
    manifest = _synthetic_manifest(tmp_path)
    root = tmp_path / "models"
    root.mkdir()
    settings = {"role": "context_budget", "output_root": root, "output_dir": root / "candidate",
                "limits": {"min_macro_f1": 0, "min_coverage": 0, "max_false_accept_rate": 1}}
    spec = {"manifest": manifest, **settings}
    state = tmp_path / "jobs.sqlite"
    service = SharedTrainingService(state, admit=lambda _: True, decision_selection_specs=(spec,))
    adapter.enqueue_selected_decision(service.orchestrator, "first", **spec)
    result = service.run("first")
    assert result["qualified"] is False and result["activated"] is False
    artifact = settings["output_dir"] / "decision.json"
    report = json.loads((settings["output_dir"] / "training.json").read_bytes())
    assert report["artifact_sha256"] == hashlib.sha256(artifact.read_bytes()).hexdigest()

    def no_retraining(*args, **kwargs):
        raise AssertionError("verified output should be reused")

    monkeypatch.setattr(adapter, "train_selected", no_retraining)
    restarted = SharedTrainingService(state, admit=lambda _: True, decision_selection_specs=(spec,))
    adapter.enqueue_selected_decision(restarted.orchestrator, "retry", **spec)
    assert restarted.run("retry")["artifact_sha256"] == result["artifact_sha256"]
    artifact.write_bytes(b"{}")
    adapter.enqueue_selected_decision(restarted.orchestrator, "tampered", **spec)
    with pytest.raises(ValueError, match="identity mismatch"):
        restarted.run("tampered")


def test_selection_policy_is_bound_to_job(tmp_path):
    manifest = _synthetic_manifest(tmp_path)
    root = tmp_path / "models"
    root.mkdir()
    settings = {"role": "context_budget", "output_root": root, "output_dir": root / "candidate",
                "limits": {"min_macro_f1": 0, "min_coverage": 0, "max_false_accept_rate": 1}}
    service = SharedTrainingService(tmp_path / "jobs.sqlite", admit=lambda _: True,
                                    decision_selection_specs=({"manifest": manifest, **settings},))
    changed = {**settings, "seed": 99}
    adapter.enqueue_selected_decision(service.orchestrator, "changed", manifest=manifest, **changed)
    with pytest.raises(ValueError, match="identity changed"):
        service.run("changed")
    assert not settings["output_dir"].exists()
