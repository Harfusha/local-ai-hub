"""Explicit patch replacement admission; all backend effects are virtual."""
from __future__ import annotations

import ast
import importlib.util
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from local_ai_hub.features import FeatureSet
from local_ai_hub.operation_contracts import (
    operation_action_guide, operation_argument_hint, operation_input_schema,
    operation_tool_input_schema, validate_operation_call,
)

FEATURES = FeatureSet({"hardware": {"profile": "high"},
                       "features": {"repo": True, "tasks": True, "local_models": True},
                       "models": {"primary": "fixture", "fast_code": "fixture"},
                       "ollama": {"enabled": True}})
BASE = {"action": "patch", "root": "C:/fixture", "path": "sample.py",
        "old_code": "do_work()", "new_code": "other()"}
INVALID = [
    {key: value for key, value in BASE.items() if key != "old_code"},
    {key: value for key, value in BASE.items() if key != "new_code"},
    {**BASE, "old_code": None}, {**BASE, "new_code": None},
    {**BASE, "old_code": ""}, {**BASE, "old_code": False},
    {**BASE, "new_code": False}, {**BASE, "new_code": 17},
    {**BASE, "new_code": ["other()"]},
]
VALID = [BASE, {**BASE, "new_code": ""},
         {**BASE, "old_code": " ", "new_code": "  "},
         {**BASE, "old_code": "číslo = 1\r\nčíslo += 1", "new_code": "číslo = 2\r\n"}]


def _module_ast(name: str) -> ast.Module:
    spec = importlib.util.find_spec(f"local_ai_hub.{name}")
    assert spec is not None and spec.origin is not None
    return ast.parse(Path(spec.origin).read_text(encoding="utf-8"), filename=spec.origin)


def _branch_function(module: str, condition: str, signature: str, scope: dict) -> Any:
    tree = _module_ast(module)
    branch = [node for node in ast.walk(tree) if isinstance(node, ast.If) and ast.unparse(node.test) == condition]
    assert len(branch) == 1
    function = ast.parse(signature + ":\n    pass").body[0]
    function.body = branch[0].body
    exec(compile(ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[])), module, "exec"), scope)
    return scope[function.name]


def _virtual_backend():
    # Exercise the actual unchanged apply_patch implementation, with a fake
    # target rather than an actual repository or target file.
    source = _module_ast("repo_tools_patch")
    method = next(node for node in ast.walk(source)
                  if isinstance(node, ast.FunctionDef) and node.name == "apply_patch")
    scope = {"Any": Any}
    exec(compile(ast.Module(body=[method], type_ignores=[]), "repo_tools_patch", "exec"), scope)

    def apply(payload, content):
        writes = []
        target = SimpleNamespace(is_file=lambda: True, read_bytes=lambda: content,
                                 write_bytes=lambda value: writes.append(value))
        repo = SimpleNamespace(_root=lambda _: None,
                               _resolve_under_base=lambda *a: (target, PurePosixPath("sample.py")),
                               invalidate_snapshot=lambda _: None)
        result = scope["apply_patch"](repo, **payload)
        return result, writes

    return apply


def test_patch_action_schema_and_guide_require_explicit_replacement():
    from local_ai_hub.generator import generate_mcp_tool_schemas

    schemas = [operation_tool_input_schema("local_ai_repo", FEATURES, compact=flag) for flag in (False, True)]
    single = operation_input_schema("local_ai_repo", "patch", FEATURES)
    generated = generate_mcp_tool_schemas({"hardware": {"profile": "high"},
        "features": {"repo": True, "local_models": True}, "models": {"primary": "fixture"},
        "ollama": {"enabled": True}})["local_ai_repo"]["parameters"]
    validators = [Draft202012Validator(schema) for schema in [*schemas, single, generated]]
    for row in INVALID:
        assert all(not validator.is_valid(row) for validator in validators)
        assert validate_operation_call("local_ai_repo", row, FEATURES)[0] == 400
    for row in VALID:
        assert all(validator.is_valid(row) for validator in validators)
        assert validate_operation_call("local_ai_repo", row, FEATURES) is None
    assert {"path", "old_code", "new_code"} <= set(single["required"])
    assert "default" not in single["properties"]["new_code"]
    assert "default" not in single["properties"]["old_code"]
    guide = operation_action_guide("local_ai_repo", "patch", FEATURES)
    assert guide["examples_execute"] is False
    assert guide["example"]["old_code"] == "before" and guide["example"]["new_code"] == "after"
    assert all(validator.is_valid(guide["example"]) for validator in validators)
    assert validate_operation_call("local_ai_repo", guide["example"], FEATURES) is None
    assert {"old_code", "new_code"} <= set(operation_argument_hint("local_ai_repo", "patch", FEATURES)["required_arguments"])
    for schema in schemas:
        assert "an empty new_code deletes the matched text, omission is rejected" in schema["properties"]["action"]["description"]
    # Existing read-only semantic comparison admits empty source sides.
    semantic = {"action": "semantic_diff", "root": BASE["root"], "old_code": "", "new_code": ""}
    semantic_schema = operation_input_schema("local_ai_repo", "semantic_diff", FEATURES)
    assert Draft202012Validator(semantic_schema).is_valid(semantic)
    assert validate_operation_call("local_ai_repo", semantic, FEATURES) is None
    for validator in validators[:2]:
        assert validator.is_valid(semantic)


@pytest.mark.parametrize("row", INVALID + VALID)
def test_patch_mcp_and_http_boundaries_preserve_explicit_values_without_io(row):
    from local_ai_hub.operation_contracts import patch_code_argument_error

    calls = []
    fake_mcp = SimpleNamespace(contract_error=lambda msg: {"success": False, "status_code": 400, "error": msg},
                               _compact=lambda raw, *a, **kw: raw, _timeout=lambda _: 1)
    def post(route, payload, **_):
        calls.append((route, payload))
        return {"success": True}
    mcp = _branch_function("mcp_tools_repo", "action == 'patch'",
                           "def invoke_mcp(action, root, path, old_code=None, new_code=None)",
                           {"services_module": fake_mcp, "_post": post,
                            "patch_code_argument_error": patch_code_argument_error})
    result = mcp(**row)

    backend_calls = []
    replies = []
    def backend(root, path, old_code, new_code):
        backend_calls.append({"root": root, "path": path, "old_code": old_code, "new_code": new_code})
        return {"success": True}
    app = SimpleNamespace(repo_tools=SimpleNamespace(apply_patch=backend))
    http = _branch_function("http_routes_post", "'post_repo_patch_1' in post_route_ids",
                            "def invoke_http(self, payload)",
                            {"__package__": "local_ai_hub", "services_module": SimpleNamespace(APP=app)})
    http(SimpleNamespace(_send=lambda status, receipt: replies.append((status, receipt))), row)
    if row in INVALID:
        assert result["success"] is False and result["status_code"] == 400
        assert calls == [] and backend_calls == []
        assert replies[0][0] == 400 and replies[0][1]["terminal"] is True
        assert replies[0][1]["retryable"] is False
    else:
        payload = {key: value for key, value in row.items() if key != "action"}
        assert result["success"] is True and calls == [("/api/repo/patch", payload)]
        assert backend_calls == [payload] and replies[0][0] == 200
        raw = (row["old_code"] + "\n").encode("utf-8")
        virtual_result, writes = _virtual_backend()(payload, raw)
        assert virtual_result["success"] is True
        assert writes == [(row["new_code"] + "\n").encode("utf-8")]
