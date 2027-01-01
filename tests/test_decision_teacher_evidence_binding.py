"""Synthetic-only tests of reviewed evidence propagation. No teacher or model service."""
import json

import pytest

from tools.model_training import decision_training_admission
from tools.model_training.select_decision_candidate import select
from tools.model_training.synthetic_decision_benchmark import synthetic_manifest
from tools.model_training.teacher_evidence_identity import teacher_evidence_identity
from tools.model_training import train_decision_classical, train_decision_hybrid, train_decision_mlp
from tools.model_training import train_decision_stumps, train_decision_tfidf


def _quality():
    # Fake identity only. Admission is stubbed explicitly in these propagation tests.
    return {"teacher_model": "fixture/teacher", "teacher_revision": "fixture-r1",
            **{name + "_sha256": digit * 64 for name, digit in
               (("gold", "1"), ("policy", "2"), ("evaluation", "3"), ("review", "4"))}}


@pytest.mark.parametrize("trainer", [train_decision_classical.train_manifest, train_decision_tfidf.train,
                                    train_decision_stumps.train, train_decision_mlp.train, train_decision_hybrid.train])
def test_reviewed_identity_propagates_after_admission(tmp_path, monkeypatch, trainer):
    manifest = synthetic_manifest(tmp_path, include_text=True)
    monkeypatch.setattr(decision_training_admission, "decision_training_admission",
                        lambda *args: "operator-reviewed-local")
    _, report = trainer(manifest, role="context_budget", teacher_quality=_quality())
    assert report["data_class"] == "operator-reviewed-local"
    assert report["teacher_evidence_identity"] == teacher_evidence_identity(_quality(), "operator-reviewed-local")
    assert "path" not in json.dumps(report["teacher_evidence_identity"])


def test_selection_rejects_mixed_teacher_evidence(tmp_path, monkeypatch):
    manifest = synthetic_manifest(tmp_path)
    monkeypatch.setattr(decision_training_admission, "decision_training_admission",
                        lambda *args: "operator-reviewed-local")
    artifact, report = train_decision_classical.train_manifest(manifest, role="context_budget", teacher_quality=_quality())
    from tools.model_training.train_decision_classical import write_artifact, write_report
    model_path, first, second = tmp_path / "model.json", tmp_path / "one.json", tmp_path / "two.json"
    write_artifact(model_path, artifact)
    write_report(first, report)
    report["teacher_evidence_identity"]["review_sha256"] = "5" * 64
    write_report(second, report)
    with pytest.raises(ValueError, match="teacher evidence mismatch"):
        select(manifest, "context_budget", [{"artifact": model_path, "training": first},
                                            {"artifact": model_path, "training": second}],
               {"min_macro_f1": 0, "min_coverage": 0, "max_false_accept_rate": 1})


def test_synthetic_identity_remains_unqualified(tmp_path):
    manifest = synthetic_manifest(tmp_path)
    _, report = train_decision_classical.train_manifest(manifest, role="context_budget")
    assert report["data_class"] == "synthetic-fixture"
    assert report["teacher_evidence_identity"] is None
    assert report["activation"] == "not_performed"
