from __future__ import annotations

from local_ai_hub.mcp_server import _quality_check_semantic_result


def test_mcp_does_not_assess_ordinary_answers_by_path_overlap(monkeypatch) -> None:
    from local_ai_hub import mcp_server

    def unexpected_assessment(*args):
        raise AssertionError("ordinary answers do not need a quality gate")

    monkeypatch.setattr(mcp_server, "assess_semantic_result", unexpected_assessment)
    result = _quality_check_semantic_result(
        {"success": True, "text": "Fix src/Calculator.java"},
        task="diagnose src/auth.py", context="src/auth.py", changed_paths=["src/auth.py"],
    )
    assert result == {"success": True, "text": "Fix src/Calculator.java"}
    assert "semantic_quality" not in result and "quality_warning" not in result


def test_plain_reasoning_without_source_paths_needs_no_source_assessment():
    result = _quality_check_semantic_result(
        {"success": True, "text": "26"}, task="What is seven plus nineteen?", context="",
    )
    assert result == {"success": True, "text": "26"}
    assert "semantic_quality" not in result


def test_mcp_reuses_service_assessment_without_repeating_it(monkeypatch):
    from local_ai_hub import mcp_server

    def unexpected_assessment(*_args):
        raise AssertionError("assessment repeated")

    monkeypatch.setattr(mcp_server, "assess_semantic_result", unexpected_assessment)
    prior = {"usable": False, "reason": "unrelated_output"}
    result = _quality_check_semantic_result(
        {"success": True, "text": "Other source", "semantic_quality": prior},
        task="Review source", context="src/auth.py", changed_paths=["src/auth.py"],
    )
    assert result["success"] is True
    assert result["semantic_quality"]["reason"] == "unrelated_output"


def test_semantic_partial_results_are_not_completed():
    for flags in (
        {"output_truncated": True}, {"stop_reason": "length"}, {"partial": True},
        {"outcome_unknown": True}, {"cleanup_unconfirmed": True},
        {"complete": False}, {"incomplete": True}, {"operation_not_started": True},
        {"job_id": "job-1", "state": "running"}, {"final_response_produced": False},
    ):
        result = _quality_check_semantic_result(
            {"success": True, "text": "partial answer", **flags}, task="answer", context="",
        )
        assert result["success"] is False
        assert result["incomplete"] is True
        assert result["retryable"] is False
        assert all(result[key] == value for key, value in flags.items())


def test_queued_semantic_acknowledgement_is_preserved():
    result = _quality_check_semantic_result(
        {"success": True, "job_id": "job-1", "state": "queued"}, task="answer", context="",
    )
    assert result["success"] is True
    assert result["job_id"] == "job-1"
    assert result["advisory_only"] is True


def test_mcp_reason_preserves_incomplete_backend_outcome(mcp_diagnostics_enabled, monkeypatch):
    import asyncio
    from unittest.mock import patch
    from local_ai_hub import mcp_server

    from local_ai_hub.features import FeatureSet
    from local_ai_hub.operational_mode import OperationalModeSnapshot

    features = FeatureSet({
        "hardware": {"profile": "balanced"},
        "features": {"local_models": True},
        "ollama": {"enabled": True},
        "models": {"primary": "fixture-reasoner"},
    })
    assert "reason" in features.supported_task_actions()
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    monkeypatch.setattr(mcp_server, "_refresh_assist_capability_projection", lambda **kwargs: False)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _: OperationalModeSnapshot("active", 0, None))
    with patch.object(mcp_server.CLIENT, "post", return_value={
        "success": True, "text": "partial answer", "outcome_unknown": True,
    }) as post:
        response = asyncio.run(mcp_server.mcp.call_tool(
            "local_ai_task", {"action": "reason", "problem": "Explain the example"},
        ))[1]
    assert [call.args[0] for call in post.call_args_list if call.args[0] != "/api/telemetry/tool-accounting"] == ["/api/reason"]
    assert response["success"] is False
    assert response["outcome_unknown"] is True
    assert response["retryable"] is False
