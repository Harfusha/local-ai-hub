"""Exact observed primitive MCP contracts; no real repository or service."""
import asyncio
from typing import Any, Literal

import pytest

from local_ai_hub.features import FeatureSet
from local_ai_hub import mcp_server
from local_ai_hub.http_api_auth import HttpAuthorizationMixin
from local_ai_hub.http_server import RequestBodyError
from local_ai_hub.operation_contracts import (
    operation_action_guide, operation_actions, operation_tool_input_schema, validate_operation_call,
)

REPO = "local_ai_repo"
ARTIFACT = "local_ai_artifact"
POST = "/api/code/batch_replace"
FEATURES = FeatureSet({"features": {"repo": True, "batch_replacement": True}})
GOOD = [
    {"path": "example.py", "old": "before", "new": "after"},
    {"path": "example.py", "old": "before", "new": ""},
    {"path": "example.py", "old": "before", "new": "after", "expected_sha256": "a" * 64},
]
BAD = [
    (None, "edits"),
    ([{"file": "example.py", "target": "before", "replacement": "after"}], "retired"),
    ([{"file": "example.py", "target_content": "before", "replacement_content": ""}], "retired"),
    ([{"path": "example.py", "old": "before", "new": "", "replacement": "ignored"}], "retired"),
    ([], "edits"),
    ([False], "edits[0]"),
    ([{"path": "example.py", "old_text": "before", "new_text": "after"}], "old"),
    ([{"path": "example.py", "old": "before", "new_text": "after"}], "new"),
    ([{"old": "before", "new": "after"}], "path"),
    ([{"path": 17, "old": "before", "new": "after"}], "path"),
    ([{"path": "example.py", "old": 17, "new": "after"}], "old"),
    ([{"path": "example.py", "old": "before", "new": None}], "new"),
    ([{"path": "example.py", "old": "before", "new": False}], "new"),
]

@pytest.mark.parametrize("edit", GOOD)
def test_valid_batch_shape_preserved(edit):
    arguments = {"action": "batch_replace", "edits": [edit], "dry_run": True}
    assert validate_operation_call(REPO, arguments, FEATURES) is None
    HttpAuthorizationMixin._validate_payload(POST, {"edits": [edit], "dry_run": True})

@pytest.mark.parametrize(("edits", "field"), BAD)
def test_invalid_batch_shape_is_typed_before_dispatch(edits, field):
    error = validate_operation_call(REPO, {"action": "batch_replace", "edits": edits}, FEATURES)
    assert error and error[0] == 400 and field in error[1]
    with pytest.raises(RequestBodyError) as exc:
        HttpAuthorizationMixin._validate_payload(POST, {"edits": edits})
    assert type(exc.value).__name__ == "RequestBodyError" and field in str(exc.value)

def test_registered_dispatch_has_no_call_for_bad_edit(monkeypatch):
    monkeypatch.setattr(mcp_server, "FEATURES", FEATURES)
    fresh = mcp_server.FastMCP("primitive-test")
    calls = []
    def batch_tool(action: Literal["batch_replace"], edits: list[dict[str, Any]], dry_run: bool = False):
        calls.append((action, edits, dry_run))
        return {"success": True}
    fresh.tool(name=REPO)(batch_tool)
    monkeypatch.setattr(mcp_server, "mcp", fresh)
    fresh.call_tool = mcp_server._compact_mcp_call_tool
    fresh._mcp_server.call_tool(validate_input=False)(mcp_server._compact_mcp_call_tool)
    invalid = asyncio.run(fresh.call_tool(REPO, {"action":"batch_replace", "edits": [{"path":"example.py","old_text":"before","new_text":"after"}]}))
    assert invalid[1]["status_code"] == 400 and invalid[1]["terminal"] is True
    assert "old" in invalid[1]["error"]
    assert calls == []
    good = asyncio.run(fresh.call_tool(REPO, {"action":"batch_replace", "edits":[GOOD[1]], "dry_run":True}))
    assert good[1]["success"] is True and calls == [("batch_replace", [GOOD[1]], True)]

@pytest.mark.parametrize("compact", [False, True])
def test_action_shape_visible_in_client_schema(compact):
    repo = operation_tool_input_schema(REPO, FEATURES, compact=compact)
    props = repo["properties"]
    assert "allOf" not in repo
    assert "batch_replace" in props["edits"]["description"]
    assert props["edits"]["minItems"] == 1
    assert {"path","old","new","expected_sha256"} <= set(props["edits"]["items"]["properties"])
    assert "structural_search" in props["max_results"]["description"]
    assert "search" in props["search_mode"]["description"]
    assert "git_status" in props["action"]["description"] and "git_diff" in props["action"]["description"]
    assert "code_index" in props["action"]["description"]
    artifact = operation_tool_input_schema(ARTIFACT, compact=compact)["properties"]
    assert "512" in artifact["max_chars"]["description"] and "12000" in artifact["max_chars"]["description"]
    assert "artifact_id" in artifact["action"]["description"] and "line_start" in artifact["action"]["description"]
    coord = operation_tool_input_schema("local_ai_coord", compact=compact)["properties"]
    assert "plan_task_edit" in coord["task_data"]["description"]
    assert "task_checkpoint" in coord["checkpoint"]["description"]

def test_disabled_batch_not_advertised_even_in_compact_schema():
    features = FeatureSet({"features": {"repo": True, "batch_replacement": False}})
    props = operation_tool_input_schema(REPO, features, compact=True)["properties"]
    assert "batch_replace" not in props["action"]["enum"]
    assert "batch_replace" not in props["action"].get("description","")
    assert "edits" not in props

def test_batch_guide_example_uses_real_valid_shape():
    guide = operation_action_guide(REPO, "batch_replace", FEATURES)
    assert guide["success"] is True and guide["examples_execute"] is False
    example = guide["example"]
    assert example["edits"] and {"path","old","new"} <= set(example["edits"][0])
    assert validate_operation_call(REPO, example, FEATURES) is None

@pytest.mark.parametrize(("tool","action","valid","invalid","field"), [
    (REPO,"search",{"query":"symbol","search_mode":"lexical","limit":4,"path":"a.py","include_code":True},{"search_mode":"auto"},"search_mode"),
    (REPO,"search",{"query":"symbol","search_mode":"hybrid"},{"mode":"lexical"},"mode"),
    (REPO,"search",{"query":"symbol","limit":4},{"paths":["a.py"]},"paths"),
    (REPO,"search",{"query":"symbol","limit":4},{"max_results":4},"max_results"),
    (REPO,"structural_search",{"query":"symbol","max_results":4},{"query":"symbol","limit":4},"limit"),
    (REPO,"code_index",{"query":"symbol","limit":4},{"query":"symbol","path":"a.py"},"path"),
    (REPO,"git_status",{"path":"a.py"},{"limit":4},"limit"),
    (REPO,"git_diff",{"path":"a.py"},{"paths":["a.py"]},"paths"),
    (ARTIFACT,"source",{"root":"/example","path":"a.py","max_chars":512,"line_start":1,"line_end":5},{"root":"/example","path":"a.py","max_chars":128},"max_chars"),
    (ARTIFACT,"slice",{"artifact_id":"A","offset":0,"max_chars":512},{"artifact_id":"A","end_line":5},"end_line"),
])
def test_observed_route_arguments(tool,action,valid,invalid,field):
    assert validate_operation_call(tool, {"action":action, **valid}) is None
    rejected = validate_operation_call(tool, {"action":action, **invalid})
    assert rejected and rejected[0] == 400 and field in rejected[1]

def test_compact_schema_checks_only_selected_primitive_shapes():
    import jsonschema
    repo = operation_tool_input_schema(REPO, FEATURES, compact=True)
    validator = jsonschema.Draft202012Validator(repo)
    assert validator.is_valid({"action":"batch_replace", "edits":[GOOD[0]]})
    assert not validator.is_valid({"action":"batch_replace"})
    assert not validator.is_valid({"action":"structural_search"})
    assert validator.is_valid({"action":"search", "query":"symbol"})
    artifact = jsonschema.Draft202012Validator(operation_tool_input_schema(ARTIFACT, compact=True))
    assert artifact.is_valid({"action":"source", "root":"/example", "path":"a.py", "max_chars":512})
    assert not artifact.is_valid({"action":"source", "root":"/example", "path":"a.py", "max_chars":128})
    assert not artifact.is_valid({"action":"source", "path":"a.py"})
    assert artifact.is_valid({"action":"slice", "artifact_id":"A", "max_chars":128})
    assert not artifact.is_valid({"action":"slice"})

def test_direct_http_dry_run_cannot_be_ambiguous():
    with pytest.raises(RequestBodyError, match="dry_run"):
        HttpAuthorizationMixin._validate_payload(POST, {"edits":[GOOD[0]], "dry_run":"false"})
