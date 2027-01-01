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


def test_qualification_replays_each_request_legal_mask(tmp_path):
    from test_train_decision_classical import _manifest
    from tools.model_training.train_decision_classical import _canonical, _sha256

    manifest = _manifest()
    for i, row in enumerate(manifest["examples"]):
        row["sample"]["provenance"]["source"] = "synthetic"
        if i % 2:
            row["sample"]["allowed_options"].append("extended")
    body = {key: value for key, value in manifest.items() if key != "sha256"}
    manifest["sha256"] = _sha256(_canonical(body))
    artifact = {"format": "local-ai-hub-linear-decision-v1", "role": "context_budget",
                "options": ["compact", "extended", "standard"],
                "bias": {"compact": 1.0, "extended": 10.0, "standard": 2.0},
                "weights": {}, "temperature": 1.0, "min_probability": 0.0, "min_margin": 0.0}
    model = tmp_path / "model.json"
    digest = write_artifact(model, artifact)
    receipt = tmp_path / "training.json"
    receipt.write_text(json.dumps({"role": "context_budget", "dataset_manifest_sha256": manifest["sha256"],
        "artifact_sha256": digest, "qualification": "training_only_not_qualified",
        "activation": "not_performed", "data_class": "synthetic-fixture"}), encoding="utf-8")
    config = prepare(manifest, "context_budget", model, model, tmp_path / "evidence",
                     {"coverage": 0.1, "macro_f1_delta_min": 0, "false_accepts": 24})
    data = json.loads(config.read_text(encoding="utf-8"))
    by_id = {row["record_id"]: row for row in manifest["examples"]}
    for case in data["candidate"]["cases"]:
        legal = by_id[case["id"]]["sample"]["allowed_options"]
        assert case["prediction"] in legal
        assert case["prediction"] == ("extended" if "extended" in legal else "standard")
    assert bind(manifest, receipt, model, model, config, evidence_class="synthetic-fixture")["activation_eligible"] is False
    data["candidate"]["cases"][0]["prediction"] = "extended"
    config.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="does not match CPU inference"):
        bind(manifest, receipt, model, model, config, evidence_class="synthetic-fixture")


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
                             "provenance": {"source": "synthetic-fixture"}},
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
    with pytest.raises(ValueError, match="forward-available splits"):
        bind(manifest, training_path, model, model, config, evidence_class="operator-reviewed-local")
    monkeypatch.setattr("tools.model_training.bind_classical_qualification._require_forward_evidence", lambda _: None)
    training["data_class"] = "operator-reviewed-local"
    training_path.write_text(json.dumps(training), encoding="utf-8")
    monkeypatch.setattr("tools.model_training.teacher_evidence_identity.validate_teacher_evidence_identity",
                        lambda _identity, _data_class: None)
    reviewed = bind(manifest, training_path, model, model, config, evidence_class="operator-reviewed-local")
    # This fixture has no abstention cases, so the real promotion gate must reject it.
    assert reviewed["activation_eligible"] is False
    with pytest.raises(ValueError):
        _qualified(reviewed, "context_budget", training["artifact_sha256"], "v1")
    # Exercise activation storage and rollback independently of the already-tested gate.
    monkeypatch.setattr("tools.model_training.bind_classical_qualification.decision_promotion_ready", lambda _: True)
    monkeypatch.setattr("local_ai_hub.decision_artifacts.decision_promotion_ready", lambda _: True)
    monkeypatch.setattr("local_ai_hub.decision_artifacts._valid_qualification_provenance", lambda *args, **kwargs: True)
    reviewed = bind(manifest, training_path, model, model, config, evidence_class="operator-reviewed-local")
    _qualified(reviewed, "context_budget", training["artifact_sha256"], "v1")
    receipt = tmp_path / "reviewed.json"
    receipt.write_text(json.dumps(reviewed), encoding="utf-8")
    for revision in range(2):
        activate_candidate(tmp_path, role="context_budget", artifact_path=model,
                           qualification_path=receipt, contract_version="v1",
                           operator_reason="synthetic test only", operator_approved=True,
                           expected_revision=revision, model_store_dir=tmp_path)
    clear_decision_model_cache()
    resolved = resolve_active_decision(tmp_path, role="context_budget", contract_version="v1",
                                       legal_options=["compact", "standard"], model_store_dir=tmp_path)
    assert resolved is not None and resolved[1] == 2
    resolve_active_decision(tmp_path, role="context_budget", contract_version="v1",
                            legal_options=["compact", "standard"], model_store_dir=tmp_path)
    assert _cached_qualification.cache_info().hits == 1
    original = receipt.read_bytes()
    receipt.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="digest changed"):
        resolve_active_decision(tmp_path, role="context_budget", contract_version="v1", legal_options=["compact"],
                                model_store_dir=tmp_path)
    receipt.write_bytes(original)
    rollback_role(tmp_path, role="context_budget", target_revision=1, expected_revision=2,
                  operator_reason="synthetic rollback test")
    assert resolve_active_decision(tmp_path, role="context_budget", contract_version="v1",
                                   legal_options=["compact"], model_store_dir=tmp_path)[1] == 3
    timing = benchmark(tmp_path, "context_budget", "v1",
                       [{"features": {"size": 1}, "legal_options": ["compact", "standard"]}], 5,
                       model_store_dir=tmp_path)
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
