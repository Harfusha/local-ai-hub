import pytest

from local_ai_hub.features import FeatureSet
from local_ai_hub.reranker import Reranker


@pytest.mark.parametrize("model", ["", "  ", None, 42, "bad\x00name"])
def test_explicit_invalid_reranker_never_loads(model, tmp_path):
    config = {"models": {"reranker": model}, "server": {"state_dir": str(tmp_path)}}
    assert not FeatureSet(config).reranking_enabled
    assert FeatureSet(config).reranker_model == ""
    reranker = Reranker(config)
    result = reranker.rerank("query", ["document"])
    assert result["error_code"] == "reranking_route_unavailable"
    assert result["operation_not_started"] is True
    assert reranker._model is None
