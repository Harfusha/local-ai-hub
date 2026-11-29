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
    assert "steps" not in pipeline_rule.get("then", {}).get("not", {}).get("anyOf", [])
    search_rule = next(
        constraint for constraint in schema.get("then", {}).get("allOf", [])
        if constraint.get("if", {}).get("properties", {}).get("action", {}).get("const") == "search"
    )
    assert {"required": ["steps"]} in search_rule.get("then", {}).get("not", {}).get("anyOf", [])
