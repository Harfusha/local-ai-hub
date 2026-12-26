from local_ai_hub.features import FeatureSet
from local_ai_hub.vision_request import select_vision_model


def test_missing_models_never_selects_an_implicit_vision_model():
    assert FeatureSet({}).vision_model == ""
    model, error = select_vision_model({}, {})
    assert model == ""
    assert error["unsupported"] is True
    assert select_vision_model({"model": "operator-vision"}, {}) == ("operator-vision", None)
