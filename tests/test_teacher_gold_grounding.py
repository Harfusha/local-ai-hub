import pytest

from file_card_fixture import CONTRACT, file_card_response
from tools.model_training.evaluate_teacher_holdout import _label


def test_preprocessing_gold_requires_valid_grounded_card():
    source = "Alpha fixture source"
    label = file_card_response(source)["label"]
    inputs = {"source": source, "contract_version": CONTRACT}
    assert _label("preprocessing", label, inputs) == label
    with pytest.raises(ValueError, match="ungrounded"):
        _label("preprocessing", label, {**inputs, "source": "Different source"})
    with pytest.raises(ValueError, match="ungrounded"):
        _label("preprocessing", {"purpose": "invented"}, inputs)
