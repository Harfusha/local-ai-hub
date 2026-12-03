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


def test_running_tools_list_refreshes_task_schema_when_capability_generation_changes(monkeypatch) -> None:
    from types import SimpleNamespace

    from local_ai_hub import mcp_server

    initial_features = SimpleNamespace(assist_manifest={"generation_id": "generation-old"}, assist_kinds=())
    refreshed_features = SimpleNamespace(
        assist_manifest={"generation_id": "generation-new"}, assist_kinds=("classify",),
    )
    tool = mcp_server._ALL_REGISTERED_TOOLS["local_ai_task"]
    previous_features = mcp_server.FEATURES
    previous_parameters = tool.parameters
    previous_description = tool.description
    metadata = tool.fn_metadata
    previous_output_schema = getattr(metadata, "output_schema", None)
    list_handler = mcp_server.mcp._mcp_server.request_handlers[t.ListToolsRequest]
    projected_compact = []
    expected_compact = mcp_server._client_adapter.capabilities.compact_mcp_schemas

    monkeypatch.setattr(mcp_server, "FEATURES", initial_features)
    monkeypatch.setattr(mcp_server.FeatureSet, "from_config", classmethod(lambda cls, cfg: refreshed_features))
    monkeypatch.setattr(mcp_server, "operation_actions", lambda name, features: ["assist"])
    monkeypatch.setattr(
        mcp_server, "operation_tool_input_schema",
        lambda name, features, compact=False: {
            "type": "object", "properties": {"action": {"enum": list(features.assist_kinds)}},
        },
    )
    monkeypatch.setattr(mcp_server, "operation_tool_output_schema", lambda name, features: {})
    monkeypatch.setattr(mcp_server, "_desc_task", lambda: "Current capability evidence")
    monkeypatch.setattr(mcp_server, "_desc_repo", lambda: "Current repository capabilities")
    monkeypatch.setattr(
        mcp_server, "_project_repo_batch_schema",
        lambda *_args, compact=False: projected_compact.append(compact),
    )

    try:
        response = asyncio.run(list_handler(t.ListToolsRequest(method="tools/list")))
        listed = next(item for item in response.root.tools if item.name == "local_ai_task")
        assert listed.inputSchema["properties"]["action"]["enum"] == ["classify"]
        assert listed.description == "Current capability evidence"
        assert mcp_server.FEATURES is refreshed_features
        assert projected_compact == [expected_compact]
    finally:
        mcp_server.FEATURES = previous_features
        tool.parameters = previous_parameters
        tool.description = previous_description
        if hasattr(metadata, "output_schema"):
            metadata.output_schema = previous_output_schema


def test_capability_route_metrics_refresh_without_schema_generation_change(monkeypatch) -> None:
    from types import SimpleNamespace

    from local_ai_hub import config as config_module, mcp_server

    old = SimpleNamespace(assist_manifest={
        "generation_id": "stable", "tasks": {"classify": {"routes": [{"p95_total_ms": 1800}]}},
    })
    fresh = SimpleNamespace(
        assist_manifest={
            "generation_id": "stable", "tasks": {"classify": {"routes": [{"p95_total_ms": 1700}]}},
        },
        local_code_generation_opt_in=False,
    )
    monkeypatch.setattr(mcp_server, "FEATURES", old)
    monkeypatch.setattr(config_module, "refresh_mcp_host_snapshot", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        mcp_server.FeatureSet, "from_config", classmethod(lambda _cls, _cfg: fresh),
    )

    assert mcp_server._refresh_assist_capability_projection() is False
    assert mcp_server.FEATURES is fresh


def test_running_tools_call_refreshes_capabilities_before_action_validation(monkeypatch) -> None:
    refreshes = []
    monkeypatch.setattr(mcp_server, "_refresh_assist_capability_projection", lambda: refreshes.append(True))

    response = asyncio.run(mcp_server._compact_mcp_call_tool("local_ai_task", {"action": "invalid-action"}))

    assert refreshes == [True]
    assert response[1]["success"] is False
    assert response[1]["terminal"] is True


def test_server_advertises_and_sends_tools_list_changed_on_runtime_refresh(monkeypatch) -> None:
    from types import SimpleNamespace

    from mcp.server.lowlevel.server import request_ctx

    options = mcp_server.mcp._mcp_server.create_initialization_options()
    assert options.capabilities.tools.listChanged is True

    notifications = []

    class Session:
        async def send_tool_list_changed(self):
            notifications.append("notifications/tools/list_changed")

    monkeypatch.setattr(mcp_server, "_refresh_assist_capability_projection", lambda: True)
    token = request_ctx.set(SimpleNamespace(session=Session(), meta={}))
    try:
        asyncio.run(mcp_server._compact_mcp_call_tool("local_ai_task", {"action": "invalid-action"}))
    finally:
        request_ctx.reset(token)

    assert notifications == ["notifications/tools/list_changed"]


def test_real_feature_set_keeps_classify_grey_until_serving_can_pin_digest(monkeypatch, tmp_path) -> None:
    import json

    import local_ai_hub.model_capability_matrix as matrix
    from local_ai_hub.model_capability_matrix import host_fingerprint

    monkeypatch.setattr(matrix, "host_instance_fingerprint", lambda: "a" * 64)

    host = {
        "platform": "Windows", "os": "windows", "arch": "amd64",
        "cpu": {"name": "Test CPU", "logical_cores": 8},
        "ram": {"total_gb": 16}, "gpus": [], "npus": [],
    }
    model = {
        "model": "small:1.5b", "model_digest": "a" * 64, "provider": "ollama",
        "quantization": "Q4_K_M", "installed": True, "backend_ready": True,
        "max_context_tokens": 4096,
    }
    receipt = {
        "model": "small:1.5b", "model_digest": "a" * 64, "provider": "ollama",
        "quantization": "Q4_K_M", "receipt_id": "reviewed-case-set", "suite_version": "1",
        "dataset_hash": "dataset-1", "run_id": "eval-1", "evaluator_id": "reviewer",
        "task_kind": "classify", "purpose": "log_level", "language": "en",
        "passed": True, "critical_failures": 0, "case_count": 40,
        "max_input_tokens": 256, "max_output_tokens": 64, "max_context_tokens": 1024,
        "max_labels": 6, "output_schema_id": "bounded_assist.classify.v1",
        "prompt_contract_id": "bounded_assist.prompt.v1",
        "valid_until": "2099-01-01T00:00:00Z",
    }
    measurement = {
        "model": "small:1.5b", "model_digest": "a" * 64, "provider": "ollama",
        "quantization": "Q4_K_M", "device": "cpu", "measured": True,
        "backend_ready": True, "max_input_tokens": 256, "max_output_tokens": 64,
        "p95_total_ms": 1800, "latency_budget_ms": 1800,
        "peak_memory_bytes": 987654321, "memory_budget_bytes": 2_000_000_000,
        "host_fingerprint": host_fingerprint(host), "output_schema_id": "bounded_assist.classify.v1",
        "task_kind": "classify", "purpose": "log_level", "language": "en",
        "qualification_receipt_id": "reviewed-case-set", "max_context_tokens": 1024,
        "prompt_contract_id": "bounded_assist.prompt.v1",
        "valid_until": "2099-01-01T00:00:00Z",
    }
    evidence_path = tmp_path / "model-capability-evidence.json"
    cfg = {
        "server": {"state_dir": str(tmp_path)},
        "_assist_evidence_path": str(evidence_path),
        "_hardware": {**host, "profile": "cpu"},
    }

    def write_green_evidence() -> None:
        evidence_path.write_text(json.dumps({
            "schema_version": 2, "installed": [model],
            "qualifications": [receipt], "host_results": [measurement],
        }), encoding="utf-8")

    initial = mcp_server.FeatureSet.from_config(cfg)
    assert initial.assist_kinds == ()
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
        matched_response = asyncio.run(list_handler(t.ListToolsRequest(method="tools/list")))
        matched_tool = next(item for item in matched_response.root.tools if item.name == "local_ai_task")
        assert "assist" not in matched_tool.inputSchema["properties"]["action"]["enum"]
        assert mcp_server.FEATURES.assist_kinds == ()
        assert mcp_server.FEATURES.assist_manifest["tasks"]["classify"]["state"] == "grey"
        assert mcp_server.FEATURES.assist_manifest["tasks"]["classify"]["reason"] == "backend_digest_pin_unavailable"

        evidence_path.write_text(json.dumps({
            "schema_version": 1, "installed": [], "qualifications": [], "host_results": [],
        }), encoding="utf-8")
        grey_response = asyncio.run(list_handler(t.ListToolsRequest(method="tools/list")))
        grey_tool = next(item for item in grey_response.root.tools if item.name == "local_ai_task")
        assert "assist" not in grey_tool.inputSchema["properties"]["action"]["enum"]
        assert mcp_server.FEATURES.assist_kinds == ()

        stale_call = asyncio.run(mcp_server._compact_mcp_call_tool("local_ai_task", {
            "action": "assist", "task_kind": "classify", "purpose": "log_level", "text": "warning",
        }))
        assert stale_call[1]["success"] is False
        assert stale_call[1]["status_code"] == 400
        assert "assist" not in stale_call[1]["error"] or "invalid action" in stale_call[1]["error"]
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
