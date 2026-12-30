from __future__ import annotations

import hashlib
import json

import pytest

from local_ai_hub.decision_artifacts import (
    activate_candidate, active_manifest_revision, resolve_active_decision, rollback_role,
)
from local_ai_hub.laya_decisions import allowed_decision_options


def _write_candidate(root, name: str, *, weight: float) -> tuple[str, str]:
    options = sorted(allowed_decision_options("context_budget"))
    artifact = root / "candidates" / f"{name}.json"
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
        "schema_version": 1,
        "role": "context_budget",
        "dataset": {"sha256": "a" * 64},
        "candidate": {"model": {"name": name, "revision": "r1", "artifact_sha256": artifact_sha}},
        "checks": {"accuracy": True, "false_accepts": True},
        "recommendation": "shadow_candidate",
        "activation": "not_performed",
    }), encoding="utf-8")
    return artifact.relative_to(root).as_posix(), qualification.relative_to(root).as_posix()


def _activate(root, artifact, qualification, expected_revision):
    return activate_candidate(
        root, role="context_budget", artifact_path=artifact, qualification_path=qualification,
        contract_version="laya-decision-v1", operator_reason="paired holdout passed",
        operator_approved=True, expected_revision=expected_revision,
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


def test_activation_resolves_only_pinned_role_and_allows_legal_subset(tmp_path):
    artifact, qualification = _write_candidate(tmp_path, "candidate", weight=1.0)
    assert active_manifest_revision(tmp_path) == 0
    assert resolve_active_decision(tmp_path, role="context_budget", contract_version="v1",
                                   legal_options=["standard"]) is None
    active = _activate(tmp_path, artifact, qualification, 0)
    assert active["revision"] == 1
    resolved = resolve_active_decision(tmp_path, role="context_budget", contract_version="laya-decision-v1",
                                       legal_options=["standard", "expanded"])
    assert resolved is not None and resolved[1] == 1
    assert resolved[0].predict({"typed": True}, ["standard", "expanded"]).suggestion == "standard"
    resolved_again = resolve_active_decision(
        tmp_path, role="context_budget", contract_version="laya-decision-v1",
        legal_options=["standard", "expanded"],
    )
    assert resolved_again is not None and resolved_again[0] is resolved[0]
    with pytest.raises(ValueError, match="revision changed"):
        _activate(tmp_path, artifact, qualification, 0)


def test_tampered_artifact_fails_closed(tmp_path):
    artifact, qualification = _write_candidate(tmp_path, "candidate", weight=1.0)
    _activate(tmp_path, artifact, qualification, 0)
    (tmp_path / artifact).write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="digest changed"):
        resolve_active_decision(tmp_path, role="context_budget", contract_version="laya-decision-v1",
                                legal_options=["standard"])


def test_rollback_restores_prior_artifact_as_new_revision(tmp_path):
    first, first_report = _write_candidate(tmp_path, "first", weight=1.0)
    second, second_report = _write_candidate(tmp_path, "second", weight=-2.0)
    _activate(tmp_path, first, first_report, 0)
    _activate(tmp_path, second, second_report, 1)
    rollback = rollback_role(tmp_path, role="context_budget", target_revision=1,
                             expected_revision=2, operator_reason="candidate regressed in shadow")
    assert rollback == {"revision": 3, "role": "context_budget", "restored_revision": 1, "active": True}
    resolved = resolve_active_decision(tmp_path, role="context_budget", contract_version="laya-decision-v1",
                                       legal_options=["standard", "expanded"])
    assert resolved is not None and resolved[1] == 3
    assert resolved[0].predict({"typed": True}, ["compact", "standard"]).suggestion == "compact"


def test_paths_cannot_escape_state_dir(tmp_path):
    outside = tmp_path.parent / f"{tmp_path.name}-candidate.json"
    outside.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="escapes"):
        activate_candidate(tmp_path, role="context_budget", artifact_path=outside,
                           qualification_path="missing.json", contract_version="v1",
                           operator_reason="approved", operator_approved=True, expected_revision=0)
