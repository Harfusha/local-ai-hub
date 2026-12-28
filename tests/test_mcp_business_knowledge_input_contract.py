"""Actual live SDK knowledge arguments must mirror dispatch before a backend call."""
from __future__ import annotations

import asyncio
import json

import pytest
from jsonschema import Draft202012Validator

from local_ai_hub.config import load_config
from local_ai_hub.features import FeatureSet
from local_ai_hub.operational_mode import set_operational_mode
from local_ai_hub.operation_contracts import (
    OPERATION_CONTRACTS, operation_input_schema, operation_tool_input_schema, validate_operation_call,
)


@pytest.mark.parametrize("adapter", ["generic_mcp", "opencode"])
def test_knowledge_wire_schema_and_actual_dispatch_match(adapter, tmp_path, monkeypatch):
    from local_ai_hub import mcp_server as server
    from local_ai_hub.client_adapters.registry import ClientRegistry

    root = tmp_path / "synthetic-project"
    root.mkdir()
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        '[local_ai_hub]\nconfig_schema_version=1\n[server]\nstate_dir=' + json.dumps(str(tmp_path / "state"))
        + '\n[hardware]\nprofile="cpu"\nauto_tune=false\n[features]\nrepo=true\nlocal_models=false'
        + '\n[security]\nallowed_roots=' + json.dumps([str(root)]) + '\n[telemetry]\nmode="off"\n',
        encoding="utf-8",
    )
    cfg = load_config(cfg_path, probe_hardware=False, include_capability_evidence=False)
    set_operational_mode(cfg["server"]["state_dir"], "active")
    features = FeatureSet(cfg)
    monkeypatch.setattr(server, "CFG", cfg)
    monkeypatch.setattr(server, "_STATIC_SURFACE_ATTEMPTED", True)
    monkeypatch.setattr(server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    old_features, old_adapter = server.FEATURES, server._client_adapter
    monkeypatch.setattr(server, "FEATURES", old_features)
    monkeypatch.setattr(server, "_client_adapter", ClientRegistry.get(client_id=adapter))
    calls = []

    def post(path, payload, **_kwargs):
        calls.append((path, dict(payload)))
        if path == "/api/repo/knowledge/query":
            assert payload["root"] == str(root)
            return {"success": True, "records": [], "complete": True, "query_mode": "ranked_declarations",
                    "answer_status": "declarations_only", "truncated": False}
        if path == "/api/search":
            return {"success": True, "results": [], "total_matches": 0, "count_exact": True,
                    "coverage_complete": True, "offset": 0, "limit": payload["limit"],
                    "has_more": False, "search_mode": "lexical"}
        pytest.fail(f"unexpected backend path {path}")

    monkeypatch.setattr(server.CLIENT, "post", post)
    try:
        server._reconcile_feature_catalog(features)
        catalog = {tool.name: tool.inputSchema for tool in asyncio.run(server.mcp.list_tools())}
        schema = catalog["local_ai_repo"]
        focused_schema = operation_input_schema("local_ai_repo", "knowledge_query", features)
        validators = [Draft202012Validator(s) for s in (schema, focused_schema)]
        base = {"action": "knowledge_query", "root": str(root), "query": "business logic"}
        invalid = [
            {key: value for key, value in base.items() if key != "query"},
            {**base, "query": ""}, {**base, "query": "  \t\n"},
            {**base, "query": "x" * 2001}, {**base, "limit": 0},
            {**base, "limit": 9}, {**base, "limit": 24},
        ]

        def call(args):
            text, out = asyncio.run(server.mcp.call_tool("local_ai_repo", args))
            assert len(text) == 1 and json.loads(text[0].text) == out
            return out

        for args in invalid:
            out = call(args)
            assert out["success"] is False and out["status_code"] == 400
            assert validate_operation_call("local_ai_repo", args, features) is not None
            assert not calls
        # Compare actual schema admission separately from canonical rejection.
        for args in invalid:
            assert all(not validator.is_valid(args) for validator in validators), args

        for args, limit in [
            (base, 8), ({**base, "query": "refund"}, 4), ({**base, "limit": 1}, 1),
            ({**base, "limit": 8}, 8), ({**base, "query": "x" * 2000, "limit": 2}, 2),
        ]:
            assert all(validator.is_valid(args) for validator in validators)
            assert validate_operation_call("local_ai_repo", args, features) is None
            out = call(args)
            assert out["success"] is True
            assert calls[-1] == ("/api/repo/knowledge/query", {
                "root": str(root), "query": args["query"], "limit": limit,
            })

        assert "default" not in focused_schema["properties"]["limit"]
        assert "default" not in schema["properties"]["limit"]
        ordinary_default = [rule for rule in schema["then"]["allOf"]
                            if rule.get("if", {}).get("properties", {}).get("action") == {"not": {"const": "knowledge_query"}}
                            and rule.get("then", {}).get("properties", {}).get("limit", {}).get("default") == 24]
        assert len(ordinary_default) == 1
        assert operation_input_schema("local_ai_repo", "search", features)["properties"]["limit"]["default"] == 24
        search = {"action": "search", "root": str(root), "query": "example", "search_mode": "lexical"}
        assert validators[0].is_valid({**search, "limit": 24})
        assert call(search)["success"] is True
        assert calls[-1][0] == "/api/search" and calls[-1][1]["limit"] == 24
        disabled = FeatureSet({"features": {"repo": False, "local_models": False}})
        server._reconcile_feature_catalog(disabled)
        assert "local_ai_repo" not in {tool.name for tool in asyncio.run(server.mcp.list_tools())}
    finally:
        server._client_adapter = old_adapter
        server._reconcile_feature_catalog(old_features)


@pytest.mark.parametrize("compact", [False, True])
def test_knowledge_constraints_preserve_catalog_limit_and_action_scope(compact):
    total = sum(len(json.dumps(operation_tool_input_schema(tool, compact=compact), separators=(",", ":")))
                for tool in OPERATION_CONTRACTS)
    assert total < 100_000
    schema = operation_tool_input_schema("local_ai_repo", compact=compact)
    assert schema["properties"]["limit"]["maximum"] == 200
    assert Draft202012Validator(schema).is_valid({
        "action": "search", "root": "/synthetic/project", "query": "search", "limit": 24,
    })
