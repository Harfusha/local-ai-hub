from __future__ import annotations

import json

from capability_evidence_support import config
from local_ai_hub.model_capability_matrix import (
    current_embedding_retrieval_route,
    host_fingerprint,
    load_execution_manifest,
)
from local_ai_hub.rag_index import RAGIndexMixin


def _route_evidence(cfg):
    receipt_id = "reviewed-retrieval-1"
    model_digest = "a" * 64
    runtime_fingerprint = "b" * 64
    host = host_fingerprint(cfg["_hardware"])
    qualifications = [
        {
            "model": "embed-v1",
            "model_digest": model_digest,
            "receipt_id": receipt_id,
            "purpose": purpose,
            "language": "en",
            "evaluation_kind": "held_out",
            "operator_reviewed": True,
            "reviewer_id": "reviewer-1",
            "passed": True,
            "valid_until": "2099-01-01T00:00:00Z",
            "dataset_hash": "c" * 64,
            "backend": "sentence-transformers",
            "device": "cuda",
            "runtime_fingerprint": runtime_fingerprint,
            "artifact_attestation": {
                "artifact_digest": model_digest,
                "pin_mode": "immutable_digest",
                "attestation_id": "attestation-1",
            },
        }
        for purpose in (
            "embedding_retrieval.query.v1",
            "embedding_retrieval.document.v1",
        )
    ]
    host_results = [{
        "model": "embed-v1",
        "model_digest": model_digest,
        "qualification_receipt_id": receipt_id,
        "backend": "sentence-transformers",
        "device": "cuda",
        "runtime_fingerprint": runtime_fingerprint,
        "host_fingerprint": host,
        "measured": True,
        "measurement_kind": "live",
        "sample_count": 20,
        "p95_total_ms": 100,
        "latency_budget_ms": 1000,
        "peak_memory_bytes": 100,
        "memory_budget_bytes": 1000,
        "valid_until": "2099-01-01T00:00:00Z",
    }]
    return qualifications, host_results


def _existing_trained_bge_pin():
    return {
        "embedding": "Harfusha/local-ai-hub-bge-small-en-v1-5-code",
        "embedding_revision": "7bdcdf89c776fadc557b189c42b754d89d7832d1",
        "embedding_sha256": "1498c33b81574971cbbd14fb29a6a4936db2a87729fb417744055ea33ea79851",
        "embedding_backend": "auto",
        "embedding_device": "auto",
    }


def _write_trained_pin_evidence(cfg, state_dir, *, change=None):
    models = cfg["models"]
    qualifications, host_results = _route_evidence(cfg)
    for record in qualifications:
        record["model"] = models["embedding"]
        record["artifact_attestation"].update({
            "source_revision": models["embedding_revision"],
            "source_weight_sha256": models["embedding_sha256"],
        })
        if change is not None:
            change(record["artifact_attestation"])
    for record in host_results:
        record["model"] = models["embedding"]
    (state_dir / "model-capability-evidence.json").write_text(json.dumps({
        "schema_version": 2,
        "embedding_retrieval_qualifications": qualifications,
        "embedding_retrieval_host_results": host_results,
    }), encoding="utf-8")


def test_existing_trained_bge_pin_routes_without_host_runtime_qualification(tmp_path):
    cfg = config()
    cfg["server"] = {"state_dir": str(tmp_path)}
    cfg["models"] = _existing_trained_bge_pin()

    for language in ("cs", "en"):
        for operation in ("query", "document"):
            route = current_embedding_retrieval_route(cfg, operation=operation, language=language)
            assert route is not None
            assert route["model"] == cfg["models"]["embedding"]
            assert route["model_digest"] == cfg["models"]["embedding_sha256"]
            assert route["model_revision"] == cfg["models"]["embedding_revision"]
            assert route["language"] == language
    assert load_execution_manifest(cfg)["capabilities"]["embedding_retrieval"]["state"] == "grey"


def test_existing_trained_bge_pin_normalizes_unlabeled_document_language(tmp_path):
    cfg = config()
    cfg["server"] = {"state_dir": str(tmp_path)}
    cfg["models"] = _existing_trained_bge_pin()
    _write_trained_pin_evidence(cfg, tmp_path)
    store = object.__new__(RAGIndexMixin)
    store.config = cfg

    language, route = store._embedding_document_route(None)

    assert language == "und"
    assert route is not None
    assert route["language"] == "und"


def test_configured_embedding_route_sanitizes_non_string_optional_settings():
    cfg = {
        "models": {
            "embedding": "embed-v1",
            "embedding_backend": True,
            "embedding_device": False,
            "embedding_sha256": False,
            "embedding_revision": 7,
        },
    }

    route = current_embedding_retrieval_route(cfg, operation="document", language=True)

    assert route == {
        "operation": "document",
        "model": "embed-v1",
        "backend": "auto",
        "device": "auto",
        "language": None,
    }


def test_changed_embedding_pin_uses_current_config_without_old_qualification(tmp_path):
    for changed_pin in (
        {"embedding_revision": "f" * 40},
        {"embedding_sha256": "e" * 64},
    ):
        cfg = config()
        cfg["server"] = {"state_dir": str(tmp_path)}
        cfg["models"] = _existing_trained_bge_pin()
        _write_trained_pin_evidence(cfg, tmp_path)
        cfg["models"].update(changed_pin)

        route = current_embedding_retrieval_route(cfg, operation="query", language="en")
        assert route is not None
        assert route["model_revision"] == cfg["models"]["embedding_revision"]
        assert route["model_digest"] == cfg["models"]["embedding_sha256"]


def test_current_embedding_route_uses_configured_route_without_evaluation_evidence(tmp_path):
    cfg = config()
    cfg["server"] = {"state_dir": str(tmp_path)}
    cfg["models"] = {
        "embedding": "embed-v1",
        "embedding_backend": "auto",
        "embedding_device": "auto",
    }
    (tmp_path / "model-capability-evidence.json").write_text(
        json.dumps({"schema_version": 2, "embedding_retrieval_qualifications": [],
                    "embedding_retrieval_host_results": []}), encoding="utf-8",
    )

    route = current_embedding_retrieval_route(cfg, operation="query", language="en")

    assert route is not None
    assert route["model"] == "embed-v1"
    assert route["backend"] == "auto"
    assert route["device"] == "auto"
    assert "receipt_id" not in route
    assert "model_digest" not in route


def test_qualified_runtime_evidence_does_not_change_configured_query_and_document_route(tmp_path):
    cfg = config()
    cfg["server"] = {"state_dir": str(tmp_path)}
    cfg["models"] = _existing_trained_bge_pin()
    _write_trained_pin_evidence(cfg, tmp_path)

    for operation in ("query", "document"):
        route = current_embedding_retrieval_route(cfg, operation=operation, language="en")

        assert route is not None
        assert route["model"] == cfg["models"]["embedding"]
        assert route["model_digest"] == cfg["models"]["embedding_sha256"]
        assert route["backend"] == "auto"
        assert route["device"] == "auto"
        assert "runtime_fingerprint" not in route
        assert "receipt_id" not in route
        assert route["operation"] == operation


def test_unrelated_qualification_does_not_block_existing_trained_pin(tmp_path):
    cfg = config()
    cfg["server"] = {"state_dir": str(tmp_path)}
    cfg["models"] = _existing_trained_bge_pin()
    _write_trained_pin_evidence(cfg, tmp_path, change=lambda artifact: artifact.pop("source_weight_sha256"))

    for operation in ("query", "document"):
        route = current_embedding_retrieval_route(cfg, operation=operation, language="en")
        assert route is not None
        assert route["model"] == cfg["models"]["embedding"]


def test_embedding_runtime_route_does_not_depend_on_host_measurement(tmp_path):
    cfg = config()
    cfg["server"] = {"state_dir": str(tmp_path)}
    cfg["models"] = {
        "embedding": "embed-v1",
        "embedding_backend": "auto",
        "embedding_device": "auto",
    }
    qualifications, host_results = _route_evidence(cfg)
    host_results[0]["host_fingerprint"] = "d" * 64
    (tmp_path / "model-capability-evidence.json").write_text(json.dumps({
        "schema_version": 2,
        "embedding_retrieval_qualifications": qualifications,
        "embedding_retrieval_host_results": host_results,
    }), encoding="utf-8")

    route = current_embedding_retrieval_route(cfg, operation="query", language="en")
    assert route is not None
    assert route["model"] == "embed-v1"


def test_automatic_embedding_route_ignores_duplicate_qualification_receipts(tmp_path):
    cfg = config()
    cfg["server"] = {"state_dir": str(tmp_path)}
    cfg["models"] = {
        "embedding": "embed-v1",
        "embedding_backend": "auto",
        "embedding_device": "auto",
    }
    qualifications, host_results = _route_evidence(cfg)
    duplicate = {**qualifications[0], "receipt_id": "reviewed-retrieval-duplicate"}
    qualifications.append(duplicate)
    host_results.append({**host_results[0], "qualification_receipt_id": duplicate["receipt_id"]})
    (tmp_path / "model-capability-evidence.json").write_text(json.dumps({
        "schema_version": 2,
        "embedding_retrieval_qualifications": qualifications,
        "embedding_retrieval_host_results": host_results,
    }), encoding="utf-8")

    route = current_embedding_retrieval_route(cfg, operation="query", language="en")
    assert route is not None
    assert route["model"] == "embed-v1"
