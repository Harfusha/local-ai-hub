from __future__ import annotations

import asyncio
import json
from unittest.mock import patch
import pytest

from local_ai_hub import mcp_server
import mcp.types as t
from local_ai_hub.mcp_wire import _current_opencode_client_instance_id, opencode_client_instance_id_from_meta
from local_ai_hub.task_memory_wire import task_memory_projection


def test_task_memory_projection_preserves_checkpoint_revision() -> None:
    result = task_memory_projection({"success": True, "task": {
        "task_id": "task-wire-revision", "checkpoint_revision": "a" * 64,
        "checkpoint": {
            "phase": "verify", "next_action": "verify", "affected_paths": [],
            "evidence_ids": [], "blockers": [], "state_data": {
                "memory_context": {
                    "schema_version": 2, "context": {}, "items": [],
                    "warnings": [], "estimated_tokens": 0,
                },
            },
        },
    }})

    assert result["task"]["checkpoint_revision"] == "a" * 64


def test_opencode_process_identity_is_accepted_only_from_bounded_mcp_metadata() -> None:
    instance_id = "0123456789abcdef0123456789abcdef"

    assert opencode_client_instance_id_from_meta({"ai.opencode/clientInstanceID": instance_id}) == instance_id
    assert opencode_client_instance_id_from_meta({"ai.opencode/clientInstanceID": "A" * 32}) == ""
    assert opencode_client_instance_id_from_meta({"ai.opencode/clientInstanceID": "0" * 33}) == ""
    assert opencode_client_instance_id_from_meta(None) == ""


def test_native_opencode_session_uses_stable_process_identity_only_when_instance_metadata_is_absent() -> None:
    from types import SimpleNamespace
    from mcp.server.lowlevel.server import request_ctx

    token = request_ctx.set(SimpleNamespace(meta={"ai.opencode/sessionID": "ses_123"}))
    try:
        instance_id = _current_opencode_client_instance_id()
        assert _current_opencode_client_instance_id() == instance_id
    finally:
        request_ctx.reset(token)

    assert len(instance_id) == 32
    assert all(char in "0123456789abcdef" for char in instance_id)

    token = request_ctx.set(SimpleNamespace(meta={
        "ai.opencode/sessionID": "ses_123",
        "ai.opencode/clientInstanceID": "malformed",
    }))
    try:
        assert _current_opencode_client_instance_id() == ""
    finally:
        request_ctx.reset(token)


def test_tools_list_wire_exposes_action_scoped_repo_steps() -> None:
    request = t.ListToolsRequest(method="tools/list")
    result = asyncio.run(
        mcp_server.mcp._mcp_server.request_handlers[t.ListToolsRequest](request)
    )

    tool = next(item for item in result.root.tools if item.name == "local_ai_repo")
    schema = tool.inputSchema
    pipeline_rule = next(
        constraint for constraint in schema.get("then", {}).get("allOf", [])
        if "steps" in constraint.get("then", {}).get("required", ())
        and ("pipeline" in constraint.get("if", {}).get("properties", {}).get("action", {}).get("enum", ())
             or constraint.get("if", {}).get("properties", {}).get("action", {}).get("const") == "pipeline")
    )
    assert "steps" in pipeline_rule.get("then", {}).get("required", [])
    steps = schema["properties"]["steps"]
    assert steps["minItems"] == 1
    assert "Valid only for actions: pipeline." in steps["description"]
    assert "pipeline" not in steps["items"]["properties"]["action"]["enum"]
    from local_ai_hub.operation_contracts import validate_operation_arguments

    assert "steps" in (validate_operation_arguments("local_ai_repo", "pipeline", {
        "action": "pipeline", "root": "C:/repo",
    }) or "")
    assert validate_operation_arguments("local_ai_repo", "search", {
        "action": "search", "root": "C:/repo", "query": "x", "steps": [],
    }) == (
        "steps is not valid for action='search' "
        "(omit steps for action='search'; valid only for: pipeline)"
    )


def test_running_tools_list_refreshes_task_schema_when_capability_generation_changes(monkeypatch) -> None:
    from types import SimpleNamespace

    from local_ai_hub import mcp_server

    from copy import copy

    initial_features = copy(mcp_server.FEATURES)
    initial_features.assist_manifest = {"generation_id": "generation-old"}
    initial_features.assist_kinds = ()
    refreshed_features = copy(initial_features)
    refreshed_features.assist_manifest = {"generation_id": "generation-new"}
    refreshed_features.assist_kinds = ("classify",)
    tool = mcp_server._ALL_REGISTERED_TOOLS["local_ai_task"]
    repo_tool = mcp_server._ALL_REGISTERED_TOOLS["local_ai_repo"]
    previous_features = mcp_server.FEATURES
    previous_parameters = tool.parameters
    previous_description = tool.description
    previous_repo_parameters = repo_tool.parameters
    previous_repo_description = repo_tool.description
    metadata = tool.fn_metadata
    previous_output_schema = getattr(metadata, "output_schema", None)
    repo_metadata = repo_tool.fn_metadata
    previous_repo_output_schema = getattr(repo_metadata, "output_schema", None)
    list_handler = mcp_server.mcp._mcp_server.request_handlers[t.ListToolsRequest]

    monkeypatch.setattr(mcp_server, "FEATURES", initial_features)
    monkeypatch.setattr(mcp_server, "_STATIC_SURFACE_RECEIPT", None)
    manager = mcp_server.mcp._tool_manager
    monkeypatch.setattr(manager, "_tools", dict(manager._tools))
    for registered in mcp_server._ALL_REGISTERED_TOOLS.values():
        monkeypatch.setattr(registered, "parameters", registered.parameters)
        monkeypatch.setattr(registered, "description", registered.description)
        if hasattr(registered.fn_metadata, "output_schema"):
            monkeypatch.setattr(registered.fn_metadata, "output_schema", registered.fn_metadata.output_schema)
    class FeatureSnapshot:
        def __new__(cls, cfg):
            return refreshed_features

        @classmethod
        def from_config(cls, cfg, **kwargs):
            return refreshed_features

    monkeypatch.setattr(mcp_server, "FeatureSet", FeatureSnapshot)
    monkeypatch.setattr(mcp_server, "operation_actions", lambda name, features=None: ["assist"])
    monkeypatch.setattr(
        mcp_server, "_live_input_schema",
        lambda name, features: {
            "type": "object", "properties": {"action": {"enum": list(features.assist_kinds)}},
        },
    )
    monkeypatch.setattr(mcp_server, "operation_tool_output_schema", lambda name, features: {})
    monkeypatch.setitem(mcp_server._all_desc_map, "local_ai_task", lambda: "Current capability evidence")
    monkeypatch.setitem(mcp_server._all_desc_map, "local_ai_repo", lambda: "Current repository capabilities")
    monkeypatch.setattr(mcp_server, "_project_repo_batch_schema", lambda *_args: None)

    try:
        mcp_server._refresh_assist_capability_projection()
        response = asyncio.run(list_handler(t.ListToolsRequest(method="tools/list")))
        listed = next(item for item in response.root.tools if item.name == "local_ai_task")
        assert listed.inputSchema["properties"]["action"]["enum"] == ["classify"]
        assert listed.description == "Current capability evidence"
        assert mcp_server.FEATURES is refreshed_features
    finally:
        mcp_server.FEATURES = previous_features
        tool.parameters = previous_parameters
        tool.description = previous_description
        repo_tool.parameters = previous_repo_parameters
        repo_tool.description = previous_repo_description
        if hasattr(metadata, "output_schema"):
            metadata.output_schema = previous_output_schema
        if hasattr(repo_metadata, "output_schema"):
            repo_metadata.output_schema = previous_repo_output_schema


def test_measurement_ranking_refreshes_features_without_republishing_schema(monkeypatch) -> None:
    from local_ai_hub import config as config_module, mcp_server

    base_config = dict(mcp_server.CFG)
    base_config.pop("_assist_evidence_path", None)

    def feature_snapshot(p95_total_ms: int):
        return mcp_server.FeatureSet.from_config(
            {
                **base_config,
                "_assist_manifest": {
                    "generation_id": "stable",
                    "tasks": {"classify": {"routes": [{"p95_total_ms": p95_total_ms}]}},
                },
            }
        )

    old = feature_snapshot(1800)
    fresh = feature_snapshot(1700)
    monkeypatch.setattr(mcp_server, "FEATURES", old)
    monkeypatch.setattr(config_module, "refresh_mcp_host_snapshot", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(mcp_server.FeatureSet, "from_config", classmethod(lambda _cls, _cfg, **kwargs: fresh))

    assert mcp_server._refresh_assist_capability_projection() is False
    assert mcp_server.FEATURES is fresh


def test_status_does_not_refresh_historical_evaluations(monkeypatch) -> None:
    def unexpected_refresh(*args, **kwargs):
        raise AssertionError("brief status must not refresh evaluation evidence")

    monkeypatch.setattr(mcp_server, "_refresh_assist_capability_projection", unexpected_refresh)
    response = asyncio.run(mcp_server._compact_mcp_call_tool("local_ai_status", {"detail": "invalid"}))
    assert response[1]["success"] is False


def test_real_feature_set_keeps_assist_schema_and_dispatch_independent_of_qualification(monkeypatch, tmp_path) -> None:
    import json

    from capability_evidence_support import config as qualified_config, evidence as qualified_evidence
    from local_ai_hub.model_capability_matrix import host_fingerprint

    evidence_path = tmp_path / "model-capability-evidence.json"
    cfg = {**qualified_config(models={"fast_code": "small:1.5b"}), "server": {"state_dir": str(tmp_path)},
           "_assist_evidence_path": str(evidence_path)}

    def write_green_evidence() -> None:
        snapshot = qualified_evidence()
        receipt = {
            **snapshot["qualifications"][0], "output_schema_id": "bounded_assist.classify.v1",
            "prompt_contract_id": "bounded_assist.prompt.v1", "valid_until": "2099-01-01T00:00:00Z",
        }
        measurement = {
            **snapshot["host_results"][0], "backend_ready": True, "task_kind": "classify",
            "purpose": "log_level", "language": "en", "output_schema_id": "bounded_assist.classify.v1",
            "prompt_contract_id": "bounded_assist.prompt.v1", "qualification_receipt_id": receipt["receipt_id"],
            "valid_until": "2099-01-01T00:00:00Z",
            "host_fingerprint": host_fingerprint(qualified_config()["_hardware"]),
        }
        snapshot["qualifications"] = [receipt]
        snapshot["host_results"] = [measurement]
        evidence_path.write_text(json.dumps(snapshot), encoding="utf-8")

    initial = mcp_server.FeatureSet.from_config(cfg)
    assert initial.assist_kinds == ("classify", "extract", "summarize")
    monkeypatch.setattr(mcp_server, "CFG", cfg)
    monkeypatch.setattr(mcp_server, "FEATURES", initial)

    tool = mcp_server._ALL_REGISTERED_TOOLS["local_ai_task"]
    previous_parameters = tool.parameters
    previous_description = tool.description
    metadata = tool.fn_metadata
    previous_output_schema = getattr(metadata, "output_schema", None)
    list_handler = mcp_server.mcp._mcp_server.request_handlers[t.ListToolsRequest]
    try:
        write_green_evidence()
        green_response = asyncio.run(list_handler(t.ListToolsRequest(method="tools/list")))
        green_tool = next(item for item in green_response.root.tools if item.name == "local_ai_task")
        assert "assist" in green_tool.inputSchema["properties"]["action"]["enum"]
        assert green_tool.inputSchema["properties"]["task_kind"]["enum"] == ["classify", "extract", "summarize"]
        assert mcp_server.FEATURES.assist_kinds == ("classify", "extract", "summarize")

        evidence_path.write_text(json.dumps({
            "schema_version": 1, "installed": [], "qualifications": [], "host_results": [],
        }), encoding="utf-8")
        grey_response = asyncio.run(list_handler(t.ListToolsRequest(method="tools/list")))
        grey_tool = next(item for item in grey_response.root.tools if item.name == "local_ai_task")
        assert "assist" in grey_tool.inputSchema["properties"]["action"]["enum"]
        assert grey_tool.inputSchema == green_tool.inputSchema
        assert mcp_server.FEATURES.assist_kinds == ("classify", "extract", "summarize")

        assist_result = {
            "success": True, "complete": True, "task_kind": "classify", "purpose": "log_level",
            "language": "en", "result": {"label": "warning", "spans": ["warning"]},
            "model": "qwen2.5-coder:3b", "advisory_only": True, "executed_tools": False,
        }
        with patch("local_ai_hub.mcp_server.CLIENT.post", return_value=assist_result) as post:
            call = asyncio.run(mcp_server._compact_mcp_call_tool("local_ai_task", {
                "action": "assist", "task_kind": "classify", "purpose": "log_level",
                "language": "en", "text": "warning", "labels": ["warning", "error"],
                "response_profile": "minimal", "max_response_tokens": 700,
            }))
        assert call[1]["success"] is True, call[1]
        assert call[1].get("complete") is True, call[1]
        assert call[1]["result"] == assist_result["result"], call[1]
        assert any(call.args[0] == "/api/assist" for call in post.call_args_list)
    finally:
        tool.parameters = previous_parameters
        tool.description = previous_description
        if hasattr(metadata, "output_schema"):
            metadata.output_schema = previous_output_schema

def test_context_compile_minimum_wire_budget_keeps_recovery_instruction() -> None:
    import json

    from local_ai_hub.token_accounting import json_tokens

    content, structured = mcp_server._mcp_budget_payload(
        "local_ai_coord",
        {"action": "context_compile", "max_response_tokens": 128, "response_profile": "minimal",
         "extra_fields": ["response_budget"]},
        {"success": False, "error": "max_response_tokens too small",
         "next_action": "request_larger_response_budget",
         "response_budget": {"requested_tokens": 128, "returned_tokens": 0, "rejected": True}},
    )
    value = structured if structured is not None else json.loads(content[0].text)
    assert value["success"] is False
    assert value["next_action"] == "request_larger_response_budget"
    assert "response_budget" not in value
    wire = {"content": [item.model_dump(mode="json", exclude_none=True) for item in content], "isError": False}
    wire["structuredContent"] = value
    assert json_tokens(wire) <= 128


@pytest.mark.parametrize("profile", ["compact", "debug"])
def test_hardware_benchmark_wire_budget_preserves_measured_metrics(profile, mcp_diagnostics_enabled) -> None:
    from local_ai_hub.token_accounting import json_tokens

    arguments = {
        "action": "hardware_benchmark", "model": "qwen3.5:4b-nvfp4",
        "prompt": "measure", "max_tokens": 8, "context_tokens": 16384,
        "max_response_tokens": 512, "response_profile": profile,
        "extra_fields": ["response_budget"],
    }
    response = {
        "success": True, "model": "qwen3.5:4b-nvfp4", "tokens_per_second": 100.2,
        "requested_context_tokens": 16384, "prefill_tokens_per_second": 32768.0,
        "peak_vram_bytes": 987654, "verbose_debug_detail": "x" * 8000,
    }
    contents, value = mcp_server._mcp_budget_payload("local_ai_task", arguments, response)
    wire = {
        "content": [item.model_dump(mode="json", exclude_none=True) for item in contents],
        "structuredContent": value, "isError": False,
    }

    assert value["tokens_per_second"] == 100.2
    assert value["requested_context_tokens"] == 16384
    assert value["prefill_tokens_per_second"] == 32768.0
    assert value["peak_vram_bytes"] == 987654
    assert "verbose_debug_detail" not in value
    assert json_tokens(wire) <= 512
    assert json.loads(contents[0].text) == value
    if profile == "debug":
        assert value["response_budget"]["returned_tokens"] == json_tokens(wire)
    else:
        assert "response_budget" not in value


def test_live_mcp_call_handler_measures_the_emitted_128_token_wire() -> None:
    import json

    from local_ai_hub.token_accounting import json_tokens

    request = t.CallToolRequest(
        method="tools/call",
        params=t.CallToolRequestParams(
            name="local_ai_status",
            arguments={"detail": "invalid", "max_response_tokens": 128,
                       "response_profile": "minimal", "extra_fields": ["response_budget"]},
        ),
    )
    result = asyncio.run(mcp_server.mcp._mcp_server.request_handlers[t.CallToolRequest](request))
    wire = result.root.model_dump(mode="json", exclude_none=True)
    value = wire["structuredContent"]

    assert value["success"] is False
    assert "response_budget" not in value
    assert json_tokens(wire) <= 128
    # Text can be a smaller error companion; the complete machine-readable
    # outcome remains in structuredContent and contributes to the same budget.
    text_value = json.loads(wire["content"][0]["text"])
    assert all(value.get(key) == item for key, item in text_value.items())
    assert value["terminal"] is True and value["retryable"] is False

def test_context_compile_lost_artifact_pointer_returns_exact_recovery(monkeypatch) -> None:
    import json

    from local_ai_hub.token_accounting import json_tokens

    pointer = "artifact-" + "a" * 64
    rejected = {"success": False, "error": "max_response_tokens too small"}
    monkeypatch.setattr(mcp_server, "_build_mcp_budget_payload",
                        lambda *args: ([t.TextContent(type="text", text=json.dumps(rejected))], rejected))
    content, structured = mcp_server._mcp_budget_payload(
        "local_ai_coord",
        {"action": "context_compile", "max_response_tokens": 1024, "response_profile": "compact",
         "extra_fields": ["response_budget"]},
        {"success": False, "task_context_artifact_id": pointer, "next_action": "read_task_context_artifact"},
    )
    value = structured if structured is not None else json.loads(content[0].text)
    assert value["success"] is False and value["complete"] is False
    assert value["task_context_artifact_id"] == pointer
    assert value["next_action"] == "read_task_context_artifact"
    assert "response_budget" not in value
    wire = {"content": [item.model_dump(mode="json", exclude_none=True) for item in content], "isError": False}
    wire["structuredContent"] = value
    assert json_tokens(wire) <= 1024


def test_catalog_change_notifies_without_loading_evidence(monkeypatch) -> None:
    from types import SimpleNamespace
    from mcp import types as t
    from mcp.server.lowlevel.server import request_ctx

    calls = []

    class Session:
        async def send_tool_list_changed(self):
            calls.append("changed")

    def refresh(*, refresh_evidence):
        assert refresh_evidence is False
        return True

    monkeypatch.setattr(mcp_server, "_refresh_assist_capability_projection", refresh)
    token = request_ctx.set(SimpleNamespace(session=Session(), meta={}))
    try:
        handler = mcp_server.mcp._mcp_server.request_handlers[t.ListToolsRequest]
        asyncio.run(handler(t.ListToolsRequest(method="tools/list")))
    finally:
        request_ctx.reset(token)
    assert calls == ["changed"]
