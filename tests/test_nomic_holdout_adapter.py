from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from local_ai_hub import service_repository
from local_ai_hub.nomic_candidate_measurements import RUNTIME_ROSTER_SHA
from local_ai_hub.nomic_retrieval_config import nomic_cuda_runtime_fingerprint


def _holdout_bytes(per_language=20, *, typed=False) -> bytes:
    documents = [
        {"document_id": f"d-{language}-{index}",
         "text": f"doc\r\n{language} {index}", "language": language}
        for language in ("cs", "en") for index in range(per_language)
    ]
    cases = [
        {"case_id": f"q-{language}-{index}", "text": f"query {language} {index}",
         "language": language, "relevant_document_ids": [f"d-{language}-{index}"],
         "judged_negative_document_ids": [row["document_id"] for row in documents
                                           if row["document_id"] != f"d-{language}-{index}"]}
        for language in ("cs", "en") for index in range(per_language)
    ]
    if typed:
        for index, case in enumerate(cases):
            case["content_type"] = "code" if index % 2 == 0 else "text"
            if case["content_type"] == "text":
                # Both languages share the same synthetic vector for this number.
                other = "en" if case["language"] == "cs" else "cs"
                equivalent = f"d-{other}-{index % per_language}"
                case["relevant_document_ids"].append(equivalent)
                case["judged_negative_document_ids"].remove(equivalent)
    return json.dumps({
        "schema": "embedding_retrieval_dataset.v2" if typed else "embedding_retrieval_dataset.v1",
        "held_out": True,
        "operator_id": "operator-1", "dataset_role": "holdout", "label_scope": "document",
        "documents": documents, "cases": cases,
    }, separators=(",", ":")).encode()


@pytest.mark.parametrize("section,prefix", [("cases", "search_query: "), ("documents", "search_document: ")])
@pytest.mark.parametrize("invalid", ["relabeled", "nested", "empty"])
def test_holdout_rejects_nonindependent_input_before_dispatch_and_replay(section, prefix, invalid):
    from tools.qualify_embedding_retrieval import _holdout_request_identities

    dataset = json.loads(_holdout_bytes())
    rows = dataset[section]
    rows[20]["text"] = {
        "relabeled": prefix + rows[0]["text"].upper(),
        "nested": prefix + prefix + "foreign",
        "empty": prefix,
    }[invalid]
    with pytest.raises(ValueError, match="candidate_heldout_"):
        _holdout_request_identities(dataset, "a" * 32)
    raw = json.dumps(dataset).encode()
    now = datetime.now(timezone.utc)
    expiry = (now + timedelta(minutes=10)).isoformat()
    attestation = {
        "schema": "nomic_operator_heldout_attestation.v1", "operator_id": "operator-1",
        "dataset_sha256": hashlib.sha256(raw).hexdigest(), "held_out_confirmed": True,
        "label_provenance": "Fixture assertion for adapter contract tests",
        "attested_at": now.isoformat(), "valid_until": expiry,
    }
    service = object.__new__(service_repository.ServiceRepositoryMixin)
    service.config = {}
    service._run_embedding_route = lambda *_a, **_kw: pytest.fail("unexpected model dispatch")
    with patch.object(service_repository, "current_execution_budget", return_value=object()):
        result = service.evaluate_nomic_embedding_candidate_holdout(
            raw, expected_device="cuda:0", run_id="a" * 32,
            approved_runtime_manifest_sha256=RUNTIME_ROSTER_SHA, runtime_manifest_raw=b"manifest",
            heldout_attestation=attestation, valid_until=expiry)
    assert result["error_code"] == "nomic_holdout_dataset_or_attestation_invalid"
    assert result["operation_not_started"] is True and result["production_authorized"] is False


@pytest.mark.parametrize("producer_case", ["valid", "typed", "missing", "wrong_digest", "unverified", "wrong_manifest",
                                           "wrong_input", "duplicate_request", "wrong_expiry", "wrong_item_count",
                                           "reordered", "partial", "cleanup_unknown", "failure_vectors",
                                           "stale_startup", "unknown_startup", "source_changed", "unreadable",
                                           "late_cancel", "late_shutdown", "claimed_unsent", "claimed_not_started",
                                           "nonterminal_success", "late_owner_change", "conflicting_failure"])
def test_holdout_adapter_uses_one_registered_owner_and_releases_vectors(producer_case, tmp_path):
    class FakeEmbeddingModel:
        def __init__(self, config):
            self.config = config

    config = {"_hardware": {"fixture": True}}
    owner = FakeEmbeddingModel(config)
    service = object.__new__(service_repository.ServiceRepositoryMixin)
    service.config = config
    service.embeddings = owner
    if producer_case in {"valid", "stale_startup", "unknown_startup", "source_changed", "unreadable"}:
        service._managed_startup_source_sha256 = None if producer_case == "unknown_startup" else "a" * 64
    fingerprints = {
        "stale_startup": ["b" * 64],
        "source_changed": ["a" * 64, "b" * 64],
        "unreadable": [OSError("unavailable")],
    }.get(producer_case, ["a" * 64, "a" * 64])
    route_calls = []
    cancelled = threading.Event()

    def run_route(actual_owner, callback, *, wait_timeout, require_current_owner):
        route_calls.append((actual_owner, wait_timeout, require_current_owner))
        shutdown = threading.Event()
        result = callback(shutdown)
        if producer_case == "late_cancel":
            cancelled.set()
        if producer_case == "late_owner_change":
            service.embeddings = FakeEmbeddingModel(config)
        if producer_case == "late_shutdown":
            shutdown.set()
        if producer_case == "claimed_unsent":
            result["request_not_sent"] = True
        if producer_case == "claimed_not_started":
            result["operation_not_started"] = True
        if producer_case == "nonterminal_success":
            result["terminal"] = False
        return result

    service._run_embedding_route = run_route
    raw = _holdout_bytes(typed=producer_case == "typed")
    dataset_sha = hashlib.sha256(raw).hexdigest()
    now = datetime.now(timezone.utc)
    valid_until = (now + timedelta(minutes=10)).isoformat()
    attestation = {
        "schema": "nomic_operator_heldout_attestation.v1", "operator_id": "operator-1",
        "dataset_sha256": dataset_sha, "held_out_confirmed": True,
        "label_provenance": "Fixture assertion for adapter contract tests",
        "attested_at": now.isoformat(), "valid_until": valid_until,
    }
    returned_vectors = []
    captured = {}

    def run_owner(actual_owner, **kwargs):
        from local_ai_hub.nomic_candidate_measurements import (
            PEAK_BASIS, RUNTIME_ROSTER_SHA, _TERMINAL_FLAGS, canonical_digest, owner_identity,
            nomic_cuda_runtime_fingerprint,
        )
        from local_ai_hub.nomic_contract import apply_nomic_prefix, NOMIC_V2_MOE_MODEL, nomic_input_protocol_id
        from local_ai_hub.nomic_managed_owner import (
            NOMIC_CUDA_ENGINE_SHA256, NOMIC_CUDA_BUILD, NOMIC_OWNED_EXECUTION_PROTOCOL,
        )
        from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256

        captured.update(kwargs)
        requests = kwargs["requests"]
        planned = [{
            "request_id": row["request_id"], "role": row["role"], "language": row["language"],
            "input_sha256": canonical_digest([apply_nomic_prefix(
                row["text"].replace("\r\n", "\n"), query=row["role"] == "query")]), "item_count": 1,
        } for row in requests]
        if producer_case == "reordered":
            planned.reverse()
        if producer_case == "wrong_input":
            planned[0]["input_sha256"] = "0" * 64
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
        producer = {"schema": attestation["schema"], "operator_id": attestation["operator_id"],
                    "attestation_sha256": canonical_digest(attestation),
                    "provenance_status": "unverified_operator_assertion"}
        if producer_case == "missing":
            producer = None
        elif producer_case == "wrong_digest":
            producer["attestation_sha256"] = "0" * 64
        elif producer_case == "unverified":
            producer["provenance_status"] = "verified"
        receipt = {
            "model": NOMIC_V2_MOE_MODEL, "model_digest": NOMIC_Q5_SHA256,
            "engine_sha256": NOMIC_CUDA_ENGINE_SHA256, "build_info": NOMIC_CUDA_BUILD,
            "runtime_fingerprint": nomic_cuda_runtime_fingerprint(),
            "device": "CUDA0", "alias": "fixture", "gpu_identity": "d" * 64,
            "native_process_identity": [123, 456], "reservation_generation": "e" * 32,
            "embedding_execution_protocol": NOMIC_OWNED_EXECUTION_PROTOCOL,
            "embedding_input_protocol": nomic_input_protocol_id(256),
            "embedding_dimension": 256, "embedding_normalized": True,
        }
        owner_hash = canonical_digest(owner_identity(receipt))
        terminal = {
            "schema": "nomic_wide_stock_cuda_terminal_v1", "owner_identity_sha256": owner_hash,
            "runtime_manifest_sha256": RUNTIME_ROSTER_SHA, "owner_trace_sha256": "a" * 64,
            "resource_receipt_sha256": "b" * 64, "runtime_closure_receipt_sha256": "d" * 64,
            "guard": [], **dict.fromkeys(_TERMINAL_FLAGS, True),
        }
        measured_at = datetime.now(timezone.utc)
        if producer_case == "wrong_item_count":
            planned[0]["item_count"] = 2
        measured = []
        for i, plan in enumerate(planned):
            begin = 1000000 + i * 3000000
            measured.append({
                **plan, "query": plan["role"] == "query", "load_state": "cold" if i == 0 else "warm",
                "started_ns": begin, "completed_ns": begin + 2000000,
                "owner_result_identity_sha256": canonical_digest({
                    "owner_identity_sha256": owner_hash, "plan": plan, "dimension": 256,
                    "normalized": True, "query": plan["role"] == "query",
                }), "result_verified": True,
            })
        if producer_case == "duplicate_request":
            measured.append(dict(measured[0]))
        observation = {
            "schema": "nomic_owned_candidate_measurement.v1", "run_id": kwargs["run_id"],
            "dataset_sha256": dataset_sha, "host_fingerprint": "c" * 64,
            "runtime_fingerprint": nomic_cuda_runtime_fingerprint(), "owner_identity_sha256": owner_hash,
            "terminal_sha256": canonical_digest(terminal), "resource_receipt_sha256": "b" * 64,
            "cold_started_ns": 1100000, "ready_ns": 1200000, "terminal_ns": 250000000,
            "peak_memory_bytes": 1024, "peak_memory_basis": PEAK_BASIS,
            "peak_observed_on_retained_job": True, "measured_at": measured_at.isoformat(),
            "requests": measured,
        }
        if producer_case == "conflicting_failure":
            return {"success": False, "terminal": True, "retryable": True, "operation_not_started": True,
                    "request_not_sent": True, "cleanup_confirmed": True, "cleanup_unconfirmed": True,
                    "error_code": "nomic_cpu_cleanup_unconfirmed", "rankings_vectors": returned_vectors}
        if producer_case == "failure_vectors":
            return {"success": False, "terminal": False, "outcome_unknown": True,
                    "cleanup_unconfirmed": True, "error_code": "nomic_cpu_cleanup_unconfirmed",
                    "rankings_vectors": returned_vectors, "metadata": {"requests": requests}}
        return {"success": True, "candidate_only": True, "production_authorized": False,
                "cleanup_confirmed": producer_case != "cleanup_unknown", "partial": producer_case == "partial",
                "device": "cuda:0", "metadata": {
                    "runtime_manifest_sha256": ("0" * 64 if producer_case == "wrong_manifest"
                                                else kwargs["approved_runtime_manifest_sha256"]),
                    "dataset_sha256": dataset_sha, "run_id": kwargs["run_id"], "device": "cuda:0",
                    "owner_receipt": receipt, "planned_requests": planned, "observation": observation, "terminal": terminal,
                    "observation_sha256": canonical_digest(observation), "terminal_sha256": canonical_digest(terminal),
                    "host_fingerprint": "c" * 64, "started_at": (measured_at - timedelta(seconds=1)).isoformat(),
                    "valid_until": ((now + timedelta(hours=1)).isoformat() if producer_case == "wrong_expiry"
                                    else kwargs["valid_until"]),
                    "operator_attestation": producer},
                "rankings_vectors": returned_vectors}

    with (patch("local_ai_hub.runtime_source_identity.package_source_fingerprint", side_effect=fingerprints),
          patch.object(service_repository, "current_execution_budget", return_value=object()),
          patch("local_ai_hub.embeddings.EmbeddingModel", FakeEmbeddingModel),
          patch("local_ai_hub.model_capability_matrix.host_fingerprint", return_value="c" * 64),
          patch("local_ai_hub.nomic_candidate_execution.run_nomic_heldout_candidate", side_effect=run_owner)):
        result = service.evaluate_nomic_embedding_candidate_holdout(
            raw, expected_device="cuda:0", run_id="a" * 32,
            approved_runtime_manifest_sha256=RUNTIME_ROSTER_SHA, runtime_manifest_raw=b"manifest",
            heldout_attestation=attestation, valid_until=attestation["valid_until"], cancel_event=cancelled)

    if producer_case in {"late_cancel", "late_shutdown", "late_owner_change"}:
        assert result["success"] is False and result["cancelled"] is True
        assert result["terminal"] is True and result["cleanup_confirmed"] is True
        assert not result.get("operation_not_started") and not result.get("request_not_sent")
        assert "retrieval_metrics" not in result and "candidate_measurement" not in result
        assert returned_vectors and all(not row["embedding"] for row in returned_vectors)
        return
    if producer_case in {"stale_startup", "unknown_startup", "unreadable"}:
        assert result["success"] is False and result["operation_not_started"] is True
        assert result["error_code"] == "nomic_holdout_startup_source_unverified"
        assert not route_calls
        return
    if producer_case == "source_changed":
        assert len(route_calls) == 1 and returned_vectors
    if producer_case == "conflicting_failure":
        assert result["retryable"] is False
        assert not result.get("operation_not_started") and not result.get("request_not_sent")
        assert not result.get("cleanup_confirmed")
    if producer_case in {"failure_vectors", "conflicting_failure"}:
        assert result["success"] is False and result["outcome_unknown"] is True
        assert "rankings_vectors" not in result and "metadata" not in result
        assert result["error_code"] == "nomic_cpu_cleanup_unconfirmed"
        assert result["cleanup_unconfirmed"] and not result["terminal"]
        assert all(not row["embedding"] for row in returned_vectors)
        return
    if producer_case not in ("valid", "typed"):
        assert result["success"] is False
        assert result["error_code"] == "nomic_holdout_candidate_receipt_invalid"
        assert all(not row["embedding"] for row in returned_vectors)
        return
    assert result["success"] is True
    assert result["candidate_only"] is True
    assert result["production_authorized"] is False
    assert result["qualification_receipt_issued"] is False
    assert result["activation_allowed"] is False
    assert result["request_count"] == 80
    assert result["retrieval_metrics"]["recall_at_5"] == 1.0
    assert result["candidate_measurement"]["peak_memory_bytes"] == 1024
    from local_ai_hub.nomic_candidate_measurements import aggregate_candidate_measurements
    from local_ai_hub.model_capability_matrix import EMBEDDING_RETRIEVAL_PURPOSES

    assert set(result["candidate_measurement"]["producer"]) == {"source_sha256", "service_sha256", "evaluator_sha256"}
    packet = json.loads(json.dumps(result["candidate_measurement"]["cuda_session"]))
    serialized = json.dumps(packet)
    assert '"text"' not in serialized and '"embedding"' not in serialized
    budgets = {role: {language: {"latency_budget_ms": 1000, "memory_budget_bytes": 4096}
                      for language in ("cs", "en")} for role in EMBEDDING_RETRIEVAL_PURPOSES}
    review = aggregate_candidate_measurements([packet], languages=["cs", "en"], budgets=budgets,
                                              now=datetime.now(timezone.utc).isoformat())
    assert len(review["groups"]) == 4
    assert all(group["within_declared_budgets"] for group in review["groups"])
    assert "embeddings" not in result
    assert route_calls == [(owner, 600.0, True)]
    assert len(captured["requests"]) == 80
    assert all(not request["text"] for request in captured["requests"])
    assert all(not row["embedding"] for row in returned_vectors)

    from copy import deepcopy
    from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256
    from tools import qualify_embedding_retrieval as qualification

    dataset_path, candidate, policy_path = (tmp_path / name for name in ("dataset", "candidate", "policy"))
    dataset_path.write_bytes(raw)
    measurement = result["candidate_measurement"]
    policy = {
        "schema": "embedding_retrieval_reviewer_policy.v1", "decision": "approve_candidate",
        "reviewer_id": "reviewer", "expires_at": valid_until,
        "bindings": {**measurement["producer"], "dataset_sha256": dataset_sha,
                     "candidate_report_sha256": "", "run_id": "a" * 32,
                     "model_tree_sha256": NOMIC_Q5_SHA256, "host_fingerprint": "c" * 64,
                     **{key: measurement[key] for key in ("observation_sha256", "terminal_sha256",
                         "operator_attestation_sha256", "runtime_manifest_sha256")}},
        "dataset_review": {"operator_id": "operator-1", "held_out_confirmed": True, "label_provenance": "fixture"},
        "quality_thresholds_by_language": {
            lang: {"min_case_count": 20, "minimums": dict.fromkeys(qualification.RETRIEVAL_METRICS, 0.1)}
            for lang in ("cs", "en")},
        "candidate_measurement_limits": {"max_query_embedding_p95_ms": 10, "max_retained_job_peak_bytes": 4096},
    }

    def review(report):
        candidate.write_text(json.dumps(report), encoding="utf-8")
        policy["bindings"]["candidate_report_sha256"] = hashlib.sha256(candidate.read_bytes()).hexdigest()
        policy_path.write_text(json.dumps(policy), encoding="utf-8")
        return qualification.review_candidate_report(candidate, dataset_path, policy_path)

    checked = review(result)
    assert checked["review_result"] == "candidate_review_passed", checked["reasons"]
    field = "retrieval_metrics_by_query_content_type"
    if producer_case == "typed":
        assert set(result[field]) == {"code", "text"}
        assert result[field]["text"]["mrr"] == 1.0
        assert result[field]["code"]["mrr"] == 0.75
        assert checked["observations"][field] == result[field]
        for change in ("missing", "changed", "extra"):
            altered = deepcopy(result)
            if change == "missing":
                del altered[field]
            elif change == "changed":
                altered[field]["code"]["recall_at_5"] = 0.0
            else:
                altered[field]["unknown"] = dict(altered[field]["text"])
            invalid = review(altered)
            assert invalid["review_result"] == "candidate_review_incomplete"
            assert "candidate_content_type_metrics_mismatch" in invalid["reasons"]
        return
    assert field not in result and field not in checked["observations"]
    assert "candidate_content_type_metrics_unlabelled" in review({**result, field: {}})["reasons"]
    assert checked["activation_allowed"] is False
    assert checked["observations"]["query_samples"] == 40
    assert checked["observations"]["query_embedding_p95_ms"] == 2.0
    assert checked["observations"]["retained_job_peak_bytes"] == 1024
    limits = policy["candidate_measurement_limits"]
    limits["by_role_and_language"] = budgets
    grouped = review(result)
    assert grouped["review_result"] == "candidate_review_passed"
    groups = grouped["observations"]["measurement_groups"]
    assert len(groups) == 4
    assert sum(group["cold_requests"] for group in groups) == 1
    assert sum(group["host_measurement_draft"] is None for group in groups) == 1
    assert next(group for group in groups if group["cold_requests"])["host_measurement_draft"] is None
    assert all(group["conservative_p95_ms"] == 2.1 for group in groups)
    budgets["document"]["cs"]["latency_budget_ms"] = 2
    rejected = review(result)
    assert "measurement_budget_exceeded:document:cs" in rejected["reasons"]
    assert all(group["host_measurement_draft"] is None for group in rejected["observations"]["measurement_groups"])
    del limits["by_role_and_language"]
    policy["reviewer_id"] = " OPERATOR-1 "
    assert "independent_reviewer_required" in review(result)["reasons"]
    policy["reviewer_id"] = "reviewer"
    for key in ("terminal_sha256", "observation_sha256", "operator_attestation_sha256", "runtime_manifest_sha256"):
        policy["bindings"][key] = "0" * 64
        assert f"review_binding_mismatch:{key}" in review(result)["reasons"]
        policy["bindings"][key] = measurement[key]
    policy["candidate_measurement_limits"]["max_query_embedding_p95_ms"] = 1
    assert review(result)["review_result"] == "candidate_review_failed"
    policy["candidate_measurement_limits"]["max_query_embedding_p95_ms"] = 10
    for tamper in ("latency", "plan_digest", "cleanup", "activation", "metric", "expiry", "synthetic", "run"):
        changed = deepcopy(result)
        if tamper == "latency":
            changed["requests"][0]["latency_ms"] += 1
        elif tamper == "plan_digest":
            changed["candidate_measurement"]["cuda_session"]["planned_requests"][0]["input_sha256"] = "0" * 64
        elif tamper == "cleanup":
            changed["cleanup_confirmed"] = False
        elif tamper == "activation":
            changed["activation_allowed"] = True
        elif tamper == "synthetic":
            changed["synthetic_only"] = True
        elif tamper == "run":
            changed["run_id"] = "b" * 32
        elif tamper == "metric":
            changed["retrieval_metrics"]["recall_at_5"] = 0.0
        else:
            changed["candidate_measurement"]["cuda_session"]["valid_until"] = (now - timedelta(seconds=1)).isoformat()
        checked = review(changed)
        assert checked["review_result"] == "candidate_review_incomplete", (tamper, checked)


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
def test_holdout_rejects_wire_alias_before_owner_lookup(device):
    service = object.__new__(service_repository.ServiceRepositoryMixin)
    service.config = {}
    dataset = json.loads(_holdout_bytes())
    dataset["cases"][1]["text"] = "search_query: " + dataset["cases"][0]["text"]
    raw = json.dumps(dataset).encode()
    attestation = {
        "schema": "nomic_operator_heldout_attestation.v1", "operator_id": "operator-1",
        "dataset_sha256": hashlib.sha256(raw).hexdigest(), "held_out_confirmed": True,
        "valid_until": "2030-01-01T00:00:00+00:00",
    }
    with (patch.object(service_repository, "current_execution_budget", return_value=object()),
          patch("local_ai_hub.model_capability_matrix.host_fingerprint") as fingerprint):
        result = service.evaluate_nomic_embedding_candidate_holdout(
            raw, expected_device=device, run_id="a" * 32,
            approved_runtime_manifest_sha256="1" * 64, runtime_manifest_raw=b"manifest",
            heldout_attestation=attestation, valid_until=attestation["valid_until"])
    fingerprint.assert_not_called()
    assert result["operation_not_started"] is True
    assert result["error_code"] == "nomic_holdout_dataset_or_attestation_invalid"


@pytest.mark.parametrize("capture", ["a" * 64, OSError("missing")])
def test_managed_app_binds_cpu_holdout_to_startup_sources(capture):
    from types import SimpleNamespace
    from local_ai_hub.app import LocalAIApp, AppRuntimeMixin

    service = object.__new__(service_repository.ServiceRepositoryMixin)
    service.config = {}
    raw = _holdout_bytes()
    attestation = {
        "schema": "nomic_operator_heldout_attestation.v1", "operator_id": "operator-1",
        "dataset_sha256": hashlib.sha256(raw).hexdigest(), "held_out_confirmed": True,
        "valid_until": "2030-01-01T00:00:00+00:00",
    }
    with (patch.object(AppRuntimeMixin, "__init__", lambda app, path: setattr(app, "services", service)),
          patch("local_ai_hub.install_identity.runtime_install_root", return_value="managed"),
          patch("local_ai_hub.install_identity.read_install_identity", return_value=SimpleNamespace(install_id="id")),
          patch("local_ai_hub.runtime_source_identity.package_source_fingerprint", side_effect=[capture, "b" * 64]),
          patch.object(service_repository, "current_execution_budget", return_value=object()),
          patch("local_ai_hub.model_capability_matrix.host_fingerprint", return_value="c" * 64)):
        app = LocalAIApp()
        assert app.runtime_source_sha256 == (capture if isinstance(capture, str) else None)
        result = app.services.evaluate_nomic_embedding_candidate_holdout(
            raw, expected_device="cpu", run_id="a" * 32,
            approved_runtime_manifest_sha256="1" * 64, runtime_manifest_raw=b"manifest",
            heldout_attestation=attestation, valid_until=attestation["valid_until"])
    assert result["operation_not_started"] is True
    assert result["error_code"] == "nomic_holdout_startup_source_unverified"


def test_cpu_holdout_rejects_bad_attestation_before_owner_route():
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
    assert result["error_code"] == "nomic_holdout_dataset_or_attestation_invalid"


def _cpu_admin_response(tmp_path, result, raw, cpu_manifest, attestation, *, skip_last=False):
    valid_until = attestation["valid_until"]
    dataset_sha = attestation["dataset_sha256"]
    raw_manifest_sha = hashlib.sha256(cpu_manifest).hexdigest()
    import base64
    import os
    from types import SimpleNamespace
    from unittest.mock import Mock
    from local_ai_hub import http_admin, http_server
    from local_ai_hub.auxiliary_execution import auxiliary_call
    from local_ai_hub.nomic_contract import NOMIC_V2_MOE_MODEL

    run_id = "a" * 32
    location = tmp_path / "holdout.json"
    location.write_bytes(raw)
    handler = SimpleNamespace(
        _authorization_actor="local", _loopback_client=lambda: True, connection=object(),
        _journal_request_id=run_id, _journal_finished=False,
        headers={"X-LocalAI-Client": "desktop", "X-LocalAI-Cancel-On-Disconnect": "1",
                 "X-LocalAI-Request-ID": run_id})
    payload = {
        "action": "evaluate_nomic_holdout_candidate", "model": NOMIC_V2_MOE_MODEL,
        "confirm": True, "device": "cpu", "dataset_path": str(location),
        "dataset_sha256": dataset_sha, "approved_manifest_sha256": raw_manifest_sha,
        "runtime_manifest_b64": base64.b64encode(cpu_manifest).decode("ascii"),
        "heldout_attestation": attestation, "run_id": run_id, "valid_until": valid_until,
    }
    jobs = Mock()
    jobs.try_begin_exclusive_resource_release.return_value = "b" * 32
    jobs.register_resource_release_worker.return_value = True
    jobs.inference_actions_active.return_value = False
    jobs.stats.return_value = {"counts": {}, "counts_truncated": False}
    app = Mock(async_jobs=jobs)
    app.scheduler.status.return_value = {
        "inflight": 0, "queued": 0, "pending_jobs_total": 0, "switching": False,
        "background_gpu_lease": False, "gpu_admission_state": "available",
        "background_cpu": {"active_leases": 0}}

    def measure(dataset_bytes, **kwargs):
        assert dataset_bytes == raw
        assert kwargs["expected_device"] == "cpu"
        assert kwargs["runtime_manifest_raw"] == cpu_manifest
        assert kwargs["valid_until"] == attestation["valid_until"]
        for _ in result["requests"][:-1] if skip_last else result["requests"]:
            with auxiliary_call(model=NOMIC_V2_MOE_MODEL, kind="embedding", input_tokens=512):
                pass
        return result

    app.services.evaluate_nomic_embedding_candidate_holdout.side_effect = measure

    def dispatch(body):
        return http_admin.HTTPAdminMixin._handle_nomic_measurement_action(handler, body)

    def invoke(registry, callback, body, *, connection):
        return callback(body, cancel_event=threading.Event())

    with (patch.object(http_server, "APP", app),
          patch.object(http_server, "_ACTIVE_DELEGATES", SimpleNamespace(active_count=lambda: 0)),
          patch.object(http_server, "_invoke_cancellable_request", invoke),
          patch.dict(os.environ, {"COMPUTERNAME": "fixture-notebook"}),
          patch.object(os, "name", "nt"),
          patch("pathlib.Path", side_effect=lambda name: location if name == str(location) else tmp_path)):
        for override in ({"device": "cuda:0"}, {"device": "auto"},
                         {"approved_manifest_sha256": "0" * 64}, {"runtime_manifest_b64": "!"}):
            assert dispatch({**payload, **override})["operation_not_started"] is True
        for change in ({"schema": True}, {"device": "cuda:0"}, {"backend": "auto"}):
            invalid = json.dumps({**json.loads(cpu_manifest), **change}).encode()
            rejected = dispatch({**payload, "approved_manifest_sha256": hashlib.sha256(invalid).hexdigest(),
                                 "runtime_manifest_b64": base64.b64encode(invalid).decode("ascii")})
            assert rejected["operation_not_started"] is True
        jobs.try_begin_exclusive_resource_release.assert_not_called()
        response = dispatch(payload)
        jobs.end_resource_release.assert_called_once_with("b" * 32)
        return response


@pytest.mark.parametrize("per_language,typed", [(20, False), (40, False), (20, True)])
def test_cpu_holdout_accepts_raw_manifest_hash_separately_from_pinned_roster(tmp_path, per_language, typed):
    from local_ai_hub.nomic_candidate_measurements import canonical_digest
    from local_ai_hub.nomic_contract import apply_nomic_prefix
    from tools import qualify_embedding_retrieval as qualification
    from local_ai_hub.nomic_candidate_measurements import (
        NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA, cpu_heldout_owner_identity,
        cpu_heldout_terminal_receipt, nomic_cpu_capability_fingerprint,
    )
    from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256
    from local_ai_hub.nomic_retrieval_config import (
        NOMIC_CPU_PROFILE, nomic_cpu_runtime_fingerprint,
    )
    from local_ai_hub.nomic_contract import nomic_input_protocol_id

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
    raw = _holdout_bytes(per_language, typed=typed)
    dataset_sha = hashlib.sha256(raw).hexdigest()
    cpu_manifest = json.dumps({"schema": 1, "backend": "llama_cpp", "device": "cpu",
                               "engine": "llama-server.exe", "build": "b1384000",
                               "engine_sha256": "1" * 64, "modules": [
                                   {"filename": "llama-server.exe", "sha256": "1" * 64}]}).encode()
    raw_manifest_sha = hashlib.sha256(cpu_manifest).hexdigest()
    assert raw_manifest_sha != NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA
    now = datetime.now(timezone.utc)
    valid_until = (now + timedelta(minutes=10)).isoformat()
    attestation = {
        "schema": "nomic_operator_heldout_attestation.v1", "operator_id": "operator-1",
        "dataset_sha256": dataset_sha, "held_out_confirmed": True,
        "label_provenance": "Synthetic adapter contract fixture",
        "attested_at": now.isoformat(), "valid_until": valid_until,
    }
    host = "c" * 64
    engine, build = "1" * 64, "b1384000"
    loaded_modules = [{"filename": "libomp.dll", "sha256": "2" * 64}]
    closure_sha = hashlib.sha256(json.dumps(
        loaded_modules, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
        allow_nan=False).encode("utf-8")).hexdigest()
    runtime_fingerprint = nomic_cpu_runtime_fingerprint(
        engine, build, closure_sha, raw_manifest_sha)
    capabilities = {
        "arch": "amd64", "isa_features": ["avx2", "fma", "bmi2"],
        "logical_cores": 16, "physical_ram_bytes": 32 * (1024 ** 3),
        "runtime_manifest_sha256": NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
        "model_sha256": NOMIC_Q5_SHA256,
    }
    capabilities_sha = nomic_cpu_capability_fingerprint(capabilities, host_fingerprint=host)
    runtime_receipt = {
        "schema": "hub-nomic-cpu-runtime-receipt/1", "receipt_id": "cpu-runtime-1",
        "model_digest": NOMIC_Q5_SHA256, "engine_sha256": engine, "build": build,
        "loaded_modules": loaded_modules, "runtime_closure_sha256": closure_sha,
        "runtime_manifest_sha256": raw_manifest_sha,
        "runtime_roster_sha256": NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
        "runtime_fingerprint": runtime_fingerprint, "host_fingerprint": host,
        "cpu_capabilities_sha256": capabilities_sha, "owner_pid": 42,
        "process_generation": "5" * 32, "launch_receipt_id": "launch-1",
        "capacity_lease_receipt_id": "lease-1", "cleanup_receipt_id": "e" * 64,
        "backend": "llama_cpp", "device": "cpu", "profile": NOMIC_CPU_PROFILE,
        "dimension": 256, "normalized": True, "input_protocol": nomic_input_protocol_id(256),
        "owner_started": True, "cleanup_confirmed": True,
    }
    owner_sha = cpu_heldout_owner_identity(runtime_receipt, (42, 123.0))
    run_capture = {}

    def run_cpu_owner(actual_owner, **kwargs):
        run_capture.update(kwargs)
        if hashlib.sha256(kwargs["runtime_manifest_raw"]).hexdigest() != kwargs["approved_runtime_manifest_sha256"]:
            return {"success": False, "error_code": "nomic_cpu_runtime_manifest_unavailable",
                    "operation_not_started": True, "terminal": True, "retryable": False,
                    "candidate_only": True, "production_authorized": False}
        assert kwargs["approved_runtime_manifest_sha256"] == raw_manifest_sha
        assert kwargs["runtime_manifest_raw"] != NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA.encode()
        rows = []
        vectors = []
        for index, request in enumerate(kwargs["requests"]):
            start = (index + 1) * 2_000_000
            rows.append({
                "request_id": request["request_id"], "role": request["role"],
                "language": request["language"],
                "input_sha256": canonical_digest([apply_nomic_prefix(
                    request["text"].replace("\r\n", "\n"), query=request["role"] == "query")]),
                "started_ns": start, "completed_ns": start + 1_000_000,
                "latency_ms": 1.0, "owner_identity_sha256": owner_sha,
                "result_verified": True,
            })
            if request["role"] == "document":
                dimension = int(request["text"].rsplit(" ", 1)[-1])
            else:
                dimension = int(request["text"].rsplit(" ", 1)[-1])
            vector = [0.0] * 256
            vector[dimension] = 1.0
            vectors.append({"request_id": request["request_id"], "role": request["role"],
                            "language": request["language"], "embedding": vector})
        terminal = cpu_heldout_terminal_receipt(
            run_id=kwargs["run_id"], dataset_sha256=kwargs["dataset_sha256"],
            runtime_receipt=runtime_receipt, process_identity=(42, 123.0),
            cpu_capabilities=capabilities, cpu_capabilities_sha256=capabilities_sha,
            measured_at=now.isoformat(), valid_until=kwargs["valid_until"],
            now=now.isoformat(), request_rows=rows, preclose_peak_rss_bytes=900_000_000,
            retained_job_peak_bytes=950_000_000, cold_started_ns=0, ready_ns=1,
            terminal_ns=(len(rows) + 2) * 2_000_000)
        return {"success": True, "candidate_only": True, "production_authorized": False,
                "device": "cpu", "cleanup_confirmed": True,
                "metadata": {"run_id": kwargs["run_id"], "dataset_sha256": kwargs["dataset_sha256"],
                    "device": "cpu", "host_fingerprint": host, "owner_receipt": runtime_receipt,
                    "cpu_terminal_receipt": terminal}, "rankings_vectors": vectors}

    with (patch.object(service_repository, "current_execution_budget", return_value=object()),
          patch("local_ai_hub.embeddings.EmbeddingModel", FakeEmbeddingModel),
          patch("local_ai_hub.model_capability_matrix.host_fingerprint", return_value=host),
          patch("local_ai_hub.nomic_candidate_execution.run_nomic_cpu_heldout_candidate",
                side_effect=run_cpu_owner)):
        result = service.evaluate_nomic_embedding_candidate_holdout(
            raw, expected_device="cpu", run_id="a" * 32,
            approved_runtime_manifest_sha256=raw_manifest_sha, runtime_manifest_raw=cpu_manifest,
            heldout_attestation=attestation, valid_until=valid_until)

    assert result["success"] is True
    assert result["device"] == "cpu"
    assert result["candidate_only"] is True
    assert result["production_authorized"] is False
    assert result["qualification_receipt_issued"] is False
    assert result["activation_allowed"] is False
    assert result["request_count"] == 4 * per_language
    assert result["retrieval_metrics"]["recall_at_5"] == 1.0
    assert result["candidate_measurement"]["runtime_manifest_sha256"] == raw_manifest_sha
    assert result["candidate_measurement"]["preclose_peak_rss_bytes"] == 900_000_000
    assert route_calls == [(owner, 600.0, True)]
    assert all(not request["text"] for request in run_capture["requests"])

    if typed:
        inconsistent = json.loads(json.dumps(result))
        inconsistent["retrieval_metrics_by_query_content_type"]["text"]["mrr"] = True
        invalid = _cpu_admin_response(tmp_path, inconsistent, raw, cpu_manifest, attestation)
        assert invalid.get("error_code") == "nomic_holdout_result_unconfirmed"
        assert "retrieval_metrics" not in invalid

    # Even internally consistent receipts must match the submitted request plan.
    switched = json.loads(json.dumps(result))
    evidence = switched["candidate_measurement"]
    terminal = evidence["cpu_terminal_receipt"]
    for rows in (terminal["requests"], switched["requests"]):
        rows[0]["input_sha256"], rows[1]["input_sha256"] = rows[1]["input_sha256"], rows[0]["input_sha256"]
    terminal["request_plan_sha256"] = canonical_digest([
        {key: row[key] for key in ("request_id", "role", "language", "input_sha256")}
        for row in terminal["requests"]])
    terminal.pop("terminal_sha256")
    evidence["terminal_sha256"] = terminal["terminal_sha256"] = canonical_digest(terminal)
    for altered in (switched, {**result, "operator_id": "operator-2"},
                    {**result, "candidate_measurement": {
                        **result["candidate_measurement"], "operator_attestation_sha256": "0" * 64}}):
        rejected = _cpu_admin_response(tmp_path, altered, raw, cpu_manifest, attestation)
        assert rejected.get("error_code") == "nomic_holdout_result_unconfirmed"
        assert rejected["outcome_unknown"] is True and "candidate_measurement" not in rejected

    # Egress must withhold the entire body if one otherwise valid row
    # unexpectedly includes the original input.
    exposed = [{**result["requests"][0], "text": "synthetic-private"}, *result["requests"][1:]]
    withheld = _cpu_admin_response(tmp_path, {**result, "requests": exposed}, raw, cpu_manifest, attestation)
    assert withheld.get("error_code") == "nomic_holdout_result_unconfirmed"
    assert withheld["outcome_unknown"] is True and "requests" not in withheld
    assert "synthetic-private" not in json.dumps(withheld)
    short_cleanup = [{**result["requests"][0], "cleanup_receipt_id": "a" * 32}, *result["requests"][1:]]
    rejected = _cpu_admin_response(tmp_path, {**result, "requests": short_cleanup}, raw, cpu_manifest, attestation)
    assert rejected["success"] is False
    missing_call = _cpu_admin_response(tmp_path, result, raw, cpu_manifest, attestation, skip_last=True)
    assert missing_call["success"] is False and missing_call["outcome_unknown"] is True
    assert missing_call["error_code"] == "nomic_holdout_result_unconfirmed"
    assert "requests" not in missing_call and "candidate_measurement" not in missing_call
    response = _cpu_admin_response(tmp_path, result, raw, cpu_manifest, attestation)
    assert response["success"] is True, response
    assert response["measurement_budget_usage"] == {
        "physical_calls": 4 * per_language, "auxiliary_calls": 4 * per_language,
        "physical_input_tokens": 4 * per_language * 512, "auxiliary_input_tokens": 4 * per_language * 512,
    }

    dataset_path, candidate, policy_path = (tmp_path / name for name in ("dataset", "candidate", "policy"))
    dataset_path.write_bytes(raw)
    candidate.write_text(json.dumps(response), encoding="utf-8")
    limits = {"max_query_embedding_p95_ms": 1, "max_retained_job_peak_bytes": 950_000_000}
    policy = {
        "schema": "embedding_retrieval_reviewer_policy.v1", "decision": "approve_candidate",
        "reviewer_id": "reviewer", "expires_at": valid_until,
        "bindings": {**result["candidate_measurement"]["producer"], "dataset_sha256": dataset_sha,
                     "candidate_report_sha256": hashlib.sha256(candidate.read_bytes()).hexdigest(),
                     "run_id": "a" * 32, "model_tree_sha256": NOMIC_Q5_SHA256, "host_fingerprint": host,
                     **{field: result["candidate_measurement"][field] for field in (
                         "terminal_sha256", "operator_attestation_sha256", "runtime_manifest_sha256",
                         "runtime_roster_sha256", "cpu_capabilities_sha256")}},
        "dataset_review": {"operator_id": "operator-1", "held_out_confirmed": True, "label_provenance": "fixture"},
        "quality_thresholds_by_language": {
            lang: {"min_case_count": 20, "minimums": dict.fromkeys(qualification.RETRIEVAL_METRICS, 0.1)}
            for lang in ("cs", "en")},
        "candidate_measurement_limits": limits,
    }

    def review():
        policy_path.write_text(json.dumps(policy), encoding="utf-8")
        return qualification.review_candidate_report(candidate, dataset_path, policy_path)

    checked = review()
    assert checked["review_result"] == "candidate_review_passed", checked["reasons"]
    assert checked["activation_allowed"] is False
    assert checked["observations"]["query_embedding_p95_ms"] == 1
    assert checked["observations"]["retained_job_peak_bytes"] == 950_000_000
    if typed:
        field = "retrieval_metrics_by_query_content_type"
        assert set(response[field]) == {"code", "text"}
        assert checked["observations"][field] == response[field]
        return
    budgets = {role: {lang: {"latency_budget_ms": 2, "memory_budget_bytes": 950_000_000}
                      for lang in ("cs", "en")} for role in ("query", "document")}
    limits["by_role_and_language"] = budgets
    grouped = review()
    assert grouped["review_result"] == "candidate_review_passed", grouped["reasons"]
    groups = grouped["observations"]["measurement_groups"]
    assert len(groups) == 4
    for group in groups:
        draft = group["host_measurement_draft"]
        assert group["conservative_p95_ms"] == 1.000001
        assert draft["device"] == "cpu" and draft["sample_count"] == per_language
        assert draft["cpu_capabilities_sha256"] == capabilities_sha
        assert draft["load_state"] == "warm" and draft["cold_load_p95_ms"] == 0.000001
        assert "qualification_receipt_id" not in draft
    original = candidate.read_bytes()
    reordered = json.loads(original)
    reordered["requests"].reverse()
    candidate.write_text(json.dumps(reordered), encoding="utf-8")
    policy["bindings"]["candidate_report_sha256"] = hashlib.sha256(candidate.read_bytes()).hexdigest()
    invalid = review()
    assert "candidate_nomic_cpu_request_order_mismatch" in invalid["reasons"]
    assert "measurement_groups" not in invalid["observations"]
    candidate.write_bytes(original)
    policy["bindings"]["candidate_report_sha256"] = hashlib.sha256(original).hexdigest()
    budgets["document"]["en"]["memory_budget_bytes"] -= 1
    assert "measurement_budget_exceeded:document:en" in review()["reasons"]
    del budgets["query"]["cs"]
    assert review()["review_result"] == "candidate_review_incomplete"
    del limits["by_role_and_language"]
    policy["reviewer_id"] = " OPERATOR-1 "
    assert "independent_reviewer_required" in review()["reasons"]
    policy["reviewer_id"] = "reviewer"
    for field in ("terminal_sha256", "operator_attestation_sha256", "runtime_manifest_sha256",
                  "runtime_roster_sha256", "cpu_capabilities_sha256"):
        expected = policy["bindings"].pop(field)
        assert f"review_binding_missing:{field}" in review()["reasons"]
        policy["bindings"][field] = "0" * 64
        assert f"review_binding_mismatch:{field}" in review()["reasons"]
        policy["bindings"][field] = expected
    assert review()["review_result"] == "candidate_review_passed"
    limits["max_retained_job_peak_bytes"] -= 1
    assert "review_candidate_measurement_memory_limit_exceeded" in review()["reasons"]
    limits["max_query_embedding_plus_bruteforce_p95_ms"] = limits.pop("max_query_embedding_p95_ms")
    assert "review_candidate_measurement_latency_limit_missing_or_invalid" in review()["reasons"]
    policy["bindings"]["service_sha256"] = "0" * 64
    assert "review_binding_mismatch:service_sha256" in review()["reasons"]

    wrong_manifest = service.evaluate_nomic_embedding_candidate_holdout(
        raw, expected_device="cpu", run_id="b" * 32,
        approved_runtime_manifest_sha256=NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
        runtime_manifest_raw=cpu_manifest, heldout_attestation=attestation, valid_until=valid_until)
    assert wrong_manifest["success"] is False
    assert wrong_manifest["operation_not_started"] is True
    assert wrong_manifest["error_code"] == "nomic_holdout_candidate_input_invalid"
    assert route_calls == [(owner, 600.0, True)]
