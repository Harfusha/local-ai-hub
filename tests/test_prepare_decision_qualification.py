import hashlib
import json

import pytest

from local_ai_hub.decision_artifacts import (_cached_qualification, _qualified, activate_candidate,
                                             clear_decision_model_cache, resolve_active_decision, rollback_role)
from tools.model_training.benchmark_decision_runtime import benchmark
from tools.model_training.prepare_decision_qualification import prepare
from tools.model_training.bind_classical_qualification import bind
from tools.model_training.qualification import main as qualify
from tools.model_training.train_decision_classical import train_manifest, write_artifact


def test_paired_cpu_evidence_from_approved_manifest(tmp_path, monkeypatch):
    rows = []
    for split in ("train", "dev", "test"):
        for i in range(4):
            key = f"{split}-{i}"
            label = "compact" if i % 2 else "standard"
            rows.append({"record_id": key, "group_id": key, "split": split,
                         "task_types": ["context_budget"], "sample": {
                             "role": "context_budget", "input": {"features": {"size": len(rows) + 1}},
                             "allowed_options": ["compact", "expanded", "standard"], "contract_version": "v1",
                             "provenance": {"source": "synthetic"}},
                         "events": [{"stage": "approved", "reviewer": "fixture", "reason": "fixture", "label": label}]})
    manifest = {"schema_version": 1, "task_type": "context_budget", "examples": rows}
    manifest["sha256"] = hashlib.sha256(json.dumps(manifest, ensure_ascii=False, sort_keys=True,
                                               separators=(",", ":")).encode()).hexdigest()
    artifact, training = train_manifest(manifest, role="context_budget")
    model = tmp_path / "model.json"
    training["artifact_sha256"] = write_artifact(model, artifact)
    training_path = tmp_path / "training.json"
    training_path.write_text(json.dumps(training), encoding="utf-8")
    config = prepare(manifest, "context_budget", model, model, tmp_path / "evidence",
                     {"coverage": 0.1, "macro_f1_delta_min": 0, "false_accepts": 4})
    assert qualify(["--input", str(config), "--output", str(tmp_path / "qualification.json")]) == 0
    result = json.loads((tmp_path / "qualification.json").read_text(encoding="utf-8"))
    assert len(result["candidate"]["cases"]) == 4
    assert result["decision_contract"]["legal_options"] == ["compact", "expanded", "standard"]
    assert result["activation_eligible"] is False
    bound = bind(manifest, training_path, model, model, config, evidence_class="synthetic-fixture")
    assert bound["activation_eligible"] is False
    assert bound["provenance"]["trainer"] == "decision_classical"
    with pytest.raises(ValueError, match="synthetic data"):
        bind(manifest, training_path, model, model, config, evidence_class="operator-reviewed-local")
    # Simulate independently reviewed provenance only for the runtime gate unit test.
    monkeypatch.setattr("tools.model_training.bind_classical_qualification._contains_synthetic", lambda _: False)
    reviewed = bind(manifest, training_path, model, model, config, evidence_class="operator-reviewed-local")
    _qualified(reviewed, "context_budget", training["artifact_sha256"], "v1")
    receipt = tmp_path / "reviewed.json"
    receipt.write_text(json.dumps(reviewed), encoding="utf-8")
    for revision in range(2):
        activate_candidate(tmp_path, role="context_budget", artifact_path=model,
                           qualification_path=receipt, contract_version="v1",
                           operator_reason="synthetic test only", operator_approved=True,
                           expected_revision=revision)
    clear_decision_model_cache()
    resolved = resolve_active_decision(tmp_path, role="context_budget", contract_version="v1",
                                       legal_options=["compact", "standard"])
    assert resolved is not None and resolved[1] == 2
    resolve_active_decision(tmp_path, role="context_budget", contract_version="v1",
                            legal_options=["compact", "standard"])
    assert _cached_qualification.cache_info().hits == 1
    original = receipt.read_bytes()
    receipt.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="digest changed"):
        resolve_active_decision(tmp_path, role="context_budget", contract_version="v1", legal_options=["compact"])
    receipt.write_bytes(original)
    rollback_role(tmp_path, role="context_budget", target_revision=1, expected_revision=2,
                  operator_reason="synthetic rollback test")
    assert resolve_active_decision(tmp_path, role="context_budget", contract_version="v1",
                                   legal_options=["compact"])[1] == 3
    timing = benchmark(tmp_path, "context_budget", "v1",
                       [{"features": {"size": 1}, "legal_options": ["compact", "standard"]}], 5)
    assert timing["samples"] == 5 and timing["revision"] == 3
    assert timing["p95_latency_ms"] >= timing["p50_latency_ms"] >= 0
    with pytest.raises(ValueError):
        _qualified(bound, "context_budget", training["artifact_sha256"], "v1")
    training["artifact_sha256"] = "0" * 64
    training_path.write_text(json.dumps(training), encoding="utf-8")
    with pytest.raises(ValueError, match="training receipt"):
        bind(manifest, training_path, model, model, config)
    with pytest.raises(FileExistsError):
        prepare(manifest, "context_budget", model, model, tmp_path / "evidence", {"coverage": 0.0})
