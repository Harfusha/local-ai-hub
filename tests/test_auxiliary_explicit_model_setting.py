import pytest

from local_ai_hub.auxiliary_execution import AuxiliaryAdmissionError, _configured_model


@pytest.mark.parametrize("kind,key", [("embedding", "embedding"), ("reranking", "reranker")])
@pytest.mark.parametrize("value", [None, "", " ", "bad\0model"])
def test_explicit_invalid_auxiliary_model_does_not_select_default(kind, key, value):
    with pytest.raises(AuxiliaryAdmissionError) as error:
        _configured_model({"models": {key: value}}, kind)
    assert error.value.result()["error_code"] == "invalid_auxiliary_config"


def test_missing_auxiliary_model_uses_portable_default():
    assert _configured_model({"models": {}}, "embedding") == "qwen3-embedding:0.6b"
