from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from local_ai_hub.cache import stable_hash
from local_ai_hub import embedding_retrieval_eval
from tools import qualify_embedding_retrieval as qualification


def test_nomic_cpu_candidate_receipt_review_accepts_v2_and_rejects_tampering():
    from local_ai_hub.nomic_candidate_measurements import (
        PEAK_BASIS, canonical_digest, cpu_heldout_owner_identity,
        cpu_heldout_terminal_receipt, nomic_cpu_capability_fingerprint,
    )
    from local_ai_hub.nomic_contract import NOMIC_V2_MOE_MODEL, apply_nomic_prefix
    from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256
    from local_ai_hub.nomic_retrieval_config import (
        NOMIC_CPU_PROFILE, NOMIC_CPU_RECEIPT_SCHEMA, NOMIC_CPU_RUNTIME_ROSTER_SHA,
        nomic_cpu_runtime_fingerprint, nomic_input_protocol_id,
    )

    dataset = _nomic_holdout_dataset()
    dataset_bytes = json.dumps(dataset, sort_keys=True).encode("utf-8")
    dataset_sha = hashlib.sha256(dataset_bytes).hexdigest()
    run_id, host, raw_manifest_sha = "a" * 32, "d" * 64, "7" * 64
    engine_sha = "1" * 64
    modules = [{"filename": "llama.dll", "sha256": "8" * 64}]
    closure_sha = canonical_digest(modules)
    caps = {"arch": "amd64", "isa_features": ["avx2", "bmi2", "fma"],
            "logical_cores": 16, "physical_ram_bytes": 32 * (1024 ** 3),
            "runtime_manifest_sha256": NOMIC_CPU_RUNTIME_ROSTER_SHA,
            "model_sha256": NOMIC_Q5_SHA256}
    caps_sha = nomic_cpu_capability_fingerprint(caps, host_fingerprint=host)
    runtime_fingerprint = nomic_cpu_runtime_fingerprint(
        engine_sha, "b1384000", closure_sha, raw_manifest_sha)
    owner = {
        "schema": NOMIC_CPU_RECEIPT_SCHEMA, "receipt_id": "runtime-1",
        "model_digest": NOMIC_Q5_SHA256, "engine_sha256": engine_sha, "build": "b1384000",
        "loaded_modules": modules, "runtime_closure_sha256": closure_sha,
        "runtime_manifest_sha256": raw_manifest_sha,
        "runtime_roster_sha256": NOMIC_CPU_RUNTIME_ROSTER_SHA,
        "runtime_fingerprint": runtime_fingerprint, "host_fingerprint": host,
        "cpu_capabilities_sha256": caps_sha, "owner_pid": 42,
        "process_generation": "5" * 32, "launch_receipt_id": "launch-1",
        "capacity_lease_receipt_id": "lease-1", "cleanup_receipt_id": "cleanup-1",
        "backend": "llama_cpp", "device": "cpu", "profile": NOMIC_CPU_PROFILE,
        "dimension": 256, "normalized": True, "input_protocol": nomic_input_protocol_id(256),
        "owner_started": True, "cleanup_confirmed": True,
    }
    owner_sha = cpu_heldout_owner_identity(owner, (42, 123.0))
    expected = []
    for role, records, id_key in (("document", dataset["documents"], "document_id"),
                                  ("query", dataset["cases"], "case_id")):
        for record in records:
            source = json.dumps(
                {"role": role, "language": record["language"], "text": record["text"]},
                sort_keys=True, separators=(",", ":"), ensure_ascii=False,
            ).encode("utf-8")
            source_sha = hashlib.sha256(source).hexdigest()
            request_id = hashlib.sha256(
                f"{run_id}\0{role}\0{record[id_key]}\0{source_sha}".encode("utf-8")).hexdigest()
            prefix = apply_nomic_prefix(record["text"], query=role == "query")
            expected.append((request_id, role, record["language"], canonical_digest([prefix])))
    rows = []
    for index, (request_id, role, language, input_sha) in enumerate(expected):
        start = 2_000_000 + index * 2_000_000
        latency = 0.0 if index == 0 else 1.0
        rows.append({
            "request_id": request_id, "role": role, "language": language,
            "input_sha256": input_sha, "started_ns": start,
            "completed_ns": start + int(latency * 1_000_000), "latency_ms": latency,
            "owner_identity_sha256": owner_sha, "result_verified": True,
        })
    measured_at = datetime.now(timezone.utc)
    valid_until = measured_at + timedelta(minutes=10)
    terminal = cpu_heldout_terminal_receipt(
        run_id=run_id, dataset_sha256=dataset_sha, runtime_receipt=owner,
        process_identity=(42, 123.0), cpu_capabilities=caps,
        cpu_capabilities_sha256=caps_sha, measured_at=measured_at.isoformat(),
        valid_until=valid_until.isoformat(), now=measured_at.isoformat(),
        request_rows=rows, preclose_peak_rss_bytes=900_000_000,
        retained_job_peak_bytes=950_000_000, cold_started_ns=0,
        ready_ns=1, terminal_ns=200_000_000)
    expected_space = canonical_digest({
        "model": NOMIC_V2_MOE_MODEL, "model_sha256": NOMIC_Q5_SHA256,
        "backend": "llama_cpp", "device": "cpu", "dimension": 256,
        "normalized": True, "input_protocol": nomic_input_protocol_id(256),
        "runtime_fingerprint": runtime_fingerprint, "cpu_capabilities_sha256": caps_sha,
        "profile": NOMIC_CPU_PROFILE,
    })
    report = {
        "run_id": run_id, "host_fingerprint": host, "runtime_fingerprint": runtime_fingerprint,
        "runtime": {"backend": "llama_cpp", "device": "cpu",
                    "runtime_fingerprint": runtime_fingerprint,
                    "runtime_manifest_sha256": raw_manifest_sha,
                    "runtime_roster_sha256": NOMIC_CPU_RUNTIME_ROSTER_SHA},
        "model": {"embedding_space_id": expected_space},
        "candidate_measurement": {"cpu_runtime_receipt": owner,
            "cpu_terminal_receipt": terminal, "runtime_manifest_sha256": raw_manifest_sha,
            "runtime_roster_sha256": NOMIC_CPU_RUNTIME_ROSTER_SHA,
            "terminal_sha256": terminal["terminal_sha256"],
            "owner_identity_sha256": owner_sha, "cpu_capabilities_sha256": caps_sha,
            "peak_memory_bytes": terminal["retained_job_peak_bytes"],
            "peak_memory_basis": PEAK_BASIS,
            "preclose_peak_rss_bytes": terminal["preclose_peak_rss_bytes"],
            "cold_load_ms": (terminal["ready_ns"] - terminal["cold_started_ns"]) / 1e6},
        "requests": [{
            "request_id": row["request_id"], "role": row["role"], "language": row["language"],
            "input_sha256": row["input_sha256"], "latency_ms": row["latency_ms"],
            "owner_identity_sha256": owner_sha, "runtime_fingerprint": runtime_fingerprint,
            "cleanup_confirmed": True, "cleanup_receipt_id": "cleanup-1",
        } for row in rows],
    }
    assert qualification._nomic_cpu_receipt_reasons(report, dataset, dataset_sha) == []

    tampered = json.loads(json.dumps(report))
    tampered["candidate_measurement"]["runtime_roster_sha256"] = raw_manifest_sha
    assert "candidate_nomic_cpu_runtime_binding_mismatch" in qualification._nomic_cpu_receipt_reasons(
        tampered, dataset, dataset_sha)
    tampered = json.loads(json.dumps(report))
    tampered["candidate_measurement"]["cpu_terminal_receipt"]["requests"][0]["started_ns"] = 0
    assert qualification._nomic_cpu_receipt_reasons(tampered, dataset, dataset_sha)
    tampered = json.loads(json.dumps(report))
    tampered["requests"][0]["latency_ms"] = 2.0
    assert "candidate_nomic_cpu_public_request_mismatch" in qualification._nomic_cpu_receipt_reasons(
        tampered, dataset, dataset_sha)


def test_candidate_host_fingerprint_matches_live_capability_identity(monkeypatch):
    from local_ai_hub import hardware, host_identity, model_capability_matrix

    inventory = {"platform": "win32", "os": "windows", "arch": "amd64",
                 "cpu": {"name": "Test CPU", "logical_cores": 8},
                 "ram": {"total_gb": 32}, "gpus": [], "npus": []}
    monkeypatch.setattr(hardware, "detect_hardware", lambda: inventory)
    monkeypatch.setattr(host_identity, "host_fingerprint", lambda: "a" * 64)
    monkeypatch.setattr(model_capability_matrix, "host_instance_fingerprint", lambda: "a" * 64)

    assert qualification._host_fingerprint() == model_capability_matrix.host_fingerprint(inventory)


def _dataset() -> dict:
    return {
        "schema": "embedding_retrieval_dataset.v1", "held_out": True, "operator_id": "operator-1",
        "documents": [
            {"document_id": "a", "text": "alpha document", "language": "en"},
            {"document_id": "b", "text": "beta document", "language": "en"},
        ],
        "cases": [
            {"case_id": "q1", "text": "alpha", "language": "en", "relevant_document_ids": ["a"], "judged_negative_document_ids": ["b"]},
            {"case_id": "q2", "text": "beta", "language": "en", "relevant_document_ids": ["b"], "judged_negative_document_ids": ["a"]},
        ],
    }


def _nomic_holdout_dataset() -> dict:
    document_ids = [f"d-{language}-{index}" for language in ("cs", "en") for index in range(20)]
    return {
        "schema": "embedding_retrieval_dataset.v1", "held_out": True,
        "operator_id": "operator-1", "dataset_role": "holdout", "label_scope": "document",
        "documents": [
            {"document_id": document_id, "text": f"dokument {index}" if language == "cs" else f"document {index}", "language": language}
            for language in ("cs", "en") for index in range(20)
            for document_id in [f"d-{language}-{index}"]
        ],
        "cases": [
            {"case_id": f"q-{language}-{index}", "text": f"dotaz {index}" if language == "cs" else f"query {index}",
             "language": language, "relevant_document_ids": [f"d-{language}-{index}"],
             "judged_negative_document_ids": [other for other in document_ids if other != f"d-{language}-{index}"]}
            for language in ("cs", "en") for index in range(20)
        ],
    }


def test_heldout_retrieval_parser_binds_complete_distinct_document_pool():
    dataset = _nomic_holdout_dataset()
    raw = json.dumps(dataset, separators=(",", ":")).encode()
    parsed, digest = embedding_retrieval_eval.parse_heldout_retrieval_dataset(raw)
    assert parsed == dataset
    assert digest == hashlib.sha256(raw).hexdigest()

    duplicate = json.loads(raw)
    duplicate["cases"][1]["text"] = duplicate["cases"][0]["text"]
    with pytest.raises(ValueError, match="query inputs must be distinct"):
        embedding_retrieval_eval.parse_heldout_retrieval_dataset(json.dumps(duplicate).encode())

    incomplete = json.loads(raw)
    incomplete["cases"][0]["judged_negative_document_ids"].pop()
    with pytest.raises(ValueError, match="fully judge"):
        embedding_retrieval_eval.parse_heldout_retrieval_dataset(json.dumps(incomplete).encode())

    with pytest.raises(ValueError, match="duplicate JSON keys"):
        embedding_retrieval_eval.parse_heldout_retrieval_dataset(
            b'{"schema":"embedding_retrieval_dataset.v1","schema":"other"}')


def test_rank_embedding_vectors_is_deterministic_and_rejects_bad_vectors():
    docs = [{"document_id": "z"}, {"document_id": "a"}, {"document_id": "b"}]
    vectors = [[1.0, 0.0], [1.0, 0.0], [0.0, 1.0]]
    assert qualification.rank_embedding_vectors([1.0, 0.0], docs, vectors) == [
        (1.0, "a"), (1.0, "z"), (0.0, "b"),
    ]
    for query, rows, candidates in [
        ([1.0, 0.0], docs, vectors[:2]),
        ([1.0, 0.0], docs, [[1.0], [1.0, 0.0], [0.0, 1.0]]),
        ([0.0, 0.0], docs, vectors),
        ([True, 0.0], docs, vectors),
        ([10**400, 0.0], docs, vectors),
        ([1.0, 0.0], [{"document_id": "same"}, {"document_id": "same"}], [[1.0, 0.0]] * 2),
    ]:
        with pytest.raises(ValueError):
            qualification.rank_embedding_vectors(query, rows, candidates)


def test_evaluator_digest_binds_shared_ranker_source(tmp_path: Path, monkeypatch):
    original = qualification._evaluator_digest()
    ranker = tmp_path / "embedding_retrieval_eval.py"
    ranker.write_text("def rank_embedding_vectors(*args): return []\n", encoding="utf-8")
    monkeypatch.setattr(qualification, "RANKER_FILE", ranker)
    assert qualification._evaluator_digest() != original


def test_shared_retrieval_metrics_validate_case_set_and_group_by_language():
    cases = [
        {"case_id": "q-en", "language": "en", "relevant_document_ids": ["a"],
         "judged_negative_document_ids": ["b"]},
        {"case_id": "q-cs", "language": "cs", "relevant_document_ids": ["b"],
         "judged_negative_document_ids": ["a"]},
    ]
    ranked = {"q-en": ["a", "b"], "q-cs": ["b", "a"]}
    assert qualification._retrieval_metrics(cases, ranked, full_relevance=True) == {
        "recall_at_5": 1.0, "recall_at_10": 1.0, "mrr": 1.0, "ndcg_at_10": 1.0,
    }
    assert set(qualification._metrics_by_language(cases, ranked, full_relevance=True)) == {"cs", "en"}
    for malformed in [
        {"q-en": ["b"], "q-cs": ["b", "a"]},
        {"q-en": ["a", "a"], "q-cs": ["b", "a"]},
        {"q-en": ["a", "b"]},
    ]:
        with pytest.raises(ValueError):
            qualification._retrieval_metrics(cases, malformed, full_relevance=True)


def test_full_relevance_downgrades_when_a_ranked_document_is_unjudged():
    cases = [{
        "case_id": "q", "language": "en", "relevant_document_ids": ["known-positive"],
        "judged_negative_document_ids": ["known-negative"],
        "unjudged_document_ids": ["unjudged"],
    }]
    ranked = {"q": ["unjudged", "known-positive", "known-negative"]}
    metrics = qualification._retrieval_metrics(cases, ranked, full_relevance=True)
    assert metrics == {"known_recall_at_5": 1.0, "known_recall_at_10": 1.0, "known_mrr": 0.5}
    assert set(qualification._metrics_by_language(cases, ranked, full_relevance=True)["en"]) == {
        "known_recall_at_5", "known_recall_at_10", "known_mrr",
    }


def test_shared_vector_evaluator_scores_document_and_query_vectors():
    from local_ai_hub.embedding_retrieval_eval import evaluate_retrieval_vectors

    documents = [{"document_id": "a"}, {"document_id": "b"}]
    cases = [
        {"case_id": "q1", "language": "en", "relevant_document_ids": ["a"],
         "judged_negative_document_ids": ["b"]},
        {"case_id": "q2", "language": "cs", "relevant_document_ids": ["b"],
         "judged_negative_document_ids": ["a"]},
    ]
    evaluated = evaluate_retrieval_vectors(
        documents, [[1.0, 0.0], [0.0, 1.0]], cases,
        {"q1": [1.0, 0.0], "q2": [0.0, 1.0]},
    )
    assert evaluated["ranked_document_ids"] == {"q1": ["a", "b"], "q2": ["b", "a"]}
    assert evaluated["retrieval_judgment_scope"] == "full_relevance"
    assert evaluated["retrieval_metrics"]["ndcg_at_10"] == 1.0
    with pytest.raises(ValueError, match="query vector identity"):
        evaluate_retrieval_vectors(documents, [[1.0, 0.0], [0.0, 1.0]], cases, {"q1": [1.0, 0.0]})


def test_vector_evaluator_downgrades_unlabeled_ranked_document():
    from local_ai_hub.embedding_retrieval_eval import evaluate_retrieval_vectors

    documents = [{"document_id": name} for name in ("positive", "negative", "unlabeled")]
    cases = [{"case_id": "q", "language": "en", "relevant_document_ids": ["positive"],
              "judged_negative_document_ids": ["negative"]}]
    evaluated = evaluate_retrieval_vectors(
        documents, [[0.8, 0.6], [0.0, 1.0], [1.0, 0.0]], cases, {"q": [1.0, 0.0]},
        full_relevance=True,
    )
    assert evaluated["ranked_document_ids"]["q"] == ["unlabeled", "positive", "negative"]
    assert evaluated["retrieval_judgment_scope"] == "known_positive_only"
    assert evaluated["retrieval_metrics"] == {
        "known_recall_at_5": 1.0, "known_recall_at_10": 1.0, "known_mrr": 0.5,
    }
    assert evaluated["retrieval_metrics_by_query_language"]["en"] == evaluated["retrieval_metrics"]


def test_dataset_case_limit_accepts_117_and_rejects_above_128():
    dataset = _dataset()
    dataset["cases"] = [
        {
            "case_id": f"q{index}",
            "text": "alpha",
            "language": "en",
            "relevant_document_ids": ["a"],
        }
        for index in range(117)
    ]
    qualification._validate_dataset(dataset)

    dataset["cases"] = [
        {
            "case_id": f"q{index}",
            "text": "alpha",
            "language": "en",
            "relevant_document_ids": ["a"],
        }
        for index in range(129)
    ]
    with pytest.raises(ValueError, match="1..128 cases"):
        qualification._validate_dataset(dataset)


def _write_review_inputs(tmp_path: Path, *, ranking_mode: str = "perfect", expires_at: str | None = None):
    dataset_path = tmp_path / "dataset.json"
    dataset_bytes = json.dumps(_dataset(), sort_keys=True).encode("utf-8")
    dataset_path.write_bytes(dataset_bytes)
    dataset_sha = hashlib.sha256(dataset_bytes).hexdigest()
    if ranking_mode == "perfect":
        ranked = {"q1": ["a", "b"], "q2": ["b", "a"]}
        metrics = {"recall_at_5": 1.0, "recall_at_10": 1.0, "mrr": 1.0, "ndcg_at_10": 1.0}
    else:
        ranked = {"q1": ["b", "a"], "q2": ["a", "b"]}
        metrics = {"recall_at_5": 1.0, "recall_at_10": 1.0, "mrr": 0.5,
                   "ndcg_at_10": 1 / math.log2(3)}
    candidate = {
        "schema": "embedding_retrieval_candidate_report.v1",
        "candidate_status": "candidate_only",
        "qualification_receipt_issued": False,
        "activation_allowed": False,
        "run_id": "test-run",
        "evaluator": {"id": "qualify_embedding_retrieval.v1", "sha256": "a" * 64},
        "dataset": {
            "sha256": dataset_sha, "operator_id": "operator-1",
            "held_out_claimed_by_operator": True, "case_count": 2,
            "document_count": 2,
            "case_count_by_query_language": {"en": 2},
        },
        "source": {"path": "src/local_ai_hub/embeddings.py", "sha256": "b" * 64},
        "model": {"identity_basis": "snapshot_tree_sha256", "tree_sha256": "c" * 64,
                  "embedding_runtime_digest": "c" * 64, "embedding_space_id": "fixture-space",
                  "digest_matched_by_embedding_runtime": True},
        "host_fingerprint": "d" * 64,
        "runtime": {"backend": "sentence-transformers", "device": "cpu", "python": "test",
                    "packages": {"sentence-transformers": "test", "torch": "test"}},
        "purpose": ["embedding_retrieval.query.v1", "embedding_retrieval.document.v1"],
        "ranked_document_ids": ranked,
        "retrieval_metrics": metrics,
        "retrieval_metrics_by_query_language": {"en": metrics},
        "measurements": {
            "query_embedding_plus_bruteforce_p95_ms": 5.0,
            "query_samples": 2,
            "peak_working_set_bytes": 1024,
            "latency_budget_ms": 10.0,
            "memory_budget_bytes": 2048,
        },
    }
    candidate["runtime_fingerprint"] = stable_hash(candidate["runtime"])
    candidate_path = tmp_path / "candidate.json"
    candidate_bytes = json.dumps(candidate, sort_keys=True).encode("utf-8")
    candidate_path.write_bytes(candidate_bytes)
    expires_at = expires_at or (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    policy = {
        "schema": "embedding_retrieval_reviewer_policy.v1",
        "decision": "approve_candidate",
        "reviewer_id": "reviewer-1",
        "bindings": {
            "candidate_report_sha256": hashlib.sha256(candidate_bytes).hexdigest(),
            "dataset_sha256": dataset_sha,
            "run_id": "test-run", "evaluator_sha256": "a" * 64,
            "source_sha256": "b" * 64, "model_tree_sha256": "c" * 64,
            "host_fingerprint": "d" * 64,
        },
        "dataset_review": {
            "operator_id": "operator-1", "held_out_confirmed": True,
            "label_provenance": "test-only fixture claim",
        },
        "quality_thresholds_by_language": {
            "en": {"min_case_count": 2, "minimums": {
                "recall_at_5": 0.5, "recall_at_10": 0.5, "mrr": 0.5, "ndcg_at_10": 0.5,
            }},
        },
        "candidate_measurement_limits": {
            "max_query_embedding_plus_bruteforce_p95_ms": 8.0,
            "max_process_peak_working_set_bytes": 1536,
        },
        "expires_at": expires_at,
    }
    policy_path = tmp_path / "review-policy.json"
    policy_path.write_text(json.dumps(policy, sort_keys=True), encoding="utf-8")
    return candidate_path, dataset_path, policy_path, candidate, policy


def _rewrite_candidate_and_policy(candidate_path: Path, policy_path: Path,
                                  report: dict, policy: dict) -> None:
    candidate_bytes = json.dumps(report, sort_keys=True).encode("utf-8")
    candidate_path.write_bytes(candidate_bytes)
    policy["bindings"]["candidate_report_sha256"] = hashlib.sha256(candidate_bytes).hexdigest()
    policy_path.write_text(json.dumps(policy, sort_keys=True), encoding="utf-8")


def test_candidate_review_binds_exact_report_and_dataset_and_never_qualifies(tmp_path: Path):
    candidate, dataset, policy, report, _ = _write_review_inputs(tmp_path)

    result = qualification.review_candidate_report(candidate, dataset, policy)

    assert result["review_result"] == "candidate_review_passed"
    assert result["candidate_review_only"] is True
    assert result["qualification_receipt_issued"] is False
    assert result["activation_allowed"] is False
    assert result["provenance_assessment"]["reviewer_identity"] == "unverified_claim"
    assert result["provenance_assessment"]["held_out_and_label_provenance"] == "operator_and_reviewer_claim_only"
    assert result["bindings"]["candidate_report_sha256"] == hashlib.sha256(candidate.read_bytes()).hexdigest()
    assert result["bindings"]["dataset_sha256"] == hashlib.sha256(dataset.read_bytes()).hexdigest()
    assert result["candidate_identity_claims"]["runtime_fingerprint"] == report["runtime_fingerprint"]


def test_candidate_review_accepts_exact_nomic_cpu_receipt_route_without_qualification(tmp_path: Path, monkeypatch):
    from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256
    from local_ai_hub.nomic_retrieval_config import NOMIC_CPU_RUNTIME_ROSTER_SHA

    candidate, dataset, policy_path, report, policy = _write_review_inputs(tmp_path)
    raw_manifest_sha = "7" * 64
    runtime_fingerprint = "e" * 64
    report["model"].update({
        "identity_basis": "gguf_sha256",
        "tree_sha256": NOMIC_Q5_SHA256,
        "embedding_runtime_digest": NOMIC_Q5_SHA256,
        "digest_matched_by_embedding_runtime": True,
    })
    report["runtime"] = {
        "backend": "llama_cpp", "device": "cpu",
        "runtime_fingerprint": runtime_fingerprint,
        "runtime_manifest_sha256": raw_manifest_sha,
        "runtime_roster_sha256": NOMIC_CPU_RUNTIME_ROSTER_SHA,
    }
    report["runtime_fingerprint"] = runtime_fingerprint
    report["candidate_measurement"] = {"runtime_fingerprint": runtime_fingerprint}
    policy["bindings"]["model_tree_sha256"] = NOMIC_Q5_SHA256
    receipt_reviewer = qualification._nomic_cpu_receipt_reasons
    monkeypatch.setattr(qualification, "_nomic_cpu_receipt_reasons", lambda *_args: [])

    _rewrite_candidate_and_policy(candidate, policy_path, report, policy)
    result = qualification.review_candidate_report(candidate, dataset, policy_path)

    assert result["review_result"] == "candidate_review_passed"
    assert result["qualification_receipt_issued"] is False
    assert result["activation_allowed"] is False
    assert result["candidate_identity_claims"]["runtime_fingerprint"] == runtime_fingerprint

    monkeypatch.setattr(qualification, "_nomic_cpu_receipt_reasons", receipt_reviewer)
    missing_receipt = qualification.review_candidate_report(candidate, dataset, policy_path)
    assert missing_receipt["review_result"] == "candidate_review_incomplete"
    assert "candidate_nomic_cpu_terminal_receipt_missing" in missing_receipt["reasons"]
    assert missing_receipt["activation_allowed"] is False


def test_candidate_review_rejects_changed_report_bytes(tmp_path: Path):
    candidate, dataset, policy, report, _ = _write_review_inputs(tmp_path)
    candidate.write_text(json.dumps(report, indent=2), encoding="utf-8")

    result = qualification.review_candidate_report(candidate, dataset, policy)

    assert result["review_result"] == "candidate_review_incomplete"
    assert "candidate_report_sha256_mismatch" in result["reasons"]
    assert result["qualification_receipt_issued"] is False


@pytest.mark.parametrize("runtime_fingerprint", [None, "e" * 64])
def test_candidate_review_rejects_unbound_runtime_fingerprint(tmp_path: Path, runtime_fingerprint):
    candidate, dataset, policy, report, reviewer_policy = _write_review_inputs(tmp_path)
    if runtime_fingerprint is None:
        report.pop("runtime_fingerprint")
    else:
        report["runtime_fingerprint"] = runtime_fingerprint
    _rewrite_candidate_and_policy(candidate, policy, report, reviewer_policy)

    result = qualification.review_candidate_report(candidate, dataset, policy)

    assert result["review_result"] == "candidate_review_incomplete"
    assert "candidate_runtime_fingerprint_mismatch" in result["reasons"]
    assert result["activation_allowed"] is False


def test_candidate_review_rejects_runtime_digest_not_matching_snapshot(tmp_path: Path):
    candidate, dataset, policy, report, reviewer_policy = _write_review_inputs(tmp_path)
    report["model"]["embedding_runtime_digest"] = "e" * 64
    candidate_bytes = json.dumps(report, sort_keys=True).encode("utf-8")
    candidate.write_bytes(candidate_bytes)
    reviewer_policy["bindings"]["candidate_report_sha256"] = hashlib.sha256(candidate_bytes).hexdigest()
    policy.write_text(json.dumps(reviewer_policy, sort_keys=True), encoding="utf-8")

    result = qualification.review_candidate_report(candidate, dataset, policy)

    assert result["review_result"] == "candidate_review_incomplete"
    assert "candidate_model_runtime_digest_mismatch" in result["reasons"]


def test_candidate_review_rejects_changed_dataset_bytes(tmp_path: Path):
    candidate, dataset, policy, _, _ = _write_review_inputs(tmp_path)
    dataset.write_bytes(dataset.read_bytes() + b" ")

    result = qualification.review_candidate_report(candidate, dataset, policy)

    assert result["review_result"] == "candidate_review_incomplete"
    assert "dataset_sha256_mismatch" in result["reasons"]


def test_candidate_review_cannot_pass_with_ranked_unjudged_documents(tmp_path: Path):
    candidate, dataset, policy, report, reviewer_policy = _write_review_inputs(tmp_path)
    ds = json.loads(dataset.read_text(encoding="utf-8"))
    ds["documents"].append({"document_id": "u", "text": "other plausible answer", "language": "en"})
    for case in ds["cases"]:
        case["unjudged_document_ids"] = ["u"]
    for ids in report["ranked_document_ids"].values():
        ids.append("u")
    raw = json.dumps(ds, sort_keys=True).encode("utf-8")
    dataset.write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    report["dataset"].update(sha256=digest, document_count=3)
    reviewer_policy["bindings"]["dataset_sha256"] = digest
    _rewrite_candidate_and_policy(candidate, policy, report, reviewer_policy)
    result = qualification.review_candidate_report(candidate, dataset, policy)
    assert result["review_result"] == "candidate_review_incomplete"
    assert "full_relevance_judgments_required" in result["reasons"]
    assert result["observations"]["recomputed_retrieval_metrics"] == {
        "known_recall_at_5": 1, "known_recall_at_10": 1, "known_mrr": 1,
    }
    assert result["activation_allowed"] is False


@pytest.mark.parametrize("defect", ["overlap", "unknown_id", "duplicate", "non_string"])
def test_qualification_rejects_malformed_explicit_judgments(defect):
    ds = _dataset()
    negatives = {"overlap": ["a", "b"], "unknown_id": ["missing"],
                 "duplicate": ["b", "b"], "non_string": [False]}[defect]
    ds["cases"][0]["judged_negative_document_ids"] = negatives
    with pytest.raises(ValueError, match="judg"):
        qualification._validate_dataset(ds)


def test_candidate_review_recomputes_metrics_instead_of_trusting_reported_values(tmp_path: Path):
    candidate, dataset, policy, report, reviewer_policy = _write_review_inputs(tmp_path, ranking_mode="reverse")
    false_metrics = {"recall_at_5": 1.0, "recall_at_10": 1.0, "mrr": 1.0, "ndcg_at_10": 1.0}
    report["retrieval_metrics"] = false_metrics
    report["retrieval_metrics_by_query_language"] = {"en": false_metrics}
    reviewer_policy["quality_thresholds_by_language"]["en"]["minimums"] = {
        name: 0.1 for name in false_metrics
    }
    _rewrite_candidate_and_policy(candidate, policy, report, reviewer_policy)

    result = qualification.review_candidate_report(candidate, dataset, policy)

    assert result["review_result"] == "candidate_review_incomplete"
    assert "candidate_retrieval_metrics_mismatch" in result["reasons"]
    assert "candidate_language_metrics_mismatch" in result["reasons"]
    assert result["qualification_receipt_issued"] is False
    assert result["observations"]["recomputed_retrieval_metrics"]["mrr"] == 0.5


@pytest.mark.parametrize("value", [10 ** 400, float("nan"), float("inf")])
def test_candidate_review_rejects_overflow_and_nonfinite_policy_thresholds(tmp_path: Path, value):
    candidate, dataset, policy, _, reviewer_policy = _write_review_inputs(tmp_path)
    reviewer_policy["quality_thresholds_by_language"]["en"]["minimums"]["mrr"] = value
    policy.write_text(json.dumps(reviewer_policy, sort_keys=True), encoding="utf-8")

    result = qualification.review_candidate_report(candidate, dataset, policy)

    assert result["review_result"] == "candidate_review_incomplete"
    assert "review_threshold_missing_or_invalid:en:mrr" in result["reasons"]
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize(("change", "reason"), [
    ("missing_case", "candidate_ranking_case_set_mismatch"),
    ("missing_document", "candidate_ranking_document_set_mismatch:q1"),
    ("duplicate_document", "candidate_ranking_duplicate_document_id:q1"),
    ("unknown_document", "candidate_ranking_unknown_document_id:q1"),
])
def test_candidate_review_rejects_invalid_ranking_ids(tmp_path: Path, change: str, reason: str):
    candidate, dataset, policy, report, reviewer_policy = _write_review_inputs(tmp_path)
    if change == "missing_case":
        report["ranked_document_ids"].pop("q2")
    elif change == "missing_document":
        report["ranked_document_ids"]["q1"] = ["a"]
    elif change == "duplicate_document":
        report["ranked_document_ids"]["q1"] = ["a", "a"]
    else:
        report["ranked_document_ids"]["q1"] = ["a", "unknown"]
    _rewrite_candidate_and_policy(candidate, policy, report, reviewer_policy)

    result = qualification.review_candidate_report(candidate, dataset, policy)

    assert result["review_result"] == "candidate_review_incomplete"
    assert reason in result["reasons"]


@pytest.mark.parametrize(("identity", "reason"), [
    ("run_id", "candidate_run_id_missing"),
    ("evaluator_sha256", "candidate_evaluator_sha256_missing"),
    ("source_sha256", "candidate_source_sha256_missing"),
    ("model_tree_sha256", "candidate_model_tree_sha256_missing"),
    ("host_fingerprint", "candidate_host_fingerprint_missing"),
])
def test_candidate_review_missing_identity_is_incomplete(tmp_path: Path, identity: str, reason: str):
    candidate, dataset, policy, report, reviewer_policy = _write_review_inputs(tmp_path)
    if identity == "run_id":
        report.pop("run_id")
    elif identity == "evaluator_sha256":
        report["evaluator"].pop("sha256")
    elif identity == "source_sha256":
        report["source"].pop("sha256")
    elif identity == "model_tree_sha256":
        report["model"].pop("tree_sha256")
    else:
        report.pop("host_fingerprint")
    candidate_bytes = json.dumps(report, sort_keys=True).encode("utf-8")
    candidate.write_bytes(candidate_bytes)
    reviewer_policy["bindings"]["candidate_report_sha256"] = hashlib.sha256(candidate_bytes).hexdigest()
    if identity == "run_id":
        reviewer_policy["bindings"].pop("run_id")
    policy.write_text(json.dumps(reviewer_policy, sort_keys=True), encoding="utf-8")

    result = qualification.review_candidate_report(candidate, dataset, policy)

    assert result["review_result"] == "candidate_review_incomplete"
    assert reason in result["reasons"]


def test_candidate_review_fails_unexpired_quality_and_runtime_limits(tmp_path: Path):
    candidate, dataset, policy, _, reviewer_policy = _write_review_inputs(tmp_path, ranking_mode="reverse")
    reviewer_policy["candidate_measurement_limits"]["max_query_embedding_plus_bruteforce_p95_ms"] = 4.0
    reviewer_policy["candidate_measurement_limits"]["max_process_peak_working_set_bytes"] = 512
    reviewer_policy["quality_thresholds_by_language"]["en"]["minimums"]["ndcg_at_10"] = 0.7
    policy.write_text(json.dumps(reviewer_policy, sort_keys=True), encoding="utf-8")

    result = qualification.review_candidate_report(candidate, dataset, policy)

    assert result["review_result"] == "candidate_review_failed"
    assert "quality_threshold_failed:en:ndcg_at_10" in result["reasons"]
    assert "review_candidate_measurement_latency_limit_exceeded" in result["reasons"]
    assert "review_candidate_measurement_memory_limit_exceeded" in result["reasons"]


def test_candidate_review_enforces_reviewer_case_floor_and_identity(tmp_path: Path):
    candidate, dataset, policy, _, reviewer_policy = _write_review_inputs(tmp_path)
    reviewer_policy["reviewer_id"] = ""
    reviewer_policy["quality_thresholds_by_language"]["en"]["min_case_count"] = 3
    policy.write_text(json.dumps(reviewer_policy, sort_keys=True), encoding="utf-8")

    result = qualification.review_candidate_report(candidate, dataset, policy)

    assert result["review_result"] == "candidate_review_incomplete"
    assert "reviewer_id_missing" in result["reasons"]
    assert "quality_case_count_below_minimum:en" in result["reasons"]


def test_candidate_review_rejects_expired_policy_and_failed_thresholds(tmp_path: Path):
    expired = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    candidate, dataset, policy, _, reviewer_policy = _write_review_inputs(tmp_path, ranking_mode="reverse", expires_at=expired)
    reviewer_policy["quality_thresholds_by_language"]["en"]["minimums"]["ndcg_at_10"] = 0.7
    policy.write_text(json.dumps(reviewer_policy, sort_keys=True), encoding="utf-8")

    result = qualification.review_candidate_report(candidate, dataset, policy)

    assert result["review_result"] == "candidate_review_incomplete"
    assert "review_policy_expired" in result["reasons"]
    assert "quality_threshold_failed:en:ndcg_at_10" in result["reasons"]


def test_candidate_review_requires_explicit_thresholds_and_no_clobber_output(tmp_path: Path):
    candidate, dataset, policy, _, reviewer_policy = _write_review_inputs(tmp_path)
    reviewer_policy["quality_thresholds_by_language"]["en"]["minimums"].pop("mrr")
    policy.write_text(json.dumps(reviewer_policy, sort_keys=True), encoding="utf-8")

    result = qualification.review_candidate_report(candidate, dataset, policy)

    assert result["review_result"] == "candidate_review_incomplete"
    assert "review_thresholds_missing:en:mrr" in result["reasons"]
    output = tmp_path / "existing-review.json"
    output.write_text("keep", encoding="utf-8")
    with pytest.raises(FileExistsError):
        qualification._write_report(output, result)
    assert output.read_text(encoding="utf-8") == "keep"


def test_review_cli_writes_only_candidate_review_and_never_clobbers(tmp_path: Path, monkeypatch, capsys):
    candidate, dataset, policy, _, _ = _write_review_inputs(tmp_path)
    output = tmp_path / "review.json"
    monkeypatch.setattr("sys.argv", [
        "qualify_embedding_retrieval.py", "--dataset", str(dataset),
        "--candidate-report", str(candidate), "--review-policy", str(policy),
        "--output", str(output),
    ])

    qualification.main()

    saved = json.loads(output.read_text(encoding="utf-8"))
    summary = json.loads(capsys.readouterr().out)
    assert saved["schema"] == "embedding_retrieval_candidate_review.v1"
    assert saved["qualification_receipt_issued"] is False
    assert saved["activation_allowed"] is False
    assert "receipt_id" not in saved
    assert "state" not in saved
    assert summary["qualification_receipt_issued"] is False
    output.write_text("keep", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        qualification.main()
    assert exc.value.code == 1
    assert output.read_text(encoding="utf-8") == "keep"


def test_review_cli_failing_candidate_policy_writes_review_and_exits_nonzero(
    tmp_path: Path, monkeypatch, capsys,
):
    candidate, dataset, policy, _, reviewer_policy = _write_review_inputs(tmp_path, ranking_mode="reverse")
    reviewer_policy["quality_thresholds_by_language"]["en"]["minimums"]["ndcg_at_10"] = 0.7
    policy.write_text(json.dumps(reviewer_policy, sort_keys=True), encoding="utf-8")
    original_candidate_bytes = candidate.read_bytes()
    output = tmp_path / "failed-review.json"
    monkeypatch.setattr("sys.argv", [
        "qualify_embedding_retrieval.py", "--dataset", str(dataset),
        "--candidate-report", str(candidate), "--review-policy", str(policy),
        "--output", str(output),
    ])

    with pytest.raises(SystemExit) as exc:
        qualification.main()

    assert exc.value.code == 2
    assert json.loads(output.read_text(encoding="utf-8"))["review_result"] == "candidate_review_failed"
    assert candidate.read_bytes() == original_candidate_bytes
    assert json.loads(capsys.readouterr().out)["activation_allowed"] is False


@pytest.mark.skipif(os.name != "nt", reason="candidate snapshots require a Windows fixed drive")
def test_snapshot_digest_matches_embeddings_tree_framing(tmp_path: Path):
    (tmp_path / "model.bin").write_bytes(b"abc")
    name = b"model.bin"
    digest = hashlib.sha256()
    digest.update(len(name).to_bytes(4, "big"))
    digest.update(name)
    digest.update((3).to_bytes(8, "big"))
    digest.update(b"abc")

    assert qualification._snapshot_digest(tmp_path) == digest.hexdigest()


def test_dataset_requires_explicit_held_out_labels(tmp_path: Path):
    import json

    path = tmp_path / "dataset.json"
    value = _dataset()
    value["held_out"] = False
    path.write_text(json.dumps(value), encoding="utf-8")

    with pytest.raises(ValueError, match="held_out flag"):
        qualification._read_dataset(path)


def test_dataset_size_limit_reads_only_one_byte_past_bound(tmp_path: Path, monkeypatch):
    path = tmp_path / "oversized.json"
    path.write_bytes(b"123456")
    monkeypatch.setattr(qualification, "MAX_DATASET_BYTES", 5)

    with pytest.raises(ValueError, match="exceeds 5 bytes"):
        qualification._read_dataset(path)


@pytest.mark.skipif(os.name != "nt", reason="candidate snapshots require a Windows fixed drive")
@pytest.mark.parametrize(("pin_state", "scope"),
                         [("matched", "document"), ("mismatched", "document"),
                          ("unavailable", "document"), ("matched", "file")])
def test_candidate_benchmark_fixture_records_metrics_without_receipt(
    monkeypatch, tmp_path: Path, pin_state: str, scope: str,
):
    import json

    from local_ai_hub import embeddings

    dataset = _dataset()
    if scope == "file":
        dataset.update(label_scope="file", provenance={
            "source_revision": "a" * 40, "label_fixture_path": qualification.LABEL_FIXTURE,
            "label_fixture_sha256": "b" * 64, "chunk_max_bytes": qualification.FILE_CHUNK_BYTES,
            "source_files_sha256": {"a": "c" * 64},
        })
        dataset["documents"] = [{**dataset["documents"][0], "document_id": "a#0", "path": "a", "byte_start": 0}]
        for case in dataset["cases"]:
            case.pop("relevant_document_ids")
            case.pop("judged_negative_document_ids")
        dataset["cases"][0].update(expected_paths=["a"], expected_symbols=[], category="symbol", negative=False)
        dataset["cases"][1].update(expected_paths=[], expected_symbols=[], category="no_match", negative=True,
                                   language="cz")
    dataset_path = tmp_path / "dataset.json"
    dataset_path.write_text(json.dumps(dataset), encoding="utf-8")
    snapshot = tmp_path / "snapshot"
    snapshot.mkdir()
    (snapshot / "weights.bin").write_bytes(b"weights")
    digest = qualification._snapshot_digest(snapshot)
    if pin_state == "matched":
        monkeypatch.setattr(qualification, "DOCUMENT_BATCH_SIZE", 1, raising=False)
    calls = []

    class FakeEmbeddingModel:
        def __init__(self, config):
            assert config["models"]["embedding"] == str(snapshot.resolve())
            assert config["models"]["embedding_backend"] == "sentence-transformers"
            assert config["models"]["embedding_device"] == "cpu"

        def encode_qualified(self, texts, *, query, expected_model_digest, **_kwargs):
            calls.append((texts, query, expected_model_digest))
            if not query and pin_state == "matched":
                assert len(texts) <= 1, "document batch exceeds the qualified call bound"
            if pin_state == "unavailable":
                return {"success": False, "error_code": "qualified_embedding_model_unavailable"}
            vectors = {"alpha document": [1.0, 0.0], "beta document": [0.0, 1.0],
                       "alpha": [1.0, 0.0], "beta": [0.0, 1.0]}
            runtime_digest = digest if pin_state == "matched" else "e" * 64
            return {"success": True, "model_digest": runtime_digest, "backend": "sentence-transformers",
                    "device": "cpu", "degraded": False,
                    "embedding_space_id": "space-1",
                    "embeddings": [vectors[text] for text in texts]}

        def release(self):
            return True

    monkeypatch.setattr(embeddings, "EmbeddingModel", FakeEmbeddingModel)
    monkeypatch.setattr(qualification, "_host_fingerprint", lambda: "d" * 64)
    runtime = {"backend": "sentence-transformers", "device": "cpu", "python": "test",
               "packages": {"sentence-transformers": "1", "transformers": "1", "torch": "1"}}
    monkeypatch.setattr(embeddings, "embedding_runtime_identity", lambda *_args: runtime)
    monkeypatch.setattr(qualification, "_peak_working_set_bytes", lambda: 1024)
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "1")
    if pin_state != "matched":
        with pytest.raises(ValueError, match="document embedding lacks exact runtime snapshot digest or CPU route"):
            qualification.run_candidate_benchmark(
                dataset_path, snapshot=snapshot,
                latency_budget_ms=1000, memory_budget_bytes=2048,
            )
        assert len(calls) == 1
        assert calls[0][2] == digest
        return

    report = qualification.run_candidate_benchmark(
        dataset_path, snapshot=snapshot,
        latency_budget_ms=1000, memory_budget_bytes=2048,
        expected_snapshot_sha256=digest if scope == "file" else None,
    )

    expected_document_calls = [[document["text"]] for document in dataset["documents"]]
    assert [texts for texts, query, _ in calls if not query] == expected_document_calls
    assert [query for _, query, _ in calls] == [False] * len(expected_document_calls) + [True, True]
    assert all(call[2] == digest for call in calls)
    assert report["candidate_status"] == "candidate_only"
    assert report["qualification_receipt_issued"] is False
    assert report["activation_allowed"] is False
    assert report["dataset"]["sha256"] == hashlib.sha256(dataset_path.read_bytes()).hexdigest()
    assert report["source"]["sha256"] == hashlib.sha256(qualification.SOURCE_FILE.read_bytes()).hexdigest()
    assert report["runtime"] == runtime
    assert report["runtime_fingerprint"] == embeddings.stable_hash(runtime)
    if scope == "file":
        assert report["retrieval_judgment_scope"] == "known_positive_only"
        assert report["retrieval_metrics"] == {"known_recall_at_5": 1.0, "known_recall_at_10": 1.0, "known_mrr": 1.0}
    else:
        assert report["retrieval_judgment_scope"] == "full_relevance"
        assert report["retrieval_metrics"] == {
            "recall_at_5": 1.0, "recall_at_10": 1.0, "mrr": 1.0, "ndcg_at_10": 1.0,
        }
    if scope == "file":
        assert report["ranked_document_ids"] == {"q1": ["a#0"], "q2": ["a#0"]}
        assert report["dataset"]["positive_case_count_by_query_language"] == {"en": 1}
        assert report["negative_no_match"] == {
            "q2": {"top1_chunk_id": "a#0", "top1_file_path": "a", "top1_cosine": 0.0},
        }
        review_root = tmp_path / "review"
        review_root.mkdir()
        candidate_path, _, policy_path, _, policy = _write_review_inputs(review_root)
        policy["retrieval_scope"] = "file"
        policy["quality_thresholds_by_language"]["en"]["min_case_count"] = 1
        policy["candidate_measurement_limits"]["max_query_embedding_plus_bruteforce_p95_ms"] = 1000
        policy["bindings"].update({
            "dataset_sha256": report["dataset"]["sha256"], "run_id": report["run_id"],
            "evaluator_sha256": report["evaluator"]["sha256"], "source_sha256": report["source"]["sha256"],
            "model_tree_sha256": digest,
        })
        _rewrite_candidate_and_policy(candidate_path, policy_path, report, policy)
        review = qualification.review_candidate_report(candidate_path, dataset_path, policy_path)
        assert review["review_result"] == "candidate_review_incomplete", review["reasons"]
        assert "full_relevance_judgments_required" in review["reasons"]
        assert review["qualification_receipt_issued"] is False
        assert review["activation_allowed"] is False
    else:
        assert report["ranked_document_ids"] == {"q1": ["a", "b"], "q2": ["b", "a"]}
    assert report["measurements"]["source"] == "measured_in_this_process"
    assert "load_and_encode" in next(key for key in report["measurements"] if key.startswith("document_"))
    assert "bruteforce" in next(key for key in report["measurements"] if key.startswith("query_"))
    assert report["measurements"]["deadline_mode"].startswith("cooperative")
    assert "cannot be interrupted" in report["measurements"]["deadline_mode"]
    assert "receipt_id" not in report
    assert "state" not in report


def test_unc_snapshot_is_rejected_before_path_access():
    with pytest.raises(ValueError, match="UNC or network"):
        qualification._local_snapshot(Path(r"\\server\share\snapshot"))


@pytest.mark.skipif(os.name != "nt", reason="snapshot qualification uses local Windows drives")
@pytest.mark.parametrize("position", ["ancestor", "directory", "file"])
def test_snapshot_does_not_read_reparse_entries(tmp_path, monkeypatch, position):
    from types import SimpleNamespace

    snapshot = tmp_path / "model" / "snapshot"
    nested = snapshot / "weights"
    nested.mkdir(parents=True)
    weight = nested / "weights.bin"
    weight.write_bytes(b"synthetic model weights")
    blocked = {"ancestor": snapshot.parent, "directory": nested, "file": weight}[position]
    original_lstat = Path.lstat
    visited = []

    def lstat(path):
        metadata = original_lstat(path)
        visited.append(path)
        if path == blocked:
            return SimpleNamespace(st_mode=metadata.st_mode, st_file_attributes=metadata.st_file_attributes | 0x400)
        return metadata

    monkeypatch.setattr(Path, "lstat", lstat)
    with pytest.raises(ValueError, match="reparse point"):
        qualification._snapshot_digest(snapshot)
    assert blocked in visited
    if position == "ancestor":
        assert snapshot not in visited


def test_report_output_uses_exclusive_create(tmp_path: Path):
    output = tmp_path / "existing.json"
    output.write_text("keep", encoding="utf-8")

    with pytest.raises(FileExistsError):
        qualification._write_report(output, {"candidate_status": "candidate_only"})

    assert output.read_text(encoding="utf-8") == "keep"
    assert list(tmp_path.glob("*.tmp")) == []


def test_report_link_failure_leaves_no_partial_output_or_temporary_file(tmp_path: Path, monkeypatch):
    output = tmp_path / "candidate.json"

    def fail_link(*_args):
        raise OSError("simulated link failure")

    monkeypatch.setattr(qualification.os, "link", fail_link)
    with pytest.raises(OSError, match="simulated link failure"):
        qualification._write_report(output, {"candidate_status": "candidate_only"})

    assert not output.exists()
    assert list(tmp_path.glob(".*.tmp")) == []


@pytest.mark.parametrize("external_labels", [False, True])
def test_prepare_holdout_uses_candidate_commit_and_preserves_file_labels(tmp_path: Path, external_labels: bool):
    root = tmp_path / "candidate"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "test@example.invalid"], check=True)

    source = root / "docs" / "alpha.md"
    source.parent.mkdir()
    source.write_text("committed alpha text", encoding="utf-8")
    corpus = {
        "schema_version": "relevance_corpus.v1",
        "total_queries": 2,
        "queries": [
            {"id": "positive", "category": "exact_symbol", "language": "en",
             "query": "alpha", "expected_paths": ["docs/alpha.md"],
             "expected_symbols": ["metadata_only"], "negative": False},
            {"id": "no_match", "category": "no_match", "language": "en",
             "query": "unknown", "expected_paths": [],
             "expected_symbols": [], "negative": True},
        ],
    }
    fixture = root / "tests" / "fixtures" / "relevance_quality_corpus.json"
    fixture.parent.mkdir(parents=True)
    fixture_bytes = json.dumps(corpus, sort_keys=True).encode("utf-8")
    fixture.write_bytes(fixture_bytes)
    subprocess.run(["git", "-C", str(root), "add", "docs/alpha.md",
                    "tests/fixtures/relevance_quality_corpus.json"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-qm", "candidate snapshot"], check=True)
    revision = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"], check=True,
        capture_output=True, text=True,
    ).stdout.strip()

    source.write_text("dirty replacement text", encoding="utf-8")
    fixture.write_text("{}", encoding="utf-8")
    if external_labels:
        labels = tmp_path / "independent-labels.json"
        corpus["source_revision"] = "0" * 40
        labels.write_text(json.dumps(corpus), encoding="utf-8")
        with pytest.raises(ValueError, match="label fixture source_revision"):
            qualification._prepare_holdout(root, revision, "operator-test", label_fixture=labels)
        corpus["source_revision"] = revision
        corpus["queries"][0]["query"] = "independent external query"
        fixture_bytes = json.dumps(corpus, sort_keys=True).encode("utf-8")
        labels.write_bytes(fixture_bytes)
        holdout = qualification._prepare_holdout(root, revision, "operator-test", label_fixture=labels)
        assert holdout["provenance"]["label_fixture_origin"] == "external"
        assert holdout["provenance"]["label_fixture_path"] == labels.name
        assert holdout["cases"][0]["text"] == "independent external query"
    else:
        holdout = qualification._prepare_holdout(root, revision, "operator-test")

    assert holdout["label_scope"] == "file"
    assert holdout["provenance"]["source_revision"] == revision
    assert holdout["provenance"]["label_fixture_sha256"] == hashlib.sha256(fixture_bytes).hexdigest()
    assert [case["case_id"] for case in holdout["cases"]] == ["positive", "no_match"]
    assert holdout["cases"][0]["expected_paths"] == ["docs/alpha.md"]
    assert holdout["cases"][0]["negative"] is False
    assert holdout["cases"][1]["expected_paths"] == []
    assert holdout["cases"][1]["negative"] is True
    assert holdout["provenance"]["source_files_sha256"] == {
        "docs/alpha.md": hashlib.sha256(b"committed alpha text").hexdigest(),
    }
    assert len(holdout["documents"]) == 1
    document = holdout["documents"][0]
    assert (document["path"], document["text"], document["document_id"]) == (
        "docs/alpha.md", "committed alpha text", "docs/alpha.md#0",
    )


@pytest.mark.parametrize("full_judgment", [False, True])
def test_file_ranking_collapses_chunks_and_excludes_no_match_from_ranking_metrics(full_judgment):
    dataset = {
        "label_scope": "file",
        "documents": [
            {"document_id": "a#0", "path": "a"},
            {"document_id": "a#2048", "path": "a"},
            {"document_id": "b#0", "path": "b"},
        ],
        "cases": [
            {"case_id": "positive", "language": "en", "expected_paths": ["b"], "negative": False},
            {"case_id": "no_match", "language": "cz", "expected_paths": [], "negative": True},
        ],
    }
    ranked = {"positive": ["a#0", "a#2048", "b#0"], "no_match": ["b#0", "a#0", "a#2048"]}

    if full_judgment:
        dataset["cases"][0]["judged_negative_paths"] = ["a"]
    metrics, by_language = qualification._dataset_metrics(dataset, ranked)

    if full_judgment:
        assert metrics["mrr"] == 0.5
        assert metrics["recall_at_5"] == 1
        assert metrics["ndcg_at_10"] == pytest.approx(1 / math.log2(3))
    else:
        assert metrics == {"known_recall_at_5": 1, "known_recall_at_10": 1, "known_mrr": 0.5}
    assert by_language == {"en": metrics}


def test_file_ranking_preserves_all_judgment_labels_after_path_projection(monkeypatch):
    dataset = {
        "label_scope": "file",
        "documents": [
            {"document_id": "a#0", "path": "a"},
            {"document_id": "b#0", "path": "b"},
            {"document_id": "c#0", "path": "c"},
        ],
        "cases": [{
            "case_id": "positive", "language": "en", "expected_paths": ["a"],
            "judged_negative_paths": ["b"], "unjudged_paths": ["c"], "negative": False,
        }],
    }
    captured = {}

    def metrics(cases, ranked, *, full_relevance):
        captured["cases"] = cases
        captured["ranked"] = ranked
        captured["full_relevance"] = full_relevance
        return {}

    monkeypatch.setattr(qualification, "_retrieval_metrics", metrics)
    monkeypatch.setattr(qualification, "_metrics_by_language", lambda *args, **kwargs: {})
    qualification._dataset_metrics(dataset, {"positive": ["c#0", "a#0", "b#0"]})
    case = captured["cases"][0]
    assert case["relevant_document_ids"] == ["a"]
    assert case["judged_negative_document_ids"] == ["b"]
    assert case["unjudged_document_ids"] == ["c"]
    assert captured["ranked"]["positive"] == ["c", "a", "b"]
    assert captured["full_relevance"] is False


def test_file_scope_unjudged_path_downgrades_after_chunk_to_path_projection():
    dataset = {
        "label_scope": "file",
        "documents": [
            {"document_id": "alpha#0", "path": "alpha"},
            {"document_id": "beta#0", "path": "beta"},
            {"document_id": "beta#2048", "path": "beta"},
            {"document_id": "gamma#0", "path": "gamma"},
        ],
        "cases": [{
            "case_id": "q", "language": "en", "expected_paths": ["beta"],
            "judged_negative_paths": ["alpha"], "unjudged_paths": ["gamma"], "negative": False,
        }],
    }
    metrics, by_language = qualification._dataset_metrics(
        dataset, {"q": ["gamma#0", "alpha#0", "beta#0", "beta#2048"]},
    )

    assert metrics == {"known_recall_at_5": 1.0, "known_recall_at_10": 1.0, "known_mrr": 1 / 3}
    assert "ndcg_at_10" not in metrics
    assert by_language == {"en": metrics}


def test_prepare_calibration_preserves_role_and_verifies_source_anchors_and_absent_tokens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    root = tmp_path / "calibration-source"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "test@example.invalid"], check=True)
    source = root / "src" / "alpha.py"
    source.parent.mkdir()
    source.write_text("def knowledge_search():\n    return 'catalog'\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "src/alpha.py"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "source"], check=True)
    revision = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"], check=True,
        capture_output=True, text=True,
    ).stdout.strip()
    blob_oid = subprocess.run(
        ["git", "-C", str(root), "rev-parse", f"{revision}:src/alpha.py"], check=True,
        capture_output=True, text=True,
    ).stdout.strip()
    blob_bytes = subprocess.run(
        ["git", "-C", str(root), "cat-file", "blob", blob_oid], check=True,
        capture_output=True,
    ).stdout
    blob_sha256 = hashlib.sha256(blob_bytes).hexdigest()

    corpus = {
        "schema": "relevance_corpus.v1",
        "source_revision": revision,
        "dataset_role": "calibration",
        "calibration_purpose": "no_match_cutoff",
        "metadata": {
            "source_pool": ["src/alpha.py"],
            "source_fingerprint": "git_blob_object_id_sha1",
            "source_sha256_algorithm": "sha256_raw_blob_bytes",
            "source_blob_object_ids": {"src/alpha.py": blob_oid},
            "source_blob_sha256": {"src/alpha.py": blob_sha256},
        },
        "total_queries": 2,
        "queries": [
            {"id": "positive-cs", "category": "source_function", "language": "cs",
             "query": "Jak hledá knowledge_search?", "expected_paths": ["src/alpha.py"],
             "expected_symbols": ["knowledge_search"], "negative": False,
             "evidence": [{"path": "src/alpha.py", "anchor": "def knowledge_search("}]},
            {"id": "negative-en", "category": "no_match", "language": "en",
             "query": "Find calib_nomatch_absent_001", "expected_paths": [],
             "expected_symbols": [], "negative": True, "evidence": [],
             "negative_exact_term": "calib_nomatch_absent_001"},
        ],
    }
    labels = tmp_path / "calibration-labels.json"
    label_bytes = json.dumps(corpus, sort_keys=True).encode("utf-8")
    labels.write_bytes(label_bytes)

    dataset = qualification._prepare_holdout(
        root, revision, "calibration-author", label_fixture=labels, dataset_role="calibration",
    )

    assert dataset["dataset_role"] == "calibration"
    assert dataset["held_out"] is False
    assert dataset["provenance"]["source_revision"] == revision
    assert dataset["provenance"]["calibration_purpose"] == "no_match_cutoff"
    assert dataset["provenance"]["source_pool"] == ["src/alpha.py"]
    assert dataset["provenance"]["label_fixture_sha256"] == hashlib.sha256(label_bytes).hexdigest()
    assert dataset["cases"][1]["negative_exact_term"] == "calib_nomatch_absent_001"
    qualification._validate_dataset(dataset)

    dataset_path = tmp_path / "calibration-dataset.json"
    qualification._write_report(dataset_path, dataset)
    lexical = qualification.run_lexical_reference(dataset_path, source_root=root)
    assert lexical["retrieval"]["metrics_computed"] is False
    assert lexical["retrieval"]["threshold_selection"] is False
    assert lexical["cases"][0]["ranked_file_paths"] == ["src/alpha.py"]
    assert lexical["cases"][1]["ranked_file_paths"] == []

    holdout = dict(dataset, dataset_role="holdout", held_out=True)
    holdout_path = tmp_path / "holdout-dataset.json"
    qualification._write_report(holdout_path, holdout)
    with pytest.raises(ValueError, match="requires a calibration dataset"):
        qualification.run_lexical_reference(holdout_path, source_root=root)

    from local_ai_hub.repo_tools import RepositoryTools

    monkeypatch.setattr(RepositoryTools, "search", lambda *_args, **_kwargs: {
        "success": True, "results": [], "truncated": True, "has_more": False,
    })
    with pytest.raises(ValueError, match="ranking is incomplete"):
        qualification.run_lexical_reference(dataset_path, source_root=root)

    monkeypatch.setattr(RepositoryTools, "search", lambda *_args, **_kwargs: {
        "success": True, "results": [], "truncated": False,
    })
    with pytest.raises(ValueError, match="ranking is incomplete"):
        qualification.run_lexical_reference(dataset_path, source_root=root)

    monkeypatch.setattr(RepositoryTools, "search", lambda *_args, **_kwargs: {
        "success": True, "results": [{"path": "../outside.py"}],
        "truncated": False, "has_more": False,
    })
    with pytest.raises(ValueError, match="outside the pinned candidate pool"):
        qualification.run_lexical_reference(dataset_path, source_root=root)

    monkeypatch.setattr(RepositoryTools, "search", lambda *_args, **_kwargs: {
        "success": True, "results": [{"path": "src/alpha.py", "score": "invalid"}],
        "truncated": False, "has_more": False,
    })
    with pytest.raises(ValueError, match="score is malformed"):
        qualification.run_lexical_reference(dataset_path, source_root=root)

    monkeypatch.setattr(RepositoryTools, "search", lambda *_args, **_kwargs: {
        "success": True, "results": [
            {"path": "src/alpha.py", "score": 1.0}, {"path": "src/alpha.py"},
        ], "truncated": False, "has_more": False,
    })
    with pytest.raises(ValueError, match="mixes scored and unscored hits"):
        qualification.run_lexical_reference(dataset_path, source_root=root)

    pool_sha256 = qualification._source_pool_sha256(["src/alpha.py"], {"src/alpha.py": blob_sha256})
    corpus["calibration_purpose"] = "semantic_no_match"
    corpus["metadata"]["source_pool_sha256"] = pool_sha256
    semantic_negative = corpus["queries"][1]
    semantic_negative["query"] = "Which API provides absent semantic capability?"
    semantic_negative.pop("negative_exact_term")
    corpus["metadata"].pop("semantic_label_review", None)
    reviewed_fixture_bytes = (
        json.dumps(corpus, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")
    reviewed_fixture_sha256 = hashlib.sha256(reviewed_fixture_bytes).hexdigest()
    corpus["metadata"]["semantic_label_review"] = {
        "review_status": "independently_reviewed",
        "reviewer_id": "independent-test-reviewer",
        "reviewed_fixture_sha256": reviewed_fixture_sha256,
        "reviewed_source_revision": revision,
        "reviewed_pool_sha256": pool_sha256,
        "reviewed_case_count": 1,
        "scenario_count": 1,
    }
    semantic_negative["semantic_no_match_review"] = {
        "review_status": "independently_reviewed",
        "reviewer_id": "independent-test-reviewer",
        "rationale": "Test-only synthetic label for a pool-bound reviewer record.",
        "reviewed_source_revision": revision,
        "reviewed_fixture_sha256": reviewed_fixture_sha256,
        "reviewed_pool_sha256": pool_sha256,
    }
    labels.write_text(json.dumps(corpus), encoding="utf-8")
    semantic_dataset = qualification._prepare_holdout(
        root, revision, "calibration-author", label_fixture=labels, dataset_role="calibration",
    )
    assert semantic_dataset["held_out"] is False
    assert semantic_dataset["provenance"]["calibration_purpose"] == "semantic_no_match"
    assert semantic_dataset["provenance"]["source_pool_sha256"] == pool_sha256
    assert semantic_dataset["cases"][1]["semantic_no_match_review"]["reviewer_id"] == "independent-test-reviewer"
    corpus["metadata"]["semantic_label_review"]["reviewed_fixture_sha256"] = "0" * 64
    semantic_negative["semantic_no_match_review"]["reviewed_fixture_sha256"] = "0" * 64
    labels.write_text(json.dumps(corpus), encoding="utf-8")
    with pytest.raises(ValueError, match="fixture digest mismatch"):
        qualification._prepare_holdout(
            root, revision, "calibration-author", label_fixture=labels, dataset_role="calibration",
        )
    corpus["metadata"]["semantic_label_review"]["reviewed_fixture_sha256"] = reviewed_fixture_sha256
    semantic_negative["semantic_no_match_review"]["reviewed_fixture_sha256"] = reviewed_fixture_sha256
    semantic_negative["semantic_no_match_review"]["reviewed_pool_sha256"] = "0" * 64
    labels.write_text(json.dumps(corpus), encoding="utf-8")
    with pytest.raises(ValueError, match="review pool fingerprint mismatch"):
        qualification._prepare_holdout(
            root, revision, "calibration-author", label_fixture=labels, dataset_role="calibration",
        )
    semantic_negative["semantic_no_match_review"]["reviewed_pool_sha256"] = pool_sha256

    corpus["queries"][0]["evidence"][0]["anchor"] = "def absent_function("
    reviewed_fixture_sha256 = qualification._semantic_review_input_sha256(corpus)
    corpus["metadata"]["semantic_label_review"]["reviewed_fixture_sha256"] = reviewed_fixture_sha256
    semantic_negative["semantic_no_match_review"]["reviewed_fixture_sha256"] = reviewed_fixture_sha256
    labels.write_text(json.dumps(corpus), encoding="utf-8")
    with pytest.raises(ValueError, match="calibration source anchor missing"):
        qualification._prepare_holdout(root, revision, "calibration-author", label_fixture=labels,
                                       dataset_role="calibration")

    corpus["queries"][0]["evidence"][0]["anchor"] = "def knowledge_search("
    corpus["calibration_purpose"] = "no_match_cutoff"
    corpus["queries"][1].pop("semantic_no_match_review")
    corpus["queries"][1]["negative_exact_term"] = "knowledge_search"
    corpus["queries"][1]["query"] = "Find knowledge_search"
    labels.write_text(json.dumps(corpus), encoding="utf-8")
    with pytest.raises(ValueError, match="no-match term occurs in the pinned candidate pool"):
        qualification._prepare_holdout(root, revision, "calibration-author", label_fixture=labels,
                                       dataset_role="calibration")
