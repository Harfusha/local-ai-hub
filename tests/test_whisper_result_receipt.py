"""One verified worker-result receipt for actual transcription and telemetry."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from local_ai_hub import process_utils
from local_ai_hub.service_transcription import transcribe
from test_whisper_bounded_execution import audio, installed
from whisper_fixture_support import _verified_whisper_cache  # autouse synthetic cache


VALID_SEGMENT = {"text": "synthetic transcript", "eval_count": 4, "output_truncated": False, "language": "en"}


def _setup(tmp_path, monkeypatch, *, telemetry_callback=None):
    service, _, leases, releases, _ = installed(tmp_path, monkeypatch)
    events, opens = [], []
    original_read_text, original_open = Path.read_text, os.open

    def read_text(path, *args, **kwargs):
        if path.name == "result.json":
            opens.append("text")
        return original_read_text(path, *args, **kwargs)

    def open_fd(path, flags, *args, **kwargs):
        if isinstance(path, (str, Path)) and Path(path).name == "result.json":
            opens.append("descriptor")
        return original_open(path, flags, *args, **kwargs)

    def record(**event):
        events.append(event)
        if telemetry_callback is not None:
            telemetry_callback()

    monkeypatch.setattr(Path, "read_text", read_text)
    monkeypatch.setattr(os, "open", open_fd)
    service.telemetry = SimpleNamespace(enabled=True, mode="full", record_stage=record)
    return service, leases, releases, events, opens


def _worker(monkeypatch, response, *, result_paths=None, returncode=0):
    def run(argv, **_kwargs):
        spec = json.loads(Path(argv[-1]).read_text())
        output = Path(spec["output"])
        output.write_text(json.dumps(response), encoding="utf-8")
        if result_paths is not None:
            result_paths.append(output)
        return subprocess.CompletedProcess(argv, returncode, "", "")
    monkeypatch.setattr(process_utils, "run_hidden", run)


@pytest.mark.parametrize("response,api_success,telemetry_success,error_code", [
    ({"success": True, "segments": [VALID_SEGMENT]}, True, True, None),
    ({"success": True, "segments": [None]}, False, False, "transcription_worker_invalid"),
    ({"success": True, "segments": [{**VALID_SEGMENT, "output_truncated": True}]}, False, True, "transcription_output_limit"),
    ({"success": False, "error_code": "transcription_worker_fixture_failure", "error": "fixture failure"}, False, False, "transcription_worker_fixture_failure"),
])
def test_exact_result_receipt_one_read_and_truthful_telemetry(tmp_path, monkeypatch, response, api_success,
                                                            telemetry_success, error_code):
    service, leases, releases, events, opens = _setup(tmp_path, monkeypatch)
    _worker(monkeypatch, response)
    result = transcribe(service, {"audio": str(audio(tmp_path)), "language": "en"})
    assert result["success"] is api_success and result.get("error_code") == error_code
    assert len(leases) == len(releases) == 1
    assert len(opens) == 1, opens
    assert [(e["stage"], e["success"]) for e in events] == [("auxiliary_inference_attempt", telemetry_success)]
    if api_success:
        assert result["text"] == VALID_SEGMENT["text"]


def test_telemetry_callback_cannot_replace_already_read_worker_receipt(tmp_path, monkeypatch):
    result_paths = []

    def change_file_after_telemetry():
        result_paths[0].write_text(json.dumps({"success": True, "segments": [
            {**VALID_SEGMENT, "text": "changed after receipt"}]}), encoding="utf-8")

    service, _, releases, events, opens = _setup(tmp_path, monkeypatch, telemetry_callback=change_file_after_telemetry)
    _worker(monkeypatch, {"success": True, "segments": [VALID_SEGMENT]}, result_paths=result_paths)
    result = transcribe(service, {"audio": str(audio(tmp_path)), "language": "en"})
    assert result["success"] and result["text"] == VALID_SEGMENT["text"]
    assert len(opens) == len(releases) == len(events) == 1


def test_nonzero_worker_exit_never_reads_result(tmp_path, monkeypatch):
    service, _, releases, events, opens = _setup(tmp_path, monkeypatch)
    _worker(monkeypatch, {"success": True, "segments": [VALID_SEGMENT]}, returncode=1)
    result = transcribe(service, {"audio": str(audio(tmp_path)), "language": "en"})
    assert not result["success"] and result["error_code"] == "transcription_worker_failed"
    assert not opens and len(releases) == 1 and events[0]["success"] is False


def test_symlink_worker_output_does_not_read_synthetic_decoy(tmp_path, monkeypatch):
    service, _, releases, events, opens = _setup(tmp_path, monkeypatch)
    decoy = tmp_path / "synthetic-decoy.json"
    decoy.write_text(json.dumps({"success": True, "segments": [VALID_SEGMENT]}), encoding="utf-8")
    probe = tmp_path / "symlink-probe"
    try:
        probe.symlink_to(decoy)
        probe.unlink()
    except (OSError, NotImplementedError):
        pytest.skip("synthetic symlink fixture unavailable")

    def run(argv, **_kw):
        spec = json.loads(Path(argv[-1]).read_text())
        Path(spec["output"]).symlink_to(decoy)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(process_utils, "run_hidden", run)
    result = transcribe(service, {"audio": str(audio(tmp_path)), "language": "en"})
    assert not result["success"] and result["error_code"] == "transcription_worker_failed"
    assert not opens and len(releases) == 1 and events[0]["success"] is False


def test_hardlinked_worker_output_does_not_read_synthetic_decoy(tmp_path, monkeypatch):
    service, _, releases, events, opens = _setup(tmp_path, monkeypatch)
    def run(argv, **_kw):
        spec = json.loads(Path(argv[-1]).read_text())
        output = Path(spec["output"])
        # Same worker-temp volume, not the potentially different pytest volume.
        decoy = output.with_name("synthetic-hardlink-decoy.json")
        decoy.write_text(json.dumps({"success": True, "segments": [VALID_SEGMENT]}), encoding="utf-8")
        try:
            os.link(decoy, output)
        except OSError:
            pytest.skip("synthetic hardlink fixture unavailable")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(process_utils, "run_hidden", run)
    result = transcribe(service, {"audio": str(audio(tmp_path)), "language": "en"})
    assert not result["success"] and result["error_code"] == "transcription_worker_failed"
    assert not opens and len(releases) == 1 and events[0]["success"] is False


def test_growing_result_reads_only_initial_size_plus_one(tmp_path, monkeypatch):
    service, _, releases, events, opens = _setup(tmp_path, monkeypatch)
    outputs = []
    original_read_text, original_read = Path.read_text, os.read
    initial_size = []
    observed = []
    mutated = False

    def grow(path):
        nonlocal mutated
        if not mutated:
            mutated = True
            with path.open("ab") as stream:
                stream.write(b" " * (1024 * 1024))

    def read_text(path, *args, **kwargs):
        if outputs and path == outputs[0]:
            grow(path)
            text = original_read_text(path, *args, **kwargs)
            observed.append(len(text.encode("utf-8")))
            return text
        return original_read_text(path, *args, **kwargs)

    def read_fd(fd, count):
        block = original_read(fd, count)
        if outputs and os.fstat(fd).st_ino == outputs[0].stat().st_ino:
            observed.append(len(block))
            grow(outputs[0])
        return block

    def run(argv, **_kw):
        spec = json.loads(Path(argv[-1]).read_text())
        path = Path(spec["output"])
        path.write_text(json.dumps({"success": True, "segments": [VALID_SEGMENT]}), encoding="utf-8")
        outputs.append(path)
        initial_size.append(path.stat().st_size)
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(Path, "read_text", read_text)
    monkeypatch.setattr(os, "read", read_fd)
    monkeypatch.setattr(process_utils, "run_hidden", run)
    result = transcribe(service, {"audio": str(audio(tmp_path)), "language": "en"})
    assert not result["success"] and result["error_code"] == "transcription_worker_failed"
    assert mutated and sum(observed) == initial_size[0] + 1
    assert len(opens) == len(releases) == 1 and events[0]["success"] is False
