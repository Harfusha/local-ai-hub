import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import wave

from local_ai_hub import mcp_server
from local_ai_hub.features import FeatureSet
from local_ai_hub.generator import generate_mcp_tool_schemas
from local_ai_hub.operation_contracts import operation_actions, operation_enabled
from local_ai_hub.service_transcription import transcribe
from local_ai_hub import whisper_execution


def whisper_config(**overrides):
    return {"ollama": {"enabled": False}, "llama_cpp": {"mode": "off"}, **overrides}


def test_whisper_is_available_without_a_text_model_backend():
    features = FeatureSet(whisper_config())
    assert not features.tasks
    assert operation_enabled(features, "local_ai_task")
    actions = set(operation_actions("local_ai_task", features))
    assert {"transcribe", "status", "wait", "result", "cancel"} <= actions
    assert not {"delegate", "review", "complete_code"} & actions
    with (
        patch.object(mcp_server, "FEATURES", features),
        patch("local_ai_hub.mcp_server.CLIENT.post", return_value={"success": True, "text": "fixture"}) as post,
    ):
        _, response = asyncio.run(mcp_server.mcp.call_tool(
            "local_ai_task", {"action": "transcribe", "candidate": "fixture.wav"},
        ))
    assert response["success"] is True
    assert any(call.args[0] == "/api/task/transcribe" for call in post.call_args_list)


def test_disabled_task_tools_or_transcription_stay_disabled():
    features = FeatureSet(whisper_config(features={"tasks": False}))
    assert not operation_enabled(features, "local_ai_task")
    assert operation_actions("local_ai_task", features) == ()
    features = FeatureSet(whisper_config(features={"local_models": False}))
    actions = set(operation_actions("local_ai_task", features))
    assert {"status", "wait", "result", "cancel"} <= actions
    assert not {"transcribe", "delegate", "review", "complete_code"} & actions
    features = FeatureSet(whisper_config(transcription={"enabled": False}))
    actions = set(operation_actions("local_ai_task", features))
    assert {"status", "wait", "result", "cancel"} <= actions
    assert "transcribe" not in actions


def test_whisper_only_discovery_describes_the_available_runtime():
    features = FeatureSet(whisper_config())
    description = mcp_server._desc_task(features)
    assert "Whisper" in description
    assert "Local inference is disabled" not in description
    schema = generate_mcp_tool_schemas(whisper_config())["local_ai_task"]
    assert "Whisper" in schema["description"]
    assert "transcribe" in features.selection_guide()


def test_existing_async_jobs_can_be_cancelled_without_a_text_backend():
    features = FeatureSet(whisper_config(transcription={"enabled": False}, async_jobs={"enabled": True}))
    assert not features.tasks
    actions = set(operation_actions("local_ai_task", features))
    assert {"status", "wait", "result", "cancel"} <= actions
    assert "transcribe" not in actions
    with (patch.object(mcp_server, "FEATURES", features),
          patch("local_ai_hub.mcp_server.CLIENT.post", return_value={"success": True, "state": "cancelled"}) as post):
        _, response = asyncio.run(mcp_server.mcp.call_tool(
            "local_ai_task", {"action": "cancel", "job_id": "job_fixture"},
        ))
    assert response["success"] is True
    assert any(call.args[0] == "/api/async-jobs" and call.args[1]["action"] == "cancel"
               for call in post.call_args_list)


def test_cancel_remains_available_after_new_jobs_are_disabled():
    features = FeatureSet(whisper_config(transcription={"enabled": False}, async_jobs={"enabled": False}))
    actions = set(operation_actions("local_ai_task", features))
    assert {"status", "wait", "result", "cancel"} <= actions
    assert "transcribe" not in actions
    with (patch.object(mcp_server, "FEATURES", features),
          patch("local_ai_hub.mcp_server.CLIENT.post", return_value={"success": True, "state": "cancelled"}) as post):
        _, response = asyncio.run(mcp_server.mcp.call_tool(
            "local_ai_task", {"action": "cancel", "job_id": "job_fixture"},
        ))
    assert response["success"] is True
    assert any(call.args[0] == "/api/async-jobs" for call in post.call_args_list)


def test_whisper_only_mcp_reaches_bounded_transcription_worker(tmp_path, monkeypatch):
    audio = tmp_path / "sample.wav"
    with wave.open(str(audio), "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        stream.writeframes(b"\0\0" * 16000)
    weights = tmp_path / "weights"
    weights.write_bytes(b"fixture")
    monkeypatch.setattr(whisper_execution, "locate_whisper_model_for_worker", lambda *_a, **_kw:
                        SimpleNamespace(ok=True, cached_model=str(weights)))
    monkeypatch.setattr(whisper_execution, "whisper_identity", lambda *_a: {})
    monkeypatch.setattr(whisper_execution, "validate_whisper_execution", lambda *_a: None)
    chunks = []

    def run_worker(command, **_kwargs):
        spec = json.loads(Path(command[-1]).read_text(encoding="utf-8"))
        chunks.extend(spec["chunks"])
        Path(spec["output"]).write_text(json.dumps({"success": True, "segments": [
            {"text": "fixture transcript", "eval_count": 2, "output_truncated": False}
            for _ in spec["chunks"]
        ]}), encoding="utf-8")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(whisper_execution.process_utils, "run_hidden", run_worker)
    releases = []
    scheduler = SimpleNamespace(
        acquire_background_cpu=lambda *_a, **_kw: {"state": "accepted", "lease_id": "lease"},
        release_background_cpu=lambda *args: releases.append(args),
    )
    service = SimpleNamespace(config={**whisper_config(), "_execution_manifest": {},
                                      "hardware": {"profile": "cpu"}}, scheduler=scheduler)
    completed = []

    def post(path, payload, **_kwargs):
        if path == "/api/task/transcribe":
            result = transcribe(service, payload)
            completed.append(result)
            return result
        return {"success": True}

    with (patch.object(mcp_server, "FEATURES", FeatureSet(whisper_config())),
          patch("local_ai_hub.mcp_server.CLIENT.post", side_effect=post)):
        _, response = asyncio.run(mcp_server.mcp.call_tool(
            "local_ai_task", {"action": "transcribe", "candidate": str(audio)},
        ))
    assert response["success"] is True
    assert completed[0]["text"] == "fixture transcript"
    assert len(chunks) == 1 and releases[0][0] == "lease"
