from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from capability_evidence_support import config as evidence_config, evidence, sync_host_result_task_identity
from local_ai_hub import process_utils, whisper_execution, whisper_policy
from local_ai_hub.model_capability_matrix import execution_settings_identity
from local_ai_hub.service_transcription import transcribe
from whisper_fixture_support import _verified_whisper_cache


def installed(tmp_path, monkeypatch, qualified_tokens=224):
    config = {**evidence_config(), "_execution_manifest": {},
        "server": {"state_dir": str(tmp_path), "request_timeout_seconds": 30},
        "transcription": {"enabled": True, "device": "cpu"}}
    payload = whisper_execution.whisper_payload("en", qualified_tokens)
    execution = {"model_digest": whisper_policy.MODEL_SHA256["base"], "provider": "whisper",
        "device": "cpu", "runtime_version": "fixture.1", "quantization": "fp32", "tokenizer_digest": "b" * 64,
        "template_digest": hashlib.sha256(b"auto-or-explicit-language/transcribe/no-timestamps").hexdigest(),
        "prompt_contract": "whisper-transcribe-v2", "recipe_version": "whisper-bounded-v2",
        "stop_contract": "greedy-eot-or-sample-limit-v1", "execution_settings_hash": execution_settings_identity(payload)}
    source = evidence()
    for row in (source["installed"][0], source["qualifications"][0], source["host_results"][0]):
        row.update(execution)
        row.update(model="whisper:base", max_context_tokens=448, max_input_tokens=4,
                   max_output_tokens=224, context_reserve_tokens=0, max_audio_seconds=60)
    source["installed"][0]["provider_max_context_tokens"] = 448
    source["qualifications"][0].update(task_kind="transcription", purpose="transcribe", language="en", modality="audio")
    sync_host_result_task_identity(source)
    source["host_results"][0]["p95_total_ms"] = 1
    receipt = tmp_path / "model-capability-evidence.json"
    receipt.write_text(json.dumps(source), encoding="utf-8")
    monkeypatch.setattr(whisper_execution, "whisper_identity", lambda _model, actual_payload: {
        **execution, "execution_settings_hash": execution_settings_identity(actual_payload)})
    leases = []
    releases = []
    scheduler = SimpleNamespace(
        acquire_background_cpu=lambda owner, memory, **kwargs: leases.append((owner, memory, kwargs)) or {"state": "accepted", "lease_id": "cpu-lease"},
        release_background_cpu=lambda lease, owner: releases.append((lease, owner)) or True)
    return SimpleNamespace(config=config, scheduler=scheduler), receipt, leases, releases, execution


def audio(tmp_path, seconds=1):
    path = tmp_path / "speech.wav"
    whisper_execution._write_pcm(path, b"\0\0" * 16000 * seconds)
    return path


def test_missing_evaluation_receipt_does_not_block_installed_local_transcription(tmp_path, monkeypatch, _verified_whisper_cache):
    service, receipt, leases, _, _ = installed(tmp_path, monkeypatch)
    receipt.write_text("{}", encoding="utf-8")
    service.config["transcription"]["cache_dir"] = str(_verified_whisper_cache)

    def run(argv, **_kwargs):
        spec = json.loads(Path(argv[-1]).read_text())
        Path(spec["output"]).write_text(json.dumps({
            "success": True, "text": "local result", "eval_count": 4, "output_truncated": False,
        }))
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(process_utils, "run_hidden", run)
    result = transcribe(service, {"audio": str(audio(tmp_path)), "language": "en"})
    assert result["success"] is True and result["text"] == "local result"
    assert len(leases) == 1 and "qualification_id" not in result


def test_installed_transcription_supports_automatic_language_detection(tmp_path, monkeypatch, _verified_whisper_cache):
    service, _, leases, _, _ = installed(tmp_path, monkeypatch)
    service.config["transcription"]["cache_dir"] = str(_verified_whisper_cache)

    def run(argv, **_kwargs):
        spec = json.loads(Path(argv[-1]).read_text())
        assert spec["payload"]["options"]["language"] is None
        Path(spec["output"]).write_text(json.dumps({
            "success": True, "text": "detected speech", "eval_count": 4,
            "output_truncated": False, "language": "cs",
        }))
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(process_utils, "run_hidden", run)
    result = transcribe(service, {"audio": str(audio(tmp_path)), "language": "auto"})
    assert result["success"] is True and result["language"] == "cs"
    assert len(leases) == 1


def test_bounded_transcription_divides_total_tokens_and_shares_deadline_across_chunks(tmp_path, monkeypatch):
    service, _, leases, releases, _ = installed(tmp_path, monkeypatch, qualified_tokens=128)
    requests = []
    def run(argv, **kwargs):
        spec = json.loads(Path(argv[-1]).read_text())
        requests.append((spec, kwargs))
        Path(spec["output"]).write_text(json.dumps({"success": True, "text": "hello", "eval_count": 5, "output_truncated": False}))
        return subprocess.CompletedProcess(argv, 0, "", "")
    monkeypatch.setattr(process_utils, "run_hidden", run)
    result = transcribe(service, {"audio": str(audio(tmp_path, 31)), "language": "en",
        "execution_budget": {"max_model_calls": 2, "max_output_tokens": 256}})
    assert result["success"] is True, result
    assert len(requests) == 2 and len(leases) == len(releases) == 1
    assert [request[0]["payload"]["options"]["num_predict"] for request in requests] == [128, 128]
    assert requests[0][0]["deadline"] == requests[1][0]["deadline"]
    assert requests[0][1]["timeout"] <= 15 and requests[1][1]["timeout"] <= requests[0][1]["timeout"]
    assert result["execution_budget"]["usage"]["model_calls"] == 2
    assert result["execution_budget"]["usage"]["output_tokens"] == 10
    assert result["audio_seconds"] == 31 and result["text"] == "hello hello"


def test_long_audio_cannot_start_more_chunks_than_request_call_allowance(tmp_path, monkeypatch):
    service, _, leases, _, _ = installed(tmp_path, monkeypatch)
    monkeypatch.setattr(process_utils, "run_hidden", lambda *_args, **_kwargs: pytest.fail("unfunded chunk"))
    result = transcribe(service, {"audio": str(audio(tmp_path, 31)), "language": "en"})
    assert result["error_code"] == "execution_budget_exceeded"
    assert result["budget_reason"] == "model_calls" and leases == []


def test_whisper_runtime_deadline_replaces_evaluation_latency_gate(tmp_path, monkeypatch, _verified_whisper_cache):
    service, receipt, leases, _, _ = installed(tmp_path, monkeypatch, qualified_tokens=128)
    service.config["transcription"]["cache_dir"] = str(_verified_whisper_cache)
    source = json.loads(receipt.read_text())
    source["host_results"][0]["p95_total_ms"] = 10000
    receipt.write_text(json.dumps(source))

    def run(argv, **_kwargs):
        spec = json.loads(Path(argv[-1]).read_text())
        Path(spec["output"]).write_text(json.dumps({
            "success": True, "text": "chunk", "eval_count": 3, "output_truncated": False,
        }))
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(process_utils, "run_hidden", run)
    result = transcribe(service, {"audio": str(audio(tmp_path, 31)), "language": "en",
        "execution_budget": {"max_model_calls": 2, "max_output_tokens": 256}})
    assert result["success"] is True, result
    assert result["text"] == "chunk chunk" and len(leases) == 1


def test_sample_limit_is_incomplete_and_does_not_claim_full_transcript(tmp_path, monkeypatch):
    service, _, _, releases, _ = installed(tmp_path, monkeypatch, qualified_tokens=20)
    def run(argv, **_kwargs):
        spec = json.loads(Path(argv[-1]).read_text())
        Path(spec["output"]).write_text(json.dumps({"success": True, "text": "partial", "eval_count": 20, "output_truncated": True}))
        return subprocess.CompletedProcess(argv, 0, "", "")
    monkeypatch.setattr(process_utils, "run_hidden", run)
    result = transcribe(service, {"audio": str(audio(tmp_path)), "language": "en", "max_tokens": 20})
    assert result["success"] is False and result["output_truncated"] is True
    assert result["error_code"] == "transcription_output_limit" and len(releases) == 1


def test_unconfirmed_whisper_cleanup_retains_cpu_capacity(tmp_path, monkeypatch):
    service, _, _, releases, _ = installed(tmp_path, monkeypatch)
    def run(argv, **_kwargs):
        raise process_utils.ProcessCleanupUnverifiedError(argv, process=SimpleNamespace(), tree_termination_confirmed=False)
    monkeypatch.setattr(process_utils, "run_hidden", run)
    with pytest.raises(process_utils.ProcessCleanupUnverifiedError):
        transcribe(service, {"audio": str(audio(tmp_path)), "language": "en"})
    assert releases == []


def test_whisper_cpu_lease_waits_for_confirmed_process_exit(tmp_path, monkeypatch):
    service, _, _, releases, _ = installed(tmp_path, monkeypatch)
    exited = threading.Event()
    released = threading.Event()
    original_release = service.scheduler.release_background_cpu
    service.scheduler.release_background_cpu = lambda *args: original_release(*args) and released.set()

    def run(argv, **_kwargs):
        process = SimpleNamespace(wait=lambda: exited.wait(2))
        raise process_utils.ProcessCleanupUnverifiedError(argv, process=process, tree_termination_confirmed=True)

    monkeypatch.setattr(process_utils, "run_hidden", run)
    with pytest.raises(process_utils.ProcessCleanupUnverifiedError):
        transcribe(service, {"audio": str(audio(tmp_path)), "language": "en"})
    assert releases == []
    exited.set()
    assert released.wait(1) and len(releases) == 1


def test_worker_enforces_sample_len_before_model_decode(tmp_path, monkeypatch, _verified_whisper_cache):
    from local_ai_hub.whisper_worker import decode_bounded

    service, _, _, _, execution = installed(tmp_path, monkeypatch, qualified_tokens=20)
    path = audio(tmp_path)
    seen = []
    class Array:
        def astype(self, _dtype): return self
        def __truediv__(self, _value): return self
    class Model:
        def __init__(self, dims): self.dims = dims
        def load_state_dict(self, _state): pass
        def to(self, device): assert device == "cpu"; return self
        def eval(self): return self
    def decode(model, mel, options):
        seen.append(options)
        assert options.sample_len == 20 and options.language == "en"
        assert options.temperature == 0 and options.beam_size is None and options.best_of is None
        assert options.fp16 is False and options.without_timestamps is True
        return SimpleNamespace(tokens=[1] * 20, text="at limit")
    monkeypatch.setitem(sys.modules, "numpy", SimpleNamespace(frombuffer=lambda *_a, **_k: Array(), int16="int16", float32="float32"))
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(set_num_threads=lambda n: None,
        load=lambda *_a, **_k: {"dims": {"n_text_ctx": 448, "n_mels": 80}, "model_state_dict": {}}))
    monkeypatch.setitem(sys.modules, "whisper", SimpleNamespace(Whisper=Model, ModelDimensions=lambda **kw: SimpleNamespace(**kw),
        DecodingOptions=lambda **kw: SimpleNamespace(**kw), pad_or_trim=lambda x: x,
        log_mel_spectrogram=lambda *_a, **_k: object(), decode=decode))
    monkeypatch.setitem(sys.modules, "whisper.decoding", SimpleNamespace(DecodingTask=lambda *_a: SimpleNamespace(initial_tokens=[1, 2, 3, 4])))
    spec = {"config": service.config, "model": "base", "weights": str(_verified_whisper_cache / "base.pt"),
        "audio": str(path), "audio_sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "audio_seconds": 1,
        "payload": whisper_execution.whisper_payload("en", 20), "execution": execution, "deadline": time.monotonic() + 5}
    result = decode_bounded(spec)
    assert len(seen) == 1 and result["eval_count"] == 20 and result["output_truncated"] is True


def test_isolated_whisper_worker_rejects_unbounded_request_before_provider_load(tmp_path):
    from local_ai_hub import whisper_worker

    spec = {"deadline": time.monotonic() + 5, "model": "base", "payload": {"options": {"num_predict": 0, "language": "en"}},
            "output": str(tmp_path / "result.json")}
    request = tmp_path / "request.json"
    request.write_text(json.dumps(spec))
    completed = process_utils.run_hidden([sys.executable, "-I", whisper_worker.__file__, str(request)],
        capture_output=True, text=True, timeout=5, check=False)
    assert completed.returncode == 0, completed.stderr
    result = json.loads((tmp_path / "result.json").read_text())
    assert result["success"] is False and "invalid bounded Whisper decode options" in result["error"]
