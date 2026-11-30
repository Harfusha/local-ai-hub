import asyncio

import pytest
from pathlib import Path

from local_ai_hub import mcp_server
from local_ai_hub.operation_contracts import validate_operation_arguments
from local_ai_hub.mcp_server import mcp


def _call_tool(name, arguments):
    return asyncio.run(mcp.call_tool(name, arguments))


def _use_active_operational_mode(monkeypatch):
    from local_ai_hub.operational_mode import OperationalModeSnapshot

    snapshot = OperationalModeSnapshot("active", 1, None)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _state_dir: snapshot)


def test_repo_split_changes_defaults_to_summary(monkeypatch, tmp_path):
    captured = {}

    def capture(action, root, query, diff, task, workspace, path, base, staged, dry_run, max_tokens, evidence, mode, *args, **kwargs):
        captured["mode"] = mode
        return {"success": True}

    monkeypatch.setattr(mcp_server, "_local_ai_repo_impl", capture)
    _use_active_operational_mode(monkeypatch)

    _call_tool("local_ai_repo", {"action": "split_changes", "root": str(tmp_path)})

    assert captured["mode"] == "summary"


def test_mcp_module_comes_from_current_checkout():
    expected = Path(__file__).resolve().parents[2] / "src" / "local_ai_hub" / "mcp_server.py"
    assert Path(mcp_server.__file__).resolve() == expected.resolve()


@pytest.mark.parametrize("profile", ["standard", "debug"])
def test_response_profile_does_not_raise_explicit_budget(profile):
    budget, actual_profile, _, _ = mcp_server._response_budget(
        "repo", {"max_response_tokens": 128, "response_profile": profile},
    )

    assert actual_profile == profile
    assert budget == 128


def test_response_budget_contract_accepts_none_and_rejects_invalid_explicit_values():
    from local_ai_hub.operation_contracts import operation_parameters_schema

    schema = operation_parameters_schema("local_ai_repo")["properties"]["max_response_tokens"]
    assert schema["type"] == ["integer", "null"]
    assert schema["minimum"] == 128
    assert schema["default"] is None
    assert validate_operation_arguments(
        "local_ai_repo", "search", {"query": "Widget", "max_response_tokens": None},
    ) is None
    for value in (True, 0, 127, "128", 128.0):
        assert validate_operation_arguments(
            "local_ai_repo", "search", {"query": "Widget", "max_response_tokens": value},
        ) is not None




def test_repo_accepts_canonical_root_and_query_keywords(monkeypatch, tmp_path):
    captured = {}

    def capture(action, root, query, *args, **kwargs):
        captured.update(action=action, root=root, query=query)
        return {"success": True}

    monkeypatch.setattr(mcp_server, "_local_ai_repo_impl", capture)

    mcp_server.local_ai_repo(action="search", root=str(tmp_path), query="needle")

    assert captured == {"action": "search", "root": str(tmp_path), "query": "needle"}


def test_repo_accepts_canonical_diagnose_query(monkeypatch, tmp_path):
    captured = {}

    class DummyClient:
        def post(self, url, payload, **kwargs):
            if url == "/api/repo/diagnose":
                captured.update(url=url, payload=payload)
            return {"success": True}

    monkeypatch.setattr(mcp_server, "CLIENT", DummyClient())

    mcp_server.local_ai_repo(
        action="diagnose", root=str(tmp_path), query="inspect this diff",
    )

    assert captured["url"] == "/api/repo/diagnose"
    assert captured["payload"]["text"] == "inspect this diff"


def test_repo_forwards_canonical_changed_paths_and_phase(monkeypatch, tmp_path):
    captured = {}

    class DummyClient:
        def post(self, url, payload, **kwargs):
            if url == "/api/context/pack":
                captured.update(url=url, payload=payload)
            return {"success": True, "context": "ok"}

    monkeypatch.setattr(mcp_server, "CLIENT", DummyClient())

    result = mcp_server.local_ai_repo(
        action="context",
        root=str(tmp_path),
        task_id="task_context_normalization",
        query="find changes",
        changed_paths=["src/changed.py"],
        phase="review",
        focus=["src/focus.py"],
        guarded=True,
    )

    assert captured.get("url") == "/api/context/pack", repr(result)
    assert captured["payload"]["changed_paths"] == ["src/changed.py"]
    assert captured["payload"]["task_id"] == "task_context_normalization"
    assert captured["payload"]["phase"] == "review"






@pytest.mark.parametrize("alias,value", [
    ("cwd", "."), ("symbol", "Widget.run"), ("paths", ["module.py"]), ("files", ["module.py"]),
])
def test_repo_registered_wrapper_rejects_aliases_before_client(monkeypatch, alias, value):
    calls = []
    _use_active_operational_mode(monkeypatch)
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_kwargs: None)

    class DummyClient:
        def post(self, url, payload, **kwargs):
            calls.append((url, payload))
            return {"success": True}

    monkeypatch.setattr("local_ai_hub.mcp_server.CLIENT", DummyClient())
    result = _call_tool("local_ai_repo", {
        "action": "search", "root": ".", "query": "Widget.run", alias: value,
    })

    assert calls == []
    assert "unsupported" in str(result).lower() or "unexpected" in str(result).lower()


@pytest.mark.parametrize("alias,value", [
    ("cwd", "."), ("unknown_kwarg", "Widget.run"),
])
def test_repo_direct_python_call_rejects_alias_keyword(monkeypatch, alias, value):
    _use_active_operational_mode(monkeypatch)
    with pytest.raises(TypeError):
        mcp_server.local_ai_repo(action="search", root=".", query="Widget.run", **{alias: value})


def test_repo_direct_python_call_accepts_normalized_arguments(monkeypatch):
    _use_active_operational_mode(monkeypatch)
    with pytest.raises(TypeError):
        mcp_server.local_ai_repo(action="callers", root=str(Path(".").resolve()), symbol="Widget.run")


def test_repo_direct_python_call_accepts_paths_and_files(monkeypatch):
    _use_active_operational_mode(monkeypatch)
    for alias in ("paths", "files"):
        with pytest.raises(TypeError):
            mcp_server.local_ai_repo(action="affected_tests", root=".", **{alias: ["src/app.py"]})


def test_coord_direct_python_call_accepts_normalized_arguments(monkeypatch):
    calls = []
    _use_active_operational_mode(monkeypatch)

    class DummyClient:
        def coord(self, action, **kwargs):
            calls.append((action, kwargs))
            return {"success": True}

    monkeypatch.setattr("local_ai_hub.mcp_server.CLIENT", DummyClient())
    with pytest.raises(TypeError):
        mcp_server.local_ai_coord(action="plan_board_view", root=".", plan="plan_123")
    mcp_server.local_ai_coord(action="task_get", root=".", task_id="task_abc")
    assert calls[-1][1].get("task_id") == "task_abc"


def test_repo_schema_excludes_aliases_and_allows_relation_pagination():
    from local_ai_hub.operation_contracts import (
        operation_parameters_schema, operation_tool_input_schema, validate_operation_arguments,
    )

    properties = operation_parameters_schema("local_ai_repo")["properties"]
    assert not {"cwd", "symbol", "paths", "files"} & set(properties)
    input_schema = operation_tool_input_schema("local_ai_repo")
    assert input_schema["additionalProperties"] is False
    for action in ("callers", "callees", "implementations"):
        assert validate_operation_arguments(
            "local_ai_repo", action, {"limit": 2, "offset": 4},
        ) is None
        assert validate_operation_arguments(
            "local_ai_repo", action, {"limit": True, "offset": 0},
        ) is not None
