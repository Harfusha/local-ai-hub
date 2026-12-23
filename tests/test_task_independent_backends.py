"""Task lifecycle and Whisper do not require a text-model backend."""

from local_ai_hub.features import FeatureSet
from local_ai_hub.operation_contracts import operation_actions, operation_enabled


def test_whisper_and_job_lifecycle_without_text_backend():
    features = FeatureSet.from_config({"ollama": {"enabled": False}, "llama_cpp": {"mode": "off"}})
    assert not features.tasks
    assert operation_enabled(features, "local_ai_task")
    actions = set(operation_actions("local_ai_task", features))
    assert {"transcribe", "status", "wait", "result", "cancel"} <= actions
    assert not {"delegate", "review", "complete_code"} & actions


def test_task_opt_out_still_hides_task_tools():
    features = FeatureSet.from_config({"features": {"tasks": False}})
    assert not operation_enabled(features, "local_ai_task")


def test_whisper_mcp_dispatch_without_text_backend(monkeypatch, mcp_diagnostics_enabled):
    import asyncio
    from unittest.mock import patch
    from local_ai_hub import mcp_server
    from local_ai_hub.generator import generate_mcp_tool_schemas

    config = {"ollama": {"enabled": False}, "llama_cpp": {"mode": "off"}}
    features = FeatureSet.from_config(config)
    schema = generate_mcp_tool_schemas(config)["local_ai_task"]
    assert set(schema["parameters"]["properties"]["action"]["enum"]) == set(
        operation_actions("local_ai_task", features)
    )
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    monkeypatch.setattr(mcp_server, "_refresh_assist_capability_projection", lambda **_kwargs: False)
    with patch.object(mcp_server.CLIENT, "post", return_value={"success": True}) as post:
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "transcribe", "candidate": "fixture.wav",
        }))
    assert result[1]["success"] is True, (result[1].get("error"), result[1].get("error_code"))
    assert any(call.args[0] == "/api/task/transcribe" for call in post.call_args_list)


def test_existing_job_can_be_cancelled_after_submissions_disabled(monkeypatch, mcp_diagnostics_enabled):
    import asyncio
    from unittest.mock import patch
    from local_ai_hub import mcp_server

    features = FeatureSet.from_config({
        "ollama": {"enabled": False}, "llama_cpp": {"mode": "off"}, "async_jobs": {"enabled": False},
    })
    monkeypatch.setattr(mcp_server, "FEATURES", features)
    monkeypatch.setattr(mcp_server, "_refresh_assist_capability_projection", lambda **_kwargs: False)
    with patch.object(mcp_server.CLIENT, "post", return_value={"success": True}) as post:
        result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "cancel", "job_id": "job_fixture",
        }))
    assert result[1]["success"] is True, result[1].get("error")
    assert any(call.args[0] == "/api/async-jobs"
               for call in post.call_args_list)
