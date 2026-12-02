from __future__ import annotations

import io
import subprocess
import threading
from pathlib import Path

import pytest

from local_ai_hub import process_utils, service_transcription
from local_ai_hub.services import LocalAIServices
from whisper_fixture_support import _verified_whisper_cache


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


def _run_whisper_flow_unit_only(
    services: LocalAIServices,
    args: object,
    *,
    cancel_event: threading.Event | None = None,
):
    return service_transcription._transcribe_after_qualification(
        services, args, cancel_event=cancel_event
    )


def test_transcribe_reports_cancellation_after_owned_output_cleanup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    audio = tmp_path / "sample.wav"
    audio.write_bytes(b"test audio")
    output_directories: list[Path] = []
    cancel_event = threading.Event()

    def cancelled_run(args: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        output_dir = Path(args[args.index("--output_dir") + 1])
        output_directories.append(output_dir)
        assert output_dir.is_dir()
        partial_output = output_dir / "sample.json"
        partial_output.write_text('{"text": "partial"}', encoding="utf-8")
        assert kwargs["cancel_event"] is cancel_event
        cancel_event.set()
        raise process_utils.ProcessCancelledError(args)

    monkeypatch.setattr("local_ai_hub.services.shutil.which", lambda _name: "whisper-cli")
    monkeypatch.setattr(process_utils, "run_hidden", cancelled_run)
    service = object.__new__(LocalAIServices)
    service.config = {"transcription": {"allow_model_downloads": False, "device": "cpu"}}
    result = _run_whisper_flow_unit_only(
        service,
        {"audio": str(audio)}, cancel_event=cancel_event
    )

    assert result["success"] is False
    assert result["reason"] == "cancelled"
    assert result["cancelled"] is True
    assert cancel_event.is_set()
    assert output_directories
    assert not output_directories[0].exists()
