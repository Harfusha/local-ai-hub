import pytest

from local_ai_hub.features import FeatureSet
from local_ai_hub.vision_request import select_vision_model, vision_feature_error


def test_explicit_vision_model_does_not_require_a_default():
    config = {"models": {"vision": ""}}
    features = FeatureSet(config)
    assert features.operation_enabled("local_ai_task", "vision")
    assert features.vision_model == ""
    assert select_vision_model({"model": "local-vision"}, config) == ("local-vision", None)
    model, error = select_vision_model({}, config)
    assert not model and error is not None


@pytest.mark.parametrize("default", [None, 42])
def test_invalid_vision_configuration_disables_discovery(default):
    assert not FeatureSet({"models": {"vision": default}}).operation_enabled("local_ai_task", "vision")


def test_explicit_vision_opt_out_is_respected():
    config = {"features": {"vision": False}, "models": {"vision": ""}}
    assert not FeatureSet(config).operation_enabled("local_ai_task", "vision")
    assert vision_feature_error(config)["error_code"] == "vision_disabled"


@pytest.mark.parametrize("model", [0, False, [], "bad\x00name"])
def test_invalid_explicit_vision_model_is_not_replaced_by_default(model):
    selected, error = select_vision_model({"model": model}, {"models": {"vision": "default"}})
    assert selected == ""
    assert error["error_code"] == "invalid_vision_model"


@pytest.mark.parametrize("model", [None, ""])
def test_omitted_vision_model_uses_configured_default(model):
    assert select_vision_model({"model": model}, {"models": {"vision": "default"}}) == ("default", None)
