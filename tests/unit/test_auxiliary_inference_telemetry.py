from __future__ import annotations

from unittest.mock import Mock

from local_ai_hub.embeddings import EmbeddingModel
from local_ai_hub.reranker import Reranker
from whisper_fixture_support import _verified_whisper_cache


class _Telemetry:
    enabled = True
    mode = "full"

    def __init__(self):
        self.events = []

    def record_stage(self, **event):
        self.events.append(event)


def test_embedding_records_only_physical_encode_attempt(tmp_path):
    model = EmbeddingModel({
        "server": {"state_dir": str(tmp_path)},
        "models": {"embedding": "fixture-embedding", "embedding_backend": "sentence-transformers"},
        "cache": {"embeddings": False},
    })

    class Encoder:
        prompts = {}

        def encode(self, texts, **_kwargs):
            return [[0.25, 0.75] for _ in texts]

    model._model = Encoder()
    model.active_backend = "sentence-transformers"
    model.active_device = "cpu"
    model._loaded_model_name = "fixture-embedding"
    model.telemetry = _Telemetry()
    model._embedding_input_tokens = lambda *_args: 1
    model._admit_embedding_batch = lambda *_args, **_kwargs: None

    vectors, backend = model._encode_st_batch_locked(["fixture input"], query=False, priority=3)

    assert vectors == [[0.25, 0.75]]
    assert backend == "sentence-transformers"
    assert len(model.telemetry.events) == 1
    event = model.telemetry.events[0]
    assert event["action"] == "auxiliary.embedding"
    assert event["model"] == "fixture-embedding"
    assert event["stage"] == "auxiliary_inference_attempt"
    assert event["success"] is True


def test_reranker_records_physical_predict_attempt():
    reranker = Reranker({
        "models": {"reranker": "fixture-reranker", "reranker_backend": "sentence-transformers",
                   "reranker_device": "cpu"},
    })
    reranker.active_backend = "sentence-transformers"
    reranker.active_device = "cpu"
    reranker.telemetry = _Telemetry()
    reranker._model = Mock()
    reranker._model.predict.return_value = [0.8]
    reranker._ensure_model = Mock(return_value=True)
    reranker._admit_pairs = lambda _pairs, **_kwargs: None
    reranker._reranking_input_tokens = lambda _payload: 1

    scores = reranker._predict([("query", "candidate")], priority=3)

    assert list(scores) == [0.8]
    assert reranker.telemetry.events == [{
        "action": "auxiliary.reranking", "model": "fixture-reranker",
        "stage": "auxiliary_inference_attempt",
        "created_at": reranker.telemetry.events[0]["created_at"],
        "success": True, "error_type": "",
    }]


def test_whisper_worker_handoff_records_bounded_attempt(tmp_path, monkeypatch, _verified_whisper_cache):
    import json
    import subprocess
    from pathlib import Path

    from local_ai_hub import process_utils
    from local_ai_hub.service_transcription import transcribe
    from local_ai_hub.telemetry import TelemetryStore
    from test_whisper_bounded_execution import audio, installed

    service, _receipt, _leases, _releases, _execution = installed(tmp_path, monkeypatch)
    service.config["transcription"]["cache_dir"] = str(_verified_whisper_cache)
    telemetry = TelemetryStore(tmp_path / "telemetry", enabled=True)
    service.telemetry = telemetry

    def fake_worker(argv, **_kwargs):
        spec = json.loads(Path(argv[-1]).read_text(encoding="utf-8"))
        Path(spec["output"]).write_text(json.dumps({
            "success": True,
            "segments": [{
                "text": "fixture transcript", "eval_count": 4,
                "output_truncated": False,
            } for _ in spec["chunks"]],
        }), encoding="utf-8")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(process_utils, "run_hidden", fake_worker)
    try:
        result = transcribe(service, {
            "audio": str(audio(tmp_path)), "language": "en",
            "execution_budget": {"max_model_calls": 1, "max_output_tokens": 32},
        })
        assert result["success"] is True
        report = telemetry.report(scope="process")
        assert report["auxiliary_attempts_status"] == "observed"
        assert report["auxiliary_by_model"] == [{
            "operation": "auxiliary.transcription", "model": "base", "attempts": 1,
            "last_attempt_at": report["auxiliary_by_model"][0]["last_attempt_at"],
            "last_attempt_status": "success", "last_attempt_error_type": None,
        }]
    finally:
        telemetry.close()


def test_whisper_worker_failure_result_is_not_recorded_as_success(tmp_path):
    import json
    import subprocess

    from local_ai_hub.whisper_execution import _read_whisper_worker_result

    output = tmp_path / "result.json"
    expected = {"success": False, "error_code": "transcription_worker_failed"}
    output.write_text(json.dumps(expected), encoding="utf-8")
    completed = subprocess.CompletedProcess(["whisper-worker"], 0)
    assert _read_whisper_worker_result(completed, output, 1024, chunk_count=1, allocation=224) == expected
