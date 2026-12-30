import json

import pytest

from local_ai_hub.classical_decisions import LinearDecisionModel


def _artifact(**overrides):
    value = {
        "format": "local-ai-hub-linear-decision-v1",
        "role": "retrieval_strategy",
        "options": ["lexical_bm25", "hybrid", "dense_rag"],
        "bias": {"lexical_bm25": 0.0, "hybrid": 0.0, "dense_rag": 0.0},
        "weights": {"language=cs": {"hybrid": 2.0}},
        "temperature": 1.0,
        "min_probability": 0.55,
        "min_margin": 0.1,
    }
    value.update(overrides)
    return value


def test_masks_illegal_options_before_scoring():
    model = LinearDecisionModel(_artifact())
    result = model.predict({"language": "cs"}, ["hybrid", "dense_rag"])
    assert result.suggestion == "hybrid"
    assert result.reason == "selected"


def test_abstains_when_calibrated_threshold_is_not_met():
    model = LinearDecisionModel(_artifact(min_probability=0.99))
    result = model.predict({"language": "cs"}, ["hybrid", "dense_rag"])
    assert result.suggestion is None
    assert result.reason == "low_confidence"


def test_invalid_artifact_and_feature_values_fail_closed(tmp_path):
    with pytest.raises(ValueError, match="schema"):
        LinearDecisionModel(_artifact(extra=True))
    path = tmp_path / "model.json"
    path.write_text(json.dumps(_artifact()), encoding="utf-8")
    model = LinearDecisionModel.load(path)
    with pytest.raises(ValueError, match="finite"):
        model.predict({"score": float("nan")}, ["hybrid", "dense_rag"])


def test_abstains_with_fewer_than_two_legal_choices():
    result = LinearDecisionModel(_artifact()).predict({}, ["hybrid"])
    assert result.suggestion is None
    assert result.reason == "insufficient_legal_options"
