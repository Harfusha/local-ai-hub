import asyncio

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.features import FeatureSet
from local_ai_hub.operational_mode import OperationalModeSnapshot


@pytest.mark.parametrize("language", [None, "auto", "*", "en"])
def test_assist_dispatches_supported_language(monkeypatch, language):
    features = FeatureSet({
        "hardware": {"profile": "high"},
        "features": {"tasks": True, "local_semantic_analysis": True},
        "models": {"fast_code": "test-model"},
    })
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    monkeypatch.setattr(features, "has_any_model", lambda: True)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _: OperationalModeSnapshot("active", 0, None))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    calls = []

    def post(path, payload, **kwargs):
        calls.append((path, payload))
        return {"success": True, "complete": True, "result": {"summary": "Example", "spans": ["Example"]}}

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    args = {"action": "assist", "task_kind": "summarize", "purpose": "test_label", "text": "Example"}
    if language is not None:
        args["language"] = language
    asyncio.run(mcp_server.mcp.call_tool("local_ai_task", args))
    assert len(calls) == 1
    assert calls[0][0] == "/api/assist"
    assert calls[0][1]["language"] == ("*" if language in (None, "auto") else language)

def test_language_wildcard_is_scoped_to_assist():
    from local_ai_hub.operation_contracts import validate_operation_arguments

    assert validate_operation_arguments("local_ai_task", "reason", {
        "action": "reason", "language": "*",
    }) is not None
    assert validate_operation_arguments("local_ai_task", "assist", {
        "action": "assist", "task_kind": "summarize", "purpose": "test_label",
        "text": "Example", "language": "invalid language",
    }) is not None
