from types import SimpleNamespace

import pytest

from local_ai_hub.features import FeatureSet
from local_ai_hub.generator import generate_mcp_tool_schemas
from local_ai_hub.mcp_tools_work import local_ai_work
from local_ai_hub.model_capability_matrix import host_fingerprint


def _qualified_config(profile: str) -> dict:
    hardware = {
        "profile": profile,
        "cpu": {"name": "fixture cpu"},
        "ram": {"total_gb": 32},
        "platform": "windows",
        "os": "Windows",
        "arch": "AMD64",
    }
    current_host = host_fingerprint(hardware)
    route = {
        "action": "repo_delegate",
        "model": "model-fixture",
        "model_digest": "a" * 64,
        "provider": "fixture-backend",
        "quantization": "Q4_K_M",
        "purpose": "semantic.repo_delegate.v1",
        "receipt_id": "receipt-fixture",
        "output_schema_id": "semantic.repo_delegate.output.v1",
        "prompt_contract_id": "semantic.repo_delegate.v1.prompt.v1",
        "host_fingerprint": current_host,
        "limits": {
            "max_input_tokens": 4096,
            "max_output_tokens": 1400,
            "max_context_tokens": 8192,
        },
    }
    return {
        "features": {
            "bounded_local_work": True,
            "local_semantic_analysis": True,
        },
        "hardware": {"profile": profile},
        "_hardware": hardware,
        "_assist_manifest": {
            "capabilities": {
                "semantic_analysis": {"state": "green", "routes": [route]},
            },
        },
    }


def test_profile_and_rollout_flag_do_not_advertise_submit():
    config = {
        "features": {"bounded_local_work": True},
        "hardware": {"profile": "high"},
        "_hardware": {"profile": "high"},
    }
    features = FeatureSet(config)
    schema = generate_mcp_tool_schemas(config)["local_ai_work"]["parameters"]

    assert features.bounded_work_qualified is False
    assert "submit" not in features.supported_work_actions()
    assert "submit" not in schema["properties"]["action"]["enum"]
    assert {"status", "wait", "get", "cancel"}.issubset(schema["properties"]["action"]["enum"])


def test_submit_requires_current_route_and_keeps_high_max_categories_equal():
    high = FeatureSet(_qualified_config("high"))
    maximum = FeatureSet(_qualified_config("max"))

    assert "submit" in high.supported_work_actions()
    assert high.supported_work_actions() == maximum.supported_work_actions()


def test_direct_http_submit_rejects_missing_current_qualification_and_keeps_reads():
    from local_ai_hub.http_server import _http_hardware_capability_error

    config = {
        "features": {"bounded_local_work": True},
        "hardware": {"profile": "high"},
        "_hardware": {"profile": "high"},
    }

    rejected = _http_hardware_capability_error(
        "/api/work-orders", {"action": "submit", "mode": "bounded"}, config,
    )
    read_action = _http_hardware_capability_error(
        "/api/work-orders", {"action": "get", "work_id": "wo-known"}, config,
    )

    assert rejected["error_code"] == "work_submission_not_qualified"
    assert rejected["terminal"] is True and rejected["retryable"] is False
    assert read_action is None


def test_direct_http_submit_reloads_revoked_qualification_evidence(tmp_path):
    from local_ai_hub.http_server import _http_hardware_capability_error

    config = _qualified_config("high")
    config["server"] = {"state_dir": str(tmp_path)}
    config["_assist_evidence_path"] = str(tmp_path / "model-capability-evidence.json")

    rejected = _http_hardware_capability_error(
        "/api/work-orders", {"action": "submit", "mode": "bounded"}, config,
    )

    assert rejected["error_code"] == "work_submission_not_qualified"
    assert rejected["terminal"] is True and rejected["retryable"] is False


@pytest.mark.parametrize(
    ("features", "action", "mode"),
    [
        ({"work_orchestrator": False}, "status", "bounded"),
        ({"work_orchestrator": True, "bounded_work_tier": True, "bounded_work_qualified": True}, "submit", "unbounded"),
        ({"work_orchestrator": True, "bounded_work_tier": False, "bounded_work_qualified": True}, "submit", "bounded"),
        ({"work_orchestrator": True, "bounded_work_tier": True, "bounded_work_qualified": False}, "submit", "bounded"),
    ],
)
def test_mcp_admission_rejections_are_terminal_and_non_retryable(monkeypatch, features, action, mode):
    from local_ai_hub import mcp_server

    monkeypatch.setattr(mcp_server, "FEATURES", SimpleNamespace(**features))

    result = local_ai_work(action=action, mode=mode)

    assert result["success"] is False
    assert result["terminal"] is True
    assert result["retryable"] is False
