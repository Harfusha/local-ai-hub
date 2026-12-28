"""Reason discovery must match its existing nonblank dispatch contract."""
from __future__ import annotations

import asyncio
import re

from jsonschema import Draft202012Validator

from local_ai_hub.features import FeatureSet
from local_ai_hub.generator import generate_mcp_tool_schemas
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
VALID = {"action": "reason", "problem": "  Explain the synthetic result.  "}
RECIPE = 'reason: supply a non-blank problem, not task or prompt.'
BLANKS = ("", " ", "\t\r\n", "\u001c\u001d\u001e\u001f", "\u0085", "\u00a0",
          "\u1680", "\u2000\u200a", "\u2028\u2029", "\u202f", "\u205f", "\u3000")
BAD = [{"action": "reason"}, *({"action": "reason", "problem": blank} for blank in BLANKS),
       {"action": "reason", "problem": None}, {"action": "reason", "problem": 5}]
GOOD = [VALID, {"action": "reason", "problem": "\ufeff"},
        {"action": "reason", "problem": "\u200b"}, {"action": "reason", "problem": "\nčíslo\n"}]


def test_reason_schema_guide_and_repair_agree_with_dispatch():
    features = FeatureSet(CONFIG)
    assert "reason" in features.supported_task_actions()
    guide = operation_action_guide("local_ai_task", "reason", features)
    assert guide["example"]["problem"] == "Explain the observed failure."
    assert guide["examples_execute"] is False
    hint = operation_argument_hint("local_ai_task", "reason", features)
    assert "problem" in hint["required_arguments"]
    assert hint["suggestion"].startswith(RECIPE)
    schemas = [guide["input_schema"],
               *[operation_tool_input_schema("local_ai_task", features, compact=flag) for flag in (False, True)],
               generate_mcp_tool_schemas(CONFIG)["local_ai_task"]["parameters"]]
    for schema in schemas:
        Draft202012Validator.check_schema(schema)
        validator = Draft202012Validator(schema)
        assert not any(validator.is_valid(row) for row in BAD)
        assert all(validator.is_valid(row) for row in GOOD)
        assert validator.is_valid(guide["example"])
        assert "default" not in schema["properties"]["problem"]
    for row in BAD:
        assert validate_operation_call("local_ai_task", row, features)[0] == 400
    for row in GOOD:
        assert validate_operation_call("local_ai_task", row, features) is None
    # The full/compact live tool schemas carry the visible selector recipe;
    # the generated schema shares the same typed field and conditional requirement.
    for schema in schemas[1:3]:
        assert RECIPE in schema["properties"]["action"]["description"]
        assert "Required for actions: reason." in schema["properties"]["problem"]["description"]
    for schema in schemas[1:]:
        validator = Draft202012Validator(schema)
        # Existing callers of other actions do not acquire a reason requirement.
        assert validator.is_valid({"action": "route", "task": "Synthetic", "delivery": "sync"})
        assert validator.is_valid({"action": "assist", "task_kind": "summarize", "purpose": "incident_summary", "text": "Synthetic"})
    assert validate_operation_call("local_ai_task", guide["example"], features) is None
    disabled_cfg = dict(CONFIG, features=dict(CONFIG["features"], local_models=False))
    disabled = FeatureSet(disabled_cfg)
    assert "reason" not in disabled.supported_task_actions()
    assert "suggestion" not in operation_argument_hint("local_ai_task", "reason", disabled)
    # Exhaustively match Python's current strip semantics for each codepoint,
    # including nonblank FEFF and controls some schema consumers classify differently.
    pattern = re.compile(schemas[0]["properties"]["problem"]["pattern"])
    assert all(bool(pattern.search(chr(code))) == bool(chr(code).strip())
               for code in range(0x110000))


def test_real_codex_mcp_reason_bad_inputs_fail_before_backend_and_valid_passes(monkeypatch):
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
        return {"success": True, "complete": True, "text": "This is a synthetic explanation.", "stop_reason": "stop"}

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)

    async def run():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            listed = await session.list_tools()
            task = next(item for item in listed.tools if item.name == "local_ai_task")
            assert RECIPE in task.inputSchema["properties"]["action"]["description"]
            validator = Draft202012Validator(task.inputSchema)
            for args in BAD:
                assert not validator.is_valid(args)
                result = await session.call_tool("local_ai_task", args)
                receipt = result.structuredContent
                assert receipt["success"] is False
                assert receipt["status_code"] == 400 and receipt["terminal"] is True
                assert receipt["retryable"] is False and "problem" in receipt["error"]
                assert receipt["argument_help"]["suggestion"].startswith(RECIPE)
                assert "problem" in receipt["argument_help"]["required_arguments"]
                assert calls == []
            result = await session.call_tool("local_ai_task", VALID)
            assert result.structuredContent["success"] is True

    asyncio.run(run())
    assert len(calls) == 1 and calls[0][0] == "/api/reason"
    assert calls[0][1]["problem"] == VALID["problem"]
    assert calls[0][1]["operation"] == "reason"
