from __future__ import annotations

import hashlib
import json
import threading
from unittest.mock import patch

from local_ai_hub import service_repository


def _holdout_bytes() -> bytes:
    documents = [
        {"document_id": f"d-{language}-{index}",
         "text": f"doc {language} {index}", "language": language}
        for language in ("cs", "en") for index in range(20)
    ]
    cases = [
        {"case_id": f"q-{language}-{index}", "text": f"query {language} {index}",
         "language": language, "relevant_document_ids": [f"d-{language}-{index}"],
         "judged_negative_document_ids": [row["document_id"] for row in documents
                                           if row["document_id"] != f"d-{language}-{index}"]}
        for language in ("cs", "en") for index in range(20)
    ]
    return json.dumps({
        "schema": "embedding_retrieval_dataset.v1", "held_out": True,
        "operator_id": "operator-1", "dataset_role": "holdout", "label_scope": "document",
        "documents": documents, "cases": cases,
    }, separators=(",", ":")).encode()


def test_holdout_adapter_uses_one_registered_owner_and_releases_vectors():
    class FakeEmbeddingModel:
        def __init__(self, config):
            self.config = config

    config = {"_hardware": {"fixture": True}}
    owner = FakeEmbeddingModel(config)
    service = object.__new__(service_repository.ServiceRepositoryMixin)
    service.config = config
    service.embeddings = owner
    route_calls = []

    def run_route(actual_owner, callback, *, wait_timeout, require_current_owner):
        route_calls.append((actual_owner, wait_timeout, require_current_owner))
        return callback(threading.Event())

    service._run_embedding_route = run_route
    raw = _holdout_bytes()
    dataset_sha = hashlib.sha256(raw).hexdigest()
    attestation = {
        "schema": "nomic_operator_heldout_attestation.v1", "operator_id": "operator-1",
        "dataset_sha256": dataset_sha, "held_out_confirmed": True,
        "label_provenance": "Fixture assertion for adapter contract tests",
        "attested_at": "2026-12-30T00:00:00+00:00", "valid_until": "2030-01-01T00:00:00+00:00",
    }
    returned_vectors = []
    captured = {}

    def run_owner(actual_owner, **kwargs):
        captured.update(kwargs)
        requests = kwargs["requests"]
        planned = [{
            "request_id": row["request_id"], "role": row["role"], "language": row["language"],
            "input_sha256": hashlib.sha256(row["text"].encode()).hexdigest(), "item_count": 1,
        } for row in requests]
        vectors = {}
        for document in requests:
            if document["role"] != "document":
                continue
            identifier = document["text"].rsplit(" ", 1)[-1]
            vector = [0.0] * 256
            vector[int(identifier)] = 1.0
            vectors[(document["language"], identifier)] = vector
            returned_vectors.append({"request_id": document["request_id"],
                                     "role": document["role"], "language": document["language"],
                                     "embedding": vector})
        for query in requests:
            if query["role"] != "query":
                continue
            identifier = query["text"].rsplit(" ", 1)[-1]
            vector = [0.0] * 256
            vector[int(identifier)] = 1.0
            returned_vectors.append({"request_id": query["request_id"],
                                     "role": query["role"], "language": query["language"],
                                     "embedding": vector})
        return {"success": True, "candidate_only": True, "production_authorized": False,
                "device": "cuda:0", "metadata": {
                    "dataset_sha256": dataset_sha, "run_id": kwargs["run_id"], "device": "cuda:0",
                    "owner_receipt": {}, "planned_requests": planned, "observation": {}, "terminal": {},
                    "observation_sha256": "a" * 64, "terminal_sha256": "b" * 64,
                    "host_fingerprint": "c" * 64, "started_at": kwargs["valid_until"],
                    "valid_until": kwargs["valid_until"],
                    "operator_attestation": {"attestation_sha256": "d" * 64,
                                             "provenance_status": "unverified_operator_assertion"}},
                "rankings_vectors": returned_vectors}

    def collect(**kwargs):
        return {"owner_identity_sha256": "e" * 64, "runtime_fingerprint": "f" * 64,
                "host_fingerprint": "c" * 64, "cold_load_ms": 19.0, "peak_memory_bytes": 1024,
                "requests": [{**row, "total_ms": 2.0} for row in kwargs["planned_requests"]]}

    with (patch.object(service_repository, "current_execution_budget", return_value=object()),
          patch("local_ai_hub.embeddings.EmbeddingModel", FakeEmbeddingModel),
          patch("local_ai_hub.model_capability_matrix.host_fingerprint", return_value="c" * 64),
          patch("local_ai_hub.nomic_candidate_execution.run_nomic_heldout_candidate", side_effect=run_owner),
          patch("local_ai_hub.nomic_candidate_measurements.collect_candidate_session", side_effect=collect)):
        result = service.evaluate_nomic_embedding_candidate_holdout(
            raw, expected_device="cuda:0", run_id="a" * 32,
            approved_runtime_manifest_sha256="1" * 64, runtime_manifest_raw=b"manifest",
            heldout_attestation=attestation, valid_until=attestation["valid_until"])

    assert result["success"] is True
    assert result["candidate_only"] is True
    assert result["production_authorized"] is False
    assert result["qualification_receipt_issued"] is False
    assert result["activation_allowed"] is False
    assert result["request_count"] == 80
    assert result["retrieval_metrics"]["recall_at_5"] == 1.0
    assert result["candidate_measurement"]["peak_memory_bytes"] == 1024
    assert "embeddings" not in result
    assert route_calls == [(owner, 600.0, True)]
    assert len(captured["requests"]) == 80
    assert all(not request["text"] for request in captured["requests"])
    assert all(not row["embedding"] for row in returned_vectors)


def test_cpu_holdout_is_rejected_before_owner_route():
    service = object.__new__(service_repository.ServiceRepositoryMixin)
    service.config = {}
    service.embeddings = None
    service._run_embedding_route = lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("owner called"))
    with patch.object(service_repository, "current_execution_budget", return_value=object()):
        result = service.evaluate_nomic_embedding_candidate_holdout(
            _holdout_bytes(), expected_device="cpu", run_id="a" * 32,
            approved_runtime_manifest_sha256="1" * 64, runtime_manifest_raw=b"manifest",
            heldout_attestation={}, valid_until="2030-01-01T00:00:00+00:00")
    assert result["success"] is False
    assert result["operation_not_started"] is True
    assert result["terminal"] is True
    assert result["error_code"] == "nomic_holdout_candidate_input_invalid"
