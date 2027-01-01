import pytest

from local_ai_hub.classical_decisions import LinearDecisionModel, _encode_features
from local_ai_hub.hybrid_decisions import HybridDecisionModel, hybrid_features
from local_ai_hub.tfidf_decisions import qualification_features
from tools.model_training.train_decision_hybrid import _fold, train
from tools.model_training.train_selected_decision import train_selected
from test_decision_teacher_training import _synthetic_manifest


def test_hybrid_uses_both_inputs_and_is_selectable(tmp_path, monkeypatch):
    manifest = _synthetic_manifest(tmp_path, include_text=True)
    artifact, report = train(manifest, "context_budget", evaluate_test=False)
    assert report["test"] is None
    model = LinearDecisionModel.from_dict(artifact)
    assert isinstance(model, HybridDecisionModel)
    sample = manifest["examples"][0]["sample"]
    inputs = qualification_features(model, sample)
    assert inputs == {"text": sample["input"]["text"], "typed": sample["input"]["features"]}
    combined = hybrid_features(_encode_features(inputs["typed"]), inputs["text"], artifact["idf"])
    assert any(key.startswith("typed:") for key in combined)
    assert any(key.startswith("tfidf:") for key in combined)
    assert model.predict(inputs, ["compact", "standard"]) == LinearDecisionModel(artifact["linear"]).predict(
        combined, ["compact", "standard"])
    assert model.predict({"text": inputs["text"]}, ["compact", "standard"]).suggestion is None
    from types import SimpleNamespace
    from local_ai_hub.app_laya_runtime import _classical_decision_result
    from local_ai_hub.laya_decisions import DecisionCategory, DecisionMode, DecisionRequest
    monkeypatch.setattr("local_ai_hub.decision_artifacts.resolve_active_decision", lambda *a, **k: (model, 7))
    request = DecisionRequest(decision_id="fixture", mode=DecisionMode.ADVISORY,
        category=DecisionCategory.CONTEXT_BUDGET, repository_id="fixture", task_id=None, session_id=None,
        evidence_ids=("fixture",), options=("compact", "standard"))
    app = SimpleNamespace(config={"server": {"state_dir": str(tmp_path)}})
    result, revision = _classical_decision_result(app, request, inputs["typed"], "standard",
                                                  content={"task_input": inputs["text"]})
    prediction = model.predict(inputs, request.options)
    assert revision == 7
    assert result.suggestion == (prediction.suggestion or "standard")
    result = train_selected(manifest, "context_budget",
        {"min_macro_f1": 0, "min_coverage": 0, "max_false_accept_rate": 1},
        tmp_path / "output", include_hybrid=True)
    assert result["selection"]["candidate_names"] == ["typed", "hybrid"]



def test_hybrid_preserves_typed_features_and_rejects_total_feature_overflow():
    typed = {f"field_{index:04d}": 1.0 for index in range(2049)}
    combined = hybrid_features(_encode_features(typed), "known", {"known": 1.0})
    assert sum(key.startswith("typed:") for key in combined) == 2049
    assert sum(key.startswith("tfidf:") for key in combined) == 1

    oversized = {f"field_{index:04d}": 1.0 for index in range(4096)}
    with pytest.raises(ValueError, match="feature limit"):
        hybrid_features(_encode_features(oversized), "known", {"known": 1.0})


def test_hybrid_fold_excludes_held_text_vocabulary():
    fit = [{"typed": {"size": 1}, "text": "known training"}]
    held = [{"typed": {"size": 2}, "text": "unseen holdout"}]
    _, transformed = _fold(fit, held)
    assert not any(key.startswith("tfidf:") for key in transformed[0]["features"])
    assert any(key.startswith("typed:") for key in transformed[0]["features"])


def test_hybrid_requires_bound_reviewed_text(tmp_path):
    manifest = _synthetic_manifest(tmp_path)
    with pytest.raises(ValueError, match="text"):
        train(manifest, "context_budget")
