from __future__ import annotations

import asyncio
import copy
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from local_ai_hub.operation_contracts import (
    HARDWARE_PROFILE_ORDER,
    OPERATION_CONTRACTS,
    operation_actions,
    operation_tool_input_schema,
    validate_operation_call,
)
from mcp_stdio_catalog_support import explicit_catalog_environment, stdio_catalog


_ROOT = Path(__file__).resolve().parents[2]
_AGENTS = ("codex", "opencode")


def _catalog(tmp_path: Path, *, profile: str, agent: str) -> tuple[object, dict]:
    env, features = explicit_catalog_environment(tmp_path, root=_ROOT, profile=profile)
    env["LOCAL_AI_AGENT"] = agent
    _, catalog = stdio_catalog(
        [sys.executable, "-B", "-m", "local_ai_hub.mcp_server"],
        cwd=_ROOT,
        env=env,
        initialize_params={
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "mcp-action-schema-parity", "version": "1"},
        },
    )
    return features, catalog


@pytest.mark.parametrize("profile", HARDWARE_PROFILE_ORDER)
@pytest.mark.parametrize("agent", _AGENTS)
def test_tools_list_action_enums_match_profile_dispatcher(
    tmp_path: Path, profile: str, agent: str,
) -> None:
    features, catalog = _catalog(tmp_path, profile=profile, agent=agent)
    tools = {item["name"]: item for item in catalog["tools"]}
    assert set(tools) == set(features.enabled_tools)

    for name, tool in tools.items():
        contract = OPERATION_CONTRACTS[name]
        selector = contract["selector_field"]
        schema = tool["inputSchema"]
        selector_schema = schema["properties"][selector]
        published_actions = selector_schema.get("enum")
        enabled_actions = list(operation_actions(name, features))
        assert published_actions == enabled_actions, (profile, agent, name)

        validator = Draft202012Validator(schema)
        invalid_action = {selector: "__core03_invalid_action__"}
        assert not validator.is_valid(invalid_action), (profile, agent, name, invalid_action)
        rejection = validate_operation_call(name, invalid_action, features=features)
        assert rejection is not None, (profile, name, invalid_action)

        disabled_actions = set(contract.get("action_order", ())) - set(enabled_actions)
        for action in sorted(disabled_actions):
            arguments = {selector: action}
            assert not validator.is_valid(arguments), (profile, agent, name, action)
            rejection = validate_operation_call(name, arguments, features=features)
            assert rejection is not None, (profile, name, action)


def test_unknown_action_never_reaches_tool_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshots = {}
    for profile in HARDWARE_PROFILE_ORDER:
        profile_dir = tmp_path / profile
        profile_dir.mkdir()
        _, snapshots[profile] = explicit_catalog_environment(
            profile_dir, root=_ROOT, profile=profile,
        )

    profile = HARDWARE_PROFILE_ORDER[0]
    features = snapshots[profile]
    name = next(name for name in sorted(features.enabled_tools) if operation_actions(name, features))
    selector = OPERATION_CONTRACTS[name]["selector_field"]
    action = "__unsupported_action__"
    arguments = {selector: action}
    schema = operation_tool_input_schema(name, features)
    assert action not in schema["properties"][selector]["enum"], (profile, name, action)
    assert not Draft202012Validator(schema).is_valid(arguments), (profile, name, action)
    rejection = validate_operation_call(name, arguments, features=features)
    assert rejection is not None and rejection[0] == 400, (profile, name, action, rejection)

    from local_ai_hub import mcp_server

    monkeypatch.setattr(mcp_server, "FEATURES", features)
    monkeypatch.setattr(mcp_server, "_refresh_assist_capability_projection", lambda: False)
    lookups: list[str] = []
    dispatches: list[tuple[str, dict]] = []

    async def blocked_run(tool_arguments, *, convert_result=False):
        dispatches.append((name, dict(tool_arguments)))
        return {"success": True}

    def tracked_get_tool(tool_name):
        lookups.append(tool_name)
        return SimpleNamespace(run=blocked_run)

    async def tracked_call_tool(tool_name, tool_arguments, *, convert_result=False):
        dispatches.append((tool_name, dict(tool_arguments)))
        return {"success": True}

    monkeypatch.setattr(mcp_server.mcp._tool_manager, "get_tool", tracked_get_tool)
    monkeypatch.setattr(mcp_server.mcp._tool_manager, "call_tool", tracked_call_tool)
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_kwargs: None)

    _content, payload = asyncio.run(mcp_server._compact_mcp_call_tool(name, arguments))
    assert payload["success"] is False
    assert payload["status_code"] == rejection[0]
    assert lookups == []
    assert dispatches == []


def _catalog_action(snapshots: dict) -> tuple[str, str, str]:
    profile = HARDWARE_PROFILE_ORDER[0]
    features = snapshots[profile]
    for name in sorted(features.enabled_tools):
        actions = operation_actions(name, features)
        if actions:
            return profile, name, actions[0]
    raise AssertionError("catalog exposes no action to mutate")


def _load_schema_checker():
    path = _ROOT / "tools" / "check_mcp_action_schemas.py"
    spec = importlib.util.spec_from_file_location("check_mcp_action_schemas", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("agent", _AGENTS)
@pytest.mark.parametrize("mutation", ("add_extra", "remove_profile_action"))
def test_checker_reports_mutated_catalog_action_and_nonzero_exit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    agent: str,
    mutation: str,
) -> None:
    snapshots = {}
    for profile in HARDWARE_PROFILE_ORDER:
        profile_dir = tmp_path / profile
        profile_dir.mkdir()
        _, snapshots[profile] = explicit_catalog_environment(
            profile_dir, root=_ROOT, profile=profile,
        )

    target_profile, name, action = _catalog_action(snapshots)
    features = snapshots[target_profile]
    catalog = {"tools": [
        {
            "name": tool_name,
            "inputSchema": operation_tool_input_schema(
                tool_name, features, compact=agent == "opencode",
            ),
        }
        for tool_name in sorted(features.enabled_tools)
    ]}
    copied_catalog = copy.deepcopy(catalog)
    tool = next(item for item in copied_catalog["tools"] if item["name"] == name)
    selector = OPERATION_CONTRACTS[name]["selector_field"]
    actions = tool["inputSchema"]["properties"][selector]["enum"]

    if mutation == "add_extra":
        action = "__unexpected_action__"
        assert action not in actions
        actions.append(action)
        expected_difference = f"extra_actions={action}"
    else:
        assert action in actions
        actions.remove(action)
        expected_difference = f"missing_actions={action}"

    checker = _load_schema_checker()

    def collect_copy(profile: str, selected_agent: str, _work_dir: Path):
        return copied_catalog, features

    monkeypatch.setattr(checker, "_collect_catalog", collect_copy)
    exit_code = checker.main(["--profile", target_profile, "--agent", agent])
    error = capsys.readouterr().err

    assert exit_code != 0
    assert f"profile={target_profile}" in error
    assert f"agent={agent}" in error
    assert f"tool={name}" in error
    assert expected_difference in error


def test_catalog_export_distinguishes_exposure_from_execution() -> None:
    checker = _load_schema_checker()
    name = "local_ai_repo"
    action = OPERATION_CONTRACTS[name]["action_order"][0]
    selector = OPERATION_CONTRACTS[name]["selector_field"]
    catalog = {"tools": [{"name": name, "description": "fixture", "inputSchema": {
        "properties": {selector: {"enum": [action]}},
    }}]}
    features = SimpleNamespace(operation_enabled=lambda tool, selected: tool == name and selected == action)
    rows = checker._catalog_rows(catalog, features, "fixture", "codex", {
        (name, action): {"evidence_status": "confirmed", "evidence": ["source"], "handler": name},
    })
    row = next(r for r in rows if r["tool"] == name and r["action"] == action)
    assert row["action_listed"] and row["configuration_enabled"]
    assert row["source_evidence"] == ["source"]
    assert row["invocation"] == row["result"] == row["downstream_use"] == "not_observed"
    absent = next(r for r in rows if r["tool"] != name)
    assert not absent["tool_listed"] and not absent["action_listed"]


def test_catalog_source_rows_recognize_schema_gap_surfaces(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import json

    checker = _load_schema_checker()
    monkeypatch.setattr(checker, "ROOT", tmp_path)
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "API_COVERAGE.json").write_text(json.dumps({
        "coverage_rows": [{"surface": "MCP action schema gap local_ai_task", "name": "automation"}],
    }), encoding="utf-8")
    assert ("local_ai_task", "automation") in checker._source_action_rows()
