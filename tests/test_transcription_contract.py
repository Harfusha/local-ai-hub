from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from local_ai_hub.services import LocalAIServices


def _service() -> LocalAIServices:
    service = object.__new__(LocalAIServices)
    service.config = {"transcription": {"allow_model_downloads": False, "device": "cpu"}}
    return service


@pytest.mark.parametrize("payload", [None, [], "malformed"])
def test_transcribe_rejects_non_object_request_payload(payload: object) -> None:
    result = _service().transcribe(payload)

    assert result["success"] is False
    assert result["reason"] == "invalid_request"
    assert result["terminal"] is True
    assert result["retryable"] is False


def test_transcribe_rejects_non_string_language_hint_before_running_whisper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected_worker(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Whisper must not run for an invalid language hint")

    monkeypatch.setattr("local_ai_hub.whisper_execution.transcribe_bounded", unexpected_worker)

    result = _service().transcribe(
        {"audio": str(tmp_path / "missing.wav"), "language": 42}
    )

    assert result["success"] is False
    assert result["reason"] == "invalid_language"
    assert not result.get("text")


def test_audio_directory_is_not_reported_as_missing_file_preserved_checkpoint_1(tmp_path: Path) -> None:
    result = _service().transcribe({"audio": str(tmp_path), "model": "small"})

    assert result["success"] is False
    assert result["reason"] == "audio_not_regular_file"
    assert not result.get("text")


def test_missing_audio_has_machine_readable_failure_reason(tmp_path: Path) -> None:
    missing_audio = tmp_path / "missing.wav"

    result = _service().transcribe({"audio": str(missing_audio), "model": "small"})

    assert result["success"] is False
    assert result["reason"] == "audio_not_found"
    assert result["audio_path"] == str(missing_audio.resolve())
    assert result["status_code"] == 404
    assert result["terminal"] is True and result["retryable"] is False
    assert result["operation_not_started"] is True
    assert not result.get("text")


def test_audio_directory_is_not_reported_as_missing_file(tmp_path: Path) -> None:
    result = _service().transcribe({"audio": str(tmp_path), "model": "small"})

    assert result["success"] is False
    assert result["reason"] == "audio_not_regular_file"


def test_unreadable_audio_has_degraded_unavailable_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    audio = tmp_path / "private.wav"
    audio.write_bytes(b"audio")
    real_stat = Path.stat
    resolved_audio = audio.resolve()

    def deny_audio_stat(path: Path, *args: object, **kwargs: object):
        if path == resolved_audio:
            raise PermissionError("access denied")
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", deny_audio_stat)

    result = _service().transcribe({"audio": str(audio), "model": "small"})

    assert result["success"] is False
    assert result["reason"] == "audio_unavailable"
    assert result["degraded"] is True
    assert not result.get("text")


def test_audio_resolution_failure_has_invalid_path_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    audio = tmp_path / "loop.wav"
    real_resolve = Path.resolve

    def fail_audio_resolution(path: Path, *args: object, **kwargs: object) -> Path:
        if path == audio:
            raise RuntimeError("symlink loop")
        return real_resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", fail_audio_resolution)

    result = _service().transcribe({"audio": str(audio), "model": "small"})

    assert result["success"] is False
    assert result["reason"] == "audio_path_invalid"
    assert not result.get("text")


def test_http_transcribe_route_preserves_requested_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading
    import urllib.request

    from local_ai_hub.app import LocalAIApp
    from local_ai_hub import http_server

    config_path = tmp_path / "config.toml"
    config_path.write_text(
        "\n".join(
            [
                '[local_ai_hub]',
                'config_schema_version = 1',
                '',
                '[server]',
                'bind = "127.0.0.1"',
                'port = 11436',
                f'state_dir = "{(tmp_path / "state").as_posix()}"',
                '[code_intelligence]',
                'enabled = false',
            ]
        ),
        encoding="utf-8",
    )
    app = LocalAIApp(str(config_path))
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(
        app.services,
        "transcribe",
        lambda payload, **_kwargs: {
            "success": False,
            "model": payload.get("model"),
            "language": payload.get("language"),
            "audio_path": payload.get("audio_path"),
        },
    )
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        request_id = "t17-transcribe-route-request"
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/task/transcribe",
            data=json.dumps(
                {"audio_path": "/fixture/sample.wav", "model": "base.en", "language": "cs"}
            ).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-LocalAI-Request-ID": request_id,
            },
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request)
        assert error.value.code == 500
        result = json.loads(error.value.read().decode("utf-8"))
        assert result["success"] is False
        assert result["request_id"] == request_id
        assert result["model"] == "base.en"
        assert result["language"] == "cs"
        assert result["audio_path"] == "/fixture/sample.wav"
        assert result["status_code"] == 500
        assert result["retryable"] is False
    finally:
        server.shutdown()
        server.server_close()
        app.close()


def test_missing_transcription_survives_http_and_mcp(tmp_path, monkeypatch):
    import asyncio
    import threading
    import urllib.error
    import urllib.request

    from local_ai_hub import http_server, mcp_server
    from local_ai_hub.app import LocalAIApp
    from local_ai_hub.client import HubClient

    config = tmp_path / "config.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        f'[server]\nbind = "127.0.0.1"\nport = 11436\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        '[code_intelligence]\nenabled = false\n',
        encoding="utf-8",
    )
    app = LocalAIApp(str(config))
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(mcp_server, "ADOPTION_METRICS", None)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda *a, **k: None)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client = HubClient(auto_start=False)
    client._http_port = server.server_address[1]
    client.base_url = f"http://127.0.0.1:{client._http_port}"
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    try:
        missing = str(tmp_path / "missing.wav")
        request = urllib.request.Request(
            client.base_url + "/api/task/transcribe",
            data=json.dumps({"audio_path": missing}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request)
        assert error.value.code == 404
        response = json.loads(error.value.read())
        assert response["reason"] == "audio_not_found"
        assert response["terminal"] and not response["retryable"]

        async def transcribe():
            _, result = await mcp_server.mcp.call_tool(
                "local_ai_task", {"action": "transcribe", "candidate": missing}
            )
            return result

        result = asyncio.run(transcribe())
        assert result["reason"] == "audio_not_found"
        assert result["status_code"] == 404
        assert result["terminal"] and not result["retryable"]
    finally:
        client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        app.close()


@pytest.mark.parametrize("resolved", [False, True])
def test_transcription_uses_owned_worker_for_all_configurations(tmp_path, monkeypatch, resolved):
    audio = tmp_path / "sample.wav"
    audio.write_bytes(b"fixture")
    service = _service()
    if resolved:
        service.config["_execution_manifest"] = {}
    cancel = threading.Event()
    calls = []

    def worker(services, args, path, model, language, cancel_event):
        calls.append((services, args, path, model, language, cancel_event))
        return {"success": False, "outcome_unknown": True, "retryable": False}

    monkeypatch.setattr("local_ai_hub.whisper_execution.transcribe_bounded", worker)
    request = {"audio": str(audio), "model": "base.en", "language": "cs"}
    result = service.transcribe(request, cancel_event=cancel)
    assert calls == [(service, request, audio.resolve(), "base.en", "cs", cancel)]
    assert result["outcome_unknown"] and result["retryable"] is False
