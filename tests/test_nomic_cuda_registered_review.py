import pytest

from local_ai_hub.embedding_retrieval_eval import parse_heldout_retrieval_dataset
from local_ai_hub.nomic_candidate_measurements import RUNTIME_ROSTER_SHA
from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256
from tests.test_nomic_holdout_adapter import _holdout_bytes
from tools import qualify_embedding_retrieval as qualification


@pytest.fixture
def cuda_report(monkeypatch):
    # Exercise the outer registered contract and actual CUDA report binding.
    # Only the inner owner-session replay is mocked. No native evidence is implied.
    import local_ai_hub.nomic_candidate_measurements as measurements

    raw = _holdout_bytes()
    dataset, digest = parse_heldout_retrieval_dataset(raw)
    run_id = "a" * 32
    expected = qualification._holdout_request_identities(dataset, run_id)
    session = {
        "run_id": run_id, "dataset_sha256": digest, "host_fingerprint": "c" * 64,
        "runtime_fingerprint": "d" * 64, "owner_identity_sha256": "e" * 64,
        "terminal_sha256": "f" * 64, "observation_sha256": "1" * 64,
        "cold_load_ms": 10.0, "peak_memory_bytes": 1024, "peak_memory_basis": "fixture",
        "requests": [{"request_id": request_id, "role": role, "language": language,
                      "input_sha256": input_sha, "item_count": 1, "total_ms": 2.0}
                     for request_id, (role, language, input_sha) in expected.items()],
    }
    monkeypatch.setattr(measurements, "collect_candidate_session", lambda **kwargs: session)
    public = [{"request_id": row["request_id"], "role": row["role"], "language": row["language"],
               "input_sha256": row["input_sha256"], "latency_ms": row["total_ms"],
               "owner_identity_sha256": session["owner_identity_sha256"],
               "runtime_fingerprint": session["runtime_fingerprint"],
               "cleanup_confirmed": True, "cleanup_receipt_id": None} for row in session["requests"]]
    measurement = {key: session[key] for key in (
        "owner_identity_sha256", "terminal_sha256", "observation_sha256",
        "cold_load_ms", "peak_memory_bytes", "peak_memory_basis")}
    measurement.update(runtime_manifest_sha256=RUNTIME_ROSTER_SHA, cuda_session={},
                       provenance_status="unverified_operator_assertion",
                       operator_attestation_sha256="2" * 64, producer={"service_sha256": "3" * 64,
                       "source_sha256": "4" * 64, "evaluator_sha256": "5" * 64})
    result = {
        "schema": "nomic_embedding_retrieval_candidate.v1", "success": True,
        "terminal": True, "retryable": False, "operation_not_started": False,
        "request_not_sent": False, "synthetic_only": False,
        "candidate_only": True, "production_authorized": False, "cleanup_confirmed": True,
        "backend": "llama_cpp", "device": "cuda:0", "run_id": run_id,
        "dataset_sha256": digest, "operator_id": dataset["operator_id"],
        "held_out_claimed_by_operator": True, "request_count": len(public), "requests": public,
        "retrieval_judgment_scope": "full_relevance", "model_digest": NOMIC_Q5_SHA256,
        "host_fingerprint": session["host_fingerprint"], "runtime_fingerprint": session["runtime_fingerprint"],
        "candidate_measurement": measurement,
    }
    return result, raw


def test_registered_cuda_valid_outer_contract(cuda_report):
    result, raw = cuda_report
    reviewed = qualification._registered_nomic_report(result, raw)
    assert reviewed["candidate_status"] == "candidate_only"
    assert reviewed["run_id"] == result["run_id"]
    assert reviewed["production_authorized"] is False


@pytest.mark.parametrize("field,value", [
    ("terminal", False), ("operation_not_started", True), ("request_not_sent", True),
    ("retryable", True), ("synthetic_only", True), ("run_id", "b" * 32),
    ("cleanup_unconfirmed", True),
])
def test_registered_cuda_rejects_contradictory_lifecycle(cuda_report, field, value):
    result, raw = cuda_report
    result[field] = value
    with pytest.raises(ValueError):
        qualification._registered_nomic_report(result, raw)


@pytest.mark.parametrize("field", ["cpu_terminal_receipt", "cpu_runtime_receipt"])
def test_registered_cuda_rejects_cpu_receipt_injection(cuda_report, field):
    result, raw = cuda_report
    result["candidate_measurement"][field] = {}
    with pytest.raises(ValueError):
        qualification._registered_nomic_report(result, raw)
