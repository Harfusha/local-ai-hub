import pytest

from local_ai_hub.rag_index import RAGIndexMixin


def test_auto_backend_matches_actual_runtime_when_pinned_revision_matches():
    route = {
        "model": "Harfusha/local-ai-hub-bge-small-en-v1-5-code",
        "backend": "auto", "device": "cpu",
        "model_digest": "a" * 64, "model_revision": "7bdcdf89c776fadc557b189c42b754d89d7832d1",
    }
    result = {
        "success": True, "model": route["model"], "backend": "sentence-transformers", "device": "cpu",
        "model_digest": None, "model_revision": route["model_revision"],
    }

    assert RAGIndexMixin._embedding_route_matches(route, result)


@pytest.mark.parametrize("result", [
    {"success": True, "model": "other", "backend": "sentence-transformers", "device": "cpu",
     "model_digest": None, "model_revision": "7bdcdf89c776fadc557b189c42b754d89d7832d1"},
    {"success": True, "model": "Harfusha/local-ai-hub-bge-small-en-v1-5-code", "backend": "sentence-transformers",
     "device": "cpu", "model_digest": None, "model_revision": "f" * 40},
    {"success": True, "model": "Harfusha/local-ai-hub-bge-small-en-v1-5-code", "backend": "sentence-transformers",
     "device": "cuda", "model_digest": None, "model_revision": "7bdcdf89c776fadc557b189c42b754d89d7832d1"},
])
def test_explicit_route_identity_conflicts_are_rejected(result):
    route = {
        "model": "Harfusha/local-ai-hub-bge-small-en-v1-5-code",
        "backend": "auto", "device": "cpu", "model_revision": "7bdcdf89c776fadc557b189c42b754d89d7832d1",
    }
    assert not RAGIndexMixin._embedding_route_matches(route, result)


def test_pinned_route_needs_at_least_one_observed_matching_identity():
    route = {"model": "embedding", "backend": "auto", "device": "auto", "model_digest": "a" * 64}
    result = {"success": True, "model": "embedding", "backend": "sentence-transformers", "device": "cpu",
              "model_digest": None, "model_revision": None}
    assert not RAGIndexMixin._embedding_route_matches(route, result)


def test_unpinned_auto_route_matches_actual_configured_model():
    route = {"model": "embedding", "backend": "auto", "device": "auto"}
    result = {"success": True, "model": "embedding", "backend": "sentence-transformers", "device": "cpu"}
    assert RAGIndexMixin._embedding_route_matches(route, result)
