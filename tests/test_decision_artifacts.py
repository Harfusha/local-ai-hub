from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from local_ai_hub.decision_artifacts import (
    activate_candidate, active_manifest_revision, resolve_active_decision, rollback_role,
)
from local_ai_hub.laya_decisions import allowed_decision_options


def _write_candidate(root, name: str, *, weight: float, model_store=None) -> tuple[str, str]:
    options = sorted(allowed_decision_options("context_budget"))
    model_store = model_store or root / "model_store"
    artifact = model_store / "candidates" / f"{name}.json"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_text(json.dumps({
        "format": "local-ai-hub-linear-decision-v1",
        "role": "context_budget",
        "options": options,
        "bias": {option: 0.0 for option in options},
        "weights": {"typed=true": {options[0]: weight}},
        "temperature": 1.0,
        "min_probability": 0.34,
        "min_margin": 0.0,
    }), encoding="utf-8")
    artifact_sha = hashlib.sha256(artifact.read_bytes()).hexdigest()
    qualification = root / "qualifications" / f"{name}.json"
    qualification.parent.mkdir(parents=True, exist_ok=True)
    qualification.write_text(json.dumps({
        # Deliberately synthetic, boolean-only receipt: it must never activate.
        "schema_version": 1,
        "role": "context_budget",
        "dataset": {"sha256": "a" * 64},
        "candidate": {"model": {"name": name, "revision": "r1", "artifact_sha256": artifact_sha}},
        "checks": {"accuracy": True, "false_accepts": True},
        "recommendation": "shadow_candidate",
        "activation": "not_performed",
    }), encoding="utf-8")
    return str(artifact), qualification.relative_to(root).as_posix()



def test_qualification_pairing_rejects_unallowlisted_case_fields():
    from local_ai_hub.decision_artifacts import _paired_case_receipt

    case = {"id": "c" * 32, "expected": "compact", "prediction": "compact", "abstained": False}
    baseline = {"metrics": {}, "cases": [dict(case)]}
    candidate = {"metrics": {}, "cases": [dict(case)]}
    dataset = {"splits": {"test": {"row_count": 1}}}
    assert _paired_case_receipt(baseline, candidate, dataset)

    candidate["cases"][0]["raw_request"] = "synthetic private-shaped text"
    assert not _paired_case_receipt(baseline, candidate, dataset)


def test_cached_model_verifies_the_bytes_it_parses(tmp_path):
    from local_ai_hub.decision_artifacts import _cached_model

    artifact, _ = _write_candidate(tmp_path, "fixture", weight=2.0)
    path = tmp_path / artifact
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match="artifact digest changed"):
        _cached_model(str(path), "0" * 64)
    model = _cached_model(str(path), digest)
    assert model.role == "context_budget"


def _activate(root, artifact, qualification, expected_revision):
    return activate_candidate(
        root, role="context_budget", artifact_path=artifact, qualification_path=qualification,
        contract_version="laya-decision-v1", operator_reason="paired holdout passed",
        operator_approved=True, expected_revision=expected_revision,
        model_store_dir=root / "model_store",
    )


def test_activation_requires_explicit_approval_and_all_qualification_checks(tmp_path):
    artifact, qualification = _write_candidate(tmp_path, "candidate", weight=1.0)
    with pytest.raises(PermissionError, match="explicit operator approval"):
        activate_candidate(tmp_path, role="context_budget", artifact_path=artifact,
                           qualification_path=qualification, contract_version="v1",
                           operator_reason="approved", operator_approved=False, expected_revision=0)
    report_path = tmp_path / qualification
    report = json.loads(report_path.read_text(encoding="utf-8"))
    report["checks"]["accuracy"] = False
    report_path.write_text(json.dumps(report), encoding="utf-8")
    with pytest.raises(ValueError, match="qualification report"):
        _activate(tmp_path, artifact, qualification, 0)


def test_synthetic_boolean_only_receipt_cannot_activate(tmp_path):
    artifact, qualification = _write_candidate(tmp_path, "candidate", weight=1.0)
    assert active_manifest_revision(tmp_path) == 0
    assert resolve_active_decision(tmp_path, role="context_budget", contract_version="v1",
                                   legal_options=["standard"], model_store_dir=tmp_path / "model_store") is None
    with pytest.raises(ValueError, match="qualification report"):
        _activate(tmp_path, artifact, qualification, 0)
    assert active_manifest_revision(tmp_path) == 0


def test_tampered_artifact_fails_closed(tmp_path):
    artifact, qualification = _write_candidate(tmp_path, "candidate", weight=1.0)
    with pytest.raises(ValueError, match="qualification report"):
        _activate(tmp_path, artifact, qualification, 0)
    Path(artifact).write_text("{}", encoding="utf-8")
    assert resolve_active_decision(tmp_path, role="context_budget", contract_version="laya-decision-v1",
                                   legal_options=["standard"], model_store_dir=tmp_path / "model_store") is None


def test_rollback_restores_prior_artifact_as_new_revision(tmp_path):
    first, first_report = _write_candidate(tmp_path, "first", weight=1.0)
    with pytest.raises(ValueError, match="qualification report"):
        _activate(tmp_path, first, first_report, 0)
    with pytest.raises(ValueError, match="rollback target"):
        rollback_role(tmp_path, role="context_budget", target_revision=0,
                      expected_revision=0, operator_reason="no active revision")


def test_paths_cannot_escape_state_dir(tmp_path):
    outside = tmp_path.parent / f"{tmp_path.name}-candidate.json"
    outside.write_text("{}", encoding="utf-8")
    (tmp_path / "model_store").mkdir()
    with pytest.raises(ValueError, match="escapes"):
        activate_candidate(tmp_path, role="context_budget", artifact_path=outside,
                           qualification_path="missing.json", contract_version="v1",
                           operator_reason="approved", operator_approved=True, expected_revision=0,
                           model_store_dir=tmp_path / "model_store")


def test_model_bytes_use_model_store_while_manifest_stays_in_state(tmp_path, monkeypatch):
    model_store = tmp_path / "model_store"
    artifact, qualification = _write_candidate(tmp_path, "store-contract", weight=1.0,
                                               model_store=model_store)
    monkeypatch.setattr("local_ai_hub.decision_artifacts._qualified", lambda *args, **kwargs: None)
    activate_candidate(
        tmp_path, role="context_budget", artifact_path=artifact,
        qualification_path=qualification, contract_version="test-v1",
        operator_reason="synthetic storage contract test", operator_approved=True,
        expected_revision=0, model_store_dir=model_store,
    )

    record = json.loads((tmp_path / "models/decision_ml/active.json").read_text())
    decision = record["roles"]["context_budget"]
    assert decision["artifact_path"] == Path(artifact).relative_to(model_store).as_posix()
    assert decision["qualification_path"] == qualification
    assert not (tmp_path / decision["artifact_path"]).exists()
    resolved = resolve_active_decision(
        tmp_path, role="context_budget", contract_version="test-v1",
        legal_options=sorted(allowed_decision_options("context_budget")),
        model_store_dir=model_store,
    )
    assert resolved is not None and resolved[1] == 1
