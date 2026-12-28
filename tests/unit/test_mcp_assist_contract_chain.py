"""End-to-end contract checks for MCP `local_ai_task(action='assist')` and schema scoping."""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path

import anyio
import pytest
from jsonschema import Draft202012Validator
from mcp import ClientSession, types
from mcp.client.stdio import StdioServerParameters, stdio_client

from local_ai_hub import mcp_server
from local_ai_hub.features import FeatureSet
from local_ai_hub.generator import (
    generate_global_policy,
    generate_mcp_tool_schemas,
    generate_skill_markdown,
)
from local_ai_hub.mcp_tool_descriptions import describe_task
from local_ai_hub.mcp_tools_task import local_ai_task
from local_ai_hub.operation_contracts import (
    ASSIST_PURPOSE_MAX_LENGTH,
    ASSIST_PURPOSE_PATTERN,
    EXECUTION_BUDGET_ACTIONS,
    HARDWARE_PROFILE_ORDER,
    OPERATION_CONTRACTS,
    _ACTION_SCOPED_FIELDS,
    assist_purpose_error,
    operation_actions,
    operation_tool_input_schema,
    validate_operation_call,
)
from local_ai_hub.operational_mode import OperationalModeSnapshot
from local_ai_hub.service_bounded_assist import ServiceBoundedAssistMixin
from mcp_stdio_catalog_support import explicit_catalog_environment

_ROOT = Path(__file__).resolve().parents[2]


def _assist_features() -> FeatureSet:
    return FeatureSet({
        "hardware": {"profile": "high"},
        "ollama": {"enabled": True},
        "features": {"tasks": True, "local_semantic_analysis": True},
        "models": {"fast_code": "test-model"},
    })


def test_operation_contracts_single_source_invariants() -> None:
    """No duplicate allowed entries or _ACTION_SCOPED_FIELDS contradicting closed allowed sets."""
    for tool, contract in OPERATION_CONTRACTS.items():
        budget_actions = EXECUTION_BUDGET_ACTIONS.get(tool, frozenset())
        scoped = _ACTION_SCOPED_FIELDS.get(tool, {})
        for action, spec in contract["actions"].items():
            allowed = spec.get("allowed")
            if allowed is None:
                continue
            allowed_set = set(allowed)
            assert len(allowed) == len(allowed_set), f"duplicate allowed field in {tool}.{action}"
            if action in budget_actions:
                assert "execution_budget" in allowed_set, f"missing execution_budget in {tool}.{action}"
            for field, scoped_actions in scoped.items():
                if field == "execution_budget":
                    continue
                assert not (action in scoped_actions and field not in allowed_set), (
                    f"{tool}.{action} listed in _ACTION_SCOPED_FIELDS[{field!r}] but absent from allowed"
                )


@pytest.mark.parametrize("compact", [False, True])
def test_assist_schema_exposes_exact_contract_and_rejects_forbidden_fields(compact: bool) -> None:
    features = _assist_features()
    schema = operation_tool_input_schema("local_ai_task", features, compact=compact)
    props = schema["properties"]

    assert props["purpose"]["pattern"] == ASSIST_PURPOSE_PATTERN
    assert props["purpose"]["maxLength"] == ASSIST_PURPOSE_MAX_LENGTH
    assert ASSIST_PURPOSE_PATTERN in props["purpose"]["description"]
    assert "2-64 chars" in props["purpose"]["description"]
    assert "Omit for actions that do not accept delivery" in props["delivery"]["description"]
    assert "Valid only for actions:" in props["delivery"]["description"]
    assert "assist" not in props["delivery"]["description"].split("Valid only for actions:", 1)[1]
    assert "assist:" in props["action"]["description"]
    assert "classify" in props["labels"]["description"]
    assert "extract" in props["fields"]["description"]

    validator = Draft202012Validator(schema)
    valid = {"action": "assist", "task_kind": "summarize", "purpose": "summary", "text": "hello"}
    assert validator.is_valid(valid)
    assert validate_operation_call("local_ai_task", valid, features) is None

    for field, bad_value in (
        ("delivery", "sync"),
        ("latency_budget_ms", 100),
        ("conversation", True),
        ("profile", "fast"),
        ("task_id", "task_123"),
        ("root", str(_ROOT)),
        ("context", "extra"),
        ("task", "summarize"),
        ("request_id", "req_123"),
    ):
        bad = {**valid, field: bad_value}
        assert not validator.is_valid(bad), (compact, field)
        result = validate_operation_call("local_ai_task", bad, features)
        assert result is not None and result[0] == 400
        assert f"{field} is not valid for action='assist'" in result[1]
        assert f"omit {field}" in result[1]


@pytest.mark.parametrize(
    "purpose, expected_fragment",
    [
        (123, "must be a string"),
        ("a", "length 1 is outside 2-64 chars"),
        ("a" * 65, "length 65 is outside 2-64 chars"),
        ("Summarize diff please", "invalid format"),
        ("UPPER_CASE", "invalid format"),
        ("1bad_start", "invalid format"),
    ],
)
def test_assist_purpose_errors_are_consistent_across_contract_and_service(
    purpose: object, expected_fragment: str,
) -> None:
    expected = assist_purpose_error(purpose)
    assert expected is not None and expected_fragment in expected
    assert ASSIST_PURPOSE_PATTERN in expected

    features = _assist_features()
    call_err = validate_operation_call(
        "local_ai_task",
        {"action": "assist", "task_kind": "summarize", "purpose": purpose, "text": "hello"},
        features,
    )
    assert call_err == (400, expected)

    class _DummyService(ServiceBoundedAssistMixin):
        config = {"models": {"fast_code": "test-model"}}

    service_err = _DummyService().assist(
        {"task_kind": "summarize", "purpose": purpose, "text": "hello"},
    )
    assert service_err["success"] is False
    assert service_err["status_code"] == 400
    assert service_err["error_code"] == "invalid_assist_purpose"
    assert service_err["terminal"] is True
    assert service_err["retryable"] is False
    assert service_err["error"] == expected


def test_direct_python_assist_scope_mismatch_names_offending_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    features = _assist_features()
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    monkeypatch.setattr(features, "has_any_model", lambda: True)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _dir: OperationalModeSnapshot("active", 0, None))

    result = local_ai_task(
        action="assist", task_kind="summarize", purpose="summary", text="hello",
        delivery="async", root=str(_ROOT),
    )
    assert result["success"] is False
    assert result["status_code"] == 400
    assert result["error_code"] == "assist_scope_mismatch"
    assert result["terminal"] is True
    assert result["retryable"] is False
    assert "delivery" in result["error"] and "root" in result["error"]


@pytest.mark.parametrize("profile", HARDWARE_PROFILE_ORDER)
def test_generated_guidance_matches_profile_assist_availability(profile: str) -> None:
    cfg = {
        "hardware": {"profile": profile},
        "ollama": {"enabled": True},
        "features": {"tasks": True, "local_semantic_analysis": True},
        "models": {"fast_code": "test-model"},
    }
    fs = FeatureSet(cfg)
    actions = operation_actions("local_ai_task", fs)
    skill = generate_skill_markdown(cfg)
    policy = generate_global_policy(cfg)
    description = describe_task(
        fs, False, lambda acts: f" Actions: {', '.join(acts)}.", lambda *_: "", lambda *_: "",
    )
    if "assist" in actions:
        assert "with task kind, purpose, language and input" not in skill
        assert 'task_kind="summarize", purpose="summary", text="..."' in skill
        assert ASSIST_PURPOSE_PATTERN in skill
        assert ASSIST_PURPOSE_PATTERN in description
        assert "omit delivery" in description
    else:
        assert 'action="assist"' not in skill
        assert 'action="assist"' not in policy
        assert "For assist," not in description


def test_disabled_tasks_profile_does_not_advertise_assist() -> None:
    cfg = {"hardware": {"profile": "cpu"}, "features": {"tasks": False, "local_semantic_analysis": False}}
    skill = generate_skill_markdown(cfg)
    schemas = generate_mcp_tool_schemas(cfg)
    assert 'action="assist"' not in skill
    if "local_ai_task" in schemas:
        assert "assist" not in schemas["local_ai_task"]["parameters"]["properties"]["action"]["enum"]


@pytest.mark.parametrize("mode", ["gaming", "maintenance", "preprocessing"])
def test_mode_pause_is_transient_unlike_terminal_validation_error(
    monkeypatch: pytest.MonkeyPatch, mode: str,
) -> None:
    features = _assist_features()
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    monkeypatch.setattr(features, "has_any_model", lambda: True)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _dir: OperationalModeSnapshot(mode, 0, None))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)

    _content, paused = asyncio.run(mcp_server._compact_mcp_call_tool(
        "local_ai_task",
        {"action": "assist", "task_kind": "summarize", "purpose": "summary", "text": "hello"},
    ))
    assert paused["success"] is False
    assert paused["terminal"] is False
    assert paused["retryable"] is True
    assert paused["operation_not_started"] is True
    assert paused["outcome_unknown"] is False

    _content, bad = asyncio.run(mcp_server._compact_mcp_call_tool(
        "local_ai_task",
        {"action": "assist", "task_kind": "summarize", "purpose": "summary", "text": "hello", "delivery": "sync"},
    ))
    assert bad["success"] is False
    assert bad["status_code"] == 400
    assert bad["terminal"] is True
    assert bad["retryable"] is False


@pytest.mark.parametrize("agent", ["codex", "antigravity"])
def test_real_stdio_mcp_handshake_rejects_invalid_assist_without_inference(
    tmp_path: Path, agent: str,
) -> None:
    env, _features = explicit_catalog_environment(tmp_path, root=_ROOT, profile="high")
    cfg_path = Path(env["LOCAL_AI_CONFIG"])
    cfg_path.write_text(cfg_path.read_text(encoding="utf-8") + '\n[models]\nfast_code = "test-model"\n', encoding="utf-8")
    env["LOCAL_AI_AGENT"] = agent
    params = StdioServerParameters(
        command=sys.executable,
        args=["-B", "-m", "local_ai_hub.mcp_server"],
        cwd=str(_ROOT),
        env=env,
    )

    async def run() -> None:
        with tempfile.TemporaryFile(mode="w+b") as stderr:
            async with stdio_client(params, errlog=stderr) as (read, write):
                async with ClientSession(read, write) as session:
                    with anyio.fail_after(20):
                        await session.send_request(
                            types.ClientRequest(types.InitializeRequest(
                                params=types.InitializeRequestParams(
                                    protocolVersion="2025-06-18",
                                    capabilities={},
                                    clientInfo={"name": "assist-contract-check", "version": "1"},
                                ),
                            )),
                            types.InitializeResult,
                        )
                        await session.send_notification(types.ClientNotification(
                            types.InitializedNotification(),
                        ))
                        listed = await session.list_tools()
                        task_tool = next(t for t in listed.tools if t.name == "local_ai_task")
                        schema = task_tool.inputSchema
                        assert "Omit for actions that do not accept delivery" in schema["properties"]["delivery"]["description"]
                        if "assist" not in schema["properties"]["action"]["enum"]:
                            # Unconfigured model manifest omits assist; verify invalid call is still rejected cleanly.
                            res = await session.call_tool("local_ai_task", {
                                "action": "assist", "task_kind": "summarize", "purpose": "summary", "text": "hello",
                            })
                            body = json.loads(res.content[0].text) if res.content else res.structuredContent
                            assert body["success"] is False and body["terminal"] is True and body["retryable"] is False
                            return
                        assert ASSIST_PURPOSE_PATTERN in schema["properties"]["purpose"]["description"]
                        for bad_args, needle in (
                            ({"action": "assist", "task_kind": "summarize", "purpose": "summary", "text": "hello", "delivery": "sync"}, "omit delivery"),
                            ({"action": "assist", "task_kind": "summarize", "purpose": "a" * 70, "text": "hello"}, "length 70 is outside 2-64 chars"),
                            ({"action": "assist", "task_kind": "summarize", "purpose": "Bad Format", "text": "hello"}, "invalid format"),
                        ):
                            res = await session.call_tool("local_ai_task", bad_args)
                            body = json.loads(res.content[0].text) if res.content else res.structuredContent
                            assert body["success"] is False
                            assert body["status_code"] == 400
                            assert body["terminal"] is True
                            assert body["retryable"] is False
                            assert needle in body["error"]

    anyio.run(run)
