from __future__ import annotations

from local_ai_hub.model_capability_matrix import (
    ASSIST_PROMPT_CONTRACT_ID, REPOSITORY_SEARCH_PURPOSE, RERANKER_EVALUATION_ID, RERANKER_PURPOSE,
    host_fingerprint, resolve_assist_manifest, select_assist_route,
)


HOST = {"platform": "Windows", "os": "windows", "arch": "amd64",
        "cpu": {"name": "Test CPU", "logical_cores": 8},
        "ram": {"total_gb": 16}, "gpus": [], "npus": []}


def config(profile="balanced", **extra):
    return {"_hardware": {**HOST, "profile": profile}, **extra}


def model():
    return {"model": "small:1.5b", "model_digest": "a" * 64, "provider": "ollama",
            "quantization": "Q4_K_M", "installed": True, "backend_ready": True,
            "max_context_tokens": 4096}


def receipt():
    return {"model": "small:1.5b", "model_digest": "a" * 64, "provider": "ollama",
            "quantization": "Q4_K_M", "receipt_id": "reviewed-case-set", "suite_version": "1",
            "dataset_hash": "dataset-1", "run_id": "eval-1", "evaluator_id": "reviewer",
            "task_kind": "classify", "purpose": "log_level", "language": "en",
            "passed": True, "critical_failures": 0, "case_count": 40,
            "max_input_tokens": 256, "max_output_tokens": 64,
            "max_context_tokens": 1024, "max_labels": 6,
            "output_schema_id": "bounded_assist.classify.v1", "prompt_contract_id": "bounded_assist.prompt.v1",
            "valid_until": "2099-01-01T00:00:00Z"}


def perf():
    return {"model": "small:1.5b", "model_digest": "a" * 64, "provider": "ollama",
            "quantization": "Q4_K_M", "device": "cpu", "measured": True,
            "backend_ready": True, "max_input_tokens": 256, "max_output_tokens": 64,
            "p95_total_ms": 1800, "peak_memory_bytes": 987654321, "memory_budget_bytes": 2_000_000_000,
            "host_fingerprint": host_fingerprint(HOST), "output_schema_id": "bounded_assist.classify.v1",
            "task_kind": "classify", "purpose": "log_level", "language": "en",
            "qualification_receipt_id": "reviewed-case-set", "max_context_tokens": 1024,
            "prompt_contract_id": "bounded_assist.prompt.v1",
            "valid_until": "2099-01-01T00:00:00Z"}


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
    m = resolve_assist_manifest(config(), installed=[
        {**model(), "model": "unverified:14b"}
    ], qualifications=[], host_results=[])
    assert m["available_kinds"] == []
    assert m["tasks"]["classify"]["state"] == "grey"
    assert m["tasks"]["summarize"]["state"] == "grey"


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


def test_one_task_evaluation_does_not_promote_other_tasks():
    m = resolve_assist_manifest(config(), installed=[model()], qualifications=[receipt()], host_results=[perf()])
    assert m["available_kinds"] == []
    assert m["tasks"]["classify"]["state"] == "grey"
    assert m["tasks"]["classify"]["reason"] == "backend_digest_pin_unavailable"
    assert m["tasks"]["extract"]["state"] == "grey"
    assert m["tasks"]["summarize"]["state"] == "grey"
    assert select_assist_route(m, "classify", purpose="log_level", language="en",
                               input_tokens=100, output_tokens=32, label_count=5) is None
    assert select_assist_route(m, "classify", purpose="security_review", language="en",
                               input_tokens=100, output_tokens=32, label_count=5) is None
    assert select_assist_route(m, "classify", purpose="log_level", language="en",
                               input_tokens=1000, output_tokens=32, label_count=5) is None
    assert select_assist_route(m, "classify", purpose="log_level", language="en",
                               input_tokens=100, output_tokens=32, label_count=9) is None


def test_repository_search_route_requires_its_exact_assist_prompt_and_wildcard_language():
    repository_receipt = {
        **receipt(), "task_kind": "summarize", "purpose": REPOSITORY_SEARCH_PURPOSE, "language": "*",
        "output_schema_id": "bounded_assist.summarize.v1",
        "prompt_contract_id": ASSIST_PROMPT_CONTRACT_ID,
    }
    repository_measurement = {
        **perf(), "task_kind": "summarize", "purpose": REPOSITORY_SEARCH_PURPOSE, "language": "*",
        "output_schema_id": "bounded_assist.summarize.v1",
        "prompt_contract_id": ASSIST_PROMPT_CONTRACT_ID,
    }
    qualified = resolve_assist_manifest(
        config(), installed=[model()], qualifications=[repository_receipt],
        host_results=[repository_measurement],
    )
    route = select_assist_route(
        qualified, "summarize", purpose=REPOSITORY_SEARCH_PURPOSE, language="*",
        input_tokens=100, output_tokens=32, prompt_contract_id=ASSIST_PROMPT_CONTRACT_ID,
    )
    assert qualified["tasks"]["summarize"]["state"] == "grey", qualified["tasks"]["summarize"]
    assert qualified["tasks"]["summarize"]["reason"] == "backend_digest_pin_unavailable"
    assert route is None
    assert select_assist_route(
        qualified, "summarize", purpose=REPOSITORY_SEARCH_PURPOSE, language="en",
        input_tokens=100, output_tokens=32, prompt_contract_id=ASSIST_PROMPT_CONTRACT_ID,
    ) is None
    assert select_assist_route(
        qualified, "summarize", purpose=REPOSITORY_SEARCH_PURPOSE, language="*",
        input_tokens=100, output_tokens=32, prompt_contract_id="other-prompt.v1",
    ) is None

    missing_prompt = resolve_assist_manifest(
        config(), installed=[model()], qualifications=[{k: v for k, v in repository_receipt.items()
                                                        if k != "prompt_contract_id"}],
        host_results=[repository_measurement],
    )
    assert missing_prompt["tasks"]["summarize"]["state"] == "grey"


def test_nonmatching_model_digest_cannot_grant_green():
    bad = {**receipt(), "model_digest": "b" * 64}
    m = resolve_assist_manifest(config(), installed=[model()], qualifications=[bad], host_results=[perf()])
    assert m["tasks"]["classify"]["state"] == "grey"


def test_missing_host_measurement_keeps_candidate_grey():
    m = resolve_assist_manifest(config(), installed=[model()], qualifications=[receipt()], host_results=[])
    assert m["tasks"]["classify"]["state"] == "grey"


def test_host_measurement_must_match_task_and_qualification_envelope():
    for changed in ({"task_kind": "extract"}, {"purpose": "other"}, {"language": "cs"},
                    {"qualification_receipt_id": "different"}, {"max_context_tokens": 512},
                    {"memory_budget_bytes": None}, {"prompt_contract_id": "old-prompt"}):
        m = resolve_assist_manifest(config(), installed=[model()], qualifications=[receipt()],
                                    host_results=[{**perf(), **changed}])
        assert m["tasks"]["classify"]["state"] == "grey"


def test_unknown_prompt_contract_is_not_qualified_for_any_assistance_kind():
    m = resolve_assist_manifest(config(), installed=[model()],
                                qualifications=[{**receipt(), "prompt_contract_id": "old-prompt"}],
                                host_results=[perf()])
    assert m["tasks"]["classify"]["state"] == "grey"


def test_boolean_critical_failure_count_cannot_grant_green():
    for passed in (True, False):
        m = resolve_assist_manifest(config(), installed=[model()],
                                    qualifications=[{**receipt(), "passed": passed, "critical_failures": False}],
                                    host_results=[perf()])
        assert m["tasks"]["classify"]["state"] == "grey"


def test_unknown_backend_state_is_not_green():
    m = resolve_assist_manifest(config(), installed=[{**model(), "backend_ready": None}],
                                qualifications=[receipt()], host_results=[perf()])
    assert m["tasks"]["classify"]["state"] == "grey"


def test_qualified_model_requires_evaluation_scope_and_passed_cases():
    weak = {**receipt(), "case_count": 2}
    m = resolve_assist_manifest(config(), installed=[model()], qualifications=[weak], host_results=[perf()])
    assert m["tasks"]["classify"]["state"] == "grey"


def test_reviewed_failed_evaluation_is_red_but_expired_evidence_is_grey():
    failed = {**receipt(), "passed": False}
    m = resolve_assist_manifest(config(), installed=[model()], qualifications=[failed], host_results=[perf()])
    assert m["tasks"]["classify"]["state"] == "red"
    expired = {**failed, "valid_until": "2020-01-01T00:00:00Z"}
    m = resolve_assist_manifest(config(), installed=[model()], qualifications=[expired], host_results=[perf()])
    assert m["tasks"]["classify"]["state"] == "grey"


def test_profile_does_not_forge_task_capability_and_manifest_is_stable():
    cfg = config("high")
    left = resolve_assist_manifest(cfg, installed=[model()], qualifications=[receipt()], host_results=[perf()])
    right = resolve_assist_manifest(cfg, installed=[model()], qualifications=[receipt()], host_results=[perf()])
    assert left == right
    assert left["generation_id"] != resolve_assist_manifest(config("max"),
        installed=[model()], qualifications=[receipt()], host_results=[perf()])["generation_id"]


def test_disabled_local_models_remain_red():
    m = resolve_assist_manifest(config(features={"tasks": False}), installed=[model()],
                                qualifications=[receipt()], host_results=[perf()])
    assert m["tasks"]["classify"]["state"] == "red"


def test_file_evidence_is_revalidated_not_trusted_as_a_green_flag(tmp_path):
    import json
    from local_ai_hub.model_capability_matrix import load_assist_manifest

    cfg = {**config("cpu"), "server": {"state_dir": str(tmp_path)}}
    path = tmp_path / "model-capability-evidence.json"
    path.write_text(json.dumps({
        "schema_version": 2, "installed": [model()],
        "qualifications": [receipt()], "host_results": [perf()],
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
        "qualifications": [receipt()], "host_results": [perf()],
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
    foreign_host = {**perf(), "host_fingerprint": "0" * 64}
    m = resolve_assist_manifest(config(), installed=[model()], qualifications=[receipt()], host_results=[foreign_host])
    assert m["tasks"]["classify"]["state"] == "grey"

    old_contract = {**receipt()}
    old_contract.pop("output_schema_id")
    m = resolve_assist_manifest(config(), installed=[model()], qualifications=[old_contract], host_results=[perf()])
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
        qualification = {**receipt(), "valid_until": invalid}
        m = resolve_assist_manifest(config(), installed=[model()], qualifications=[qualification], host_results=[perf()])
        assert m["available_kinds"] == []
        host = {**perf(), "valid_until": invalid}
        m = resolve_assist_manifest(config(), installed=[model()], qualifications=[receipt()], host_results=[host])
        assert m["available_kinds"] == []


def test_capabilities_endpoint_projects_live_task_states(tmp_path):
    import json
    from types import SimpleNamespace
    from local_ai_hub.app import AppRuntimeMixin

    cfg = {**config(), "server": {"state_dir": str(tmp_path)}}
    path = tmp_path / "model-capability-evidence.json"
    path.write_text(json.dumps({"schema_version": 2, "installed": [model()],
                                "qualifications": [receipt()], "host_results": [perf()]}))
    app = SimpleNamespace(config=cfg, external_tools=SimpleNamespace(status=lambda: {}))
    capability = AppRuntimeMixin.capabilities(app)["model_capabilities"]
    assert capability["tasks"]["classify"]["state"] == "grey"
    assert capability["tasks"]["classify"]["reason"] == "backend_digest_pin_unavailable"
    assert capability["tasks"]["classify"]["routes"] == []
    assert capability["tasks"]["summarize"]["state"] == "grey"
    path.unlink()
    assert AppRuntimeMixin.capabilities(app)["model_capabilities"]["tasks"]["classify"]["state"] == "grey"
