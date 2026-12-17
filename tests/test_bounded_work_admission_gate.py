import pytest

from local_ai_hub.features import FeatureSet
from local_ai_hub.generator import generate_mcp_tool_schemas
from capability_evidence_support import execution_manifest_for_operations


def _config(profile="high", *, qualified=False):
    config = {
        "features": {"bounded_local_work": True},
        "hardware": {"profile": profile},
        "_hardware": {"profile": profile},
        "work_orchestrator": {"enabled": True},
    }
    if qualified:
        config["_execution_manifest"] = execution_manifest_for_operations((("local_ai_work", "submit"),))
    return config


def test_configured_work_is_advertised_without_quality_evidence():
    config = _config("low")
    features = FeatureSet(config)
    schema = generate_mcp_tool_schemas(config)["local_ai_work"]["parameters"]
    assert features.bounded_work_enabled is True
    assert "submit" in features.supported_work_actions()
    assert "submit" in schema["properties"]["action"]["enum"]
    assert {"status", "wait", "get", "cancel"}.issubset(schema["properties"]["action"]["enum"])


def test_configured_work_keeps_bounded_mode_schema():
    config = _config()
    schema = generate_mcp_tool_schemas(config)["local_ai_work"]["parameters"]
    submit = next(
        item["then"] for item in schema["allOf"]
        if item["if"]["properties"]["action"].get("const") == "submit"
        and item["then"].get("properties", {}).get("mode", {}).get("const") == "bounded"
    )
    assert submit["properties"]["mode"] == {"type": "string", "const": "bounded"}


def test_work_actions_are_independent_of_hardware_labels():
    actions = [FeatureSet(_config(profile)).supported_work_actions() for profile in ("low", "high", "max")]
    assert all(value == actions[0] for value in actions)


@pytest.mark.parametrize("action", ["submit", "continue"])
def test_http_work_respects_operator_configuration(action):
    from local_ai_hub.http_server import _http_hardware_capability_error
    config = _config()
    request = {"action": action}
    if action == "submit":
        request["mode"] = "bounded"
    assert _http_hardware_capability_error("/api/work-orders", request, config) is None
    config["work_orchestrator"]["enabled"] = False
    rejected = _http_hardware_capability_error("/api/work-orders", request, config)
    assert rejected["error_code"] == "bounded_work_disabled"
    assert rejected["terminal"] and not rejected["retryable"]
    assert _http_hardware_capability_error("/api/work-orders", {"action": "get"}, config) is None
