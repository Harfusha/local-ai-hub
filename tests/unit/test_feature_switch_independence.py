import pytest

from local_ai_hub.features import FeatureSet


@pytest.mark.parametrize(
    ("features", "artifacts", "compact", "expected"),
    [
        (True, True, False, True),
        (True, True, True, True),
        (False, True, False, False),
        (True, False, False, False),
    ],
)
def test_artifact_access_is_independent_of_response_compaction(features, artifacts, compact, expected):
    config = {
        "features": {"artifacts": features},
        "artifacts": {"enabled": artifacts},
        "token_saving": {"compact_responses": compact},
    }
    snapshot = FeatureSet(config)
    assert snapshot.artifacts is expected
    assert bool(snapshot.supported_artifact_actions()) is expected


@pytest.mark.parametrize("local_models", [True, False])
def test_reranking_respects_local_model_opt_out(local_models):
    snapshot = FeatureSet({"features": {"rag": True, "reranker": True, "local_models": local_models}})
    assert snapshot.reranking_enabled is local_models
    assert snapshot.model_task_available("reranking") is local_models

@pytest.mark.parametrize("enabled", [True, False])
def test_non_model_task_operations_survive_local_model_opt_out(enabled):
    snapshot = FeatureSet({
        "features": {"tasks": enabled, "local_models": False},
        "automation": {"enabled": True},
    })
    actions = snapshot.supported_task_actions()
    assert ("automation" in actions) is enabled
    assert ("cancel" in actions) is enabled
    assert ("status" in actions) is enabled
    assert "reason" not in actions
    assert "transcribe" not in actions


def test_automation_still_requires_explicit_enablement():
    snapshot = FeatureSet({"features": {"local_models": False}, "automation": {"enabled": False}})
    assert "automation" not in snapshot.supported_task_actions()

def test_local_validation_does_not_require_a_model_backend():
    snapshot = FeatureSet({
        "features": {"local_models": False, "commands": True},
        "speculative_lint": {"enabled": True},
    })
    assert snapshot.operation_enabled("local_ai_task", "speculative_lint")
    assert snapshot.model_task_available("speculative_lint")
    assert "complete_code" not in snapshot.supported_task_actions()

def test_async_submission_keeps_per_job_capability_checks_without_text_models():
    from local_ai_hub.http_server import _http_hardware_capability_error

    config = {
        "features": {"tasks": True, "local_models": False, "commands": True},
        "speculative_lint": {"enabled": True},
    }
    snapshot = FeatureSet(config)
    assert "submit" in snapshot.supported_task_actions()
    assert _http_hardware_capability_error(
        "/api/async-jobs", {"action": "submit", "job_action": "speculative_lint"}, config
    ) is None
    assert _http_hardware_capability_error(
        "/api/async-jobs", {"action": "submit", "job_action": "reason"}, config
    ) is not None

def test_mcp_submit_local_lint_without_text_model(tmp_path, mcp_diagnostics_enabled):
    import asyncio
    from unittest.mock import patch
    from local_ai_hub import mcp_server

    config = {
        "features": {"tasks": True, "local_models": False, "commands": True},
        "speculative_lint": {"enabled": True},
    }
    with (
        patch.object(mcp_server, "FEATURES", FeatureSet(config)),
        patch.object(mcp_server, "load_operational_mode", return_value=None),
        patch.object(mcp_server, "operational_mode_gate_error", return_value=None),
        patch.object(mcp_server.CLIENT, "post", return_value={"success": True}) as post,
    ):
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "submit", "job_action": "speculative_lint", "task": "Check file",
            "root": str(tmp_path), "changed_paths": ["sample.py"],
        }))
    assert result[1]["success"] is True, result[1].get("error")
    call = next(call for call in post.call_args_list if call.args[0] == "/api/async-jobs")
    assert call.args[1]["paths"] == ["sample.py"]
    assert call.args[1]["job_action"] == "speculative_lint"

def test_mcp_stored_evaluation_is_available_without_models(mcp_diagnostics_enabled):
    import asyncio
    from unittest.mock import patch
    from local_ai_hub import mcp_server

    config = {"features": {"tasks": True, "local_models": False}}
    snapshot = FeatureSet(config)
    assert {"evaluation_record", "evaluation_report", "candidate_create",
            "candidate_advance", "candidate_promote"} <= set(snapshot.supported_task_actions())
    with (
        patch.object(mcp_server, "FEATURES", snapshot),
        patch.object(mcp_server, "load_operational_mode", return_value=None),
        patch.object(mcp_server, "operational_mode_gate_error", return_value=None),
        patch.object(mcp_server.CLIENT, "post", return_value={"success": True}) as post,
    ):
        for arguments in (
            {"action": "evaluation_report", "evaluation_days": 7},
            {"action": "evaluation_record", "evaluation_task_id": "test-task",
             "evaluation_cohort": "test", "quality_pass": True, "test_pass": True},
        ):
            result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", arguments))
            assert result[1]["success"] is True, result[1].get("error")
    calls = [call.args[1] for call in post.call_args_list if call.args[0] == "/api/evaluation"]
    assert [call["action"] for call in calls] == ["report", "record"]

def test_mcp_browser_capture_does_not_require_a_text_model(mcp_diagnostics_enabled):
    import asyncio
    from unittest.mock import patch
    from local_ai_hub import mcp_server

    snapshot = FeatureSet({"features": {"tasks": True, "local_models": False}})
    assert "browser" in snapshot.supported_task_actions()
    with (
        patch.object(mcp_server, "FEATURES", snapshot),
        patch.object(mcp_server, "load_operational_mode", return_value=None),
        patch.object(mcp_server, "operational_mode_gate_error", return_value=None),
        patch.object(mcp_server.CLIENT, "post", return_value={"success": True}) as post,
    ):
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "browser", "url": "http://localhost:8765/",
        }))
    assert result[1]["success"] is True, result[1].get("error")
    call = next(call for call in post.call_args_list if call.args[0] == "/api/task/browser")
    assert call.args[1]["url"] == "http://localhost:8765/"

@pytest.mark.parametrize("disabled", ["local_models", "commands", "coord", "tasks"])
def test_work_order_management_survives_execution_opt_out(disabled):
    snapshot = FeatureSet({
        "features": {disabled: False},
        "models": {"fast_code": "fixture"},
        "_hardware": {"profile": "balanced", "inventory_deferred": True},
    })
    assert {"status", "wait", "get", "cancel"} <= set(snapshot.supported_work_actions())
    if disabled in {"local_models", "tasks"}:
        assert not {"submit", "continue"} & set(snapshot.supported_work_actions())
    else:
        # Optional command and coordination tools do not authorize execution.
        # Work requests retain their own scope and permission checks.
        assert {"submit", "continue"} <= set(snapshot.supported_work_actions())


def test_mcp_cancel_existing_work_without_models(tmp_path, mcp_diagnostics_enabled):
    import asyncio
    from unittest.mock import patch
    from local_ai_hub import mcp_server

    snapshot = FeatureSet({"features": {"local_models": False}})
    with (
        patch.object(mcp_server, "FEATURES", snapshot),
        patch.object(mcp_server.CLIENT, "post", return_value={"success": True}) as post,
    ):
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_work", {
            "action": "cancel", "root": str(tmp_path), "work_id": "work-test",
        }))
        assert result[1]["success"] is True, result[1].get("error")
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_work", {
            "action": "continue", "root": str(tmp_path), "work_id": "work-test", "answer": "continue",
        }))
        assert result[1]["success"] is False
    calls = [call for call in post.call_args_list if call.args[0] == "/api/work-orders"]
    assert len(calls) == 1
    assert calls[0].args[1]["action"] == "cancel"


def test_work_management_respects_explicit_opt_out():
    snapshot = FeatureSet({"features": {"work_orchestrator": False}})
    assert set(snapshot.supported_work_actions()) == {"status", "wait", "get", "cancel"}
