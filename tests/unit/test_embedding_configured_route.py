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


def test_legacy_configured_model_stays_visible_without_advertising_retrieval():
    legacy = "BAAI/bge-small-en-v1.5"
    features = FeatureSet({"models": {"embedding": legacy}})
    assert features.embedding_model == legacy
    assert features.embedding_retrieval_enabled is False
    assert features.embedding_disabled_reason == "nomic_only_embedding_required"


def test_missing_embedding_setting_does_not_open_an_unqualified_route():
    assert current_embedding_retrieval_route({}, operation="document") is None


def test_missing_embedding_setting_selects_only_nomic_native_cpu_route():
    from local_ai_hub.nomic_contract import NOMIC_V2_MOE_MODEL

    encoder = EmbeddingModel({})

    features = FeatureSet({})
    assert features.embedding_model == NOMIC_V2_MOE_MODEL
    assert features.embedding_retrieval_enabled is False
    assert features.embedding_disabled_reason == "nomic_embedding_route_unavailable"
    assert encoder.model_name == NOMIC_V2_MOE_MODEL
    assert encoder.backend == "llama_cpp"
    assert encoder.device == "cpu"
