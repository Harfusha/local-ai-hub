from __future__ import annotations

import asyncio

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
        if constraint.get("if", {}).get("properties", {}).get("action", {}).get("const") == "pipeline"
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
    }) == "steps is not valid for action='search'"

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
    assert value["response_budget"]["rejected"] is True
    wire = {"content": [item.model_dump(mode="json", exclude_none=True) for item in content], "isError": False}
    wire["structuredContent"] = value
    assert value["response_budget"]["returned_tokens"] == json_tokens(wire)
    assert json_tokens(wire) <= 128


def test_hardware_benchmark_wire_budget_preserves_measured_metrics() -> None:
    from local_ai_hub.token_accounting import json_tokens

    arguments = {
        "action": "hardware_benchmark", "model": "qwen3.5:4b-nvfp4",
        "prompt": "measure", "max_tokens": 8, "context_tokens": 16384,
        "max_response_tokens": 512, "response_profile": "compact",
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
    assert value["response_budget"]["returned_tokens"] == json_tokens(wire)
    assert json_tokens(wire) <= 512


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
    assert value["response_budget"]["requested_tokens"] == 128
    assert value["response_budget"]["returned_tokens"] == json_tokens(wire)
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
    wire = {"content": [item.model_dump(mode="json", exclude_none=True) for item in content], "isError": False}
    wire["structuredContent"] = value
    assert value["response_budget"]["returned_tokens"] == json_tokens(wire)
    assert json_tokens(wire) <= 1024
