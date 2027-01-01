import copy

import pytest

from local_ai_hub.classical_decisions import LinearDecisionModel, _encode_features
from local_ai_hub.mlp_decisions import MlpDecisionModel, mlp_logits
from tools.model_training.train_decision_mlp import train
from tools.model_training.train_selected_decision import train_selected
from test_decision_teacher_training import _synthetic_manifest


def test_compact_mlp_is_reproducible_masked_and_selectable(tmp_path):
    manifest = _synthetic_manifest(tmp_path)
    artifact, report = train(manifest, "context_budget", seed=19, evaluate_test=False)
    assert report["test"] is None
    model = LinearDecisionModel.from_dict(artifact)
    assert isinstance(model, MlpDecisionModel)
    features = manifest["examples"][0]["sample"]["input"]["features"]
    logits = mlp_logits(_encode_features(features), artifact["network"])
    linear = LinearDecisionModel(artifact["linear"])
    assert model.predict(features, ["compact", "standard"]) == linear.predict(
        {f"logit{i}": value for i, value in enumerate(logits)}, ["compact", "standard"])
    assert model.predict(features, ["unknown"]).suggestion is None
    assert model.predict({"bad": []}, ["compact", "standard"]).suggestion is None
    invalid = copy.deepcopy(artifact)
    invalid["network"]["scales"][0] = 0
    with pytest.raises(ValueError):
        LinearDecisionModel.from_dict(invalid)
    invalid = copy.deepcopy(artifact)
    invalid["network"]["hidden_bias"][0] = float("nan")
    with pytest.raises(ValueError):
        LinearDecisionModel.from_dict(invalid)
    result = train_selected(manifest, "context_budget",
        {"min_macro_f1": 0, "min_coverage": 0, "max_false_accept_rate": 1},
        tmp_path / "output", include_mlp=True)
    assert result["written"]
    assert result["selection"]["candidate_names"] == ["typed", "mlp"]
