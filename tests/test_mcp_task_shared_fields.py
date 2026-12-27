"""One shared tool schema must not apply assist-only limits to other actions."""
from __future__ import annotations

import asyncio
import os
import json
from pathlib import Path
import sys

import pytest
from jsonschema import Draft202012Validator

from local_ai_hub.config import load_config
from local_ai_hub.features import FeatureSet
from local_ai_hub.operation_contracts import (
    operation_input_schema, operation_parameters_schema, operation_tool_input_schema,
)
from mcp_stdio_catalog_support import explicit_catalog_environment, stdio_catalog


_ASSIST = {"action": "assist", "task_kind": "summarize", "purpose": "fixture",
           "text": "Short supplied text"}
_LONG_MODEL = "fixture-" + "x" * 122


def configured_features():
    # A declared alias, not a loaded model or a claim of provider readiness.
    result = FeatureSet({
        "_hardware": {"profile": "balanced", "inventory_deferred": True},
        "features": {"tasks": True, "local_models": True}, "ollama": {"enabled": True},
        "models": {"primary": _LONG_MODEL, "general": _LONG_MODEL},
    })
    assert result.complex_text_enabled
    return result


def cases():
    valid = [
        {"action": "reason", "problem": "Answer yes", "max_tokens": n}
        for n in (0, 1, 16, 63, 512, 513, 1024)
    ] + [
        {"action": "compress", "text": "", "max_tokens": 0},
        {"action": "compress", "text": "sample " * 1300, "max_tokens": 650},
        {"action": "compress", "text": "sample", "max_tokens": 128},
        {"action": "scaffold", "prompt": "Make a fixture class", "language": "C++"},
        # Ordinary configured model aliases are not constrained by assist's
        # particular tag-length rule; their provider validates the route.
        {"action": "delegate", "task": "Check fixture", "model": _LONG_MODEL},
        *({**_ASSIST, "max_tokens": n} for n in (0, 64, 256, 512)),
        _ASSIST,
    ]
    invalid = [
        {"action": "reason", "problem": "Answer yes", "max_tokens": -1},
        {"action": "compress", "text": "sample", "max_tokens": 64},
        {"action": "compress", "text": "sample", "max_tokens": -1},
        *({**_ASSIST, "max_tokens": n} for n in (-1, 1, 63, 513)),
        {**_ASSIST, "text": "x" * 8193},
        {**_ASSIST, "text": ""},
        {**_ASSIST, "language": "C++"},
        {**_ASSIST, "model": "x" * 129},
        {**_ASSIST, "purpose": "Invalid label"},
        {k: v for k, v in _ASSIST.items() if k != "text"},
        {k: v for k, v in _ASSIST.items() if k != "purpose"},
        {k: v for k, v in _ASSIST.items() if k != "task_kind"},
    ]
    return valid, invalid


def assert_cases(schema, valid, invalid):
    validator = Draft202012Validator(schema)
    for args in valid:
        assert validator.is_valid(args), (args["action"], args.get("max_tokens"),
                                          [error.message[:120] for error in validator.iter_errors(args)])
    for args in invalid:
        assert not validator.is_valid(args), (args["action"], args.get("max_tokens"))


def test_canonical_generated_action_and_live_contracts_scope_assist_fields():
    features = configured_features()
    valid, invalid = cases()
    for schema in (
        operation_parameters_schema("local_ai_task", features),
        operation_tool_input_schema("local_ai_task", features, compact=False),
        operation_tool_input_schema("local_ai_task", features, compact=True),
    ):
        assert_cases(schema, valid, invalid)
    for action in ("reason", "compress", "assist", "scaffold", "delegate"):
        assert_cases(operation_input_schema("local_ai_task", action, features),
                     [args for args in valid if args["action"] == action],
                     [args for args in invalid if args["action"] == action])


@pytest.mark.parametrize("agent", ["codex", "opencode"])
def test_actual_configured_stdio_schema_accepts_non_assist_limits(tmp_path, agent):
    root = Path(__file__).resolve().parents[1]
    env, _ = explicit_catalog_environment(tmp_path, root=root, profile="high")
    config = Path(env["LOCAL_AI_CONFIG"])
    config.write_text(config.read_text(encoding="utf-8") +
                      "\n[models]\nprimary=" + json.dumps(_LONG_MODEL) +
                      "\n[ollama]\nenabled=true\n", encoding="utf-8")
    features = FeatureSet(load_config(config, probe_hardware=False, include_capability_evidence=False))
    assert features.complex_text_enabled
    env["PYTHONPATH"] = str(tmp_path) + os.pathsep + env["PYTHONPATH"]
    env["LOCAL_AI_AGENT"] = agent
    (tmp_path / "sitecustomize.py").write_text(
        "from local_ai_hub.client import HubClient\n"
        "HubClient.read_static_capability_surface = lambda self: None\n",
        encoding="utf-8",
    )
    _, catalog = stdio_catalog(
        [sys.executable, "-B", "-m", "local_ai_hub.mcp_server"], cwd=root, env=env,
        initialize_params={
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "task-shared-fields-test", "version": "1"},
        },
    )
    tool = next(item for item in catalog["tools"] if item["name"] == "local_ai_task")
    assert set(tool["inputSchema"]["properties"]["action"]["enum"]) == set(features.supported_task_actions())
    assert_cases(tool["inputSchema"], *cases())


def test_valid_configured_dispatch_preserves_other_action_arguments_and_assist_bounds(monkeypatch):
    from local_ai_hub import mcp_server

    features = configured_features()
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    monkeypatch.setattr(mcp_server, "_refresh_assist_capability_projection", lambda **_kwargs: False)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    calls = []

    def post(path, payload, **kwargs):
        calls.append((path, payload))
        return {"success": True, "text": "fixture", "complete": True}

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    for action, args, route, field, expected in (
        ("reason", {"problem": "Answer yes", "max_tokens": 1}, "/api/reason", "max_tokens", 1),
        ("reason", {"problem": "Answer yes", "max_tokens": 1024}, "/api/reason", "max_tokens", 1024),
        ("compress", {"text": "sample " * 1300, "max_tokens": 650}, "/api/compress", "target_tokens", 650),
        ("compress", {"text": "", "max_tokens": 0}, "/api/compress", "target_tokens", 650),
        ("scaffold", {"prompt": "Make a fixture class", "language": "C++"}, "/api/task/scaffold", "language", "C++"),
        ("delegate", {"task": "Check fixture", "model": _LONG_MODEL}, "/api/delegate", "model", _LONG_MODEL),
        ("assist", {"task_kind": "summarize", "purpose": "fixture", "text": "source", "max_tokens": 0}, "/api/assist", "max_tokens", 256),
        ("assist", {"task_kind": "summarize", "purpose": "fixture", "text": "source", "max_tokens": 512}, "/api/assist", "max_tokens", 512),
    ):
        calls.clear()
        _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {"action": action, **args}))
        assert result["success"] is True, result
        observed = [payload for endpoint, payload in calls if endpoint == route]
        assert len(observed) == 1 and observed[0][field] == expected
        if action == "compress":
            assert observed[0]["text"] == args["text"]

    for args in cases()[1]:
        calls.clear()
        _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", args))
        assert result["success"] is False
        assert not calls
