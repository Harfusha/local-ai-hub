"""Ingress and transport tests; synthetic manifests are not model evaluations."""
from __future__ import annotations

from copy import deepcopy
import math

from jsonschema import Draft202012Validator
import pytest

from capability_evidence_support import config, model, perf, receipt, sync_host_result_task_identity
from local_ai_hub.features import FeatureSet
from local_ai_hub.model_capability_matrix import ASSIST_OUTPUT_SCHEMAS, resolve_assist_manifest
from local_ai_hub.operation_contracts import (
    operation_action_guide,
    operation_input_schema,
    operation_metadata,
    operation_parameters_schema,
    operation_tool_input_schema,
    validate_operation_arguments,
    validate_operation_call,
)
from local_ai_hub.request_budget import LIMIT_FIELDS


def manifest():
    other_model = {**model(), "model": "other:3b", "model_digest": "e" * 64}
    other_receipt = {**receipt(), "model": "other:3b", "model_digest": "e" * 64,
                     "receipt_id": "other-reviewed-set", "purpose": "incident_label", "language": "cs",
                     "max_input_tokens": 768, "max_output_tokens": 128, "max_labels": 3}
    extracted = {**receipt(), "receipt_id": "extract-set", "task_kind": "extract",
                 "purpose": "counter_value", "output_schema_id": ASSIST_OUTPUT_SCHEMAS["extract"],
                 "max_fields": 2}
    summarized = {**receipt(), "receipt_id": "summary-set", "task_kind": "summarize",
                  "purpose": "brief_note", "output_schema_id": ASSIST_OUTPUT_SCHEMAS["summarize"],
                  "max_output_tokens": 128}
    qualifications = [receipt(), other_receipt, extracted, summarized]
    host_results = []
    for qualification in qualifications:
        host_result = perf()
        host_result.update(model=qualification["model"], model_digest=qualification["model_digest"])
        sync_host_result_task_identity({"qualifications": [qualification], "host_results": [host_result]})
        host_results.append(host_result)
    return resolve_assist_manifest(config(), installed=[model(), other_model],
                                   qualifications=qualifications, host_results=host_results)


def installed_features():
    return FeatureSet({"hardware": {"profile": "cpu"}, "ollama": {"enabled": True},
                       "models": {"primary": "small:1.5b"},
                       "_execution_manifest": manifest()})


def request():
    return {"action": "assist", "task_kind": "classify", "purpose": "log_level",
            "language": "en", "model": "small:1.5b", "text": "ERROR disk full",
            "labels": ["ERROR", "INFO"], "max_tokens": 128}


@pytest.mark.parametrize("tool,action", [("local_ai_task", "reason"), ("local_ai_repo", "solve")])
def test_budget_schema_matches_ledger_fields_and_does_not_expose_restore_state(tool, action, tmp_path):
    schema = operation_input_schema(tool, action)["properties"]["execution_budget"]
    assert set(schema["properties"]) == LIMIT_FIELDS
    assert schema["additionalProperties"] is False
    value = {field: 2.5 if field == "timeout_seconds" else 0 for field in LIMIT_FIELDS}
    assert Draft202012Validator(schema).is_valid(value)
    assert not Draft202012Validator(schema).is_valid({"budget_id": "caller-owned"})
    args = {"action": action, "root": str(tmp_path), "execution_budget": value, "task": "bounded"} if tool == "local_ai_repo" else {
        "action": action, "execution_budget": value, "problem": "bounded",
    }
    assert validate_operation_arguments(tool, action, args) is None


@pytest.mark.parametrize("value", [None, [], "large", {"max_model_calls": True},
    {"max_input_tokens": -1}, {"max_retries": 1.5}, {"max_model_calls": 10**1000},
    {"timeout_seconds": 0}, {"timeout_seconds": math.inf}, {"timeout_seconds": math.nan},
    {"timeout_seconds": False}, {"limits": {"max_model_calls": 100}}, {"expires_at": 0}])
def test_invalid_or_restored_client_budgets_are_rejected(value):
    error = validate_operation_arguments("local_ai_task", "reason", {
        "action": "reason", "problem": "bounded", "execution_budget": value,
    })
    assert error


@pytest.mark.parametrize("tool,action", [
    ("local_ai_task", action) for action in ("status", "wait", "result", "cancel", "evaluation_report", "candidate_promote", "prompt_eval", "benchmark")
] + [("local_ai_repo", action) for action in ("pipeline", "preprocess_status", "preprocess_cancel", "git_status", "profile", "resolve_imports")])
def test_status_recovery_and_client_pipeline_cannot_mint_new_allowance(tool, action):
    assert "execution_budget" not in operation_input_schema(tool, action)["properties"]
    error = validate_operation_arguments(tool, action, {"action": action, "execution_budget": {}})
    assert error == f"execution_budget is not valid for action='{action}'"
    assert not Draft202012Validator(operation_tool_input_schema(tool)).is_valid({"action": action, "execution_budget": {}})


@pytest.mark.parametrize("compact", [False, True])
def test_assist_schema_and_metadata_use_generic_bounded_contract(compact):
    features = installed_features()
    schema = operation_tool_input_schema("local_ai_task", features, compact=compact)
    Draft202012Validator.check_schema(schema)
    validate = Draft202012Validator(schema).is_valid
    assert validate(request())
    czech = {**request(), "purpose": "incident_label", "language": "cs", "model": "other:3b"}
    assert validate(czech)
    assert validate({key: value for key, value in request().items() if key not in {"language", "model"}})
    assert validate({**request(), "language": "auto"})
    assert validate({**request(), "model": "small:1.5b"})
    assert validate({**request(), "purpose": "log_level"})
    assert validate({**request(), "max_tokens": 129})
    assert validate({**request(), "labels": ["A", "B", "C", "D"]})
    summarize = {**request(), "task_kind": "summarize", "labels": [], "fields": {}}
    assert validate(summarize)
    extract = {"action": "assist", "task_kind": "extract", "purpose": "counter_value", "text": "count 2",
               "fields": {"count": "integer"}, "max_tokens": 128}
    assert validate(extract)
    for changed in (
        {"text": "x" * 8193}, {"language": "not a language"}, {"purpose": "Uppercase"},
        {"max_tokens": 513}, {"labels": ["A", "A"]}, {"labels": ["white space", "ERROR"]},
        {"fields": {"value": "string"}}, {"task_kind": "unsupported"},
    ):
        assert not validate({**czech, **changed}), changed
        assert validate_operation_call("local_ai_task", {**czech, **changed}, features) is not None
    metadata = operation_metadata("local_ai_task", features)["actions"]["assist"]["input_schema"]
    assert metadata == operation_input_schema("local_ai_task", "assist", features)
    assert "anyOf" not in metadata
    assert "x-qualification" not in str(metadata)


def test_assist_wire_validates_rendered_tokens_and_task_specific_structure():
    features = installed_features()
    assert validate_operation_call("local_ai_task", request(), features) is None
    for changed in (
        {"text": "ERROR " * 1500}, {"labels": ["ERROR", "ERROR"]}, {"fields": {"value": "string"}},
        {"labels": ["white space", "ERROR"]}, {"execution_budget": {"max_model_calls": True}},
    ):
        assert validate_operation_call("local_ai_task", {**request(), **changed}, features) is not None
    extract = {"action": "assist", "task_kind": "extract", "purpose": "counter_value", "text": "count 2",
               "fields": {"count": "integer"}, "max_tokens": 128}
    assert validate_operation_call("local_ai_task", extract, features) is None
    too_many_fields = {f"field_{index}": "integer" for index in range(9)}
    for fields in (too_many_fields, {"bad-name": "integer"}, {"a": "object"}):
        assert validate_operation_call("local_ai_task", {**extract, "fields": fields}, features) is not None


def test_assist_generation_projection_is_independent_of_route_manifest():
    features = installed_features()
    before = operation_parameters_schema("local_ai_task", features)
    features.assist_manifest = {"generation_id": "stale", "tasks": {
        kind: {"state": "red", "routes": []}
        for kind in ("classify", "extract", "summarize")
    }}
    features.assist_kinds = ()
    after = operation_parameters_schema("local_ai_task", features)
    assert before == after
    assert Draft202012Validator(after).is_valid(request())
    assert Draft202012Validator(after).is_valid({**request(), "task_kind": "extract", "labels": [],
                                                 "fields": {"count": "integer"}})
    assert Draft202012Validator(after).is_valid({**request(), "task_kind": "summarize", "labels": [], "fields": {}})
    portable = operation_input_schema("local_ai_task", "assist")
    assert portable["properties"]["task_kind"]["enum"] == ["classify", "extract", "summarize"]
    assert "anyOf" not in portable


def test_installed_assist_guide_uses_generic_bounded_example():
    features = installed_features()
    guide = operation_action_guide("local_ai_task", "assist", features)
    assert guide["success"] is True
    assert "anyOf" not in guide["input_schema"]
    assert Draft202012Validator(guide["input_schema"]).is_valid(guide["example"])
    assert validate_operation_call("local_ai_task", guide["example"], features) is None


@pytest.fixture
def transport(monkeypatch, tmp_path):
    from local_ai_hub import mcp_server
    from local_ai_hub.operational_mode import OperationalModeSnapshot
    cfg = {"hardware": {"profile": "high"}, "ollama": {"enabled": True},
           "models": {"primary": "fixture-explicit"},
           "server": {"state_dir": str(tmp_path)}, "_assist_manifest": manifest(),
           "features": {"local_semantic_analysis": True, "local_code_generation": True,
                        "search_summaries": True},
           "async_jobs": {"enabled": True}}
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet(cfg))
    monkeypatch.setattr(mcp_server.FEATURES, "vision", True)
    monkeypatch.setattr(mcp_server, "CFG", cfg)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda *_: OperationalModeSnapshot("active", 0, None))
    monkeypatch.setattr(mcp_server, "_load_task_context", lambda **kw: (kw.get("context", ""), {"success": True}))
    monkeypatch.setattr(mcp_server, "_quality_check_semantic_result", lambda result, **_: result)
    monkeypatch.setattr(mcp_server, "_attach_task_context_receipt", lambda result, *_: result)
    monkeypatch.setattr(mcp_server, "_compact", lambda result, *_, **kw: result)
    monkeypatch.setattr(mcp_server, "_context_pack_projection", lambda result, **_: result)
    calls = []

    def post(path, payload, **kwargs):
        calls.append((path, deepcopy(payload), kwargs))
        return {"success": True, "text": "bounded result", "results": []}

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    return mcp_server, calls, tmp_path


@pytest.mark.parametrize("action,args,endpoint", [
    ("delegate", {"task": "bounded"}, "/api/delegate"),
    ("explore", {"task": "bounded"}, "/api/delegate"),
    ("reason", {"problem": "bounded", "delivery": "auto"}, "/api/reason"),
    ("review", {"code": "x = 1"}, "/api/review"),
    ("second_opinion", {"question": "bounded", "candidate": "yes"}, "/api/second-opinion"),
    ("continue", {"conversation_id": "conversation", "task": "bounded"}, "/api/conversations/continue"),
    ("compress", {"text": "bounded"}, "/api/compress"),
    ("route", {"task": "bounded", "context": "source"}, "/api/route"),
    ("batch", {"tasks": [{"task": "one"}, {"task": "two"}]}, "/api/delegate/batch"),
    ("submit", {"task": "bounded", "job_action": "reason"}, "/api/async-jobs"),
    ("hardware_benchmark", {"model": "small:1.5b", "prompt": "bounded"}, "/api/benchmark/run"),
    ("speculative_draft", {"task": "bounded", "candidate": "a.py"}, "/api/task/speculative_draft"),
    ("vision", {"prompt": "describe", "candidate": "a.png"}, "/api/task/vision"),
    ("transcribe", {"candidate": "a.wav"}, "/api/task/transcribe"),
    ("eval_suite", {"task": "bounded"}, "/api/task/eval_suite"),
    ("eval_drift", {"task": "bounded"}, "/api/task/eval_drift"),
    ("complete_code", {"prompt": "def x():"}, "/api/complete"),
    ("scaffold", {"prompt": "bounded"}, "/api/task/scaffold"),
    ("assist", {key: value for key, value in request().items() if key != "action"}, "/api/assist"),
])
def test_all_cost_task_endpoints_forward_original_budget_once(transport, action, args, endpoint):
    from local_ai_hub.mcp_tools_task import local_ai_task
    _, calls, _ = transport
    limits = {"timeout_seconds": 12.5, "max_model_calls": 1, "max_retries": 0}
    result = local_ai_task(action=action, execution_budget=limits, **args)
    assert result["success"] is True, result
    assert len(calls) == 1
    assert calls[0][0] == endpoint
    assert calls[0][1]["execution_budget"] == limits
    if action in {"batch", "submit"}:
        assert all("execution_budget" not in child for child in calls[0][1].get("tasks", []))


def test_assist_preserves_admission_bytes_in_compact_response(transport, monkeypatch):
    from local_ai_hub.compact import compact_result
    from local_ai_hub.mcp_tools_task import local_ai_task
    server, _, _ = transport
    keys = ("last_admission_vram_budget_bytes", "last_admission_vram_available_bytes",
            "last_admission_vram_required_bytes")
    failure = {"success": False, "error": "admission rejected", **dict(zip(keys, (16, 8, 12)))}
    monkeypatch.setattr(server.CLIENT, "post", lambda *args, **kwargs: failure)
    monkeypatch.setattr(server, "_compact", lambda value, *args, **kwargs:
                        compact_result(value, extra_fields=kwargs.get("extra_fields")))
    result = local_ai_task(**request())
    assert [result.get(key) for key in keys] == [16, 8, 12]


def test_speculative_draft_forwards_explicit_output_limit(transport):
    from local_ai_hub.mcp_tools_task import local_ai_task
    _, calls, _ = transport
    result = local_ai_task(action="speculative_draft", task="bounded", max_tokens=123)
    assert result["success"] is True
    assert calls[0][1]["max_tokens"] == 123


@pytest.mark.parametrize("action,args,endpoint", [
    ("delegate", {"task": "bounded"}, "/api/delegate/repo"),
    ("solve", {"task": "bounded"}, "/api/solve/repo"),
    ("review_diff", {"diff": "bounded"}, "/api/review/diff"),
    ("generate_tests", {"path": "a.py", "query": "function"}, "/api/generate_tests"),
    ("route", {"path": "a.py", "query": "question"}, "/api/route"),
    ("context", {"query": "bounded"}, "/api/context/pack"),
    ("search", {"query": "bounded"}, "/api/search"),
    ("split_changes", {"mode": "semantic"}, "/api/repo/split_changes"),
    ("investigate", {"query": "bounded"}, "/api/repo/investigate"),
])
def test_repo_cost_endpoints_forward_original_budget(transport, action, args, endpoint):
    from local_ai_hub.mcp_tools_repo import local_ai_repo
    _, calls, root = transport
    result = local_ai_repo(action=action, root=str(root), execution_budget={"max_model_calls": 1}, **args)
    assert result["success"] is True, result
    assert calls[0][0] == endpoint
    assert calls[0][1]["execution_budget"] == {"max_model_calls": 1}


def test_supplied_review_diff_does_not_bind_default_workspace(transport):
    from local_ai_hub.mcp_tools_repo import local_ai_repo
    _, calls, _ = transport
    result = local_ai_repo(action="review_diff", diff="diff --git a/a b/a\n+change\n")
    assert result["success"] is True
    assert calls[0][0] == "/api/review/diff" and "root" not in calls[0][1]


def test_supplied_review_diff_with_path_label_does_not_bind_default_workspace(transport):
    from local_ai_hub.mcp_tools_repo import local_ai_repo
    _, calls, root = transport
    result = local_ai_repo(action="review_diff", diff="diff --git a/a b/a\n+change\n", path="a")
    assert result["success"] is True
    assert calls[0][0] == "/api/review/diff"
    assert calls[0][1]["path"] == "a" and "root" not in calls[0][1]
    local_ai_repo(action="review_diff", root=str(root), diff="diff --git a/a b/a\n+change\n", path="a")
    assert calls[1][1]["root"] == str(root)


def test_deterministic_review_diff_does_not_queue_model_work(transport):
    from local_ai_hub.mcp_tools_repo import local_ai_repo
    _, calls, root = transport
    result = local_ai_repo(action="review_diff", root=str(root), mode="ast")
    assert result["success"] is True
    assert calls[0][1]["delivery"] == "sync"
    assert "latency_budget_ms" not in calls[0][1]


def test_business_logic_overview_query_uses_wide_default_but_keeps_explicit_limit(transport, monkeypatch):
    from local_ai_hub.mcp_tools_repo import local_ai_repo

    server, calls, root = transport

    def post(path, payload, **kwargs):
        calls.append((path, deepcopy(payload), kwargs))
        return {"success": True, "query_mode": "business_logic_overview",
                "answer_status": "declarations_only", "records": [], "complete": True,
                "truncated": False,
                "business_logic_draft": {"status": "generated_draft", "epistemic_class": "llm_draft"}}

    monkeypatch.setattr(server.CLIENT, "post", post)
    result = local_ai_repo(action="knowledge_query", root=str(root), query="business logic")
    assert result["success"] is True
    assert result["query_mode"] == "business_logic_overview"
    assert result["answer_status"] == "declarations_only"
    assert result["business_logic_draft"]["epistemic_class"] == "llm_draft"
    assert calls[-1][0] == "/api/repo/knowledge/query"
    assert calls[-1][1]["limit"] == 8

    result = local_ai_repo(action="knowledge_query", root=str(root), query="business logic", limit=2)
    assert result["success"] is True
    assert calls[-1][1]["limit"] == 2


def test_scenario_link_query_preserves_complete_source_pairs(transport, monkeypatch):
    from local_ai_hub.mcp_tools_repo import local_ai_repo

    server, _calls, root = transport
    links = [{"scenario_step": {"path": "shipping.feature", "line": 3},
              "definition": {"path": "steps.py", "line": 2, "quote": "then('ship')"},
              "runtime_verified": False} for _ in range(8)]
    monkeypatch.setattr(server.CLIENT, "post", lambda *_a, **_kw: {
        "success": True, "query_mode": "business_logic_overview", "records": [],
        "business_logic_source_page": {"page": 0, "scenario_links": {"links": links}},
    })
    result = local_ai_repo(action="knowledge_query", root=str(root), query="business logic source page 0")
    assert result["business_logic_source_page"]["scenario_links"]["links"] == links


def test_knowledge_history_survives_mcp_compact_projection(transport, monkeypatch):
    from local_ai_hub.mcp_tools_repo import local_ai_repo

    server, calls, root = transport
    history = {"status": "available", "head": "a" * 40, "working_tree_changed": True,
               "commits": [{"commit": "b" * 40, "committed_at": 1700000000}], "truncated": False,
               "record_changes": {"status": "available", "changes": [
                   {"commit": "b" * 40, "status": "compared", "values": {"statement": {"before": "A", "after": "B"}}}
               ]}}

    def post(path, payload, **kwargs):
        calls.append((path, deepcopy(payload), kwargs))
        return {"success": True, "query_mode": "record_history", "answer_status": "declarations_only",
                "records": [], "complete": True, "record_history": history}

    monkeypatch.setattr(server.CLIENT, "post", post)
    result = local_ai_repo(action="knowledge_query", root=str(root),
                           query="history: business_rule/order-paid", response_profile="compact")
    assert result["success"] is True
    assert result["record_history"] == history
    assert calls[-1][1]["query"] == "history: business_rule/order-paid"


def test_grounded_answer_survives_mcp_compact_projection(transport, monkeypatch):
    from local_ai_hub.mcp_tools_repo import local_ai_repo

    server, calls, root = transport
    answer = {"mode": "extractive_declarations", "runtime_verified": False,
              "statements": [{"id": "paid", "sources": [{"path": "order.py", "start_line": 1, "end_line": 2}]}]}

    def post(path, payload, **kwargs):
        calls.append((path, deepcopy(payload), kwargs))
        return {"success": True, "query_mode": "business_logic_overview", "records": [],
                "complete": True, "grounded_answer": answer}

    monkeypatch.setattr(server.CLIENT, "post", post)
    result = local_ai_repo(action="knowledge_query", root=str(root), query="business logic",
                           response_profile="compact")
    assert result["grounded_answer"] == answer
    assert calls[-1][1]["query"] == "business logic"


def test_knowledge_graph_survives_mcp_compact_projection(transport, monkeypatch):
    from local_ai_hub.mcp_tools_repo import local_ai_repo

    server, calls, root = transport
    graph = {"root_found": True, "nodes": [{"kind": "business_rule", "id": "order-paid", "depth": 0}],
             "edges": [{"type": "depends_on", "source": {"kind": "business_rule", "id": "order-paid"},
                        "target": {"kind": "business_rule", "id": f"rule-{i}"},
                        "target_status": "unpinned"} for i in range(128)], "truncated": False}

    def post(path, payload, **kwargs):
        calls.append((path, deepcopy(payload), kwargs))
        return {"success": True, "query_mode": "record_graph", "records": [], "complete": True, "graph": graph}

    monkeypatch.setattr(server.CLIENT, "post", post)
    result = local_ai_repo(action="knowledge_query", root=str(root),
                           query="graph: business_rule/order-paid", response_profile="compact")
    assert result["graph"] == graph
    assert calls[-1][1]["query"] == "graph: business_rule/order-paid"


def test_named_evidence_gap_schema_is_closed_and_solve_only():
    schema = operation_input_schema("local_ai_repo", "solve")["properties"]["evidence_gaps"]
    valid = [{"name": "missing guard", "path": "src/main.py", "start_line": 2,
              "end_line": 8, "expected_file_sha256": "a" * 64}]
    assert Draft202012Validator(schema).is_valid(valid)
    assert schema["maxItems"] == 8 and schema["items"]["additionalProperties"] is False
    assert "evidence_gaps" not in operation_input_schema("local_ai_repo", "context")["properties"]
    for path in ("../private", "/tmp/private", "C:\\private", "src/*", "src//main.py", "src/../main.py"):
        assert not Draft202012Validator(schema).is_valid([{**valid[0], "path": path}])
    assert not Draft202012Validator(schema).is_valid([{**valid[0], "expected_file_sha256": "\n"}])


@pytest.mark.parametrize("gaps", [
    [], [{"name": "gap", "path": "a.py"}] * 9,
    [{"name": "gap", "path": "a.py", "start_line": True}],
    [{"name": "gap", "path": "a.py", "start_line": 2, "end_line": 1}],
    [{"name": "gap", "path": "a.py", "start_line": 1, "end_line": 201}],
    [{"name": "gap", "path": "../a.py"}],
    [{"name": "gap", "path": "a.py", "broad_search": True}],
    [{"name": "gap", "path": "a.py", "expected_file_sha256": "wrong"}],
    [{"name": "gap", "path": "a.py"}, {"name": "gap", "path": "b.py"}],
])
def test_invalid_named_gaps_reject_before_http(transport, gaps):
    from local_ai_hub.mcp_tools_repo import local_ai_repo
    _, calls, root = transport
    result = local_ai_repo(action="solve", root=str(root), task="bounded", evidence_gaps=gaps)
    assert result["success"] is False and result["status_code"] == 400
    assert calls == []


def test_named_gaps_forward_without_client_reads_or_extra_requests(transport):
    from local_ai_hub.mcp_tools_repo import local_ai_repo
    _, calls, root = transport
    gaps = [{"name": "missing guard", "path": "not-read-by-mcp.py", "start_line": 3,
             "end_line": 12, "expected_file_sha256": "b" * 64}]
    result = local_ai_repo(action="solve", root=str(root), task="bounded", evidence_gaps=gaps,
                           execution_budget={"max_model_calls": 0})
    assert result["success"] is True
    assert len(calls) == 1 and calls[0][0] == "/api/solve/repo"
    assert calls[0][1]["evidence_gaps"] == gaps
    assert calls[0][1]["execution_budget"] == {"max_model_calls": 0}


def test_named_gaps_rejected_on_context_in_public_and_internal_entrypoints(transport):
    from local_ai_hub.mcp_tools_repo import _local_ai_repo_impl, local_ai_repo
    _, calls, root = transport
    for entry in (local_ai_repo, _local_ai_repo_impl):
        result = entry(action="context", root=str(root), query="bounded",
                       evidence_gaps=[{"name": "gap", "path": "a.py"}])
        assert result["success"] is False and "only valid" in result["error"]
    assert calls == []


def test_client_composites_fail_before_dispatch_instead_of_duplicating_allowance(transport):
    from local_ai_hub.mcp_tools_repo import local_ai_repo
    _, calls, root = transport
    for args in ({"action": "pipeline", "steps": [{"action": "delegate", "task": "bounded"}]},
                 {"action": "search", "query": "bounded", "summarize_results": True}):
        result = local_ai_repo(root=str(root), execution_budget={"max_model_calls": 1}, **args)
        assert result["success"] is False
        assert "execution_budget" in result["error"]
    assert calls == []


def test_direct_status_and_invalid_budget_reject_before_transport(transport):
    from local_ai_hub.mcp_tools_task import local_ai_task
    _, calls, _ = transport
    for args in ({"action": "status", "job_id": "existing", "execution_budget": {}},
                 {"action": "reason", "problem": "bounded", "execution_budget": {"max_model_calls": True}}):
        assert local_ai_task(**args)["success"] is False
    assert calls == []
