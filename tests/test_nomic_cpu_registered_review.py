"""Offline review of a registered CPU candidate using the real service/runner."""
from copy import deepcopy
import hashlib
import json
from types import SimpleNamespace

import threading

from local_ai_hub import embeddings, model_capability_matrix, nomic_managed_owner as native
from local_ai_hub import service_repository
from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256
from local_ai_hub.request_budget import execution_budget_scope
from tests.test_nomic_cpu_holdout_incumbent import heldout as cpu_owner_fixture  # noqa: F401
from tests.test_nomic_holdout_adapter import _holdout_bytes
from tools import qualify_embedding_retrieval as qualification


def test_registered_cpu_report_review_rejects_contradictory_lifecycle(cpu_owner_fixture, monkeypatch, tmp_path):
    heldout = cpu_owner_fixture
    raw = _holdout_bytes()
    dataset_sha = hashlib.sha256(raw).hexdigest()
    observation = heldout.runtime
    manifest_sha = observation["runtime_manifest_sha256"]

    class ReviewOwner(native.NomicManagedOwner):
        def embed(self, texts, **kwargs):
            result = super().embed(texts, **kwargs)
            language, index = texts[0].split()[-2:]
            dimension = int(index) + (20 if language == "en" else 0)
            vector = [0.0] * 256
            vector[dimension] = 1.0
            result["embeddings"] = [vector]
            return result

    monkeypatch.setattr(native, "NomicManagedOwner", ReviewOwner)
    monkeypatch.setattr(embeddings, "EmbeddingModel", SimpleNamespace)
    monkeypatch.setattr(model_capability_matrix, "host_fingerprint", lambda _: observation["host_fingerprint"])
    service = object.__new__(service_repository.ServiceRepositoryMixin)
    service.config = heldout.config
    service.embeddings = heldout.embedder
    service._run_embedding_route = lambda owner, callback, **kw: callback(threading.Event())
    attestation = dict(heldout.attestation, dataset_sha256=dataset_sha)
    expiry = attestation["valid_until"]
    with execution_budget_scope(heldout.limits) as budget:
        response = service.evaluate_nomic_embedding_candidate_holdout(
            raw, expected_device="cpu", run_id="a" * 32,
            approved_runtime_manifest_sha256=manifest_sha, runtime_manifest_raw=heldout.raw,
            heldout_attestation=attestation, valid_until=expiry)
    assert response["success"] is True, response
    assert len(heldout.calls) == 80
    dataset_path, candidate, policy_path = (tmp_path / name for name in ("dataset", "candidate", "policy"))
    dataset_path.write_bytes(raw)
    measurement = response["candidate_measurement"]
    policy = {
        "schema": "embedding_retrieval_reviewer_policy.v1", "decision": "approve_candidate",
        "reviewer_id": "reviewer", "expires_at": expiry,
        "bindings": {**measurement["producer"], "dataset_sha256": dataset_sha, "run_id": "a" * 32,
                     "model_tree_sha256": NOMIC_Q5_SHA256, "host_fingerprint": observation["host_fingerprint"],
                     **{field: measurement[field] for field in (
                         "terminal_sha256", "operator_attestation_sha256", "runtime_manifest_sha256",
                         "runtime_roster_sha256", "cpu_capabilities_sha256")}},
        "dataset_review": {"operator_id": "operator-1", "held_out_confirmed": True, "label_provenance": "fixture"},
        "quality_thresholds_by_language": {
            lang: {"min_case_count": 20, "minimums": dict.fromkeys(qualification.RETRIEVAL_METRICS, 0.1)}
            for lang in ("cs", "en")},
        "candidate_measurement_limits": {
            "max_query_embedding_p95_ms": 1000, "max_retained_job_peak_bytes": 1_000_000,
            "by_role_and_language": {
                role: {lang: {"latency_budget_ms": 1000, "memory_budget_bytes": 1_000_000}
                       for lang in ("cs", "en")} for role in ("query", "document")}},
    }

    def review(report):
        candidate.write_text(json.dumps(report), encoding="utf-8")
        policy["bindings"]["candidate_report_sha256"] = hashlib.sha256(candidate.read_bytes()).hexdigest()
        policy_path.write_text(json.dumps(policy), encoding="utf-8")
        return qualification.review_candidate_report(candidate, dataset_path, policy_path)

    checked = review(response)
    assert checked["review_result"] == "candidate_review_passed", checked["reasons"]
    assert checked["activation_allowed"] is False
    assert len(checked["observations"]["measurement_groups"]) == 4
    usage = budget.snapshot()["usage"]
    response["measurement_budget_usage"] = {key: usage[key] for key in (
        "physical_calls", "physical_input_tokens", "auxiliary_calls", "auxiliary_input_tokens")}
    assert review(response)["review_result"] == "candidate_review_passed"
    for field, value in (
        ("run_id", "b" * 32), ("synthetic_only", True), ("request_count", 80.0),
        ("operation_not_started", True), ("terminal", False), ("retryable", True),
        ("candidate_measurement.cuda_session", {}),
        ("candidate_measurement.peak_memory_bytes", float(measurement["peak_memory_bytes"])),
        ("measurement_budget_usage.physical_calls", 0), ("measurement_budget_usage.physical_calls", 80.0),
        ("measurement_budget_usage.auxiliary_input_tokens", 40959), ("measurement_budget_usage", None),
        ("candidate_status", "qualified"), ("model", {"tree_sha256": "b" * 64}),
    ):
        contradictory = deepcopy(response)
        parent, _, key = field.rpartition(".")
        (contradictory[parent] if parent else contradictory)[key] = value
        rejected = review(contradictory)
        assert rejected["review_result"] == "candidate_review_incomplete", (field, rejected)
        assert "measurement_groups" not in rejected.get("observations", {}), field
