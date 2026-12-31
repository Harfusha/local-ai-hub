import hashlib
import json

import pytest

from tools.model_training.prepare_decision_qualification import prepare
from tools.model_training.bind_classical_qualification import bind
from tools.model_training.qualification import main as qualify
from tools.model_training.train_decision_classical import train_manifest, write_artifact


def test_paired_cpu_evidence_from_approved_manifest(tmp_path):
    rows = []
    for split in ("train", "dev", "test"):
        for i in range(4):
            key = f"{split}-{i}"
            label = "small" if i % 2 else "large"
            rows.append({"record_id": key, "group_id": key, "split": split,
                         "task_types": ["budget"], "sample": {
                             "role": "budget", "input": {"features": {"size": len(rows) + 1}},
                             "allowed_options": ["small", "large"], "contract_version": "v1",
                             "provenance": {"source": "synthetic"}},
                         "events": [{"stage": "approved", "reviewer": "fixture", "reason": "fixture", "label": label}]})
    manifest = {"schema_version": 1, "task_type": "budget", "examples": rows}
    manifest["sha256"] = hashlib.sha256(json.dumps(manifest, ensure_ascii=False, sort_keys=True,
                                               separators=(",", ":")).encode()).hexdigest()
    artifact, training = train_manifest(manifest, role="budget")
    model = tmp_path / "model.json"
    training["artifact_sha256"] = write_artifact(model, artifact)
    training_path = tmp_path / "training.json"
    training_path.write_text(json.dumps(training), encoding="utf-8")
    config = prepare(manifest, "budget", model, model, tmp_path / "evidence", {"coverage": 0.0})
    assert qualify(["--input", str(config), "--output", str(tmp_path / "qualification.json")]) == 0
    result = json.loads((tmp_path / "qualification.json").read_text(encoding="utf-8"))
    assert len(result["candidate"]["cases"]) == 4
    assert result["decision_contract"]["legal_options"] == ["small", "large"]
    assert result["activation_eligible"] is False
    bound = bind(manifest, training_path, model, model, config, evidence_class="synthetic-fixture")
    assert bound["activation_eligible"] is False
    assert bound["provenance"]["trainer"] == "decision_classical"
    training["artifact_sha256"] = "0" * 64
    training_path.write_text(json.dumps(training), encoding="utf-8")
    with pytest.raises(ValueError, match="training receipt"):
        bind(manifest, training_path, model, model, config)
    with pytest.raises(FileExistsError):
        prepare(manifest, "budget", model, model, tmp_path / "evidence", {"coverage": 0.0})
