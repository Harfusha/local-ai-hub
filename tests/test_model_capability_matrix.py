from __future__ import annotations

from local_ai_hub.model_capability_matrix import (
    ASSIST_PROMPT_CONTRACT_ID, REPOSITORY_SEARCH_PURPOSE,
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


def test_missing_evidence_is_grey_not_inferred_from_14b_name():
    m = resolve_assist_manifest(config(), installed=[
        {**model(), "model": "unverified:14b"}
    ], qualifications=[], host_results=[])
    assert m["available_kinds"] == []
    assert m["tasks"]["classify"]["state"] == "grey"
    assert m["tasks"]["summarize"]["state"] == "grey"


def test_one_task_evaluation_does_not_promote_other_tasks():
    m = resolve_assist_manifest(config(), installed=[model()], qualifications=[receipt()], host_results=[perf()])
    assert m["available_kinds"] == ["classify"]
    assert m["tasks"]["extract"]["state"] == "grey"
    assert m["tasks"]["summarize"]["state"] == "grey"
    assert select_assist_route(m, "classify", purpose="log_level", language="en",
                               input_tokens=100, output_tokens=32, label_count=5) is not None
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
    assert good["available_kinds"] == ["classify"]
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
    assert "assist" in qualified["properties"]["action"]["enum"]
    assert any(
        rule.get("if", {}).get("properties", {}).get("action", {}).get("const") == "assist"
        and rule.get("then", {}).get("properties", {}).get("task_kind", {}).get("enum") == ["classify"]
        for rule in qualified["allOf"]
    )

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
    assert capability["tasks"]["classify"]["state"] == "green"
    assert capability["tasks"]["classify"]["routes"][0]["model"] == "small:1.5b"
    assert capability["tasks"]["summarize"]["state"] == "grey"
    path.unlink()
    assert AppRuntimeMixin.capabilities(app)["model_capabilities"]["tasks"]["classify"]["state"] == "grey"
