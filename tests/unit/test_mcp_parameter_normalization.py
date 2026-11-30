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
def test_explicit_small_response_budget_is_not_silently_raised(profile):
    budget, actual_profile, _, _ = mcp_server._response_budget(
        "repo", {"max_response_tokens": 128, "response_profile": profile},
    )

    assert actual_profile == profile
    assert budget == 128


def test_response_budget_contract_accepts_soft_limits_and_rejects_invalid_values():
    from local_ai_hub.operation_contracts import operation_parameters_schema

    schema = operation_parameters_schema("local_ai_repo")["properties"]["max_response_tokens"]
    assert schema["type"] == ["integer", "null"]
    assert schema["minimum"] == 128
    assert schema["default"] is None
    assert validate_operation_arguments(
        "local_ai_repo", "search", {"query": "Widget", "max_response_tokens": None},
    ) is None
    for value in (128,):
        assert validate_operation_arguments(
            "local_ai_repo", "search", {"query": "Widget", "max_response_tokens": value},
        ) is None
    for value in (True, "128", 128.0, -1, 0, 1, 127):
        assert validate_operation_arguments(
            "local_ai_repo", "search", {"query": "Widget", "max_response_tokens": value},
        ) is not None


<<<<<<< HEAD
<<<<<<< HEAD
@pytest.mark.parametrize("budget", [0, 64])
def test_registered_tool_rejects_explicit_small_response_budget_before_http(monkeypatch, budget):
    _use_active_operational_mode(monkeypatch)
    called = False

    class DummyClient:
        def get(self, *_args, **_kwargs):
            nonlocal called
            called = True
            return {"success": True}

    monkeypatch.setattr(mcp_server, "CLIENT", DummyClient())
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_kwargs: None)
    result = _call_tool("local_ai_status", {"max_response_tokens": budget})

    assert result[1]["success"] is False
    assert "must be at least 128" in result[1]["error"]
    assert called is False


def test_context_accepts_common_phase_aliases():
    for phase in ("", "plan", "planning", "discover", "discovery", "edit",
=======
def test_context_accepts_common_phase_aliases():
    for phase in ("plan", "planning", "discover", "discovery", "edit",
>>>>>>> origin/feat/native-desktop-hub
=======
def test_context_accepts_common_phase_aliases():
    for phase in ("plan", "planning", "discover", "discovery", "edit",
>>>>>>> codex/pr9-v4-completion
                  "implementation", "review", "test", "testing", "handoff"):
        assert validate_operation_arguments(
            "local_ai_repo", "context", {"query": "Widget", "phase": phase},
        ) is None
    assert validate_operation_arguments(
        "local_ai_repo", "context", {"query": "Widget", "phase": "discovery"},
    ) is None
    error = validate_operation_arguments(
        "local_ai_repo", "context", {"query": "Widget", "phase": "bogus"},
    )
<<<<<<< HEAD
<<<<<<< HEAD
    assert error is not None and "must be one of empty string, plan, planning" in error
    assert "must be one of" in error


def test_context_dispatch_accepts_empty_phase_as_unspecified(monkeypatch, tmp_path):
    captured = {}

    class DummyClient:
        def post(self, url, payload, **kwargs):
            if url == "/api/context/pack":
                captured.update(url=url, payload=payload)
            return {"success": True, "context": "partial context"}

    monkeypatch.setattr(mcp_server, "CLIENT", DummyClient())

    result = mcp_server.local_ai_repo(
        action="context", root=str(tmp_path), query="inspect source", phase="",
    )

    assert result["success"] is True
    assert captured["url"] == "/api/context/pack"
    assert "phase" not in captured["payload"]
=======
    assert error is not None and "must be one of plan, planning" in error
=======
    assert error is not None and "must be one of plan, planning" in error
    assert "must be one of ," not in error
>>>>>>> codex/pr9-v4-completion
    empty_phase_error = validate_operation_arguments(
        "local_ai_repo", "context", {"query": "Widget", "phase": ""},
    )
    assert empty_phase_error == error
<<<<<<< HEAD
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion


def test_context_dispatch_normalizes_phase_alias_without_task_identity(monkeypatch, tmp_path):
    captured = {}

    class DummyClient:
        def post(self, url, payload, **kwargs):
            if url == "/api/context/pack":
                captured.update(url=url, payload=payload)
            return {"success": True, "context": "partial context"}

    monkeypatch.setattr(mcp_server, "CLIENT", DummyClient())

    result = mcp_server.local_ai_repo(
        action="context", root=str(tmp_path), query="inspect source", phase="discovery",
        focus=["src/example.py"],
    )

    assert result["success"] is True
    assert captured["url"] == "/api/context/pack"
    assert captured["payload"]["phase"] == "discover"
    assert captured["payload"].get("guarded", False) is False
    assert captured["payload"].get("task_id", "") == ""


def test_task_create_requires_canonical_contract():
    assert validate_operation_arguments(
<<<<<<< HEAD
        "local_ai_coord", "task_create", {"root": "C:/repo", "contract": {"goal": "Fix agent responses"}},
=======
        "local_ai_coord", "task_create", {"root": "C:/repo", "contract": {
            "goal": "Fix agent responses", "acceptance_criteria": ["Fix the contract behavior"],
        }},
>>>>>>> codex/pr9-v4-completion
    ) is None
    for field in ("goal", "objective", "task"):
        assert validate_operation_arguments(
            "local_ai_coord", "task_create", {"root": "C:/repo", field: "Fix agent responses"},
        ) is not None
<<<<<<< HEAD
<<<<<<< HEAD
    assert validate_operation_arguments(
        "local_ai_coord", "task_create", {"root": "C:/repo", "objective": "Fix agent responses"},
    ) == "task_create does not accept objective; use contract.goal"
=======
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion


def test_registered_task_create_contract_passes_public_mcp_dispatch(monkeypatch, tmp_path):
    _use_active_operational_mode(monkeypatch)
    captured = {}

    class DummyClient:
        def coord(self, **kwargs):
            captured.update(kwargs)
            return {"success": True, "task_id": "task-public-dispatch"}

    monkeypatch.setattr(mcp_server, "CLIENT", DummyClient())
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_kwargs: None)
    result = _call_tool("local_ai_coord", {
        "action": "task_create", "root": str(tmp_path),
        "contract": {
            "goal": "Fix agent responses", "acceptance_criteria": ["preserve pagination"],
            "scope": "repository", "description": "Keep useful partial pages",
        },
    })

    assert result[1]["success"] is True, result[1]
    assert captured["contract"]["goal"] == "Fix agent responses"
    assert captured["contract"]["acceptance_criteria"] == ["preserve pagination"]
    assert captured["contract"]["scope"] == "repository"
    assert captured["contract"]["description"] == "Keep useful partial pages"


def test_registered_task_create_rejects_flat_objective_before_dispatch(monkeypatch, tmp_path):
    _use_active_operational_mode(monkeypatch)
    called = False

    class DummyClient:
        def coord(self, **kwargs):
            nonlocal called
            called = True
            return {"success": True}

    monkeypatch.setattr(mcp_server, "CLIENT", DummyClient())
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_kwargs: None)
    result = _call_tool("local_ai_coord", {
        "action": "task_create", "root": str(tmp_path), "objective": "Fix agent responses",
    })

    assert result[1]["success"] is False
<<<<<<< HEAD
<<<<<<< HEAD
    assert result[1]["error"] == "task_create does not accept objective; use contract.goal"
    assert called is False


@pytest.mark.parametrize(("phase", "normalized"), [("planning", "plan"), ("", None)])
def test_registered_context_phase_passes_public_mcp_dispatch(monkeypatch, tmp_path, phase, normalized):
=======
=======
>>>>>>> codex/pr9-v4-completion
    assert "unexpected argument" in result[1]["error"]
    assert called is False


def test_registered_context_phase_alias_passes_public_mcp_dispatch(monkeypatch, tmp_path):
<<<<<<< HEAD
>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-completion
    _use_active_operational_mode(monkeypatch)
    captured = {}

    class DummyClient:
        def post(self, url, payload, **_kwargs):
            captured.update(url=url, payload=payload)
            return {"success": True, "context": "bounded context"}

    monkeypatch.setattr(mcp_server, "CLIENT", DummyClient())
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_kwargs: None)
    result = _call_tool("local_ai_repo", {
<<<<<<< HEAD
<<<<<<< HEAD
        "action": "context", "root": str(tmp_path), "query": "renderer cache", "phase": phase,
=======
        "action": "context", "root": str(tmp_path), "query": "renderer cache", "phase": "planning",
>>>>>>> origin/feat/native-desktop-hub
=======
        "action": "context", "root": str(tmp_path), "query": "renderer cache", "phase": "planning",
>>>>>>> codex/pr9-v4-completion
    })

    assert result[1]["success"] is True, result[1]
    assert captured["url"] == "/api/context/pack"
<<<<<<< HEAD
<<<<<<< HEAD
    if normalized is None:
        assert "phase" not in captured["payload"]
    else:
        assert captured["payload"]["phase"] == normalized
=======
    assert captured["payload"]["phase"] == "plan"
>>>>>>> origin/feat/native-desktop-hub
=======
    assert captured["payload"]["phase"] == "plan"
>>>>>>> codex/pr9-v4-completion


def test_registered_context_phase_rejection_is_readable_and_pre_dispatch(monkeypatch, tmp_path):
    _use_active_operational_mode(monkeypatch)
    called = False

    class DummyClient:
        def post(self, *_args, **_kwargs):
            nonlocal called
            called = True
            return {"success": True}

    monkeypatch.setattr(mcp_server, "CLIENT", DummyClient())
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_kwargs: None)
    result = _call_tool("local_ai_repo", {
        "action": "context", "root": str(tmp_path), "query": "renderer cache", "phase": "bogus",
    })

    assert result[1]["success"] is False
<<<<<<< HEAD
<<<<<<< HEAD
    assert "must be one of empty string, plan, planning" in result[1]["error"]
=======
    assert "must be one of plan, planning" in result[1]["error"]
>>>>>>> origin/feat/native-desktop-hub
=======
    assert "must be one of plan, planning" in result[1]["error"]
>>>>>>> codex/pr9-v4-completion
    assert called is False


def test_registered_guarded_context_schema_reports_required_task_id(monkeypatch):
    from local_ai_hub.operation_contracts import operation_input_schema

    schema = operation_input_schema("local_ai_repo", "context")
    assert any(
        rule.get("if", {}).get("properties", {}).get("guarded", {}).get("const") is True
        and "task_id" in rule.get("then", {}).get("required", ())
        for rule in schema.get("allOf", ())
    )


def test_registered_guarded_context_without_task_id_fails_before_http_dispatch(monkeypatch, tmp_path):
    _use_active_operational_mode(monkeypatch)
    called = False

    class DummyClient:
        def post(self, *_args, **_kwargs):
            nonlocal called
            called = True
            return {"success": True}

    monkeypatch.setattr(mcp_server, "CLIENT", DummyClient())
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_kwargs: None)
    result = _call_tool("local_ai_repo", {
        "action": "context", "root": str(tmp_path), "query": "renderer cache", "guarded": True,
    })

    assert result[1]["success"] is False
    assert result[1]["error"] == "guarded context requires a non-empty task_id"
    assert called is False


def test_task_create_direct_dispatch_requires_contract_goal(monkeypatch, tmp_path):
    called = False

    class DummyClient:
        def coord(self, **kwargs):
            nonlocal called
            called = True
            return {"success": True, "task_id": "task-1"}

    monkeypatch.setattr(mcp_server, "CLIENT", DummyClient())
    result = mcp_server.local_ai_coord(
        action="task_create", root=str(tmp_path), task="Fix agent response contracts",
    )

    assert result["success"] is False
<<<<<<< HEAD
    assert result["error"] == "task_create requires contract.goal"
=======
    assert result["error"] == "task_create requires a contract with a non-empty goal"
>>>>>>> codex/pr9-v4-completion
    assert called is False


def test_context_focus_without_identity_does_not_force_guard(monkeypatch, tmp_path):
    captured = {}

    class DummyClient:
        def post(self, url, payload, **kwargs):
            if url == "/api/context/pack":
                captured.update(url=url, payload=payload)
            return {"success": False, "error": "stub"}

    monkeypatch.setattr(mcp_server, "CLIENT", DummyClient())
    mcp_server.local_ai_repo(
        action="context", root=str(tmp_path), query="needle",
        focus=["sample.py"], changed_paths=["sample.py"],
    )

    assert captured["url"] == "/api/context/pack"
    assert captured["payload"].get("guarded", False) is False
    assert captured["payload"]["focus"] == ["sample.py"]
    assert captured["payload"]["changed_paths"] == ["sample.py"]
    assert "task_id" not in captured["payload"]
    assert "base" not in captured["payload"]
    assert "token_budget" not in captured["payload"]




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
