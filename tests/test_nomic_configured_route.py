from __future__ import annotations

from copy import deepcopy

import pytest

from local_ai_hub.nomic_contract import NOMIC_V2_MOE_MODEL, nomic_input_protocol_id
from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256
from local_ai_hub.nomic_managed_retrieval import (
    configured_nomic_retrieval_route,
    qualified_nomic_retrieval_route,
)


def _config(tmp_path):
    url = "http://127.0.0.1:12440"
    return {
        "server": {"state_dir": str(tmp_path / "state"), "port": 11435},
        "mcp_http": {"enabled": True, "port": 11436},
        "features": {"rag": True, "local_models": True},
        "models": {
            "embedding": NOMIC_V2_MOE_MODEL,
            "embedding_backend": "llama_cpp",
            "embedding_device": "cuda:0",
            "embedding_digest": NOMIC_Q5_SHA256,
            "embedding_url": url,
            "embedding_normalized": True,
            "embedding_dimension": 256,
            "embedding_input_protocol": nomic_input_protocol_id(256),
            "allow_hf_downloads": False,
            "embedding_precision_contract": "",
        },
        "cpu_retrieval": {
            "embedding_dimension": 256,
            "embedding_max_seq_length": 512,
            "embedding_batch_size": 64,
        },
        "nomic_retrieval": {
            "enabled": True,
            "model_dir": str(tmp_path / "models"),
            "url": url,
        },
        # Deliberately empty: production route resolution must not require
        # candidate evaluation receipts or host qualification evidence.
        "embedding_retrieval_qualifications": [],
        "embedding_retrieval_host_results": [],
    }


def test_configured_route_uses_exact_declared_model_without_qualification_receipts(tmp_path):
    route = configured_nomic_retrieval_route(_config(tmp_path), operation="query", language=" EN ")

    assert route is not None
    assert route["model"] == NOMIC_V2_MOE_MODEL
    assert route["backend"] == "llama_cpp"
    assert route["device"] == "cuda:0"
    assert route["model_digest"] == NOMIC_Q5_SHA256
    assert route["embedding_space_id"]
    assert route["language"] == "en"
    assert route["operation"] == "query"
    assert "qualification_id" not in route
    assert "paired_qualification_id" not in route
    assert "runtime_fingerprint" not in route


@pytest.mark.parametrize("mutation", [
    "missing_declaration",
    "invalid_declaration",
    "wrong_model",
    "conflicting_endpoint",
    "downloads_enabled",
])
def test_configured_route_fails_closed_for_invalid_contract(tmp_path, mutation):
    config = deepcopy(_config(tmp_path))
    if mutation == "missing_declaration":
        config.pop("nomic_retrieval")
    elif mutation == "invalid_declaration":
        config["nomic_retrieval"]["unexpected"] = True
    elif mutation == "wrong_model":
        config["models"]["embedding"] = "Harfusha/local-ai-hub-bge-small-en-v1-5-code"
    elif mutation == "conflicting_endpoint":
        config["nomic_retrieval"]["url"] = "http://127.0.0.1:11435"
    elif mutation == "downloads_enabled":
        config["models"]["allow_hf_downloads"] = True

    assert configured_nomic_retrieval_route(config, operation="document") is None


def test_qualified_candidate_helper_still_requires_reviewed_evidence(tmp_path, monkeypatch):
    from local_ai_hub import model_capability_matrix

    monkeypatch.setattr(model_capability_matrix, "load_capability_evidence", lambda _config: {})

    assert qualified_nomic_retrieval_route(_config(tmp_path), operation="query") is None


def test_configured_production_runner_does_not_consult_candidate_qualification(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from local_ai_hub import nomic_candidate_execution, nomic_managed_retrieval

    seen = {}

    def run_owned(embedder, texts, **kwargs):
        seen["embedder"] = embedder
        seen["texts"] = texts
        seen.update(kwargs)
        return {"success": True, "embeddings": [[0.0] * 256 for _ in texts]}

    monkeypatch.setattr(nomic_candidate_execution, "_run_owned_nomic", run_owned)
    monkeypatch.setattr(
        nomic_managed_retrieval,
        "qualified_nomic_retrieval_route",
        lambda *_args, **_kwargs: pytest.fail("production route must not require candidate receipts"),
    )
    embedder = SimpleNamespace(config=_config(tmp_path))

    result = nomic_managed_retrieval.run_nomic_managed_retrieval(
        embedder, ["bounded test input"], query=True, priority=1,
        wait_timeout_seconds=10.0, cancel_event=None, language="en",
    )

    assert result["success"] is True
    assert seen["embedder"] is embedder
    assert seen["expected_model_digest"] == NOMIC_Q5_SHA256
    assert seen["retrieval_route"]["model"] == NOMIC_V2_MOE_MODEL
    assert "qualification_id" not in seen["retrieval_route"]


def test_rag_index_uses_configured_nomic_route_without_qualification_receipts(tmp_path, monkeypatch):
    from local_ai_hub import model_capability_matrix, nomic_managed_retrieval
    from local_ai_hub.rag_index import RAGIndexMixin

    monkeypatch.setattr(
        model_capability_matrix,
        "load_capability_evidence",
        lambda _config: pytest.fail("configured Nomic route must not request qualification evidence"),
    )
    config = _config(tmp_path)
    probe = type("Probe", (RAGIndexMixin,), {"config": config})()

    route = probe._embedding_retrieval_route("document", language="und")

    assert route == nomic_managed_retrieval.configured_nomic_retrieval_route(
        config, operation="document", language="und",
    )
    assert route is not None
    assert route["embedding_space_id"]
