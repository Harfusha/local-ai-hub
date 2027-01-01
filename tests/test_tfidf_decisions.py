import hashlib
import json
from types import SimpleNamespace

import pytest

from local_ai_hub.classical_decisions import LinearDecisionModel
from local_ai_hub.tfidf_decisions import decision_text, terms, vectorize
from tools.model_training.train_decision_classical import train_manifest, write_artifact
from tools.model_training.train_decision_tfidf import train
from tools.model_training.select_decision_candidate import select
from tools.model_training.prepare_decision_qualification import prepare
from tools.model_training.bind_classical_qualification import bind
from test_decision_pipeline_capture import _app, _evaluate


def test_text_uses_only_request_context():
    assert decision_text({"task_input": "request", "context_excerpt": "context",
                          "model_response": "target", "tool_output_excerpt": "result"}) == "request\ncontext"
    assert decision_text(None) == ""


def test_tfidf_features_casefold_bigrams_and_l2_normalization():
    assert terms("Alpha Beta") == ["alpha", "beta", "alpha:beta"]
    vector = vectorize("Alpha Beta Alpha", {"alpha": 1.0, "beta": 1.0, "alpha:beta": 1.0})
    assert vector
    assert sum(value * value for value in vector.values()) == pytest.approx(1.0)


def test_text_capture_requires_separate_opt_in(tmp_path, monkeypatch):
    samples = []

    def record(sample, **kwargs):
        samples.append(sample)
        return {"record_id": "a" * 32}

    app, root, _ = _app(tmp_path, monkeypatch, enabled=True, store=SimpleNamespace(record=record))
    _evaluate(app, root)
    assert "text" not in samples[-1]["input"]
    app.config["training_capture"]["decision_text_enabled"] = True
    _evaluate(app, root)
    assert samples[-1]["input"]["text"] == "private text must never persist"


def test_tfidf_candidate_trains_loads_and_binds_on_synthetic_data(tmp_path):
    rows = []
    for split in ("train", "dev", "test"):
        for i in range(4):
            key = f"{split}-{i}"
            label = "compact" if i % 2 else "standard"
            text = f"brief narrow {key}" if i % 2 else f"broad detailed {key}"
            rows.append({"record_id": key, "group_id": key, "split": split, "task_types": ["context_budget"],
                         "sample": {"role": "context_budget", "input": {"features": {"size": len(rows) + 1}, "text": text},
                                    "allowed_options": ["compact", "expanded", "standard"], "contract_version": "v1",
                                     "provenance": {"source": "synthetic-fixture"}},
                         "events": [{"stage": "approved", "reviewer": "fixture", "reason": "fixture", "label": label}]})
    manifest = {"schema_version": 1, "task_type": "context_budget", "examples": rows}
    manifest["sha256"] = hashlib.sha256(json.dumps(manifest, ensure_ascii=False, sort_keys=True,
                                               separators=(",", ":")).encode()).hexdigest()
    artifact, report = train(manifest, "context_budget")
    assert train(manifest, "context_budget")[0] == artifact
    path = tmp_path / "model.json"
    report["artifact_sha256"] = write_artifact(path, artifact)
    training = tmp_path / "training.json"
    training.write_text(json.dumps(report), encoding="utf-8")
    model = LinearDecisionModel.load(path)
    assert model.predict({"text": "unseenword"}, artifact["linear"]["options"]).reason == "unknown_vocabulary"
    assert model.predict({}, artifact["linear"]["options"]).reason == "invalid_text"
    baseline, baseline_report = train_manifest(manifest, role="context_budget")
    baseline_path = tmp_path / "typed.json"
    baseline_report["artifact_sha256"] = write_artifact(baseline_path, baseline)
    baseline_training = tmp_path / "typed-training.json"
    baseline_training.write_text(json.dumps(baseline_report), encoding="utf-8")
    candidates = [{"artifact": baseline_path, "training": baseline_training}, {"artifact": path, "training": training}]
    limits = {"min_macro_f1": 0.0, "min_coverage": 0.0, "max_false_accept_rate": 1.0}
    selection = select(manifest, "context_budget", candidates, limits)
    assert selection["split"] == "dev" and selection["selected_index"] in (0, 1)
    assert selection["activation"] == "not_performed"
    rejected = select(manifest, "context_budget", candidates,
                      {**limits, "min_macro_f1": 1.0, "min_coverage": 1.0,
                       "max_false_accept_rate": 0.0})
    assert rejected["split"] == "dev" and rejected["selected_index"] is None
    with pytest.raises(ValueError, match="receipt mismatch"):
        select(manifest, "context_budget", [{"artifact": path, "training": baseline_training}], limits)
    config = prepare(manifest, "context_budget", baseline_path, path, tmp_path / "evidence", {"coverage": 0.0})
    assert not bind(manifest, training, path, baseline_path, config, evidence_class="synthetic-fixture")["activation_eligible"]
    artifact["idf"]["brief"] = float("nan")
    with pytest.raises(ValueError):
        LinearDecisionModel.from_dict(artifact)


def test_selection_replays_each_development_legal_mask(tmp_path, monkeypatch):
    from test_train_decision_classical import _manifest
    from tools.model_training.train_decision_classical import _canonical, _sha256

    manifest = _manifest()
    for i, row in enumerate(manifest["examples"]):
        row["sample"]["provenance"]["source"] = "synthetic-fixture"
        if i % 2:
            row["sample"]["allowed_options"].append("extended")
    manifest["sha256"] = _sha256(_canonical({k: v for k, v in manifest.items() if k != "sha256"}))
    artifact, report = train_manifest(manifest, role="context_budget")
    path = tmp_path / "model.json"
    report["artifact_sha256"] = write_artifact(path, artifact)
    receipt = tmp_path / "training.json"
    receipt.write_text(json.dumps(report), encoding="utf-8")
    masks = []
    predict = LinearDecisionModel.predict

    def observe(self, features, options):
        masks.append(list(options))
        return predict(self, features, options)

    monkeypatch.setattr(LinearDecisionModel, "predict", observe)
    select(manifest, "context_budget", [{"artifact": path, "training": receipt}],
           {"min_macro_f1": 0.0, "min_coverage": 0.0, "max_false_accept_rate": 1.0})
    assert masks == [row["sample"]["allowed_options"] for row in manifest["examples"] if row["split"] == "dev"]
