from __future__ import annotations

import io
import threading

import pytest

from local_ai_hub import process_utils
from local_ai_hub.services import LocalAIServices


class _FakeProcess:
    pid = 4321
    returncode = None

    def __init__(self, cancel_event: threading.Event) -> None:
        self.stdout = io.BytesIO(b"partial")
        self.stderr = io.BytesIO(b"err")
        self.cancel_event = cancel_event
        self.first = True

    def kill(self) -> None:
        self.returncode = -9

    def poll(self):
        if self.first:
            self.first = False
            self.cancel_event.set()
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode


def test_run_hidden_cancellation_terminates_tree_and_drains_output(monkeypatch):
    cancel_event = threading.Event()
    process = _FakeProcess(cancel_event)
    calls = []
    identity = {
        "pid": 4321,
        "executable": "/usr/bin/python",
        "creation_identity": 1234,
        "creation_identity_type": "linux_proc_starttime_ticks",
    }
    real_os = process_utils.os
    host_os_name = real_os.name

    class _PosixOS:
        name = "posix"

        def __getattr__(self, name):
            return getattr(real_os, name)

    monkeypatch.setattr(process_utils, "os", _PosixOS())
    real_subprocess = process_utils.subprocess

    class _FakeSubprocess:
        def Popen(self, *args, **kwargs):
            return process

        def __getattr__(self, name):
            return getattr(real_subprocess, name)

    monkeypatch.setattr(process_utils, "subprocess", _FakeSubprocess())
    monkeypatch.setattr(process_utils, "process_identity", lambda _pid: identity)

    def terminate_tree(
        pid, *, process_group=None, expected_identity=None, grace_seconds=5.0, process_handle=None
    ):
        assert real_os.name == host_os_name
        calls.append((pid, process_group, expected_identity, grace_seconds, process_handle))
        process.returncode = -9
        return True

    monkeypatch.setattr(process_utils, "terminate_tree", terminate_tree)

    with pytest.raises(process_utils.ProcessCancelledError) as raised:
        process_utils.run_hidden(
            ["whisper"], capture_output=True, timeout=60, cancel_event=cancel_event
        )

    assert calls == [(4321, 4321, identity, 1.0, process)]
    assert process.returncode == -9
    assert raised.value.output == b"partial"
    assert raised.value.stderr == b"err"
    assert process.stdout.closed and process.stderr.closed


def test_transcribe_forwards_cancellation_to_owned_worker(tmp_path, monkeypatch):
    audio = tmp_path / "sample.wav"
    audio.write_bytes(b"fixture")
    cancel_event = threading.Event()

    def cancelled_worker(services, args, path, model, language, event):
        assert path == audio.resolve() and event is cancel_event
        event.set()
        return {"success": False, "reason": "cancelled", "cancelled": True,
                "terminal": True, "retryable": False}

    monkeypatch.setattr("local_ai_hub.whisper_execution.transcribe_bounded", cancelled_worker)
    service = object.__new__(LocalAIServices)
    service.config = {"transcription": {"allow_model_downloads": False, "device": "cpu"}}
    result = service.transcribe({"audio": str(audio)}, cancel_event=cancel_event)
    assert result["cancelled"] and result["retryable"] is False
    assert not result.get("text")
