import json

import pytest

from local_ai_hub.features import FeatureSet
from local_ai_hub.generator import generate_mcp_tool_schemas
from local_ai_hub.work_executor import _work_validation_summary
from local_ai_hub.work_orchestrator import WorkOrchestrator
from capability_evidence_support import execution_manifest_for_operations


def _config(profile="high", *, qualified=False):
    config = {
        "features": {"bounded_local_work": True},
        "hardware": {"profile": profile},
        "_hardware": {"profile": profile},
        "work_orchestrator": {"enabled": True},
        "models": {"general": "fixture-text"},
    }
    if qualified:
        config["_execution_manifest"] = execution_manifest_for_operations((("local_ai_work", "submit"),))
    return config


def test_submit_is_available_without_benchmark_qualification():
    config = _config("high")
    features = FeatureSet(config)
    schema = generate_mcp_tool_schemas(config)["local_ai_work"]["parameters"]

    assert features.bounded_work_enabled is True
    assert features.operation_enabled("local_ai_work", "submit") is True
    assert "submit" in features.supported_work_actions()
    assert "submit" in schema["properties"]["action"]["enum"]
    assert {"status", "wait", "get", "cancel"}.issubset(schema["properties"]["action"]["enum"])


@pytest.mark.parametrize("value", ["false", 1, None])
def test_execution_flags_do_not_enable_commands_or_work_from_malformed_values(value):
    config = _config()
    config["features"].update(commands=value, work_orchestrator=value)
    features = FeatureSet(config)
    assert not features.commands
    assert not features.bounded_work_enabled
    config = _config()
    config["work_orchestrator"]["enabled"] = value
    config["commands"] = {"enabled": value}
    features = FeatureSet(config)
    assert not features.commands
    assert not features.bounded_work_enabled


def test_current_bounded_work_route_keeps_bounded_mode_schema():
    config = _config(qualified=True)
    features = FeatureSet(config)
    schema = generate_mcp_tool_schemas(config)["local_ai_work"]["parameters"]

    assert "submit" in features.supported_work_actions()
    assert "submit" in schema["properties"]["action"]["enum"]
    submit = next(
        item["then"] for item in schema["allOf"]
        if item["if"]["properties"]["action"].get("const") == "submit"
        and item["then"].get("properties", {}).get("mode", {}).get("const") == "bounded"
    )
    assert submit["properties"]["mode"] == {"type": "string", "const": "bounded"}


def test_bounded_work_actions_follow_effective_profile_and_explicit_permission_not_manifest():
    actions = [FeatureSet(_config(profile)).supported_work_actions() for profile in ("low", "balanced", "medium", "high", "max")]
    assert "submit" not in actions[0] and "continue" not in actions[0]
    assert all("submit" in value and "continue" in value for value in actions[1:])
    assert all({"status", "wait", "get", "cancel"}.issubset(value) for value in actions)
    assert FeatureSet(_config("high", qualified=True)).supported_work_actions() == actions[-1]


def test_explicit_feature_opt_out_disables_submit_without_dispatch(monkeypatch):
    from local_ai_hub import mcp_server, mcp_tools_work

    config = _config()
    config["features"]["bounded_local_work"] = False
    features = FeatureSet(config)
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *_args, **_kwargs: pytest.fail(
        "unqualified submit must not dispatch"
    ))
    result = mcp_tools_work.local_ai_work("submit")
    assert result["error_code"] == "bounded_work_disabled"
    assert result["terminal"] and not result["retryable"]
    assert "submit" not in features.supported_work_actions()


def test_local_submit_dispatches_without_benchmark_manifest(monkeypatch):
    from local_ai_hub import mcp_server, mcp_tools_work

    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet(_config("high")))
    captured = {}

    def post(path, payload, **kwargs):
        captured.update(path=path, payload=payload)
        return {"success": True, "work_id": "wo_test"}

    monkeypatch.setattr(mcp_server.CLIENT, "post", post)
    result = mcp_tools_work.local_ai_work("submit", root="C:/repo", task="Fix the parser", mode="bounded")

    assert result["success"] is True
    assert captured["path"] == "/api/work-orders"
    assert captured["payload"]["action"] == "submit"
    assert captured["payload"]["mode"] == "bounded"


def test_bounded_submit_uses_task_and_safe_budget_defaults(tmp_path, monkeypatch):
    orchestrator = WorkOrchestrator(
        {"hardware": {"profile": "high"}, "work_orchestrator": {"enabled": True}, "models": {"general": "fixture-text"}}, tmp_path / "state",
        object(), None, object(), object(),
    )
    monkeypatch.setattr(orchestrator, "_ensure_workers", lambda: None)
    try:
        result = orchestrator.submit({
            "root": str(tmp_path),
            "task": "Fix the parser",
            "mode": "bounded",
            "allowed_paths": ["src/parser.py"],
        })

        assert result["success"] is True
        schema = generate_mcp_tool_schemas({
            "features": {"bounded_local_work": True},
            "hardware": {"profile": "high"},
            "work_orchestrator": {"enabled": True},
            "models": {"general": "fixture-text"},
        })["local_ai_work"]["parameters"]
        assert "minItems" not in schema["properties"]["approved_commands"]
        row = orchestrator._row(result["work_id"])
        payload = json.loads(row["payload_json"])
        assert payload["acceptance_criteria"] == []
        assert payload["approved_commands"] == []
        assert 1 <= payload["budget"]["max_steps"] <= 8
        assert 30 <= payload["budget"]["max_seconds"] <= 1800
        assert payload["permissions"]["edit"] is True
        assert payload["permissions"]["network"] is False
        assert payload["permissions"]["git_commit"] is False
        assert payload["permissions"]["create"] is True
        assert payload["permissions"]["delete"] is True
    finally:
        orchestrator.close()


def test_unrun_bounded_validation_is_not_reported_as_passed():
    assert _work_validation_summary([]) == {"passed": None, "state": "not_run", "commands": 0}
    assert _work_validation_summary([{"success": True}]) == {"passed": True, "state": "passed", "commands": 1}
    assert _work_validation_summary([{"success": False}]) == {"passed": False, "state": "failed", "commands": 1}


def test_bounded_command_allowlist_does_not_need_duplicate_test_build_flags(tmp_path, monkeypatch):
    orchestrator = WorkOrchestrator(
        {"hardware": {"profile": "high"}, "work_orchestrator": {"enabled": True}, "models": {"general": "fixture-text"}}, tmp_path / "state",
        object(), None, object(), object(),
    )
    monkeypatch.setattr(orchestrator, "_ensure_workers", lambda: None)
    try:
        result = orchestrator.submit({
            "root": str(tmp_path),
            "task": "Inspect parser",
            "mode": "bounded",
            "allowed_paths": ["src/parser.py"],
            "approved_commands": ["git diff --check"],
            "permissions": {"tests": False, "build": False},
        })
        assert result["success"] is True

        connection = orchestrator._connect()
        try:
            connection.execute(
                "UPDATE work_orders SET state='executing' WHERE work_id=?",
                (result["work_id"],),
            )
            connection.commit()
        finally:
            connection.close()

        assert orchestrator.authorize_bounded_command(
            result["work_id"], "", str(tmp_path), "git diff --check",
        ) is True
        assert orchestrator.authorize_bounded_command(
            result["work_id"], "", str(tmp_path), "python -c 'print(1)'",
        ) is False
    finally:
        orchestrator.close()


@pytest.mark.parametrize("action", ["submit", "continue"])
def test_http_work_route_accepts_enabled_work_on_each_profile(action):
    from local_ai_hub.http_server import _http_hardware_capability_error

    config = _config("high")
    request = {"action": action}
    if action == "submit":
        request["mode"] = "bounded"
    assert _http_hardware_capability_error("/api/work-orders", request, config) is None
    low = _http_hardware_capability_error("/api/work-orders", request, _config("low"))
    assert low["error_code"] == "bounded_work_disabled" and low["reason"] == "hardware_profile_below_minimum"
    assert _http_hardware_capability_error("/api/work-orders", request, {**config, "hardware": {"profile": "max"}}) is None
    assert _http_hardware_capability_error("/api/work-orders", {"action": "get"}, config) is None
