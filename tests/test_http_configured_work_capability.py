from local_ai_hub.http_server import _http_hardware_capability_error
from local_ai_hub import model_capability_matrix


def test_work_http_uses_configuration_without_loading_quality_evidence(monkeypatch):
    def no_manifest(_config):
        raise AssertionError("ordinary work must not load a qualification manifest")

    monkeypatch.setattr(model_capability_matrix, "load_execution_manifest", no_manifest)
    config = {"features": {"bounded_local_work": True, "work_orchestrator": True},
              "ollama": {"enabled": True},
              "models": {"general": "fixture-text"},
              "work_orchestrator": {"enabled": True}}
    assert _http_hardware_capability_error(
        "/api/work-orders", {"action": "submit", "mode": "bounded"}, config,
    ) is None
    assert _http_hardware_capability_error(
        "/api/work-orders", {"action": "continue"}, config,
    ) is None


def test_work_http_refuses_submit_without_configured_text_route():
    config = {"features": {"bounded_local_work": True},
              "work_orchestrator": {"enabled": True}}
    result = _http_hardware_capability_error(
        "/api/work-orders", {"action": "submit", "mode": "bounded"}, config,
    )
    assert result["error_code"] == "bounded_work_disabled"
    assert result["terminal"] and not result["retryable"]


def test_work_http_refuses_submit_without_configured_text_provider():
    config = {"features": {"bounded_local_work": True},
              "ollama": {"enabled": False},
              "models": {"general": "fixture-text"},
              "work_orchestrator": {"enabled": True}}
    result = _http_hardware_capability_error(
        "/api/work-orders", {"action": "submit", "mode": "bounded"}, config,
    )
    assert result["error_code"] == "bounded_work_disabled"
    assert result["terminal"] and not result["retryable"]


def test_work_http_preserves_operator_disable():
    config = {"features": {"bounded_local_work": True, "work_orchestrator": False}}
    result = _http_hardware_capability_error(
        "/api/work-orders", {"action": "submit", "mode": "bounded"}, config,
    )
    assert result["error_code"] == "bounded_work_disabled"
    assert result["terminal"] and not result["retryable"]


def test_work_http_and_schema_allow_command_free_work_without_coordination():
    from local_ai_hub.generator import generate_mcp_tool_schemas

    config = {"features": {"bounded_local_work": True, "commands": False, "coord": False},
              "ollama": {"enabled": True},
              "models": {"general": "fixture-text"},
              "work_orchestrator": {"enabled": True}}
    assert _http_hardware_capability_error(
        "/api/work-orders", {"action": "submit", "mode": "bounded"}, config,
    ) is None
    actions = generate_mcp_tool_schemas(config)["local_ai_work"]["parameters"]["properties"]["action"]["enum"]
    assert "submit" in actions and "cancel" in actions
