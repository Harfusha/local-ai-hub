import json

import pytest

from test_decision_teacher_training import _synthetic_manifest
from tools.model_training.bind_classical_qualification import bind
from tools.model_training.prepare_decision_qualification import prepare
from tools.model_training.qualification import _metrics, qualify_candidate
from tools.model_training.train_decision_classical import _canonical, train_manifest


def test_reviewed_labels_reach_paired_qualification(tmp_path):
    manifest = _synthetic_manifest(tmp_path)
    artifact, training = train_manifest(manifest, role="context_budget")
    model_path = tmp_path / "model.json"
    model_path.write_bytes(_canonical(artifact))
    target = prepare(manifest, "context_budget", model_path, model_path, tmp_path / "paired",
                     {"accuracy": 0.0})
    config = json.loads(target.read_text(encoding="utf-8"))
    assert {case["expected"] for case in config["candidate"]["cases"]} == {"compact", "standard", "ABSTAIN"}
    splits = {name: target.parent / filename for name, filename in config["splits"].items()}
    result = qualify_candidate(role=config["role"], splits=splits, baseline_report=config["baseline"],
                               candidate_report=config["candidate"], thresholds=config["thresholds"],
                               contract_version=config["contract_version"], legal_options=config["legal_options"])
    assert result["activation"] == "not_performed"
    training_path = tmp_path / "training.json"
    training_path.write_text(json.dumps(training), encoding="utf-8")
    bound = bind(manifest, training_path, model_path, model_path, target, evidence_class="synthetic-fixture")
    assert bound["activation_eligible"] is False
    assert "abstention_recall" in result["candidate"]["metrics"]



def test_qualification_rejects_unallowlisted_case_fields():
    from tools.model_training.qualification import _validate_report

    report = {
        "model": {"name": "fixture", "revision": "r1", "artifact_sha256": "a" * 64},
        "dataset_sha256": "b" * 64,
        "cases": [{
            "id": "c" * 32, "expected": "compact", "prediction": "compact",
            "raw_request": "synthetic private-shaped text",
        }],
    }
    with pytest.raises(ValueError, match="unsupported fields"):
        _validate_report(report, label="candidate", dataset_sha256="b" * 64)


def test_abstention_is_correct_for_macro_f1_and_measured_separately():
    cases = {
        "a": {"expected": "a", "prediction": "a", "abstained": False},
        "b": {"expected": "ABSTAIN", "prediction": None, "abstained": True},
        "c": {"expected": "ABSTAIN", "prediction": "a", "abstained": False},
    }
    result = _metrics(cases)
    assert result["abstention_recall"] == 0.5
    assert result["false_acceptance_rate"] == 0.5
    assert 0 < result["macro_f1"] < 1
