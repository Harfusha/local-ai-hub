import json
from pathlib import Path
from types import SimpleNamespace
import wave

from local_ai_hub.service_transcription import transcribe
from local_ai_hub import whisper_execution
from local_ai_hub.request_budget import current_execution_budget


def test_cpu_profile_transcribes_multiple_chunks_without_an_explicit_budget(tmp_path, monkeypatch):
    audio = tmp_path / "audio.wav"
    with wave.open(str(audio), "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        stream.writeframes(b"\0\0" * 16000 * 61)
    weights = tmp_path / "weights"
    weights.write_bytes(b"fixture")
    monkeypatch.setattr(whisper_execution, "locate_whisper_model_for_worker", lambda *_a, **_kw:
                        SimpleNamespace(ok=True, cached_model=str(weights)))
    monkeypatch.setattr(whisper_execution, "whisper_identity", lambda *_a: {})
    monkeypatch.setattr(whisper_execution, "validate_whisper_execution", lambda *_a: None)
    chunks = []
    budgets = []

    def run_worker(command, **_kwargs):
        budgets.append(current_execution_budget())
        spec = json.loads(Path(command[-1]).read_text(encoding="utf-8"))
        chunks.extend(chunk["audio_seconds"] for chunk in spec["chunks"])
        Path(spec["output"]).write_text(json.dumps({"success": True, "segments": [
            {"text": "part", "eval_count": 2, "output_truncated": False} for _ in spec["chunks"]]}),
                                        encoding="utf-8")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(whisper_execution.process_utils, "run_hidden", run_worker)
    releases = []
    scheduler = SimpleNamespace(acquire_background_cpu=lambda *_a, **_kw: {"state": "accepted", "lease_id": "lease"},
                                release_background_cpu=lambda *args: releases.append(args))
    service = SimpleNamespace(config={"_execution_manifest": {}, "hardware": {"profile": "cpu"}}, scheduler=scheduler)
    result = transcribe(service, {"audio_path": str(audio), "max_tokens": 4})
    assert result["success"] is True, result
    assert chunks == [30, 30, 1]
    assert result["text"] == "part part part"
    assert budgets[0].snapshot()["usage"]["model_calls"] == 3
    assert releases[0][0] == "lease"
