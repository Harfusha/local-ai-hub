from __future__ import annotations

from copy import deepcopy

import pytest

from local_ai_hub.model_capability_matrix import current_embedding_retrieval_route
from local_ai_hub.nomic_contract import (
    NOMIC_V2_MOE_MODEL,
    NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM,
    NOMIC_V2_MOE_MAX_SEQ_LENGTH,
    nomic_input_protocol_id,
)
from local_ai_hub.nomic_managed_preset import NOMIC_Q5_FILENAME, NOMIC_Q5_SHA256


def _nomic_config() -> dict:
    entry = {
        "embedding": True,
        "model_filename": NOMIC_Q5_FILENAME,
        "model_sha256": NOMIC_Q5_SHA256,
        "served_model": "nomic-test",
        "url": "http://127.0.0.1:18776",
        "context_length": NOMIC_V2_MOE_MAX_SEQ_LENGTH,
        "batch_size": NOMIC_V2_MOE_MAX_SEQ_LENGTH,
        "ubatch_size": NOMIC_V2_MOE_MAX_SEQ_LENGTH,
        "parallel": 1,
        "cache_type_k": "f16",
        "cache_type_v": "f16",
        "fit": "off",
    }
    return {
        "features": {"rag": True, "local_models": True},
        "models": {
            "embedding": NOMIC_V2_MOE_MODEL,
            "embedding_backend": "llama_cpp",
            "embedding_device": "cuda:0",
            "embedding_url": entry["url"],
            "embedding_digest": NOMIC_Q5_SHA256,
            "embedding_dimension": NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM,
            "embedding_normalized": True,
            "embedding_input_protocol": nomic_input_protocol_id(
                NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM
            ),
        },
        "cpu_retrieval": {
            "embedding_max_seq_length": NOMIC_V2_MOE_MAX_SEQ_LENGTH,
            "embedding_batch_size": 64,
        },
        "llama_cpp": {
            "models": {NOMIC_V2_MOE_MODEL: entry},
            "managed_model_logicals": [NOMIC_V2_MOE_MODEL],
            "mode": "on",
            "lazy_load_models": True,
            "managed_with_ollama": False,
            "fallback_to_ollama": False,
            "allow_cpu_fallback": False,
        },
    }


def test_exact_nomic_route_uses_one_space_for_query_and_document():
    config = _nomic_config()
    before = deepcopy(config)

    query = current_embedding_retrieval_route(config, operation="query", language="EN")
    document = current_embedding_retrieval_route(config, operation="document", language="cs")

    assert query is not None
    assert document is not None
    assert config == before
    assert query["model"] == document["model"] == NOMIC_V2_MOE_MODEL
    assert query["backend"] == document["backend"] == "llama_cpp"
    assert query["device"] == document["device"] == "cuda:0"
    assert query["model_digest"] == document["model_digest"] == NOMIC_Q5_SHA256
    assert query["embedding_dimension"] == document["embedding_dimension"] == 256
    assert query["embedding_normalized"] is document["embedding_normalized"] is True
    assert query["embedding_input_protocol"] == document["embedding_input_protocol"]
    assert query["embedding_space_id"] == document["embedding_space_id"]
    assert query["operation"] == "query" and query["language"] == "en"
    assert document["operation"] == "document" and document["language"] == "cs"
    assert query.get("runtime_available") is None
    assert query.get("qualified") is None


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("models", "embedding_digest"), "0" * 64),
        (("models", "embedding_sha256"), "b" * 64),
        (("models", "embedding_dimension"), 768),
        (("models", "embedding_normalized"), False),
        (("models", "embedding_input_protocol"), "nomic.other.v1"),
        (("models", "embedding_backend"), "auto"),
        (("models", "embedding_device"), "cpu"),
        (("llama_cpp", "allow_cpu_fallback"), True),
        (("llama_cpp", "models", NOMIC_V2_MOE_MODEL, "model_sha256"), "c" * 64),
        (("llama_cpp", "models", NOMIC_V2_MOE_MODEL, "url"), "http://localhost:18776"),
    ],
)
def test_nomic_route_fails_closed_on_partial_or_mismatched_space(path, value):
    config = _nomic_config()
    target = config
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value

    assert current_embedding_retrieval_route(config, operation="query") is None
    assert current_embedding_retrieval_route(config, operation="document") is None


@pytest.mark.parametrize(
    "path",
    [
        ("models", "embedding_digest"),
        ("models", "embedding_dimension"),
        ("models", "embedding_normalized"),
        ("models", "embedding_input_protocol"),
        ("llama_cpp",),
    ],
)
def test_nomic_route_requires_every_managed_space_field(path):
    config = _nomic_config()
    target = config
    for key in path[:-1]:
        target = target[key]
    target.pop(path[-1])

    assert current_embedding_retrieval_route(config, operation="query") is None


def test_bge_route_keeps_existing_selector_contract():
    route = current_embedding_retrieval_route(
        {"models": {"embedding": "BAAI/bge-small-en-v1.5"}},
        operation="document",
        language="EN",
    )

    assert route == {
        "operation": "document",
        "model": "BAAI/bge-small-en-v1.5",
        "backend": "auto",
        "device": "auto",
        "language": "en",
    }


def test_non_q5_nomic_sentence_transformers_route_keeps_existing_contract():
    route = current_embedding_retrieval_route(
        {
            "models": {
                "embedding": NOMIC_V2_MOE_MODEL,
                "embedding_backend": "sentence-transformers",
                "embedding_device": "cpu",
            }
        },
        operation="document",
        language="EN",
    )

    assert route == {
        "operation": "document",
        "model": NOMIC_V2_MOE_MODEL,
        "backend": "sentence-transformers",
        "device": "cpu",
        "language": "en",
    }


def test_q5_digest_with_auto_backend_fails_closed():
    config = _nomic_config()
    config["models"]["embedding_backend"] = "auto"

    assert current_embedding_retrieval_route(config, operation="query") is None


def test_nomic_non_retrieval_operation_has_no_route():
    assert current_embedding_retrieval_route(_nomic_config(), operation="index") is None
