"""Actual MCP assist schema/argument repair contract; no model dispatch."""
from __future__ import annotations

import asyncio
from copy import deepcopy

from jsonschema import Draft202012Validator

from local_ai_hub.agent_instruction_contracts import ASSIST_ARGUMENT_RECIPE, ASSIST_PURPOSE_HINT
from local_ai_hub.features import FeatureSet
from local_ai_hub.generator import (
    generate_global_policy, generate_mcp_tool_schemas, generate_skill_markdown,
    generate_skill_references, generate_token_economy_policy,
)
from local_ai_hub.operation_contracts import (
    operation_action_guide, operation_argument_hint, operation_tool_input_schema,
    validate_operation_call,
)

CONFIG = {
    "hardware": {"profile": "high"},
    "features": {"tasks": True, "local_models": True},
    "models": {"fast_code": "fixture-text"},
    "ollama": {"enabled": True},
}
VALID = {"action": "assist", "task_kind": "summarize",
         "purpose": "incident_summary", "text": "The example recovered."}


def test_assist_schema_and_action_guide_agree_with_dispatch():
    features = FeatureSet(CONFIG)
    assert "assist" in features.supported_task_actions()
    bad = [
        {**VALID, "delivery": "sync"},
        {**VALID, "delivery": "async"},
        {**VALID, "delivery": None},
        {**VALID, "task": "instructions"},
        {**VALID, "purpose": "good\n"},
        {**VALID, "purpose": "a" * 65},
        {**VALID, "purpose": "Incident summary"},
        {**VALID, "purpose": "incident summary"},
    ]
    for compact in (True, False):
        schema = operation_tool_input_schema("local_ai_task", features, compact=compact)
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema)
        assert validator.is_valid(VALID)
        assert all(not validator.is_valid(row) for row in bad)
        assert ASSIST_ARGUMENT_RECIPE in schema["properties"]["action"]["description"]
        assert ASSIST_PURPOSE_HINT in schema["properties"]["purpose"]["description"]
        assert "omit delivery" in schema["properties"]["delivery"]["description"]
        # The existing route action still supports its explicit sync selector.
        assert validator.is_valid({"action": "route", "task": "Example", "delivery": "sync"})
        assert validator.is_valid({"action": "route", "task": "Example", "delivery": "async"})
    for row in bad:
        assert validate_operation_call("local_ai_task", row, features)[0] == 400
    assert validate_operation_call("local_ai_task", VALID, features) is None
    guide = operation_action_guide("local_ai_task", "assist", features)
    assert "delivery" not in guide["input_schema"]["properties"]
    assert Draft202012Validator(guide["input_schema"]).is_valid(guide["example"])
    assert validate_operation_call("local_ai_task", guide["example"], features) is None
    assert operation_argument_hint("local_ai_task", "assist", features)["suggestion"] == ASSIST_ARGUMENT_RECIPE


def test_generated_assist_guidance_is_capability_gated_and_budgeted():
    for enabled in (True, False):
        cfg = deepcopy(CONFIG)
        cfg["features"]["local_models"] = enabled
        skill = generate_skill_markdown(cfg)
        refs = generate_skill_references(cfg)
        policy = generate_global_policy(cfg)
        schemas = generate_mcp_tool_schemas(cfg)
        task = schemas["local_ai_task"]
        materials = [skill, refs["tools.md"], policy, task["description"]]
        for material in materials:
            assert (ASSIST_ARGUMENT_RECIPE in material) is enabled
        if enabled:
            validator = Draft202012Validator(task["parameters"])
            assert validator.is_valid(VALID)
            assert not validator.is_valid({**VALID, "delivery": "sync"})
        else:
            assert "assist" not in task["parameters"]["properties"]["action"]["enum"]
        assert len((policy + "\n\n" + generate_token_economy_policy(cfg)).encode("utf-8")) <= 23900


def test_real_codex_mcp_schema_and_three_argument_errors_do_not_call_model(monkeypatch):
    from mcp.shared.memory import create_connected_server_and_client_session
    from local_ai_hub import mcp_server
    from local_ai_hub.operational_mode import OperationalModeSnapshot

    assert mcp_server._client_adapter.client_id == "codex"
    monkeypatch.setattr(mcp_server, "_STATIC_SURFACE_ATTEMPTED", True)
    monkeypatch.setattr(mcp_server, "_STATIC_SURFACE_RECEIPT", None)
    monkeypatch.setattr(mcp_server, "_STATIC_SURFACE_FEATURES", None)
    monkeypatch.setattr(mcp_server, "_STATIC_SURFACE_TASK", None)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _: OperationalModeSnapshot("active", 0, None))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _: None)
    monkeypatch.setattr(mcp_server.CLIENT, "ensure_server",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no actual server")))
    calls = []

    def post(path, payload, **kwargs):
        calls.append((path, payload))
        return {"success": True, "complete": True, "task_kind": "summarize",
                "purpose": "incident_summary", "result": {"summary": "The example recovered.",
                "spans": ["The example recovered."]}, "advisory_only": True, "executed_tools": []}

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    cases = [
        ({**VALID, "delivery": "sync"}, "delivery is not valid"),
        ({**VALID, "purpose": "a" * 65}, "at most 64"),
        ({**VALID, "purpose": "Incident summary"}, "short lowercase"),
        ({**VALID, "purpose": "good\n"}, "short lowercase"),
        ({**VALID, "task": "instructions"}, "task is not valid"),
    ]

    async def run():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            listed = await session.list_tools()
            task = next(item for item in listed.tools if item.name == "local_ai_task")
            assert ASSIST_ARGUMENT_RECIPE in task.description
            validator = Draft202012Validator(task.inputSchema)
            assert validator.is_valid(VALID)
            for args, error in cases:
                assert not validator.is_valid(args)
                result = await session.call_tool("local_ai_task", args)
                receipt = result.structuredContent
                assert receipt["success"] is False
                assert receipt["status_code"] == 400 and receipt["terminal"] is True
                assert receipt["retryable"] is False and error in receipt["error"]
                assert receipt["argument_help"]["suggestion"] == ASSIST_ARGUMENT_RECIPE
                assert "delivery" not in receipt["argument_help"]["allowed_arguments"]
                assert calls == []
            result = await session.call_tool("local_ai_task", VALID)
            assert result.structuredContent["success"] is True

    asyncio.run(run())
    assert len(calls) == 1 and calls[0][0] == "/api/assist"
    assert calls[0][1]["purpose"] == VALID["purpose"]
    assert calls[0][1]["text"] == VALID["text"]
    assert "delivery" not in calls[0][1]
