"""Paired business synthesis preflight never runs or creates a qualification."""
from copy import deepcopy
import hashlib
import json

from local_ai_hub.business_logic_acceptance import blind_packet, digest, extract_candidate
from local_ai_hub.business_logic_qualification import prepare_business_synthesis_pair
from local_ai_hub.execution_admission import model_input_tokens
from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.operational_mode import OperationalModeSnapshot
from local_ai_hub.preprocess import PROJECT_SCHEMA
from local_ai_hub.preprocess_cards import (_business_page_system, _fit_project_business_prompt,
                                            _project_business_generation_schema)


def _source(count=4, *, group=True):
    files = {"orders.py": "\n".join(f"rule_{i} = {i}" for i in range(count))}
    hashes = {path: hashlib.sha256(text.encode()).hexdigest() for path, text in files.items()}
    row = {"case_id": "orders", "group": "synthetic-source", "language": "en",
           "source_files": files, "source_sha256": hashes}
    revision = digest({"cases": {"orders": hashes}})
    packet = blind_packet(extract_candidate({"revision": revision, "prediction_scope": "model_synthesis",
        "drafts": [{**row, "business_logic": {"epistemic_class": "llm_draft", "status": "evidence_only", "evidence": []}}]}))
    manifest = {"schema": "hub.business_synthesis.paired_qualification_source_manifest.v1",
                "source_manifest_revision": revision, "source_packet_sha256": digest(packet),
                "blind_packet": packet, "cases": [row]}
    # The synthetic excerpts are not expected labels or model predictions.
    evidence = [{"id": f"original-{i}", "kind": "business_rule", "statement": f"Rule {i}",
                 "source": {"path": "orders.py", "quote": f"rule_{i} = {i}",
                            "start_line": i + 1, "end_line": i + 1, "content_digest": hashes["orders.py"]},
                 **({"source_relation_id": "complete-link"} if group else {})}
                for i in range(count)]
    inventories = {"orders": {"status": "evidence_only", "coverage": {}, "evidence": evidence}}
    return manifest, inventories


def _config():
    return {"preprocessing": {"model": "qwen3.5:2b", "refiner_model": "qwen3.5:4b",
                              "cascade_enabled": True, "project_business_logic_output_tokens": 1400},
            "resilience": {"model_fallback_enabled": True},
            "model_execution": {"background": {"context_tokens": 16384, "max_context_tokens": 16384,
                                                 "max_prompt_tokens": 12000}}}


def _prepare(manifest=None, inventories=None, **options):
    source, evidence = _source()
    return prepare_business_synthesis_pair(
        manifest if manifest is not None else source, inventories if inventories is not None else evidence,
        **{"config": _config(), "mode": OperationalModeSnapshot("active", 1, None),
           "max_calls": 2, "max_input_tokens": 20000, "max_output_tokens": 2800,
           "timeout_seconds": 120, **options})


def test_exact_production_page_and_complete_four_member_schema():
    source, inventories = _source()
    original = deepcopy(inventories)
    result = _prepare(source, inventories)
    assert result["input_ready"] and result["error_code"] == "business_synthesis_live_adapter_unsupported"
    assert result["physical_calls"] == 0 and result["qualified"] is False
    assert result["live_admission"] == "not_checked" and result["operation_not_started"]
    assert inventories == original
    system = _business_page_system(0)
    prompt, ids, schema = _fit_project_business_prompt(
        {}, {}, [], inventories["orders"], lambda n, group: _project_business_generation_schema(PROJECT_SCHEMA, n, group),
        ModelExecutionPolicy(_config()), "qwen3.5:2b", system, 1400)
    case = result["cases"][0]
    assert len(ids) == case["evidence_count"] == 4
    assert case["prompt_sha256"] == digest(prompt) and case["schema_sha256"] == digest(schema)
    assert case["input_tokens_per_call"] == model_input_tokens({"prompt": prompt, "system": system, "format": schema})
    assert result["planned_input_tokens"] == 2 * case["input_tokens_per_call"]
    assert result["planned_max_output_tokens"] == 2800 and result["planned_max_calls"] == 2
    assert result["route"]["purpose"] == "project_business_logic"
    assert schema["properties"]["business_logic"]["properties"]["summary_evidence_ids"]["maxItems"] == 4
    assert result["plan_sha256"] == digest({k: v for k, v in result.items() if k != "plan_sha256"})
    assert "rule_0" not in json.dumps(result)


def test_scope_and_retry_system_are_exact_and_distinct():
    initial, retry = _prepare(), _prepare(citation_retry_round=2)
    assert retry["input_ready"]
    assert retry["system_sha256"] == digest(_business_page_system(2)) != initial["system_sha256"]
    assert retry["plan_sha256"] != initial["plan_sha256"]
    assert _prepare(*_source(5), citation_retry_round=2)["error_code"] == "invalid_canonical_batch"
    assert _prepare(citation_retry_round=1)["error_code"] == "invalid_pair_budget"


def test_mode_role_and_operator_hard_budget_never_grant_live_admission():
    for mode in (None, OperationalModeSnapshot("gaming", 1, None),
                 OperationalModeSnapshot("maintenance", 1, None),
                 OperationalModeSnapshot("active", 1, None, degraded=True)):
        assert _prepare(mode=mode)["error_code"] == "operational_mode_blocked"
    assert _prepare(mode=OperationalModeSnapshot("preprocessing", 1, None))["live_admission"] == "not_checked"
    for overrides in ({"refiner_model": ""}, {"refiner_model":"qwen3.5:2b"}, {"cascade_enabled":False}):
        config = _config()
        config["preprocessing"].update(overrides)
        assert _prepare(config=config)["error_code"] == "configured_business_pair_unavailable"
    config = _config()
    config["resilience"]["model_fallback_enabled"] = False
    assert _prepare(config=config)["error_code"] == "configured_business_pair_unavailable"
    config = _config()
    config["features"] = {"preprocessing": False}
    assert _prepare(config=config)["error_code"] == "preprocessing_disabled"
    config = _config()
    config["execution_budget"] = {"limits": {"max_output_tokens": 1399}}
    assert _prepare(config=config)["error_code"] == "operator_request_budget_exceeded"
    config["execution_budget"] = {"limits": {"max_input_tokens_per_call": 1}}
    assert _prepare(config=config)["error_code"] == "operator_request_budget_exceeded"
    assert _prepare(max_calls=1)["error_code"] == "invalid_pair_budget"
    assert _prepare(max_output_tokens=2799)["error_code"] == "pair_budget_exceeded"
    assert _prepare(max_input_tokens=1)["error_code"] == "pair_budget_exceeded"


def test_manifest_and_fresh_source_citations_fail_closed():
    source, inventories = _source()
    drift = deepcopy(source)
    drift["cases"][0]["source_files"]["orders.py"] += "\n# changed"
    assert _prepare(drift, inventories)["error_code"] == "source_manifest_mismatch"
    drift = deepcopy(source)
    drift["source_packet_sha256"] = "0" * 64
    assert _prepare(drift, inventories)["error_code"] == "source_manifest_mismatch"
    missing = _prepare(source, {})
    assert missing["error_code"] == "source_evidence_required"
    assert missing["missing_inventory_case_ids"] == ["orders"]
    evidence = deepcopy(inventories)
    evidence["orders"]["evidence"] = []
    result = _prepare(source, evidence)
    assert result["error_code"] == "source_evidence_required" and result["physical_calls"] == 0
    for changes in ({"quote":"invented"}, {"content_digest":"0"*64}, {"start_line":0}, {"path":"foreign.py"}):
        evidence = deepcopy(inventories)
        evidence["orders"]["evidence"][0]["source"].update(changes)
        assert _prepare(source, evidence)["error_code"] == "invalid_canonical_evidence"
    evidence = deepcopy(inventories)
    evidence["orders"]["evidence"][0]["freshness"] = "stale"
    stale = _prepare(source, evidence)
    assert stale["error_code"] == "stale_or_unavailable_evidence" and stale["blocked_case_id"] == "orders"
    evidence = deepcopy(inventories)
    evidence["orders"]["evidence"].append(deepcopy(evidence["orders"]["evidence"][0]))
    assert _prepare(source, evidence)["error_code"] == "invalid_canonical_evidence"


def test_no_partial_group_or_arm_difference_is_planned():
    source, inventories = _source(13)
    assert _prepare(source, inventories)["error_code"] == "identical_complete_input_does_not_fit"
    config = _config()
    config["model_execution"]["background"]["max_prompt_tokens"] = 100
    result = _prepare(config=config)
    assert result["error_code"] in ("identical_complete_input_does_not_fit", "operator_request_budget_exceeded")
    assert result["input_ready"] is False and result["physical_calls"] == 0
    config = _config()
    config["llama_cpp"] = {"models": {"qwen3.5:4b": {"context_length":4096}}}
    result = _prepare(config=config)
    assert result["static_prompt_budgets"][0] > result["static_prompt_budgets"][1]
    assert result["error_code"] == "identical_complete_input_does_not_fit"
    assert result["input_ready"] is False and result["physical_calls"] == 0


def test_generic_live_adapter_still_rejects_business_scope():
    from local_ai_hub.task_qualification import _validated_suite
    try:
        _validated_suite({"schema": "task_qualification_suite.v1", "scope": {"task_kind":"business_synthesis"}}, 2)
    except ValueError as error:
        assert "file-card preprocessing" in str(error)
    else:
        raise AssertionError("generic task qualification must not accept business synthesis")


def _envelope():
    source, evidence = _source()
    return {"manifest": source, "inventories": evidence, "config_snapshot": _config(),
            "mode_snapshot":{"mode":"active","revision":2,"degraded":False},
            "budget":{"max_calls":2,"max_input_tokens":20000,"max_output_tokens":2800,"timeout_seconds":120}}


def _cli(raw, *args):
    import io
    import sys
    from contextlib import redirect_stdout
    from unittest.mock import patch
    from local_ai_hub.business_logic_acceptance import main

    if not isinstance(raw, bytes):
        raw = json.dumps(raw).encode("utf-8")
    out = io.StringIO()
    with patch.object(sys, "argv", ["business_logic_acceptance", *args]), patch.object(
            sys, "stdin", io.TextIOWrapper(io.BytesIO(raw))), redirect_stdout(out):
        try:
            code = main()
        except SystemExit as error:
            code = error.code
    return code, out.getvalue()


def test_explicit_cli_unverified_never_echoes_source_or_grants_capability():
    value = _envelope()
    code, text = _cli(value, "preflight-pair")
    result = json.loads(text)
    assert code == 3 and result["status"] == "unverified"
    assert result["input_ready"] and result["error_code"] == "business_synthesis_live_adapter_unsupported"
    assert result["physical_calls"] == 0 and not result["qualified"] and result["operation_not_started"]
    assert "rule_0" not in text and "orders.py" not in text
    value["inventories"] = {}
    code, text = _cli(value, "preflight-pair")
    result = json.loads(text)
    assert code == 3 and result["missing_inventory_case_ids"] == ["orders"]
    assert result["error_code"] == "source_evidence_required"
    value = _envelope()
    value["inventories"]["orders"]["evidence"][0]["freshness"] = "unavailable"
    code, text = _cli(value, "preflight-pair")
    result = json.loads(text)
    assert code == 3 and result["error_code"] == "stale_or_unavailable_evidence"
    assert result["blocked_case_id"] == "orders"
    value = _envelope()
    value["config_snapshot"]["model_execution"]["background"]["max_prompt_tokens"] = 100
    code, text = _cli(value, "preflight-pair")
    result = json.loads(text)
    assert code == 3 and result["blocked_case_id"] == "orders" and not result["input_ready"]


def test_explicit_cli_rejects_malformed_nonfinite_and_non_stdin_options():
    for raw in (b'{"manifest":{},"manifest":{}}', b'{"budget":NaN}', b'{"budget":1e999}',
                b'{}', b'not-json', b'\xff'):
        code, text = _cli(raw, "preflight-pair")
        result = json.loads(text)
        assert code == 2 and result["status"] == "invalid" and result["physical_calls"] == 0
        assert result["error_code"] == "invalid_preflight_input"
    value = _envelope()
    value["manifest"]["source_manifest_revision"] = "0"*64
    code, text = _cli(value, "preflight-pair")
    assert code == 2 and json.loads(text)["error_code"] == "source_manifest_mismatch"
    value = _envelope()
    for flag in ("--source-root", "--config", "--policy-sha256"):
        code, text = _cli(value, "preflight-pair", flag, "not-read")
        assert code == 2 and json.loads(text)["error_code"] == "invalid_preflight_input"
    value["mode_snapshot"]["degraded"] = 1
    code, text = _cli(value, "preflight-pair")
    assert code == 2 and json.loads(text)["error_code"] == "invalid_preflight_input"


def test_pair_cli_reads_at_most_the_declared_byte_limit():
    from local_ai_hub.business_logic_acceptance import _pair_preflight_input

    class OverLimit(bytes):
        def __len__(self):
            return 32 * 1024 * 1024 + 1

    class Stream:
        def read(self, count):
            assert count == 32 * 1024 * 1024 + 1
            return OverLimit(b"x")

    try:
        _pair_preflight_input(Stream())
    except ValueError as error:
        assert "exceeds bound" in str(error)
    else:
        raise AssertionError("bounded read must reject over limit")


def test_existing_cli_digest_and_help_preserve_default_behavior():
    code, text = _cli({"x":1}, "digest")
    assert code == 0 and json.loads(text) == {"sha256":digest({"x":1})}
    code, text = _cli(b"", "--help")
    assert code == 0 and "preflight-pair" in text and "signature-payloads" in text
