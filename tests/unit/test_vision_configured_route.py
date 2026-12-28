import pytest

from local_ai_hub.features import FeatureSet
from local_ai_hub.vision_request import select_vision_model
from local_ai_hub.vision_service import VisionService


@pytest.mark.parametrize("models", [{}, {"reasoning": "configured-text"}, {"vision": ""}])
def test_explicit_model_table_does_not_invent_vision_route(models):
    config = {"models": models}
    model, error = select_vision_model({}, config)
    assert model == ""
    assert error["success"] is False
    assert FeatureSet(config).vision_model == ""
    service = object.__new__(VisionService)
    service.config = config
    assert service.configured_vision_model() == ""


def test_explicit_vision_request_works_but_absent_configuration_is_unsupported():
    assert select_vision_model({"model": "chosen-vision"}, {"models": {}}) == ("chosen-vision", None)
    assert select_vision_model({}, {"models": {"vision": "configured-vision"}}) == ("configured-vision", None)
    assert select_vision_model({"model": ""}, {"models": {"vision": "configured-vision"}}) == ("configured-vision", None)
    model, error = select_vision_model({}, {})
    assert model == ""
    assert error["success"] is False and error["unsupported"] is True
    assert error["degraded"] is True and error["terminal"] is True and error["retryable"] is False
