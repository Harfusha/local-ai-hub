from __future__ import annotations

from copy import deepcopy
import json

import pytest

from capability_evidence_support import config, evidence, identity, model, perf as _base_perf, receipt
from local_ai_hub.model_capability_matrix import (
    ASSIST_OUTPUT_SCHEMAS, ASSIST_PROMPT_CONTRACT_ID, REPOSITORY_SEARCH_PURPOSE,
    EXECUTION_IDENTITY_FIELDS, TASK_ACTIONS, effective_context_envelope,
    load_assist_manifest, load_execution_manifest, resolve_assist_manifest,
    resolve_bounded_assist_manifest, resolve_execution_manifest, select_assist_route, select_task_route,
    RERANKER_EVALUATION_ID, RERANKER_PURPOSE, _qualification_reason, host_fingerprint, select_assist_route,
)


HOST = {"platform": "Windows", "os": "windows", "arch": "amd64",
        "cpu": {"name": "Test CPU", "logical_cores": 8},
        "ram": {"total_gb": 16}, "gpus": [], "npus": []}


def perf(**changes):
    return {**_base_perf(), "latency_budget_ms": 1800, **changes}


def resolve(*, cfg=None, models=None, receipts=None, measurements=None):
    qualifications = [receipt()] if receipts is None else receipts
    hosts = measurements
    if hosts is None:
        hosts = [{**perf(), **{key: row.get(key) for key in (
            "task_kind", "purpose", "language", "output_schema_id", "receipt_id",
        )}} for row in qualifications]
    return resolve_execution_manifest(
        config() if cfg is None else cfg,
        installed=[model()] if models is None else models,
        qualifications=qualifications,
        host_results=hosts,
    )


def choose(manifest, **overrides):
    args = {"purpose": "log_level", "language": "en", "input_tokens": 100,
            "output_tokens": 64, "label_count": 4}
    return select_assist_route(manifest, "classify", **{**args, **overrides})


def _bounded_receipt(**changes):
    return {**receipt(), "output_schema_id": "bounded_assist.classify.v1",
            "prompt_contract_id": ASSIST_PROMPT_CONTRACT_ID,
            "valid_until": "2099-01-01T00:00:00Z", **changes}


def _bounded_perf(**changes):
    hardware = config()["_hardware"]
    return {**perf(), "backend_ready": True, "task_kind": "classify", "purpose": "log_level",
            "language": "en", "output_schema_id": "bounded_assist.classify.v1",
            "prompt_contract_id": ASSIST_PROMPT_CONTRACT_ID,
            "qualification_receipt_id": "reviewed-case-set", "valid_until": "2099-01-01T00:00:00Z",
            "host_fingerprint": host_fingerprint(hardware), **changes}


def test_preprocess_q4_receipt_does_not_require_quantization_in_model_tag():
    import hashlib

    from local_ai_hub.preprocess_contract import FILE_CARD_OUTPUT_SCHEMA_ID, FILE_CARD_PROMPT_VERSION, FILE_CARD_SYSTEM

    qualification = {
        **receipt(), "model": "fixture-preprocess:final", "task_kind": "preprocess",
        "purpose": "file_card", "domain": "code", "output_schema_id": FILE_CARD_OUTPUT_SCHEMA_ID,
        "prompt_contract_id": FILE_CARD_PROMPT_VERSION,
        "prompt_contract": hashlib.sha256(FILE_CARD_SYSTEM.encode("utf-8")).hexdigest(),
    }

    assert qualification["quantization"] == "Q4_K_M"
    assert _qualification_reason(qualification) is None


def _file_card_qualification_variant(**changes):
    import hashlib

    from local_ai_hub.preprocess_contract import FILE_CARD_OUTPUT_SCHEMA_ID, FILE_CARD_PROMPT_VERSION, FILE_CARD_SYSTEM

    contract = hashlib.sha256(FILE_CARD_SYSTEM.encode("utf-8")).hexdigest()
    qualification = {**receipt(), "task_kind": "preprocess", "purpose": "file_card",
                     "domain": "code", "modality": "text", "output_schema_id": FILE_CARD_OUTPUT_SCHEMA_ID,
                     "prompt_contract_id": FILE_CARD_PROMPT_VERSION, "prompt_contract": contract, **changes}
    installed = {**model(), "prompt_contract": contract}
    measurement = {**perf(), "prompt_contract": contract,
                   **{key: qualification[key] for key in ("task_kind", "purpose", "language",
                                                         "output_schema_id", "receipt_id")}}
    return qualification, installed, measurement


def test_exact_file_card_scope_still_qualifies_configured_route():
    qualification, installed, measurement = _file_card_qualification_variant()
    manifest = resolve(models=[installed], receipts=[qualification], measurements=[measurement])
    cell = manifest["tasks"]["preprocess"]
    assert cell["state"] == "green"
    route = select_task_route(manifest, "preprocess", purpose="file_card", domain="code", language="en",
                              input_tokens=100, output_tokens=64, variant=installed["model"])
    assert route is not None
    assert route["model"] == installed["model"]
    assert route["output_schema_id"] == qualification["output_schema_id"]
    assert route["prompt_contract_id"] == qualification["prompt_contract_id"]
    assert select_task_route(manifest, "preprocess", purpose="project_business_logic", domain="code",
                             language="en", input_tokens=100, output_tokens=64, variant=installed["model"]) is None


@pytest.mark.parametrize("changes",[
    {"purpose":"project_business_logic"}, {"purpose":"project_card"}, {"purpose":"module_card"},
    {"purpose":"refiner_card"}, {"purpose":"draft_card"}, {"domain":"general"},
    {"modality":"vision"}, {"modality":"audio"},
])
def test_preprocess_file_card_receipt_cannot_be_relabeled_as_another_scope(changes):
    qualification, installed, measurement = _file_card_qualification_variant(**changes)
    assert _qualification_reason(qualification) == "preprocess_scope_mismatch"
    manifest = resolve(models=[installed], receipts=[qualification], measurements=[measurement])
    cell = manifest["tasks"]["preprocess"]
    assert cell["state"] != "green" and not cell["routes"]
    assert {"receipt_id":qualification["receipt_id"],"reason":"preprocess_scope_mismatch"} in cell["diagnostics"]
    assert select_task_route(manifest, "preprocess", purpose=qualification["purpose"],
        domain=qualification["domain"], modality=qualification["modality"], language="en",
        input_tokens=100, output_tokens=64, variant=installed["model"], image_count=1, audio_seconds=1) is None


def reranker_config():
    return {"_hardware": {**HOST, "profile": "cpu"},
            "features": {"tasks": True, "local_reranking": True},
            "models": {"reranker": "cross-encoder:test"},
            "cpu_retrieval": {"reranker_max_length": 512}, "rag": {"rerank_candidates": 16}}


def reranker_installed():
    return {"model": "cross-encoder:test", "model_digest": "c" * 64,
            "installed": True, "backend_ready": True}


def reranker_receipt(**changes):
    return {"model": "cross-encoder:test", "model_digest": "c" * 64,
            "receipt_id": "rerank-receipt", "suite_version": "search-v1",
            "dataset_hash": "d" * 64, "run_id": "run-rerank-1", "evaluator_id": "reviewed-evaluator",
            "task_kind": "rerank", "purpose": RERANKER_PURPOSE, "evaluation_id": RERANKER_EVALUATION_ID,
            "runtime_fingerprint": "f" * 64,
            "language": "*", "language_coverage": ["cs", "en", "symbol"],
            "operator_reviewed": True, "reviewer_id": "reviewer-1",
            "passed": True, "critical_failures": 0, "case_count": 24,
            "max_candidates": 16, "max_length": 512,
            "retrieval_metrics": {"status": "measured", "k": 8,
                                  "baseline": {"ndcg_at_k": 0.6, "reciprocal_rank": 0.5, "recall_at_k": 0.8},
                                  "candidate": {"ndcg_at_k": 0.7, "reciprocal_rank": 0.6, "recall_at_k": 0.8}},
            "valid_until": "2099-01-01T00:00:00Z", **changes}


def reranker_perf(**changes):
    return {"model": "cross-encoder:test", "model_digest": "c" * 64,
            "qualification_receipt_id": "rerank-receipt", "task_kind": "rerank",
            "purpose": RERANKER_PURPOSE, "evaluation_id": RERANKER_EVALUATION_ID,
            "runtime_fingerprint": "f" * 64,
            "dataset_hash": "d" * 64, "max_candidates": 16, "max_length": 512,
            "measured": True, "backend": "torch", "device": "cpu", "p95_total_ms": 800,
            "latency_budget_ms": 800,
            "peak_memory_bytes": 100, "memory_budget_bytes": 1000,
            "host_fingerprint": host_fingerprint(HOST), "valid_until": "2099-01-01T00:00:00Z", **changes}


def _onnx_export_contract(**parameters):
    return {"contract_id": "cross-encoder-onnx-export.v1",
            "parameters": {"opset": 17, "precision": "fp32", **parameters}}


def test_reranker_requires_model_digest_task_retrieval_and_exact_host_evidence(monkeypatch):
    import local_ai_hub.model_capability_matrix as matrix

    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "a" * 64)
    host = {**HOST, "profile": "cpu"}
    qualified = matrix.resolve_assist_manifest(
        {**reranker_config(), "_hardware": host}, installed=[reranker_installed()], qualifications=[], host_results=[],
        reranker_qualifications=[reranker_receipt()],
        reranker_host_results=[reranker_perf(host_fingerprint=matrix.host_fingerprint(host))],
    )
    cell = qualified["capabilities"]["reranking"]
    assert cell["state"] == "green"
    assert cell["routes"][0]["model_digest"] == "c" * 64
    assert cell["reason"] == "installed_and_measured"

    unqualified_host = reranker_perf(host_fingerprint=matrix.host_fingerprint(host))
    for key in ("qualification_receipt_id", "purpose", "evaluation_id", "dataset_hash", "runtime_fingerprint"):
        unqualified_host.pop(key, None)
    defaulted_config = reranker_config()
    defaulted_config["features"].pop("local_reranking", None)
    unqualified = matrix.resolve_assist_manifest(
        {**defaulted_config, "_hardware": host}, installed=[reranker_installed()], qualifications=[], host_results=[],
        reranker_qualifications=[], reranker_host_results=[unqualified_host],
    )
    unqualified_cell = unqualified["capabilities"]["reranking"]
    assert unqualified_cell["state"] == "green"
    assert unqualified_cell["routes"][0]["model_digest"] == "c" * 64
    assert "receipt_id" not in unqualified_cell["routes"][0]

    tasks_disabled = matrix.resolve_assist_manifest(
        {**reranker_config(), "features": {"tasks": False, "rag": True, "local_reranking": True}},
        installed=[reranker_installed()], qualifications=[], host_results=[],
        reranker_qualifications=[reranker_receipt()],
        reranker_host_results=[reranker_perf(host_fingerprint=matrix.host_fingerprint(host))],
    )
    assert tasks_disabled["capabilities"]["reranking"]["state"] == "green"

    for bad_receipt, bad_host, expected_state in (
        ({"model_digest": "e" * 64}, {}, "green"),
        ({"task_kind": "classify"}, {}, "green"),
        ({"evaluation_id": "wrong-eval"}, {}, "green"),
        ({"retrieval_metrics": {"status": "measured", "k": 8,
          "baseline": {"ndcg_at_k": .8, "reciprocal_rank": .8, "recall_at_k": .8},
          "candidate": {"ndcg_at_k": .6, "reciprocal_rank": .7, "recall_at_k": .8}}}, {}, "green"),
        ({}, {"host_fingerprint": "f" * 64}, "grey"),
        ({}, {"qualification_receipt_id": "different"}, "green"),
        ({}, {"peak_memory_bytes": 1001}, "grey"),
    ):
        result = matrix.resolve_assist_manifest(
            {**reranker_config(), "_hardware": host}, installed=[reranker_installed()],
            qualifications=[], host_results=[],
            reranker_qualifications=[reranker_receipt(**bad_receipt)],
            reranker_host_results=[{**reranker_perf(), "host_fingerprint": matrix.host_fingerprint(host), **bad_host}],
        )
        assert result["capabilities"]["reranking"]["state"] == expected_state

    malformed = matrix.resolve_assist_manifest(
        {**reranker_config(), "_hardware": host}, installed=[reranker_installed()], qualifications=[], host_results=[],
        reranker_qualifications=[reranker_receipt(critical_failures=True, passed=False)],
        reranker_host_results=[reranker_perf(host_fingerprint=matrix.host_fingerprint(host))],
    )
    assert malformed["capabilities"]["reranking"]["state"] == "green"
    unreviewed = matrix.resolve_assist_manifest(
        {**reranker_config(), "_hardware": host}, installed=[reranker_installed()], qualifications=[], host_results=[],
        reranker_qualifications=[reranker_receipt(operator_reviewed=False)],
        reranker_host_results=[reranker_perf(host_fingerprint=matrix.host_fingerprint(host))],
    )
    assert unreviewed["capabilities"]["reranking"]["state"] == "green"


def test_reranker_host_identity_missing_or_feature_disabled_never_green(monkeypatch):
    import local_ai_hub.model_capability_matrix as matrix

    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "")
    inputs = dict(installed=[reranker_installed()], qualifications=[], host_results=[],
                  reranker_qualifications=[reranker_receipt()], reranker_host_results=[reranker_perf()])
    assert matrix.resolve_assist_manifest(reranker_config(), **inputs)["capabilities"]["reranking"]["state"] == "grey"
    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "a" * 64)
    disabled = {**reranker_config(), "features": {"tasks": True, "local_reranking": False}}
    assert matrix.resolve_assist_manifest(disabled, **inputs)["capabilities"]["reranking"]["state"] == "grey"


def test_onnx_reranker_requires_matching_receipt_and_host_artifact_identity(monkeypatch):
    import local_ai_hub.model_capability_matrix as matrix

    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "a" * 64)
    host = {**HOST, "profile": "cpu"}
    artifact_identity = {
        "onnx_artifact_sha256": "a" * 64,
        "onnx_export_contract": _onnx_export_contract(exporter="sentence-transformers@5.4"),
    }

    qualified = matrix.resolve_assist_manifest(
        {**reranker_config(), "_hardware": host}, installed=[reranker_installed()],
        qualifications=[], host_results=[],
        reranker_qualifications=[reranker_receipt(**artifact_identity)],
        reranker_host_results=[reranker_perf(
            backend="onnx-directml", device="DmlExecutionProvider",
            host_fingerprint=matrix.host_fingerprint(host), **artifact_identity,
        )],
    )
    cell = qualified["capabilities"]["reranking"]
    assert cell == {"state": "grey", "reason": "onnx_runtime_artifact_unbound", "routes": []}
    identity = matrix._onnx_export_identity(artifact_identity, artifact_identity)
    assert identity["onnx_artifact_sha256"] == artifact_identity["onnx_artifact_sha256"]
    assert identity["onnx_export_contract_id"] == "cross-encoder-onnx-export.v1"
    assert len(identity["onnx_export_contract_sha256"]) == 64
    assert identity["onnx_export_contract"] == artifact_identity["onnx_export_contract"]

    invalid_cases = (
        ({"onnx_artifact_sha256": "b" * 64}, artifact_identity),
        ({}, artifact_identity),
        (artifact_identity, {**artifact_identity, "onnx_artifact_sha256": "b" * 64}),
        ({**artifact_identity, "onnx_artifact_sha256": "A" * 64}, artifact_identity),
        ({**artifact_identity, "onnx_export_contract": None}, artifact_identity),
        (artifact_identity, {**artifact_identity,
                             "onnx_export_contract": _onnx_export_contract(exporter="other@5.4")}),
        ({**artifact_identity, "onnx_export_contract": _onnx_export_contract()}, artifact_identity),
    )
    for receipt_identity, host_identity in invalid_cases:
        result = matrix.resolve_assist_manifest(
            {**reranker_config(), "_hardware": host}, installed=[reranker_installed()],
            qualifications=[], host_results=[],
            reranker_qualifications=[reranker_receipt(**receipt_identity)],
            reranker_host_results=[reranker_perf(
                backend="onnx-directml", device="DmlExecutionProvider",
                host_fingerprint=matrix.host_fingerprint(host), **host_identity,
            )],
        )
        assert result["capabilities"]["reranking"]["state"] == "grey"


def test_non_onnx_reranker_qualification_needs_no_onnx_artifact_fields(monkeypatch):
    import local_ai_hub.model_capability_matrix as matrix

    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "a" * 64)
    host = {**HOST, "profile": "cpu"}
    result = matrix.resolve_assist_manifest(
        {**reranker_config(), "_hardware": host}, installed=[reranker_installed()],
        qualifications=[], host_results=[],
        reranker_qualifications=[reranker_receipt()],
        reranker_host_results=[reranker_perf(host_fingerprint=matrix.host_fingerprint(host))],
    )
    assert result["capabilities"]["reranking"]["state"] == "green"
    result = matrix.resolve_assist_manifest(
        {**reranker_config(), "_hardware": host}, installed=[reranker_installed()],
        qualifications=[], host_results=[],
        reranker_qualifications=[reranker_receipt()],
        reranker_host_results=[
            reranker_perf(backend="onnx-cpu", device="CPUExecutionProvider",
                          host_fingerprint=matrix.host_fingerprint(host)),
            reranker_perf(host_fingerprint=matrix.host_fingerprint(host)),
        ],
    )
    assert result["capabilities"]["reranking"]["state"] == "green"


def test_missing_evidence_is_grey_not_inferred_from_14b_name():
    result = resolve(models=[{**model(), "model": "unverified:14b"}], receipts=[])
    assert result["available_kinds"] == []
    assert {cell["state"] for cell in result["tasks"].values()} == {"grey"}


def test_one_qualified_task_does_not_promote_other_tasks():
    result = resolve()
    assert result["available_kinds"] == ["classify"]
    assert choose(result) is not None
    assert choose(result, purpose="security_review") is None
    assert choose(result, input_tokens=2049) is None
    assert choose(result, output_tokens=257) is None
    assert choose(result, label_count=9) is None
    assert result["tasks"]["semantic_analysis"]["state"] == "grey"


@pytest.mark.parametrize("field", EXECUTION_IDENTITY_FIELDS)
def test_every_material_execution_change_invalidates_qualification(field):
    result = resolve(models=[{**model(), field: "changed"}])
    assert result["available_kinds"] == []
    assert choose(result) is None


@pytest.mark.parametrize("field", EXECUTION_IDENTITY_FIELDS)
def test_incomplete_execution_identity_cannot_qualify(field):
    candidate = receipt()
    del candidate[field]
    result = resolve(receipts=[candidate])
    assert result["tasks"]["classify"]["state"] == "grey"


@pytest.mark.parametrize("change", [
    {"case_count": 2}, {"case_ids": ["duplicate"] * 40}, {"group_count": 1},
    {"operator_reviewed": False}, {"evaluation_kind": "simulation"},
    {"expires_at": "2020-01-01T00:00:00+00:00"}, {"critical_failures": False},
    {"critical_failures": -1}, {"max_context_tokens": 100},
])
def test_insufficient_or_nonreviewed_evidence_never_becomes_green(change):
    assert resolve(receipts=[{**receipt(), **change}])["available_kinds"] == []


@pytest.mark.parametrize("change", [
    {"passed": False}, {"critical_failures": 1}, {"revoked": True},
    {"metrics": {**receipt()["metrics"], "hallucinated_path_rate": 0.1}},
])
def test_failed_or_revoked_qualification_is_red(change):
    result = resolve(receipts=[{**receipt(), **change}])
    assert result["tasks"]["classify"]["state"] == "red"


def test_missing_host_measurement_keeps_quality_separate_from_feasibility():
    result = resolve(measurements=[])
    assert result["tasks"]["classify"]["state"] == "amber"
    assert result["tasks"]["classify"]["quality"] == "qualified"


def test_host_measurement_requires_latency_budget_and_rejects_over_budget():
    for changed in ({}, {"latency_budget_ms": None}, {"latency_budget_ms": True},
                    {"latency_budget_ms": float("nan")}, {"latency_budget_ms": float("inf")},
                    {"latency_budget_ms": 10 ** 10000}):
        measurement = perf()
        measurement.pop("latency_budget_ms")
        measurement.update(changed)
        result = resolve(measurements=[measurement])
        assert result["tasks"]["classify"]["state"] == "amber"
        assert result["available_kinds"] == []
    for p95 in (True, float("nan"), float("inf"), 10 ** 10000):
        result = resolve(measurements=[{**perf(), "p95_total_ms": p95}])
        assert result["tasks"]["classify"]["state"] == "amber"

    exceeded = resolve(measurements=[{**perf(), "latency_budget_ms": 1799}])
    assert exceeded["tasks"]["classify"]["state"] == "red"
    assert exceeded["tasks"]["classify"]["reason"] == "latency_budget_exceeded"

    eligible = resolve()
    assert eligible["tasks"]["classify"]["state"] == "green"
    assert choose(eligible)["latency_budget_ms"] == 1800


def test_configured_embedding_route_is_independent_from_evaluation_evidence():
    import local_ai_hub.model_capability_matrix as matrix

    current = matrix.current_embedding_retrieval_route(config(), operation="query", language="en")
    assert current is not None
    assert current["model"] == "qwen3-embedding:0.6b"
    assert current["backend"] == "auto"
    assert current["device"] == "auto"
    # Historical evaluator output can remain grey until it has measurements;
    # it does not gate the configured runtime route above.
    assert resolve()["capabilities"]["embedding_retrieval"]["state"] == "grey"


@pytest.mark.parametrize("change", [
    {"host_id": "some-other-computer"}, {"runtime_version": "changed"},
    {"device": "other-device"}, {"sample_count": 2}, {"measurement_kind": "simulation"},
    {"p95_total_ms": float("nan")}, {"memory_budget_bytes": 1},
    {"peak_memory_bytes": 0}, {"memory_budget_bytes": 0}, {"max_context_tokens": 0},
    {"load_state": "warm"}, {"concurrency": True},
])
def test_other_host_or_unmeasured_execution_bucket_cannot_qualify(change):
    assert resolve(measurements=[{**perf(), **change}])["available_kinds"] == []


def test_transient_readiness_residency_and_queue_do_not_change_manifest_generation():
    before = resolve(measurements=[{**perf(), "latency_budget_ms": 3000}])
    after = resolve(models=[{**model(), "backend_ready": False, "resident": False}],
                    measurements=[{**perf(), "queue_p95_ms": 600, "p95_total_ms": 2400,
                                   "latency_budget_ms": 3000,
                                   "sample_count": 80}])
    assert after["available_kinds"] == ["classify"]
    assert before["generation_id"] == after["generation_id"]
    assert choose(after, input_tokens=100) is not None


def test_confirmed_backend_removal_or_operator_disable_revokes():
    assert resolve(models=[{**model(), "backend_compatible": False}])["tasks"]["classify"]["state"] == "red"
    assert resolve(cfg={**config(), "features": {"local_models": False}})["available_kinds"] == []


def test_warm_measurements_include_bounded_cold_load_when_not_resident():
    result = resolve(measurements=[{**perf(), "load_state": "warm", "cold_load_p95_ms": 2200,
                                    "latency_budget_ms": 4000}])
    assert choose(result)["p95_total_ms"] == 4000
    route = select_task_route(result, "classify", purpose="log_level", input_tokens=100,
                              output_tokens=64, label_count=3)
    assert route is not None and route["p95_total_ms"] == 4000


def test_warm_route_cannot_exceed_budget_after_cold_load_overhead():
    result = resolve(measurements=[{**perf(), "load_state": "warm", "cold_load_p95_ms": 2200,
                                    "latency_budget_ms": 3000}])
    assert choose(result) is None
    assert result["tasks"]["classify"]["state"] == "red"


def test_narrow_measured_bucket_is_usable_without_promoting_larger_envelope():
    result = resolve(measurements=[{**perf(), "max_input_tokens": 256, "max_output_tokens": 64}])
    assert choose(result) is not None
    assert choose(result, input_tokens=257) is None
    assert choose(result, output_tokens=65) is None


def test_hardware_change_or_legacy_measurement_cannot_remain_green():
    cfg = config()
    measurement = perf()
    legacy = {key: value for key, value in measurement.items() if key != "hardware_fingerprint"}
    changed = deepcopy(cfg)
    changed["_hardware"]["cpu"]["logical_cores"] += 1
    for host_config, host_measurement in ((changed, measurement), (cfg, legacy)):
        result = resolve(cfg=host_config, measurements=[host_measurement])
        assert result["available_kinds"] == []
        assert result["tasks"]["classify"]["state"] == "amber"

    cfg["_hardware"]["ram"]["available_gb"] = 2
    result = resolve(cfg=cfg, measurements=[measurement])
    assert result["tasks"]["classify"]["state"] == "green"
    assert result["tasks"]["classify"]["routes"][0]["hardware_fingerprint"] == measurement["hardware_fingerprint"]


def test_effective_context_intersects_actual_model_provider_host_and_policy():
    cfg = {**config(), "_hardware": {"profile": "high"}, "models": {"reasoning": "qwen2.5-coder:14b"},
           "model_execution": {"smart": {"context_tokens": 131072, "max_context_tokens": 131072}}}
    inventory = {**model(), "model": "qwen2.5-coder:14b", "max_context_tokens": 32768,
                 "provider_max_context_tokens": 65536}
    qualification = {**receipt(), "max_input_tokens": 120000, "max_output_tokens": 2048,
                     "max_context_tokens": 131072}
    measured = {**perf(), "device_kind": "gpu", "max_input_tokens": 120000,
                "max_output_tokens": 2048, "max_context_tokens": 65536,
                "memory_budget_bytes": 16 * 1024 ** 3}
    limits = effective_context_envelope(cfg, inventory, qualification, measured)
    assert limits is not None
    assert limits["max_context_tokens"] == 32768
    assert limits["max_input_tokens"] <= 32768 - 2048 - limits["context_reserve_tokens"]


def test_high_and_max_offer_same_qualified_families():
    qualifier = {**receipt(), "task_kind": "cross_file_design", "purpose": "local_ai_repo.solve", "domain": "code"}
    high = resolve(cfg=config("high"), receipts=[qualifier])
    maximum = resolve(cfg=config("max"), receipts=[qualifier])
    assert high["available_kinds"] == maximum["available_kinds"] == ["cross_file_design"]
    assert high["generation_id"] != maximum["generation_id"]
    assert high["tasks"]["cross_file_design"]["routes"] == maximum["tasks"]["cross_file_design"]["routes"]
    assert select_task_route(high, "cross_file_design", purpose="local_ai_repo.solve",
                             domain="code", input_tokens=100, output_tokens=64) is not None
    assert select_task_route(high, "cross_file_design", purpose="local_ai_repo.solve",
                             domain="general", input_tokens=100, output_tokens=64) is None


def test_vision_qualification_never_grants_text_or_unbounded_image_input():
    qualifier = {**receipt(), "task_kind": "vision", "purpose": "local_ai_task.vision",
                 "modality": "vision", "max_images": 2}
    result = resolve(receipts=[qualifier])
    args = {"purpose": "local_ai_task.vision", "input_tokens": 100, "output_tokens": 64}
    assert select_task_route(result, "vision", **args) is None
    assert select_task_route(result, "vision", modality="vision", image_count=1, **args) is not None
    assert select_task_route(result, "vision", modality="vision", image_count=3, **args) is None


def test_specific_review_diff_operation_is_not_implicitly_promoted_by_general_analysis():
    assert ("local_ai_task", "review_diff") in TASK_ACTIONS["repository_review"]
    assert ("local_ai_task", "review_diff") not in TASK_ACTIONS["semantic_analysis"]


@pytest.mark.parametrize("physical_profile", ["cpu", "high"])
def test_advisory_semantic_endpoints_do_not_require_quality_evidence(monkeypatch, physical_profile):
    from local_ai_hub import model_capability_matrix
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.http_server import _http_hardware_capability_error

    manifest = {"schema_version": 2, "tasks": {
        "cross_file_design": {"state": "grey", "routes": []},
        "semantic_analysis": {"state": "grey", "routes": []},
    }}
    monkeypatch.setattr(model_capability_matrix, "load_execution_manifest", lambda _cfg: manifest)
    cfg = {**config("high"), "models": {"general": "fixture-text:1"},
           "features": {"local_semantic_analysis": True, "bounded_local_work": True}}
    if physical_profile == "high":
        cfg["_hardware"]["gpus"] = [
            {"name": "Synthetic GPU", "vendor": "nvidia", "integrated": False, "vram_mb": 16384},
        ]

    assert _http_hardware_capability_error("/api/solve/repo", {}, cfg) is None
    assert _http_hardware_capability_error("/api/reason", {}, cfg) is None
    features = FeatureSet({**cfg, "_execution_manifest": manifest})
    assert "solve" in features.supported_repo_actions()
    assert "reason" in features.supported_task_actions()
    # Bounded mutation still requires physical capacity even with a high configured profile.
    assert features.text_capability_profile == physical_profile
    assert ("submit" in features.supported_work_actions()) is (physical_profile == "high")
    for name in ("semantic_analysis", "cross_file_design"):
        status = features.capability_status()[name]
        assert status["available"] is True
        assert "qualified" not in status
        assert status["state"] == "grey"
        assert status["provider_readiness"] == "not_checked"


def test_file_evidence_is_revalidated_not_trusted_as_a_green_flag(tmp_path):
    cfg = {**config(), "server": {"state_dir": str(tmp_path)}}
    path = tmp_path / "model-capability-evidence.json"
    strict_evidence = {"schema_version": 2, "installed": [model()],
                       "qualifications": [_bounded_receipt()], "host_results": [_bounded_perf()]}
    path.write_text(json.dumps({**strict_evidence, "tasks": {"semantic_analysis": {"state": "green"}}}))
    assert load_assist_manifest(cfg)["available_kinds"] == ["classify"]
    assert load_execution_manifest(cfg)["tasks"]["semantic_analysis"]["state"] == "grey"
    path.write_text(json.dumps({**strict_evidence, "qualifications": [{**_bounded_receipt(), "revoked": True}]}))
    assert load_assist_manifest(cfg)["available_kinds"] == []


def test_generated_assist_action_stays_available_without_quality_evidence(tmp_path):
    from local_ai_hub.generator import generate_mcp_tool_schemas

    cfg = {**config(), "models": {"general": "fixture-text:1"}, "server": {"state_dir": str(tmp_path)}}
    path = tmp_path / "model-capability-evidence.json"
    cfg["_assist_evidence_path"] = str(path)
    cfg["_assist_manifest"] = load_assist_manifest(cfg)

    def task_schema():
        return generate_mcp_tool_schemas(cfg)["local_ai_task"]["parameters"]

    path.write_text(json.dumps({"schema_version": 2, "installed": [], "qualifications": [], "host_results": []}))
    unqualified = task_schema()
    assert "assist" in unqualified["properties"]["action"]["enum"]
    expected_kinds = ["classify", "extract", "summarize"]
    assert unqualified["properties"]["task_kind"]["enum"] == expected_kinds
    path.write_text(json.dumps({"schema_version": 2, "installed": [model()],
                                "qualifications": [_bounded_receipt()], "host_results": [_bounded_perf()]}))
    qualified = task_schema()
    assert qualified == unqualified
    path.write_text(json.dumps({"schema_version": 2, "installed": [], "qualifications": [], "host_results": []}))
    assert task_schema() == unqualified


def test_capabilities_endpoint_projects_live_task_states(tmp_path):
    from types import SimpleNamespace
    from local_ai_hub.app import AppRuntimeMixin

    cfg = {**config(), "server": {"state_dir": str(tmp_path)}}
    path = tmp_path / "model-capability-evidence.json"
    payload = evidence()
    payload["host_results"] = [{**row, "latency_budget_ms": 1800} for row in payload["host_results"]]
    path.write_text(json.dumps(payload))
    app = SimpleNamespace(config=cfg, external_tools=SimpleNamespace(status=lambda: {}))
    capability = AppRuntimeMixin.capabilities(app)["model_capabilities"]
    assert capability["tasks"]["classify"]["state"] == "green"
    assert capability["tasks"]["classify"]["routes"][0]["model"] == "small:1.5b"
    assert capability["tasks"]["summarize"]["state"] == "grey"
    path.write_text(json.dumps({"schema_version": 2, "installed": [], "qualifications": [], "host_results": []}))
    assert AppRuntimeMixin.capabilities(app)["model_capabilities"]["tasks"]["classify"]["state"] == "grey"


def test_schema_one_or_malformed_snapshot_never_auto_upgrades(tmp_path):
    cfg = {**config(), "server": {"state_dir": str(tmp_path)}}
    path = tmp_path / "model-capability-evidence.json"
    for payload in ("{bad", json.dumps({**evidence(), "schema_version": 1}), '{"schema_version":2,"x":NaN}'):
        path.write_text(payload)
        assert load_assist_manifest(cfg)["available_kinds"] == []
    path.write_text("x" * (4 * 1024 * 1024 + 1))
    assert load_assist_manifest(cfg)["available_kinds"] == []


def test_route_selection_rejects_malformed_and_boolean_bounds_without_exception():
    assert choose(resolve(), input_tokens=True) is None
    assert choose(resolve(), output_tokens=True) is None
    result = resolve()
    result["tasks"]["classify"]["routes"][0]["limits"]["min_input_tokens"] = "invalid"
    assert choose(result) is None
    result = resolve()
    result["tasks"]["classify"]["routes"][0]["limits"]["context_reserve_tokens"] = -1
    assert choose(result) is None


def test_execution_identity_and_language_are_not_wildcards():
    assert choose(resolve(), language="cs") is None
    result = resolve()
    assert select_task_route(result, "classify", purpose="log_level", input_tokens=100,
                             output_tokens=64, label_count=2, execution=identity()) is not None
    assert select_task_route(result, "classify", purpose="log_level", input_tokens=100,
                             output_tokens=64, label_count=2,
                             execution={**identity(), "template_digest": "wrong"}) is None


def test_missing_output_schema_cannot_qualify_generic_task():
    qualification = receipt()
    qualification.pop("output_schema_id")
    assert all(qualification.get(key) for key in EXECUTION_IDENTITY_FIELDS)
    assert choose(resolve(receipts=[qualification])) is None


def test_generic_host_evidence_must_match_task_schema_and_receipt():
    qualification = receipt()
    for changed in ({"output_schema_id": "other-schema.v1"},
                    {"task_kind": "extract"}, {"purpose": "other"},
                    {"language": "cs"}, {"receipt_id": "other-receipt"}):
        assert choose(resolve(receipts=[qualification], measurements=[{**perf(), **changed}])) is None


def test_assist_schema_and_host_fingerprint_bind_routes_fail_closed():
    hardware = {
        "platform": "Windows", "os": "windows", "arch": "amd64",
        "cpu": {"name": "Test CPU", "logical_cores": 8}, "ram": {"total_gb": 16},
        "gpus": [], "npus": [], "profile": "cpu",
    }
    cfg = {**config(), "_hardware": hardware}
    fingerprint = host_fingerprint(hardware)
    qualification = {**receipt(), "output_schema_id": ASSIST_OUTPUT_SCHEMAS["classify"]}
    measurement = {**perf(), "host_fingerprint": fingerprint}
    route = choose(resolve(cfg=cfg, receipts=[qualification], measurements=[measurement]))
    assert route is not None
    assert route["host_fingerprint"] == fingerprint
    assert route["output_schema_id"] == ASSIST_OUTPUT_SCHEMAS["classify"]

    wrong_schema = {**qualification, "output_schema_id": "bounded_assist.extract.v1"}
    assert choose(resolve(cfg=cfg, receipts=[wrong_schema], measurements=[measurement])) is None
    foreign_host = {**measurement, "host_fingerprint": "0" * 64}
    assert choose(resolve(cfg=cfg, receipts=[qualification], measurements=[foreign_host])) is None
    changed_identity = {**model(), "template_digest": "wrong"}
    assert choose(resolve(cfg=cfg, models=[changed_identity], receipts=[qualification],
                         measurements=[measurement])) is None


def test_host_fingerprint_device_sort_matches_legacy_json_order_for_prefix_names(monkeypatch):
    import local_ai_hub.model_capability_matrix as matrix

    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "fixture-host")
    devices = [
        {"vendor": "fixture", "name": "GPU", "vram_mb": 4096, "backend": "cuda", "kind": "discrete"},
        {"vendor": "fixture", "name": "GPU+", "vram_mb": 8192, "backend": "cuda", "kind": "discrete"},
    ]
    legacy_sorted = sorted(devices, key=lambda item: json.dumps(item, sort_keys=True, default=str))
    legacy_order_fingerprint = matrix.host_fingerprint({**HOST, "gpus": legacy_sorted})
    compact_order_fingerprint = matrix.host_fingerprint({**HOST, "gpus": list(reversed(devices))})

    assert compact_order_fingerprint == legacy_order_fingerprint


def test_only_assist_projection_uses_assist_kinds_but_preserves_shared_generation():
    general = resolve()
    assist = resolve_assist_manifest(config(), installed=[model()], qualifications=[receipt()], host_results=[perf()])
    assert set(assist["tasks"]) == {"classify", "extract", "summarize"}
    assert assist["generation_id"] == general["generation_id"]


def test_order_of_evidence_does_not_change_effective_generation():
    second = {**receipt(), "task_kind": "extract", "purpose": "key_value",
              "output_schema_id": ASSIST_OUTPUT_SCHEMAS["extract"], "max_fields": 4}
    first_hosts = [perf(), {**perf(), "task_kind": "extract", "purpose": "key_value",
                            "output_schema_id": ASSIST_OUTPUT_SCHEMAS["extract"], "p95_total_ms": 1900}]
    other_hosts = [dict(first_hosts[1]), dict(first_hosts[0])]
    first = resolve(receipts=[receipt(), second], measurements=first_hosts)
    other = resolve(receipts=[second, receipt()], measurements=other_hosts)
    assert first["generation_id"] == other["generation_id"]
    assert first["tasks"] == other["tasks"]
    changed = deepcopy(second)
    changed["max_fields"] = 3
    assert resolve(receipts=[receipt(), changed])["generation_id"] != first["generation_id"]


@pytest.mark.parametrize("kind,modality,purpose,domain,count", [
    ("embedding", "embedding", "query", "retrieval", "items"),
    ("reranking", "ranking", "relevance", "retrieval", "candidates"),
    ("laya_advice", "text", "execution_decision", "coordination", "payload_bytes"),
])
def test_auxiliary_routes_use_measured_zero_generation_input_and_resource_bounds(kind, modality, purpose, domain, count):
    qualification = {**receipt(), "task_kind": kind, "modality": modality, "purpose": purpose,
                     "domain": domain, "max_output_tokens": 0, "max_context_tokens": 512,
                     "max_input_tokens": 512, "max_" + count: 8, "output_schema_id": f"test.{kind}.v1"}
    measured = {**perf(), "max_output_tokens": 0, "max_context_tokens": 512,
                "max_input_tokens": 512, "max_" + count: 4, "task_kind": kind, "purpose": purpose,
                "output_schema_id": f"test.{kind}.v1"}
    result = resolve(receipts=[qualification], measurements=[measured],
                     models=[{**model(), "max_context_tokens": 512, "provider_max_context_tokens": 512}])
    kwargs = {"purpose": purpose, "domain": domain, "modality": modality,
              "input_tokens": 512, "output_tokens": 0}
    route = select_task_route(result, kind, resource_counts={count: 4}, **kwargs)
    assert route is not None
    assert route["limits"]["context_reserve_tokens"] == 0
    assert route["device_kind"] == "cpu"
    assert route["latency_budget_ms"] == measured["latency_budget_ms"]
    assert select_task_route(result, kind, resource_counts={count: 5}, **kwargs) is None
    assert select_task_route(result, kind, **kwargs) is None
    assert select_task_route(result, kind, resource_counts={count: True}, **kwargs) is None
    assert select_task_route(result, kind, resource_counts={count: 1},
                             **{**kwargs, "output_tokens": 1}) is None
    missing_budget = {**measured}
    missing_budget.pop("latency_budget_ms")
    missing = resolve(receipts=[qualification], measurements=[missing_budget],
                      models=[{**model(), "max_context_tokens": 512, "provider_max_context_tokens": 512}])
    assert missing["tasks"][kind]["state"] == "amber"
    assert select_task_route(missing, kind, resource_counts={count: 4}, **kwargs) is None
    over_budget = {**measured, "latency_budget_ms": measured["p95_total_ms"] - 1}
    rejected = resolve(receipts=[qualification], measurements=[over_budget],
                       models=[{**model(), "max_context_tokens": 512, "provider_max_context_tokens": 512}])
    assert rejected["tasks"][kind]["reason"] == "latency_budget_exceeded"
    assert select_task_route(rejected, kind, resource_counts={count: 4}, **kwargs) is None


def test_revoked_duplicate_receipt_cannot_be_resurrected_by_an_old_success_row():
    result = resolve(receipts=[receipt(), {**receipt(), "revoked": True}])
    assert result["tasks"]["classify"]["state"] == "red"
    assert choose(result) is None


def test_execution_identity_binds_auxiliary_dimensions_and_truncation_without_changing_generation_contract():
    import hashlib
    import json
    from local_ai_hub.model_capability_matrix import execution_settings_identity
    legacy_envelope = {"options": {"temperature": 0}, "think": False, "format": "json"}
    payload = {**legacy_envelope, "options": {"temperature": 0, "num_ctx": 4096, "num_predict": 128}}
    expected = hashlib.sha256(json.dumps(legacy_envelope, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert execution_settings_identity(payload) == expected
    embedding = {"options": {}, "truncate": False, "dimensions": 384}
    assert execution_settings_identity(embedding) != execution_settings_identity({**embedding, "truncate": True})
    assert execution_settings_identity(embedding) != execution_settings_identity({**embedding, "dimensions": 768})
    assert execution_settings_identity(embedding) != execution_settings_identity({"options": {}})


@pytest.mark.parametrize("field,before,after", [
    ("tools", [{"type": "function", "function": {"name": "read", "parameters": {"type": "object"}}}],
              [{"type": "function", "function": {"name": "write", "parameters": {"type": "object"}}}]),
    ("tool_choice", "auto", "required"),
    ("response_format", {"type": "json_object"}, {"type": "json_schema", "json_schema": {"type": "array"}}),
])
def test_execution_identity_binds_tool_and_response_contracts(field, before, after):
    from local_ai_hub.model_capability_matrix import execution_settings_identity
    baseline = {"options": {"temperature": 0}}
    assert execution_settings_identity({**baseline, field: before}) != execution_settings_identity(baseline)
    assert execution_settings_identity({**baseline, field: before}) != execution_settings_identity({**baseline, field: after})


def test_transcription_uses_observed_decoder_context_and_measured_audio_duration():
    qualification = {**receipt(), "task_kind": "transcription", "purpose": "transcribe", "modality": "audio",
                     "max_context_tokens": 448, "max_input_tokens": 224, "max_output_tokens": 224,
                     "max_audio_seconds": 30, "output_schema_id": "test.transcription.v1"}
    measurement = {**perf(), "max_context_tokens": 448, "max_input_tokens": 224,
                   "max_output_tokens": 224, "max_audio_seconds": 15, "task_kind": "transcription",
                   "purpose": "transcribe", "output_schema_id": "test.transcription.v1"}
    installed = {**model(), "max_context_tokens": 448, "provider_max_context_tokens": 448,
                 "context_reserve_tokens": 0}
    result = resolve(receipts=[qualification], measurements=[measurement], models=[installed])
    arguments = {"purpose": "transcribe", "modality": "audio", "input_tokens": 224,
                 "output_tokens": 224, "audio_seconds": 15}
    route = select_task_route(result, "transcription", **arguments)
    assert route is not None
    assert route["limits"]["max_context_tokens"] == 448
    assert route["limits"]["context_reserve_tokens"] == 0
    assert route["limits"]["max_audio_seconds"] == 15
    assert select_task_route(result, "transcription", **{**arguments, "audio_seconds": 16}) is None
    assert select_task_route(result, "transcription", **{**arguments, "output_tokens": 225}) is None
    missing_host_audio = resolve(receipts=[qualification], measurements=[{k: v for k, v in measurement.items() if k != "max_audio_seconds"}], models=[installed])
    assert select_task_route(missing_host_audio, "transcription", **arguments) is None


def test_routes_retain_reviewed_corpus_and_suite_for_alternative_comparison():
    route = choose(resolve())
    assert route["dataset_hash"] == receipt()["dataset_hash"]
    assert route["suite_version"] == receipt()["suite_version"]


def test_routes_expose_only_matching_material_reproduction_settings_and_measured_allocation():
    from local_ai_hub.model_capability_matrix import execution_settings_identity
    payload = {"prompt": "not reproduction metadata", "options": {
        "num_gpu": 0, "num_thread": 1, "num_ctx": 99999, "num_predict": 99999,
        "native_backend_settings_hash": "native-settings"}, "format": "json", "think": False}
    bound = {"execution_settings_hash": execution_settings_identity(payload)}
    record = {**receipt(), **bound, "execution_parameters": payload}
    measurement = {**perf(), **bound, "max_context_tokens": 16384}
    result = resolve(models=[{**model(), **bound}], receipts=[record], measurements=[measurement])
    route = choose(result)
    assert route["performance"]["max_context_tokens"] == 16384
    assert route["limits"]["max_context_tokens"] == 8192
    assert route["execution_parameters"] == {
        "options": {"num_gpu": 0, "num_thread": 1, "native_backend_settings_hash": "native-settings"},
        "format": "json", "think": False}
    record["execution_parameters"] = {**payload, "options": {"num_gpu": 99}}
    changed = choose(resolve(models=[{**model(), **bound}], receipts=[record], measurements=[measurement]))
    assert "execution_parameters" not in changed


def test_one_task_evaluation_does_not_promote_other_tasks():
    m = resolve_bounded_assist_manifest(config(), installed=[model()], qualifications=[_bounded_receipt()], host_results=[_bounded_perf()])
    assert m["available_kinds"] == ["classify"]
    assert m["tasks"]["extract"]["state"] == "grey"
    assert m["tasks"]["summarize"]["state"] == "grey"
    assert select_assist_route(m, "classify", purpose="log_level", language="en",
                               input_tokens=100, output_tokens=32, label_count=5) is not None
    assert select_assist_route(m, "classify", purpose="security_review", language="en",
                               input_tokens=100, output_tokens=32, label_count=5) is None
    assert select_assist_route(m, "classify", purpose="log_level", language="en",
                               input_tokens=2049, output_tokens=32, label_count=5) is None
    assert select_assist_route(m, "classify", purpose="log_level", language="en",
                               input_tokens=100, output_tokens=32, label_count=9) is None


def test_assist_route_enforces_combined_context_envelope():
    manifest = {"tasks": {"classify": {
        "state": "green",
        "routes": [{
            "purpose": "log_level", "language": "en",
            "limits": {
                "max_input_tokens": 800, "max_output_tokens": 300,
                "max_context_tokens": 1024, "max_labels": 5,
            },
        }],
    }}}

    assert select_assist_route(
        manifest, "classify", purpose="log_level", language="en",
        input_tokens=800, output_tokens=300, label_count=5,
    ) is None
    assert select_assist_route(
        manifest, "classify", purpose="log_level", language="en",
        input_tokens=700, output_tokens=300, label_count=5,
    ) is not None


def test_repository_search_route_requires_its_exact_assist_prompt_and_wildcard_language():
    repository_receipt = {
        **_bounded_receipt(), "task_kind": "summarize", "purpose": REPOSITORY_SEARCH_PURPOSE, "language": "*",
        "output_schema_id": "bounded_assist.summarize.v1",
        "prompt_contract_id": ASSIST_PROMPT_CONTRACT_ID,
    }
    repository_measurement = {
        **_bounded_perf(), "task_kind": "summarize", "purpose": REPOSITORY_SEARCH_PURPOSE, "language": "*",
        "output_schema_id": "bounded_assist.summarize.v1",
        "prompt_contract_id": ASSIST_PROMPT_CONTRACT_ID,
    }
    qualified = resolve_bounded_assist_manifest(
        config(), installed=[model()], qualifications=[repository_receipt],
        host_results=[repository_measurement],
    )
    route = select_assist_route(
        qualified, "summarize", purpose=REPOSITORY_SEARCH_PURPOSE, language="*",
        input_tokens=100, output_tokens=32, prompt_contract_id=ASSIST_PROMPT_CONTRACT_ID,
    )
    assert qualified["tasks"]["summarize"]["state"] == "green", qualified["tasks"]["summarize"]
    assert route["prompt_contract_id"] == ASSIST_PROMPT_CONTRACT_ID
    assert select_assist_route(
        qualified, "summarize", purpose=REPOSITORY_SEARCH_PURPOSE, language="en",
        input_tokens=100, output_tokens=32, prompt_contract_id=ASSIST_PROMPT_CONTRACT_ID,
    ) is not None
    assert select_assist_route(
        qualified, "summarize", purpose=REPOSITORY_SEARCH_PURPOSE, language="*",
        input_tokens=100, output_tokens=32, prompt_contract_id="other-prompt.v1",
    ) is None

    missing_prompt = resolve_bounded_assist_manifest(
        config(), installed=[model()], qualifications=[{k: v for k, v in repository_receipt.items()
                                                        if k != "prompt_contract_id"}],
        host_results=[repository_measurement],
    )
    assert missing_prompt["tasks"]["summarize"]["state"] == "grey"

def test_nonmatching_model_digest_cannot_grant_green():
    bad = {**_bounded_receipt(), "model_digest": "b" * 64}
    m = resolve_bounded_assist_manifest(config(), installed=[model()], qualifications=[bad], host_results=[_bounded_perf()])
    assert m["tasks"]["classify"]["state"] == "grey"

def test_missing_host_measurement_keeps_candidate_grey():
    m = resolve_bounded_assist_manifest(config(), installed=[model()], qualifications=[_bounded_receipt()], host_results=[])
    assert m["tasks"]["classify"]["state"] == "grey"

def test_host_measurement_must_match_task_and_qualification_envelope():
    for changed in ({"task_kind": "extract"}, {"purpose": "other"}, {"language": "cs"},
                    {"qualification_receipt_id": "different"}, {"max_context_tokens": 512},
                    {"memory_budget_bytes": None}, {"prompt_contract_id": "old-prompt"}):
        m = resolve_bounded_assist_manifest(config(), installed=[model()], qualifications=[_bounded_receipt()],
                                    host_results=[{**_bounded_perf(), **changed}])
        assert m["tasks"]["classify"]["state"] == "grey"


def test_bounded_assist_latency_budget_gates_matching_host_evidence():
    for changed in ({}, {"latency_budget_ms": None}, {"latency_budget_ms": True},
                    {"latency_budget_ms": float("nan")}, {"latency_budget_ms": float("inf")}):
        host = _bounded_perf()
        host.pop("latency_budget_ms")
        host.update(changed)
        cell = resolve_bounded_assist_manifest(
            config(), installed=[model()], qualifications=[_bounded_receipt()], host_results=[host],
        )["tasks"]["classify"]
        assert cell["state"] == "grey"

    receipt = _bounded_receipt()
    over = {**_bounded_perf(), "p95_total_ms": 1801}
    cell = resolve_bounded_assist_manifest(
        config(), installed=[model()], qualifications=[receipt], host_results=[over],
    )["tasks"]["classify"]
    assert cell["state"] == "red"
    assert cell["reason"] == "latency_budget_exceeded"

    alternative_receipt = {**receipt, "receipt_id": "eligible-alternative"}
    alternative_host = {**_bounded_perf(), "qualification_receipt_id": "eligible-alternative",
                        "p95_total_ms": 1700}
    cell = resolve_bounded_assist_manifest(
        config(), installed=[model()], qualifications=[receipt, alternative_receipt],
        host_results=[over, alternative_host],
    )["tasks"]["classify"]
    assert cell["state"] == "green"
    assert [route["receipt_id"] for route in cell["routes"]] == ["eligible-alternative"]


def test_unknown_prompt_contract_is_not_qualified_for_any_assistance_kind():
    m = resolve_bounded_assist_manifest(config(), installed=[model()],
                                qualifications=[{**_bounded_receipt(), "prompt_contract_id": "old-prompt"}],
                                host_results=[_bounded_perf()])
    assert m["tasks"]["classify"]["state"] == "grey"

def test_boolean_critical_failure_count_cannot_grant_green():
    for passed in (True, False):
        m = resolve_bounded_assist_manifest(config(), installed=[model()],
                                    qualifications=[{**_bounded_receipt(), "passed": passed, "critical_failures": False}],
                                    host_results=[_bounded_perf()])
        assert m["tasks"]["classify"]["state"] == "grey"

def test_unknown_backend_state_is_not_green():
    m = resolve_bounded_assist_manifest(config(), installed=[{**model(), "backend_ready": None}],
                                qualifications=[_bounded_receipt()], host_results=[_bounded_perf()])
    assert m["tasks"]["classify"]["state"] == "grey"

def test_qualified_model_requires_evaluation_scope_and_passed_cases():
    weak = {**_bounded_receipt(), "case_count": 2}
    m = resolve_bounded_assist_manifest(config(), installed=[model()], qualifications=[weak], host_results=[_bounded_perf()])
    assert m["tasks"]["classify"]["state"] == "grey"

def test_reviewed_failed_evaluation_is_red_but_expired_evidence_is_grey():
    failed = {**_bounded_receipt(), "passed": False}
    m = resolve_bounded_assist_manifest(config(), installed=[model()], qualifications=[failed], host_results=[_bounded_perf()])
    assert m["tasks"]["classify"]["state"] == "red"
    expired = {**failed, "valid_until": "2020-01-01T00:00:00Z"}
    m = resolve_bounded_assist_manifest(config(), installed=[model()], qualifications=[expired], host_results=[_bounded_perf()])
    assert m["tasks"]["classify"]["state"] == "grey"

def test_profile_does_not_forge_task_capability_and_manifest_is_stable():
    cfg = config("high")
    left = resolve_bounded_assist_manifest(cfg, installed=[model()], qualifications=[_bounded_receipt()], host_results=[_bounded_perf()])
    right = resolve_bounded_assist_manifest(cfg, installed=[model()], qualifications=[_bounded_receipt()], host_results=[_bounded_perf()])
    assert left == right
    assert left["generation_id"] != resolve_bounded_assist_manifest(config("max"),
        installed=[model()], qualifications=[_bounded_receipt()], host_results=[_bounded_perf()])["generation_id"]


def test_assist_measurement_reranks_routes_without_changing_generation():
    baseline = resolve_assist_manifest(
        config(), installed=[model()], qualifications=[receipt()], host_results=[perf()],
    )
    faster = resolve_assist_manifest(
        config(), installed=[model()], qualifications=[receipt()],
        host_results=[{**perf(), "p95_total_ms": 1700}],
    )

    assert baseline["generation_id"] == faster["generation_id"]
    assert baseline["tasks"]["classify"]["routes"][0]["p95_total_ms"] == 1800
    assert faster["tasks"]["classify"]["routes"][0]["p95_total_ms"] == 1700

def test_disabled_local_models_remain_red():
    m = resolve_bounded_assist_manifest(config(features={"tasks": False}), installed=[model()],
                                qualifications=[_bounded_receipt()], host_results=[_bounded_perf()])
    assert m["tasks"]["classify"]["state"] == "red"

def test_generated_assist_action_is_independent_of_quality_evidence(tmp_path):
    import json
    from local_ai_hub.generator import generate_mcp_tool_schemas
    from local_ai_hub.model_capability_matrix import load_assist_manifest

    cfg = {**config("cpu"), "models": {"general": "fixture-text:1"}, "server": {"state_dir": str(tmp_path)}}
    path = tmp_path / "model-capability-evidence.json"
    cfg["_assist_evidence_path"] = str(path)
    cfg["_assist_manifest"] = load_assist_manifest(cfg)

    def task_schema():
        return generate_mcp_tool_schemas(cfg)["local_ai_task"]["parameters"]

    path.write_text(json.dumps({
        "schema_version": 1, "installed": [], "qualifications": [], "host_results": [],
    }))
    first = task_schema()
    assert "assist" in first["properties"]["action"]["enum"]

    path.write_text(json.dumps({
        "schema_version": 2, "installed": [model()],
        "qualifications": [_bounded_receipt()], "host_results": [_bounded_perf()],
    }))
    with_evidence = task_schema()
    assert "assist" in with_evidence["properties"]["action"]["enum"]
    assert first["allOf"] == with_evidence["allOf"]

    path.write_text(json.dumps({
        "schema_version": 1, "installed": [], "qualifications": [], "host_results": [],
    }))
    assert task_schema()["allOf"] == first["allOf"]
    assert "assist" in task_schema()["properties"]["action"]["enum"]

def test_invalid_or_oversized_snapshot_does_not_promote_models(tmp_path):
    from local_ai_hub.model_capability_matrix import load_assist_manifest

    cfg = {"server": {"state_dir": str(tmp_path)}}
    path = tmp_path / "model-capability-evidence.json"
    path.write_text("{bad")
    assert load_assist_manifest(cfg)["available_kinds"] == []
    path.write_text("x" * (1024 * 1024 + 1))
    assert load_assist_manifest(cfg)["available_kinds"] == []

def test_host_and_output_schema_are_part_of_green_capability_identity():
    foreign_host = {**_bounded_perf(), "host_fingerprint": "0" * 64}
    m = resolve_bounded_assist_manifest(config(), installed=[model()], qualifications=[_bounded_receipt()], host_results=[foreign_host])
    assert m["tasks"]["classify"]["state"] == "grey"

    old_contract = {**_bounded_receipt()}
    old_contract.pop("output_schema_id")
    m = resolve_bounded_assist_manifest(config(), installed=[model()], qualifications=[old_contract], host_results=[_bounded_perf()])
    assert m["tasks"]["classify"]["state"] == "grey"

def test_expired_or_undated_evidence_cannot_grant_green():
    for invalid in (None, "2020-01-01T00:00:00Z", "2099-01-01"):
        qualification = {**_bounded_receipt(), "valid_until": invalid}
        m = resolve_bounded_assist_manifest(config(), installed=[model()], qualifications=[qualification], host_results=[_bounded_perf()])
        assert m["available_kinds"] == []
        host = {**_bounded_perf(), "valid_until": invalid}
        m = resolve_bounded_assist_manifest(config(), installed=[model()], qualifications=[_bounded_receipt()], host_results=[host])
        assert m["available_kinds"] == []
