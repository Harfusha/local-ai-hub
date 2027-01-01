from __future__ import annotations

import hashlib
import json

import pytest

from local_ai_hub.decision_artifacts import activate_candidate, active_manifest_revision
from local_ai_hub.laya_decisions import allowed_decision_options
from test_decision_pipeline_capture import _app, _evaluate


def test_synthetic_qualification_cannot_activate_decision_artifact(tmp_path, monkeypatch):
    app, root, _observed = _app(tmp_path, monkeypatch, enabled=False)
    state_dir = tmp_path / "state"
    options = sorted(allowed_decision_options("context_budget"))
    model_store = tmp_path / "model_store"
    artifact = model_store / "candidates" / "context-budget.json"
    artifact.parent.mkdir(parents=True)
    artifact.write_text(json.dumps({
        "format": "local-ai-hub-linear-decision-v1",
        "role": "context_budget",
        "options": options,
        "bias": {option: 10.0 if option == "compact" else 0.0 for option in options},
        "weights": {},
        "temperature": 1.0,
        "min_probability": 0.5,
        "min_margin": 0.1,
    }), encoding="utf-8")
    artifact_sha256 = hashlib.sha256(artifact.read_bytes()).hexdigest()
    qualification = state_dir / "qualifications" / "context-budget.json"
    qualification.parent.mkdir(parents=True)
    qualification.write_text(json.dumps({
        "schema_version": 1,
        "role": "context_budget",
        "dataset": {"sha256": "a" * 64},
        "candidate": {"model": {
            "name": "synthetic-runtime", "revision": "fixture-v1",
            "artifact_sha256": artifact_sha256,
        }},
        "checks": {"accuracy": True, "false_accepts": True},
        "recommendation": "shadow_candidate",
        "activation": "not_performed",
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="qualification report does not verify"):
        activate_candidate(
            state_dir, role="context_budget",
            artifact_path="candidates/context-budget.json",
            qualification_path="qualifications/context-budget.json",
            contract_version="laya-decision-v1",
            operator_reason="synthetic runtime integration fixture",
            operator_approved=True, expected_revision=0, model_store_dir=model_store,
        )

    result = _evaluate(app, root)

    assert result["success"] is True
    assert active_manifest_revision(state_dir) == 0
    assert result["runtime"] is None
