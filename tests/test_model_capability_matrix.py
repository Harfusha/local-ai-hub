from __future__ import annotations

from copy import deepcopy
import json

import pytest

from capability_evidence_support import config, evidence, identity, model, perf, receipt
from local_ai_hub.model_capability_matrix import (
    ASSIST_OUTPUT_SCHEMAS, ASSIST_PROMPT_CONTRACT_ID, REPOSITORY_SEARCH_PURPOSE,
    EXECUTION_IDENTITY_FIELDS, TASK_ACTIONS, effective_context_envelope,
    load_assist_manifest, load_execution_manifest, resolve_assist_manifest,
    resolve_bounded_assist_manifest, resolve_execution_manifest, select_assist_route,
    select_task_route, RERANKER_EVALUATION_ID, RERANKER_PURPOSE, host_fingerprint,
    select_vision_route, select_transcription_route,
)


HOST = {"platform": "Windows", "os": "windows", "arch": "amd64",
        "cpu": {"name": "Test CPU", "logical_cores": 8},
        "ram": {"total_gb": 16}, "gpus": [], "npus": []}


def resolve(*, cfg=None, models=None, receipts=None, measurements=None):
    return resolve_execution_manifest(
        config() if cfg is None else cfg,
        installed=[model()] if models is None else models,
        qualifications=[receipt()] if receipts is None else receipts,
        host_results=[perf()] if measurements is None else measurements,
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


def codegen_receipt(action="complete_code", **changes):
    from local_ai_hub.model_capability_matrix import (
        CODE_GENERATION_OUTPUT_SCHEMAS, CODE_GENERATION_PROMPT_CONTRACTS, CODE_GENERATION_PURPOSES,
    )

    contract_key = action + ("_tier1" if changes.pop("stage", "") == "tier1" else "")
    return {
        "model": "small:1.5b", "model_digest": "a" * 64, "provider": "ollama", "quantization": "Q4_K_M",
        "receipt_id": f"{action}-receipt", "suite_version": "1", "dataset_hash": "dataset-1",
        "run_id": "codegen-run-1", "evaluator_id": "reviewed-codegen-evaluator",
        "task_kind": action, "purpose": CODE_GENERATION_PURPOSES[action], "language": "*",
        "passed": True, "critical_failures": 0, "case_count": 40,
        "max_input_tokens": 512, "max_output_tokens": 256, "max_context_tokens": 1024,
        "output_schema_id": CODE_GENERATION_OUTPUT_SCHEMAS[action],
        "prompt_contract_id": CODE_GENERATION_PROMPT_CONTRACTS[contract_key],
        "valid_until": "2099-01-01T00:00:00Z", **changes,
    }


def codegen_perf(receipt=None, **changes):
    from local_ai_hub.model_capability_matrix import host_fingerprint

    receipt = receipt or codegen_receipt()
    return {
        "model": receipt["model"], "model_digest": receipt["model_digest"],
        "provider": receipt["provider"], "quantization": receipt["quantization"],
        "measured": True, "backend_ready": True, "device": "cpu",
        "max_input_tokens": receipt["max_input_tokens"], "max_output_tokens": receipt["max_output_tokens"],
        "max_context_tokens": receipt["max_context_tokens"], "p95_total_ms": 1800,
        "peak_memory_bytes": 100, "memory_budget_bytes": 1000,
        "task_kind": receipt["task_kind"], "purpose": receipt["purpose"], "language": receipt["language"],
        "qualification_receipt_id": receipt["receipt_id"],
        "output_schema_id": receipt["output_schema_id"],
        "prompt_contract_id": receipt["prompt_contract_id"],
        "host_fingerprint": host_fingerprint(HOST), "valid_until": "2099-01-01T00:00:00Z", **changes,
    }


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
            "peak_memory_bytes": 100, "memory_budget_bytes": 1000,
            "host_fingerprint": host_fingerprint(HOST), "valid_until": "2099-01-01T00:00:00Z", **changes}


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

    tasks_disabled = matrix.resolve_assist_manifest(
        {**reranker_config(), "features": {"tasks": False, "rag": True, "local_reranking": True}},
        installed=[reranker_installed()], qualifications=[], host_results=[],
        reranker_qualifications=[reranker_receipt()],
        reranker_host_results=[reranker_perf(host_fingerprint=matrix.host_fingerprint(host))],
    )
    assert tasks_disabled["capabilities"]["reranking"]["state"] == "green"

    for bad_receipt, bad_host, expected_state in (
        ({"model_digest": "e" * 64}, {}, "grey"),
        ({"task_kind": "classify"}, {}, "grey"),
        ({"evaluation_id": "wrong-eval"}, {}, "grey"),
        ({"retrieval_metrics": {"status": "measured", "k": 8,
          "baseline": {"ndcg_at_k": .8, "reciprocal_rank": .8, "recall_at_k": .8},
          "candidate": {"ndcg_at_k": .6, "reciprocal_rank": .7, "recall_at_k": .8}}}, {}, "red"),
        ({}, {"host_fingerprint": "f" * 64}, "grey"),
        ({}, {"qualification_receipt_id": "different"}, "grey"),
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
        reranker_host_results=[],
    )
    assert malformed["capabilities"]["reranking"]["state"] == "grey"
    unreviewed = matrix.resolve_assist_manifest(
        {**reranker_config(), "_hardware": host}, installed=[reranker_installed()], qualifications=[], host_results=[],
        reranker_qualifications=[reranker_receipt(operator_reviewed=False)],
        reranker_host_results=[reranker_perf(host_fingerprint=matrix.host_fingerprint(host))],
    )
    assert unreviewed["capabilities"]["reranking"]["state"] == "grey"


def test_reranker_host_identity_missing_or_feature_disabled_never_green(monkeypatch):
    import local_ai_hub.model_capability_matrix as matrix

    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "")
    inputs = dict(installed=[reranker_installed()], qualifications=[], host_results=[],
                  reranker_qualifications=[reranker_receipt()], reranker_host_results=[reranker_perf()])
    assert matrix.resolve_assist_manifest(reranker_config(), **inputs)["capabilities"]["reranking"]["state"] == "grey"
    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "a" * 64)
    disabled = {**reranker_config(), "features": {"tasks": True, "local_reranking": False}}
    assert matrix.resolve_assist_manifest(disabled, **inputs)["capabilities"]["reranking"]["state"] == "grey"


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
    before = resolve()
    after = resolve(models=[{**model(), "backend_ready": False, "resident": False}],
                    measurements=[{**perf(), "queue_p95_ms": 600, "p95_total_ms": 2400,
                                   "sample_count": 80}])
    assert after["available_kinds"] == ["classify"]
    assert before["generation_id"] == after["generation_id"]
    assert choose(after, input_tokens=100) is not None


def test_confirmed_backend_removal_or_operator_disable_revokes():
    assert resolve(models=[{**model(), "backend_compatible": False}])["tasks"]["classify"]["state"] == "red"
    assert resolve(cfg={**config(), "features": {"local_models": False}})["available_kinds"] == []


def test_warm_measurements_include_bounded_cold_load_when_not_resident():
    result = resolve(measurements=[{**perf(), "load_state": "warm", "cold_load_p95_ms": 2200}])
    assert choose(result)["p95_total_ms"] == 4000
    assert select_task_route(result, "classify", purpose="log_level", input_tokens=100,
                             output_tokens=64, label_count=3, max_total_ms=3999) is None


def test_narrow_measured_bucket_is_usable_without_promoting_larger_envelope():
    result = resolve(measurements=[{**perf(), "max_input_tokens": 256, "max_output_tokens": 64}])
    assert choose(result) is not None
    assert choose(result, input_tokens=257) is None
    assert choose(result, output_tokens=65) is None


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
    high = resolve(cfg={**config(), "_hardware": {"profile": "high"}}, receipts=[qualifier])
    maximum = resolve(cfg={**config(), "_hardware": {"profile": "max"}}, receipts=[qualifier])
    assert high["available_kinds"] == maximum["available_kinds"] == ["cross_file_design"]
    assert high["generation_id"] != maximum["generation_id"]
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


def test_specific_review_operation_is_not_implicitly_promoted_by_general_analysis():
    assert ("local_ai_task", "review") in TASK_ACTIONS["repository_review"]
    assert ("local_ai_task", "review") not in TASK_ACTIONS["semantic_analysis"]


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


def test_generated_assist_actions_refresh_after_evidence_changes(tmp_path):
    from local_ai_hub.generator import generate_mcp_tool_schemas

    cfg = {**config(), "server": {"state_dir": str(tmp_path)}}
    path = tmp_path / "model-capability-evidence.json"
    cfg["_assist_evidence_path"] = str(path)
    cfg["_assist_manifest"] = load_assist_manifest(cfg)

    def task_schema():
        return generate_mcp_tool_schemas(cfg)["local_ai_task"]["parameters"]

    path.write_text(json.dumps({"schema_version": 2, "installed": [], "qualifications": [], "host_results": []}))
    assert "assist" not in task_schema()["properties"]["action"]["enum"]
    path.write_text(json.dumps({"schema_version": 2, "installed": [model()],
                                "qualifications": [_bounded_receipt()], "host_results": [_bounded_perf()]}))
    qualified = task_schema()
    assert "assist" in qualified["properties"]["action"]["enum"]
    assert any(
        rule.get("if", {}).get("properties", {}).get("action", {}).get("const") == "assist"
        and rule.get("then", {}).get("properties", {}).get("task_kind", {}).get("enum") == ["classify"]
        for rule in qualified["allOf"]
    )
    path.write_text(json.dumps({"schema_version": 2, "installed": [], "qualifications": [], "host_results": []}))
    assert "assist" not in task_schema()["properties"]["action"]["enum"]


def test_capabilities_endpoint_projects_live_task_states(tmp_path):
    from types import SimpleNamespace
    from local_ai_hub.app import AppRuntimeMixin

    cfg = {**config(), "server": {"state_dir": str(tmp_path)}}
    path = tmp_path / "model-capability-evidence.json"
    path.write_text(json.dumps(evidence()))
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


def test_current_full_identity_does_not_require_retired_output_schema_field():
    qualification = receipt()
    assert "output_schema_id" not in qualification
    assert all(qualification.get(key) for key in EXECUTION_IDENTITY_FIELDS)
    assert choose(resolve(receipts=[qualification])) is not None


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


def test_only_assist_projection_uses_assist_kinds_but_preserves_shared_generation():
    general = resolve()
    assist = resolve_assist_manifest(config(), installed=[model()], qualifications=[receipt()], host_results=[perf()])
    assert set(assist["tasks"]) == {"classify", "extract", "summarize"}
    assert assist["generation_id"] == general["generation_id"]


def test_order_of_evidence_does_not_change_effective_generation():
    second = {**receipt(), "task_kind": "extract", "purpose": "key_value", "max_fields": 4}
    first = resolve(receipts=[receipt(), second], measurements=[perf(), {**perf(), "p95_total_ms": 1900}])
    other = resolve(receipts=[second, receipt()], measurements=[{**perf(), "p95_total_ms": 1900}, perf()])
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
                     "max_input_tokens": 512, "max_" + count: 8}
    measured = {**perf(), "max_output_tokens": 0, "max_context_tokens": 512,
                "max_input_tokens": 512, "max_" + count: 4}
    result = resolve(receipts=[qualification], measurements=[measured],
                     models=[{**model(), "max_context_tokens": 512, "provider_max_context_tokens": 512}])
    kwargs = {"purpose": purpose, "domain": domain, "modality": modality,
              "input_tokens": 512, "output_tokens": 0}
    route = select_task_route(result, kind, resource_counts={count: 4}, **kwargs)
    assert route is not None
    assert route["limits"]["context_reserve_tokens"] == 0
    assert route["device_kind"] == "cpu"
    assert select_task_route(result, kind, resource_counts={count: 5}, **kwargs) is None
    assert select_task_route(result, kind, **kwargs) is None
    assert select_task_route(result, kind, resource_counts={count: True}, **kwargs) is None
    assert select_task_route(result, kind, resource_counts={count: 1},
                             **{**kwargs, "output_tokens": 1}) is None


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
                     "max_audio_seconds": 30}
    measurement = {**perf(), "max_context_tokens": 448, "max_input_tokens": 224,
                   "max_output_tokens": 224, "max_audio_seconds": 15}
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


def test_semantic_profile_and_task_actions_remain_grey_without_evidence():
    manifest = resolve_assist_manifest(
        {"_hardware": {**HOST, "profile": "high"},
         "features": {"local_semantic_analysis": True}},
        installed=[], qualifications=[], host_results=[],
        semantic_qualifications=[], semantic_host_results=[],
    )
    cell = manifest["capabilities"]["semantic_analysis"]
    assert cell["state"] == "grey"
    assert cell["routes"] == []
    assert cell["reason"] == "no_semantic_task_evidence"


def test_vision_profile_and_modality_do_not_qualify_image_tasks():
    manifest = resolve_assist_manifest(
        {"_hardware": {**HOST, "profile": "high"},
         "features": {"local_vision": True}, "models": {"vision": "vl:latest"}},
        installed=[], qualifications=[], host_results=[],
        vision_qualifications=[], vision_host_results=[],
    )
    cell = manifest["capabilities"]["vision"]
    assert cell["state"] == "grey"
    assert cell["routes"] == []
    assert cell["reason"] == "installed_vision_model_evidence_unavailable"
    assert select_vision_route(manifest, purpose="vision.describe.v1", model="vl:latest") is None


def test_vision_evidence_is_purpose_specific_and_stays_grey_without_backend_digest_pin(monkeypatch):
    import local_ai_hub.model_capability_matrix as matrix
    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "h" * 64)
    selected_model = {**model(), "model": "vl:latest"}
    receipt_row = {
        **receipt(), "model": "vl:latest", "task_kind": "vision",
        "purpose": "vision.review.v1", "language": "*",
        "output_schema_id": "vision.review.output.v1",
        "prompt_contract_id": "vision.review.v1.prompt.v1",
        "runtime_fingerprint": "f" * 64, "dataset_hash": "d" * 64,
        "case_count": 24, "max_input_tokens": 256, "max_output_tokens": 64,
        "max_context_tokens": 1024, "valid_until": "2099-01-01T00:00:00Z",
    }
    host_row = {
        **perf(), "model": "vl:latest", "task_kind": "vision",
        "purpose": receipt_row["purpose"], "language": "*",
        "output_schema_id": receipt_row["output_schema_id"],
        "prompt_contract_id": receipt_row["prompt_contract_id"],
        "qualification_receipt_id": receipt_row["receipt_id"],
        "runtime_fingerprint": receipt_row["runtime_fingerprint"],
        "dataset_hash": receipt_row["dataset_hash"],
        "backend_ready": True, "host_fingerprint": host_fingerprint({**HOST, "profile": "high"}),
        "valid_until": "2099-01-01T00:00:00Z",
    }
    manifest = resolve_assist_manifest(
        {"_hardware": {**HOST, "profile": "high"},
         "features": {"local_vision": True}, "models": {"vision": "vl:latest"}},
        installed=[selected_model], qualifications=[], host_results=[],
        vision_qualifications=[receipt_row], vision_host_results=[host_row],
    )
    cell = manifest["capabilities"]["vision"]
    assert cell["state"] == "grey"
    assert cell["reason"] == "backend_digest_pin_unavailable"
    assert cell["routes"] == []
    assert select_vision_route(manifest, purpose="vision.review.v1", model="vl:latest") is None


def test_vision_selector_rejects_cross_purpose_and_model_reuse():
    route = {
        "model": "vl:latest", "model_digest": "a" * 64,
        "purpose": "vision.review.v1", "receipt_id": "review-receipt",
        "output_schema_id": "vision.review.output.v1",
        "prompt_contract_id": "vision.review.v1.prompt.v1",
    }
    manifest = {"capabilities": {"vision": {"state": "green", "routes": [route]}}}
    assert select_vision_route(manifest, purpose="vision.review.v1", model="vl:latest") == route
    assert select_vision_route(manifest, purpose="vision.compare.v1", model="vl:latest") is None
    assert select_vision_route(manifest, purpose="vision.review.v1", model="other:latest") is None
    assert select_vision_route(manifest, purpose="vision.review.v1", model="vl:latest", model_digest="b" * 64) is None


def _transcription_receipt(**changes):
    from local_ai_hub.model_capability_matrix import (
        TRANSCRIPTION_OUTPUT_SCHEMA, TRANSCRIPTION_PROMPT_CONTRACT, TRANSCRIPTION_PURPOSE,
    )
    return {
        **model(), "model": "base.en", "receipt_id": "asr-reviewed-1",
        "suite_version": "asr-v1", "dataset_hash": "d" * 64, "run_id": "asr-run-1",
        "evaluator_id": "asr-reviewer", "task_kind": "transcribe",
        "purpose": TRANSCRIPTION_PURPOSE, "language": "en",
        "output_schema_id": TRANSCRIPTION_OUTPUT_SCHEMA,
        "prompt_contract_id": TRANSCRIPTION_PROMPT_CONTRACT,
        "runtime_fingerprint": "f" * 64, "passed": True,
        "case_count": 24, "critical_failures": 0, "operator_reviewed": True,
        "reviewer_id": "human-reviewer", "max_input_tokens": 1,
        "max_output_tokens": 1, "max_context_tokens": 2,
        "transcription_metrics": {"status": "measured", "reference_words": 1000,
                                  "word_error_rate": 0.08, "max_word_error_rate": 0.1},
        "valid_until": "2099-01-01T00:00:00Z", **changes,
    }


def _transcription_host(receipt_row, **changes):
    from local_ai_hub.model_capability_matrix import TRANSCRIPTION_PURPOSE
    return {
        **model(), "model": "base.en", "task_kind": "transcribe",
        "purpose": TRANSCRIPTION_PURPOSE, "language": receipt_row["language"],
        "qualification_receipt_id": receipt_row["receipt_id"],
        "dataset_hash": receipt_row["dataset_hash"],
        "runtime_fingerprint": receipt_row["runtime_fingerprint"],
        "output_schema_id": receipt_row["output_schema_id"],
        "prompt_contract_id": receipt_row["prompt_contract_id"],
        "measured": True, "backend_ready": True, "host_fingerprint": host_fingerprint(HOST),
        "device": "cpu", "p95_total_ms": 1200, "peak_memory_bytes": 100,
        "memory_budget_bytes": 1000, "valid_until": "2099-01-01T00:00:00Z", **changes,
    }


def test_transcription_evidence_binds_language_model_and_host_but_remains_grey_without_artifact_pin(monkeypatch):
    import local_ai_hub.model_capability_matrix as matrix
    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "h" * 64)
    receipt_row = _transcription_receipt()
    host_row = _transcription_host(receipt_row)
    config_row = {"_hardware": {**HOST, "profile": "high"}, "transcription": {"enabled": True}}
    manifest = resolve_assist_manifest(
        config_row, installed=[model() | {"model": "base.en"}], qualifications=[], host_results=[],
        transcription_qualifications=[receipt_row], transcription_host_results=[host_row],
    )
    cell = manifest["capabilities"]["transcription"]
    assert cell["state"] == "grey"
    assert cell["reason"] == "whisper_artifact_pin_unavailable"
    assert cell["routes"] == []
    assert select_transcription_route(
        {"capabilities": {"transcription": {"state": "green", "routes": [{
            "action": "transcribe", "model": "base.en", "model_digest": "a" * 64,
            "purpose": "transcription.transcribe.v1", "language": "en",
            "output_schema_id": "transcription.transcript.v1", "prompt_contract_id": "transcription.asr.v1",
            "receipt_id": "asr-reviewed-1",
        }]}}}, model="base.en", language="en",
    ) is not None
    selected_manifest = {"capabilities": {"transcription": {"state": "green", "routes": [{
        "action": "transcribe", "model": "base.en", "model_digest": "a" * 64,
        "purpose": "transcription.transcribe.v1", "language": "en",
        "output_schema_id": "transcription.transcript.v1", "prompt_contract_id": "transcription.asr.v1",
        "receipt_id": "asr-reviewed-1",
    }]}}}
    assert select_transcription_route(selected_manifest, model="base.en", language="cs") is None
    assert select_transcription_route(selected_manifest, model="base", language="en") is None


def test_transcription_expired_or_mismatched_host_measurements_stay_grey(monkeypatch):
    import local_ai_hub.model_capability_matrix as matrix
    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "h" * 64)
    receipt_row = _transcription_receipt()
    config_row = {"_hardware": {**HOST, "profile": "high"}, "transcription": {"enabled": True}}
    installed = [model() | {"model": "base.en"}]
    for host_row in (
        _transcription_host(receipt_row, valid_until="2000-01-01T00:00:00Z"),
        _transcription_host(receipt_row, output_schema_id="wrong"),
        _transcription_host(receipt_row, prompt_contract_id="wrong"),
    ):
        manifest = resolve_assist_manifest(
            config_row, installed=installed, qualifications=[], host_results=[],
            transcription_qualifications=[receipt_row], transcription_host_results=[host_row],
        )
        cell = manifest["capabilities"]["transcription"]
        assert cell["state"] == "grey"
        assert cell["reason"] == "insufficient_or_stale_transcription_evidence"
        assert cell["routes"] == []


def test_transcription_rejects_wer_above_limit_and_invalid_metric_bounds(monkeypatch):
    import local_ai_hub.model_capability_matrix as matrix

    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "h" * 64)
    config_row = {"_hardware": {**HOST, "profile": "high"}, "transcription": {"enabled": True}}
    installed = [model() | {"model": "base.en"}]
    metrics_cases = (
        {"status": "measured", "reference_words": 1000, "word_error_rate": 0.11, "max_word_error_rate": 0.1},
        {"status": "measured", "reference_words": 0, "word_error_rate": 0.08, "max_word_error_rate": 0.1},
        {"status": "measured", "reference_words": 1000, "word_error_rate": 1.01, "max_word_error_rate": 1.0},
        {"status": "measured", "reference_words": 1000, "word_error_rate": 0.08, "max_word_error_rate": -0.1},
    )
    for metrics in metrics_cases:
        receipt_row = _transcription_receipt(transcription_metrics=metrics)
        cell = matrix.resolve_assist_manifest(
            config_row, installed=installed, qualifications=[], host_results=[],
            transcription_qualifications=[receipt_row],
            transcription_host_results=[_transcription_host(receipt_row)],
        )["capabilities"]["transcription"]
        assert cell["state"] == "red"
        assert cell["reason"] == "transcription_evaluation_failed"
        assert cell["routes"] == []


def test_transcription_auto_language_is_distinct_from_concrete_language(monkeypatch):
    import local_ai_hub.model_capability_matrix as matrix

    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "h" * 64)
    receipt_row = _transcription_receipt(language="auto")
    config_row = {"_hardware": {**HOST, "profile": "high"}, "transcription": {"enabled": True}}
    manifest = matrix.resolve_assist_manifest(
        config_row, installed=[model() | {"model": "base.en"}], qualifications=[], host_results=[],
        transcription_qualifications=[receipt_row],
        transcription_host_results=[_transcription_host(receipt_row)],
    )
    assert manifest["capabilities"]["transcription"]["reason"] == "whisper_artifact_pin_unavailable"

    mismatched_host = _transcription_host(receipt_row, language="en")
    mismatched = matrix.resolve_assist_manifest(
        config_row, installed=[model() | {"model": "base.en"}], qualifications=[], host_results=[],
        transcription_qualifications=[receipt_row], transcription_host_results=[mismatched_host],
    )
    cell = mismatched["capabilities"]["transcription"]
    assert cell["state"] == "grey"
    assert cell["reason"] == "insufficient_or_stale_transcription_evidence"

    route_manifest = {"capabilities": {"transcription": {"state": "green", "routes": [{
        "action": "transcribe", "model": "base.en", "model_digest": "a" * 64,
        "purpose": "transcription.transcribe.v1", "language": "auto",
        "output_schema_id": "transcription.transcript.v1", "prompt_contract_id": "transcription.asr.v1",
        "receipt_id": "asr-reviewed-1",
    }]}}}
    assert matrix.select_transcription_route(route_manifest, model="base.en", language="auto") is not None
    assert matrix.select_transcription_route(route_manifest, model="base.en", language="en") is None


def test_transcription_respects_disabled_local_models_even_with_valid_evidence(monkeypatch):
    import local_ai_hub.model_capability_matrix as matrix

    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "h" * 64)
    receipt_row = _transcription_receipt()
    host_row = _transcription_host(receipt_row)
    installed = [model() | {"model": "base.en"}]
    for local_models in (0, False, None):
        config_row = {
            "_hardware": {**HOST, "profile": "high"},
            "features": {"tasks": True, "local_models": local_models},
            "transcription": {"enabled": True},
        }
        cell = matrix.resolve_assist_manifest(
            config_row, installed=installed, qualifications=[], host_results=[],
            transcription_qualifications=[receipt_row], transcription_host_results=[host_row],
        )["capabilities"]["transcription"]
        assert cell == {"state": "red", "reason": "local_models_disabled", "routes": []}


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

def test_one_task_evaluation_stays_grey_without_pinned_backend_digest():
    manifest = resolve_assist_manifest(
        config(), installed=[model()], qualifications=[_bounded_receipt()], host_results=[_bounded_perf()]
    )
    assert manifest["tasks"]["classify"]["state"] == "grey"
    assert manifest["tasks"]["classify"]["reason"] == "backend_digest_pin_unavailable"
    assert select_assist_route(
        manifest, "classify", purpose="log_level", language="en",
        input_tokens=100, output_tokens=32, label_count=5,
    ) is None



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

def test_repository_search_route_stays_grey_without_pinned_backend_digest():
    repository_receipt = {
        **_bounded_receipt(), "task_kind": "summarize", "purpose": REPOSITORY_SEARCH_PURPOSE,
        "language": "*", "output_schema_id": "bounded_assist.summarize.v1",
        "prompt_contract_id": ASSIST_PROMPT_CONTRACT_ID,
    }
    repository_measurement = {
        **_bounded_perf(), "task_kind": "summarize", "purpose": REPOSITORY_SEARCH_PURPOSE,
        "language": "*", "output_schema_id": "bounded_assist.summarize.v1",
        "prompt_contract_id": ASSIST_PROMPT_CONTRACT_ID,
    }
    manifest = resolve_assist_manifest(
        config(), installed=[model()], qualifications=[repository_receipt],
        host_results=[repository_measurement],
    )
    cell = manifest["tasks"]["summarize"]
    assert cell["state"] == "grey"
    assert cell["reason"] == "backend_digest_pin_unavailable"
    assert select_assist_route(
        manifest, "summarize", purpose=REPOSITORY_SEARCH_PURPOSE, language="*",
        input_tokens=100, output_tokens=32, prompt_contract_id=ASSIST_PROMPT_CONTRACT_ID,
    ) is None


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

def test_disabled_local_models_remain_red():
    m = resolve_bounded_assist_manifest(config(features={"tasks": False}), installed=[model()],
                                qualifications=[_bounded_receipt()], host_results=[_bounded_perf()])
    assert m["tasks"]["classify"]["state"] == "red"


def test_file_evidence_is_revalidated_not_trusted_as_a_green_flag(tmp_path):
    import json
    from local_ai_hub.model_capability_matrix import load_assist_manifest

    cfg = {**config("cpu"), "server": {"state_dir": str(tmp_path)}}
    path = tmp_path / "model-capability-evidence.json"
    path.write_text(json.dumps({
        "schema_version": 2, "installed": [model()],
        "qualifications": [_bounded_receipt()], "host_results": [_bounded_perf()],
        "tasks": {"reason": {"state": "green"}},
    }))
    good = load_assist_manifest(cfg)
    assert good["available_kinds"] == []
    assert good["tasks"]["classify"]["reason"] == "backend_digest_pin_unavailable"
    assert "reason" not in good["tasks"]
    path.write_text(json.dumps({"schema_version": 1, "installed": [],
                                "qualifications": [], "host_results": [],
                                "tasks": {"classify": {"state": "green"}}}))
    invalidated = load_assist_manifest(cfg)
    assert invalidated["available_kinds"] == []
    assert invalidated["tasks"]["classify"]["state"] == "grey"


def test_generated_actions_refresh_after_evidence_changes_without_reloading_config(tmp_path):
    import json
    from local_ai_hub.generator import generate_mcp_tool_schemas
    from local_ai_hub.model_capability_matrix import load_assist_manifest

    cfg = {**config("cpu"), "server": {"state_dir": str(tmp_path)}}
    path = tmp_path / "model-capability-evidence.json"
    cfg["_assist_evidence_path"] = str(path)
    cfg["_assist_manifest"] = load_assist_manifest(cfg)

    def task_schema():
        return generate_mcp_tool_schemas(cfg)["local_ai_task"]["parameters"]

    path.write_text(json.dumps({
        "schema_version": 1, "installed": [], "qualifications": [], "host_results": [],
    }))
    assert "assist" not in task_schema()["properties"]["action"]["enum"]

    path.write_text(json.dumps({
        "schema_version": 2, "installed": [model()],
        "qualifications": [_bounded_receipt()], "host_results": [_bounded_perf()],
    }))
    qualified = task_schema()
    assert "assist" not in qualified["properties"]["action"]["enum"]
    assert not any(rule.get("if", {}).get("properties", {}).get("action", {}).get("const") == "assist"
                   for rule in qualified["allOf"])

    path.write_text(json.dumps({
        "schema_version": 1, "installed": [], "qualifications": [], "host_results": [],
    }))
    assert "assist" not in task_schema()["properties"]["action"]["enum"]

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


def test_code_generation_requires_action_bound_model_and_host_receipt(monkeypatch):
    import local_ai_hub.model_capability_matrix as matrix

    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "b" * 64)
    cfg = {"_hardware": {**HOST, "profile": "high"}, "features": {"local_code_generation": True},
           "models": {"fast_code": "small:1.5b"}}
    receipt = codegen_receipt()

    missing = matrix.resolve_assist_manifest(cfg, installed=[model()], qualifications=[], host_results=[])
    assert missing["capabilities"]["code_generation"]["state"] == "grey"
    assert missing["capabilities"]["code_generation"]["routes"] == []

    qualified = matrix.resolve_assist_manifest(
        cfg, installed=[model()], qualifications=[], host_results=[],
        code_generation_qualifications=[receipt], code_generation_host_results=[codegen_perf(receipt)],
    )
    cell = qualified["capabilities"]["code_generation"]
    # Current Ollama requests address mutable tags, not an immutable digest.
    # Evaluation evidence cannot qualify a request whose actual model is unpinned.
    assert cell["state"] == "grey"
    assert cell["reason"] == "backend_digest_pin_unavailable"
    assert cell["routes"] == []


def test_code_generation_requires_strict_local_models_boolean_and_digest_pin(monkeypatch):
    import local_ai_hub.model_capability_matrix as matrix

    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "b" * 64)
    receipt = codegen_receipt()
    evidence = dict(
        code_generation_qualifications=[receipt],
        code_generation_host_results=[codegen_perf(receipt)],
    )
    for local_models in (0, False, None):
        cfg = {"_hardware": {**HOST, "profile": "high"},
               "features": {"local_code_generation": True, "local_models": local_models},
               "models": {"fast_code": "small:1.5b"}}
        cell = matrix.resolve_assist_manifest(
            cfg, installed=[model()], qualifications=[], host_results=[], **evidence,
        )["capabilities"]["code_generation"]
        assert cell["state"] == "red"
        assert cell["routes"] == []


def test_generate_tests_has_its_own_receipt_and_remains_grey_without_digest_pin(monkeypatch):
    import local_ai_hub.model_capability_matrix as matrix

    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "b" * 64)
    cfg = {"_hardware": {**HOST, "profile": "high"}, "features": {"local_code_generation": True},
           "models": {"fast_code": "small:1.5b"}}
    receipt = codegen_receipt("generate_tests")
    assert receipt["purpose"] == "code_generation.generate_tests.v1"
    assert receipt["prompt_contract_id"] == "code_generation.generate_tests.unit_tests.v1"
    assert receipt["output_schema_id"] == "code_generation.unit_test_source.v1"
    manifest = matrix.resolve_assist_manifest(
        cfg, installed=[model()], qualifications=[], host_results=[],
        code_generation_qualifications=[receipt], code_generation_host_results=[codegen_perf(receipt)],
    )
    cell = manifest["capabilities"]["code_generation"]
    assert cell["state"] == "grey"
    assert cell["reason"] == "backend_digest_pin_unavailable"
    assert cell["routes"] == []


def test_runtime_code_generation_route_fails_without_digest_pinned_backend(monkeypatch):
    import local_ai_hub.model_capability_matrix as matrix

    class TagOnlyRuntime:
        def model_digest(self, model, *, force_refresh=False):
            return "a" * 64

    monkeypatch.setattr(matrix, "load_assist_manifest", lambda _config: {
        "capabilities": {"code_generation": {"state": "green", "routes": [{
            "action": "complete_code", "model": "small:1.5b", "model_digest": "a" * 64,
            "prompt_contract_id": matrix.CODE_GENERATION_PROMPT_CONTRACTS["complete_code"],
            "limits": {"max_input_tokens": 4096, "max_output_tokens": 256,
                       "max_context_tokens": 8192},
            "receipt_id": "receipt", "host_fingerprint": "b" * 64,
        }]}}
    })
    assert matrix.current_code_generation_route(
        {}, TagOnlyRuntime(), "complete_code", model="small:1.5b", input_tokens=128,
        output_tokens=80, prompt_contract_id=matrix.CODE_GENERATION_PROMPT_CONTRACTS["complete_code"],
    ) is None


def test_code_generation_fails_closed_for_wrong_host_expiry_and_prompt_contract(monkeypatch):
    import local_ai_hub.model_capability_matrix as matrix

    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "b" * 64)
    cfg = {"_hardware": {**HOST, "profile": "high"}, "features": {"local_code_generation": True},
           "models": {"fast_code": "small:1.5b"}}
    receipt = codegen_receipt()
    for bad_receipt, bad_host in (
        ({"valid_until": "2020-01-01T00:00:00Z"}, {}),
        ({}, {"host_fingerprint": "f" * 64}),
        ({"prompt_contract_id": "old-prompt"}, {}),
    ):
        candidate = {**receipt, **bad_receipt}
        manifest = matrix.resolve_assist_manifest(
            cfg, installed=[model()], qualifications=[], host_results=[],
            code_generation_qualifications=[candidate],
            code_generation_host_results=[codegen_perf(receipt, **bad_host)],
        )
        assert manifest["capabilities"]["code_generation"]["state"] == "grey"


def test_expired_or_undated_evidence_cannot_grant_green():
    for invalid in (None, "2020-01-01T00:00:00Z", "2099-01-01"):
        qualification = {**_bounded_receipt(), "valid_until": invalid}
        m = resolve_bounded_assist_manifest(config(), installed=[model()], qualifications=[qualification], host_results=[_bounded_perf()])
        assert m["available_kinds"] == []
        host = {**_bounded_perf(), "valid_until": invalid}
        m = resolve_bounded_assist_manifest(config(), installed=[model()], qualifications=[_bounded_receipt()], host_results=[host])
        assert m["available_kinds"] == []


def test_capabilities_endpoint_projects_live_task_states(tmp_path):
    import json
    from types import SimpleNamespace
    from local_ai_hub.app import AppRuntimeMixin

    cfg = {**config(), "server": {"state_dir": str(tmp_path)}}
    path = tmp_path / "model-capability-evidence.json"
    path.write_text(json.dumps({"schema_version": 2, "installed": [model()],
                                "qualifications": [_bounded_receipt()], "host_results": [_bounded_perf()]}))
    app = SimpleNamespace(config=cfg, external_tools=SimpleNamespace(status=lambda: {}))
    capability = AppRuntimeMixin.capabilities(app)["model_capabilities"]
    assert capability["tasks"]["classify"]["state"] == "grey"
    assert capability["tasks"]["classify"]["reason"] == "backend_digest_pin_unavailable"
    assert capability["tasks"]["classify"]["routes"] == []
    assert capability["tasks"]["summarize"]["state"] == "grey"
    path.unlink()
    assert AppRuntimeMixin.capabilities(app)["model_capabilities"]["tasks"]["classify"]["state"] == "grey"


def test_bounded_assist_label_limit_is_enforced():
    receipt_row = _bounded_receipt(max_labels=4)
    host_row = _bounded_perf(max_labels=4)
    manifest = resolve_bounded_assist_manifest(
        config(), installed=[model()], qualifications=[receipt_row], host_results=[host_row]
    )
    assert select_assist_route(
        manifest, "classify", purpose="log_level", language="en",
        input_tokens=100, output_tokens=32, label_count=5,
    ) is None
