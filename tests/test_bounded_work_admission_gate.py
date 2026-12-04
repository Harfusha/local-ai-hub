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


def test_profile_and_opt_in_do_not_advertise_submit_without_current_route():
    config = _config()
    features = FeatureSet(config)
    schema = generate_mcp_tool_schemas(config)["local_ai_work"]["parameters"]

    assert features.bounded_work_qualified is False
    assert "submit" not in features.supported_work_actions()
    assert "submit" not in schema["properties"]["action"]["enum"]
    assert {"status", "wait", "get", "cancel"}.issubset(schema["properties"]["action"]["enum"])


def test_current_bounded_work_route_qualifies_and_schema_keeps_bounded_mode():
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


def test_high_and_max_keep_identical_qualified_actions():
    high = FeatureSet(_config("high", qualified=True))
    maximum = FeatureSet(_config("max", qualified=True))
    assert high.supported_work_actions() == maximum.supported_work_actions()


@pytest.mark.parametrize(("action", "error_code"), [
    ("submit", "work_submission_not_qualified"),
    ("continue", "work_continuation_not_qualified"),
])
def test_http_rechecks_work_qualification_without_blocking_existing_orders(monkeypatch, action, error_code):
    from local_ai_hub import model_capability_matrix
    from local_ai_hub.http_server import _http_hardware_capability_error

    config = _config()
    manifest = execution_manifest_for_operations((("local_ai_work", action),))
    request = {"action": action}
    if action == "submit":
        request["mode"] = "bounded"
    rejected = _http_hardware_capability_error("/api/work-orders", request, {**config, "_execution_manifest": manifest})
    assert rejected["error_code"] == error_code
    assert rejected["terminal"] is True and rejected["retryable"] is False
    assert _http_hardware_capability_error("/api/work-orders", {"action": "get"}, config) is None

    current = manifest
    monkeypatch.setattr(model_capability_matrix, "load_execution_manifest", lambda _config: current)
    assert _http_hardware_capability_error("/api/work-orders", request, config) is None
    current = {}
    assert _http_hardware_capability_error("/api/work-orders", request, config)["error_code"] == error_code
