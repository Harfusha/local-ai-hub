import copy

import pytest

from local_ai_hub.classical_decisions import LinearDecisionModel, _encode_features
from local_ai_hub.stump_decisions import StumpDecisionModel, stump_features
from tools.model_training.train_decision_stumps import StumpCandidateUnavailable, _fit_stumps, train
from tools.model_training.train_selected_decision import train_selected
from test_decision_teacher_training import _synthetic_manifest


def test_stump_candidate_is_portable_masked_and_selectable(tmp_path):
    manifest = _synthetic_manifest(tmp_path)
    artifact, report = train(manifest, "context_budget", evaluate_test=False)
    assert report["test"] is None
    assert report["qualification"] == "training_only_not_qualified"
    model = LinearDecisionModel.from_dict(artifact)
    assert isinstance(model, StumpDecisionModel)
    for row in manifest["examples"]:
        features = row["sample"]["input"]["features"]
        derived = stump_features(_encode_features(features), artifact["splits"])
        linear = LinearDecisionModel(artifact["linear"])
        prediction = model.predict(features, ["compact", "standard"])
        assert prediction == linear.predict(
            {key.split("=")[0]: key.endswith("=true") for key in derived}, ["compact", "standard"])
    assert model.predict({"bad": []}, ["compact", "standard"]).suggestion is None
    invalid = copy.deepcopy(artifact)
    invalid["splits"][0][1] = float("nan")
    with pytest.raises(ValueError):
        LinearDecisionModel.from_dict(invalid)
    result = train_selected(manifest, "context_budget",
        {"min_macro_f1": 0, "min_coverage": 0, "max_false_accept_rate": 1},
        tmp_path / "output", include_stumps=True)
    assert result["written"] and len(result["selection"]["results"]) == 2


def test_constant_features_cannot_produce_a_stump():
    rows = [{"features": {"same": 1.0}, "label": label, "legal_options": ["a", "b"]}
            for label in ("a", "b", "a", "b")]
    with pytest.raises(StumpCandidateUnavailable):
        _fit_stumps(rows, ["a", "b"])
