import pytest

from local_ai_hub.embeddings import EmbeddingModel
from local_ai_hub.features import FeatureSet
from local_ai_hub.model_capability_matrix import current_embedding_retrieval_route
from local_ai_hub.rag_index import RAGIndexMixin
from local_ai_hub.service_repository import ServiceRepositoryMixin


@pytest.mark.parametrize("model", ["", "  ", None, 42, "bad\x00name"])
def test_explicit_invalid_embedding_model_never_dispatches(model, tmp_path):
    config = {"models": {"embedding": model}, "server": {"state_dir": str(tmp_path)}}
    assert current_embedding_retrieval_route(config, operation="query") is None
    assert FeatureSet(config).embedding_model == ""
    index = RAGIndexMixin()
    index.config = config
    assert index._embedding_route_disabled()
    service = ServiceRepositoryMixin()
    service.config = config
    encoder = EmbeddingModel(config)
    assert encoder.model_name == ""
    assert encoder.encode(["fixture"])["error_code"] == "embedding_route_unavailable"
    result = service.embed(["fixture"])
    assert result["error_code"] == "embedding_route_unavailable"
    assert result["operation_not_started"] is True


def test_missing_embedding_setting_retains_default():
    route = current_embedding_retrieval_route({}, operation="document")
    assert route["model"] == "qwen3-embedding:0.6b"
