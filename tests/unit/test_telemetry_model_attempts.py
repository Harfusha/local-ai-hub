import io
import subprocess
import time
from urllib.error import HTTPError
from unittest.mock import Mock

from local_ai_hub import ollama as ollama_module
from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.telemetry import TelemetryStore
from local_ai_hub.telemetry_attempts import (
    inference_attempt_callback, inference_attempt_error_type, run_auxiliary_inference_attempt,
)


def test_inference_attempt_callback_requires_explicit_runtime_support_and_records_metadata_only():
    events = []
    telemetry = type("Telemetry", (), {"record_stage": lambda self, **event: events.append(event)})()
    unsupported = type("Runtime", (), {"_supports_http_attempt_telemetry": False})()
    assert inference_attempt_callback(unsupported, telemetry, action="reason", model="test-model") is None

    supported = type("Runtime", (), {"_supports_http_attempt_telemetry": True})()
    callback = inference_attempt_callback(supported, telemetry, action="pipeline:worker", model="test-model")
    assert callable(callback)
    callback(1234.5, False, "http_503")

    assert events == [{
        "action": "pipeline:worker", "model": "test-model", "stage": "inference_attempt",
        "created_at": 1234.5, "success": False, "error_type": "http_503",
    }]
    assert "prompt" not in events[0] and "response" not in events[0]


def test_attempt_error_type_exposes_only_allowlisted_categories():
    assert inference_attempt_error_type(False, "timeout") == "timeout"
    assert inference_attempt_error_type(False, "http_error") == "http_error"
    assert inference_attempt_error_type(False, "http_503") == "http_503"
    assert inference_attempt_error_type(False, "http_999") is None
    assert inference_attempt_error_type(False, "model_request_failed") is None
    assert inference_attempt_error_type(False, "C:\\private\\prompt.txt") is None
    assert inference_attempt_error_type(True, "http_error") is None
    assert inference_attempt_error_type(None, "unknown") is None


def test_model_attempts_exclude_cache_and_preserve_logical_call_fields(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        now = time.time()
        store.record(
            event_type="inference", model="test-model", cache_hit=False, coalesced=False,
            success=True, created_at=now + 0.1,
        )
        store.record(
            event_type="inference", model="test-model", cache_hit=True, coalesced=False,
            success=True, created_at=now + 0.3,
        )
        store.record(
            event_type="inference", model="test-model", cache_hit=False, coalesced=True,
            success=False, created_at=now + 0.4,
        )
        store.record_stage(
            stage="inference_attempt", model="test-model", success=True,
            created_at=now + 0.15,
        )
        store.record_stage(
            stage="inference_attempt", model="test-model", success=False,
            error_type="http_503", created_at=now + 0.2,
        )
        store.record_stage(
            stage="model_attempt", model="test-model", success=False,
            created_at=now + 0.5,
        )
        store.record_stage(
            stage="inference_attempt", model="fallback-model", success=False, error_type="timeout",
            created_at=now + 0.25,
        )
        store.record(
            event_type="inference", model="cache-only-model", cache_hit=True, coalesced=False,
            success=True, created_at=now + 0.35,
        )
        store.record(
            event_type="inference", model="unmeasured-model", cache_hit=False, coalesced=False,
            success=False, created_at=now + 0.36,
        )

        report_by_model = {
            row["model"]: row for row in store.report(scope="process")["by_model"]
        }
        report_row = report_by_model["test-model"]
        assert report_row["calls"] == 3
        assert report_row["failures"] == 1
        assert report_row["last_used_at"] == now + 0.4
        assert report_row["inference_attempts"] == 2
        assert report_row["cache_or_coalesced_calls"] == 2
        assert report_row["inference_attempts_status"] == "observed"
        assert report_row["last_attempt_at"] == now + 0.2
        assert report_row["last_attempt_status"] == "failure"
        assert report_row["last_attempt_error_type"] == "http_503"
        assert report_row["last_attempt_success"] is False

        status_by_model = {
            row["model"]: row for row in store.realtime_summary(scope="process")["by_model"]
        }
        status_row = status_by_model["test-model"]
        assert status_row == report_row
        assert status_by_model["cache-only-model"]["inference_attempts_status"] == "observed_zero"
        assert status_by_model["cache-only-model"]["cache_or_coalesced_calls"] == 1
        assert status_by_model["cache-only-model"]["last_attempt_status"] == "unknown"
        assert status_by_model["cache-only-model"]["last_attempt_error_type"] is None
        assert status_by_model["unmeasured-model"]["inference_attempts"] == 0
        assert status_by_model["unmeasured-model"]["inference_attempts_status"] == "unknown"
        attempt_timeline = store.get_timeline_page(limit=20, event_type="stage")["timeline"]
        test_model_attempts = [
            row for row in attempt_timeline
            if row["model"] == "test-model" and row["stage"] == "inference_attempt"
        ]
        assert [row["attempt_status"] for row in test_model_attempts] == ["success", "failure"]
        assert [row["success"] for row in test_model_attempts] == [True, False]
        assert [row["attempt_transport_success"] for row in test_model_attempts] == [True, False]
        latest_timeline_attempt = {
            row["model"]: row for row in attempt_timeline if row["stage"] == "inference_attempt"
        }
        assert latest_timeline_attempt["test-model"]["attempt_status"] == "failure"
        assert latest_timeline_attempt["test-model"]["attempt_error_type"] == "http_503"
        assert latest_timeline_attempt["fallback-model"]["attempt_status"] == "unknown"
        assert latest_timeline_attempt["fallback-model"]["attempt_error_type"] == "timeout"
        assert latest_timeline_attempt["fallback-model"]["success"] is None
        assert latest_timeline_attempt["fallback-model"]["attempt_transport_success"] is False
        assert latest_timeline_attempt["fallback-model"]["attempt_status"] == "unknown"
        assert "attempt_transport_success" not in store.get_timeline_page(
            limit=20, event_type="inference"
        )["timeline"][0]
        fallback_row = report_by_model["fallback-model"]
        assert fallback_row["model"] == "fallback-model"
        assert fallback_row["calls"] == 0
        assert fallback_row["inference_attempts"] == 1
        assert fallback_row["inference_attempts_status"] == "observed"
        assert fallback_row["last_used_at"] is None
        assert fallback_row["last_attempt_status"] == "unknown"
        assert fallback_row["last_attempt_error_type"] == "timeout"
        assert fallback_row["last_attempt_success"] is None
        cache_only_row = report_by_model["cache-only-model"]
        assert cache_only_row["model"] == "cache-only-model"
        assert cache_only_row["calls"] == 1
        assert cache_only_row["inference_attempts"] == 0
        assert cache_only_row["inference_attempts_status"] == "observed_zero"
        assert cache_only_row["last_attempt_at"] is None
        assert cache_only_row["last_attempt_status"] == "unknown"
        assert cache_only_row["last_attempt_error_type"] is None
    finally:
        store.close()


def test_model_attempt_report_discloses_empty_measurement_and_bounded_listing(tmp_path):
    store = TelemetryStore(tmp_path / "full", enabled=True)
    try:
        now = time.time()
        for index in range(101):
            store.record(
                event_type="inference", model=f"model-{index:03d}",
                cache_hit=True, success=True, created_at=now + index / 1000,
            )
        report = store.report(scope="process")
        assert len(report["by_model"]) == 100
        assert report["by_model_page"] == {
            "limit": 100, "returned_count": 100, "total": 101, "truncated": True,
        }
        summary = store.realtime_summary(scope="process")
        assert summary["by_model_page"] == report["by_model_page"]
        assert all(row["inference_attempts"] == 0 for row in report["by_model"])
        assert all(row["inference_attempts_status"] == "observed_zero" for row in report["by_model"])
    finally:
        store.close()

    disabled = TelemetryStore(tmp_path / "off", enabled=False)
    assert disabled.report(scope="process") == {"enabled": False}

    minimal = TelemetryStore(tmp_path / "minimal", enabled=True, mode="minimal")
    try:
        minimal_report = minimal.report(scope="process")
        assert minimal_report["status"] == "unavailable"
        assert minimal_report["reason"] == "telemetry_mode_minimal"
        assert minimal_report["by_model"] == []
        assert "by_model_page" not in minimal_report
    finally:
        minimal.close()


def test_model_mixed_cached_and_uncached_calls_without_markers_remain_unknown(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        store.record(
            event_type="inference", model="mixed-model", cache_hit=True, success=True,
        )
        store.record(
            event_type="inference", model="mixed-model", cache_hit=False, coalesced=False,
            success=True,
        )
        assert store.flush(10)

        row = next(
            row for row in store.report(scope="process")["by_model"]
            if row["model"] == "mixed-model"
        )
        assert row["calls"] == 2
        assert row["inference_attempts"] == 0
        assert row["cache_or_coalesced_calls"] == 1
        assert row["inference_attempts_status"] == "unknown"
    finally:
        store.close()


def test_auxiliary_attempt_recorder_keeps_only_bounded_metadata():
    events = []
    telemetry = type("Telemetry", (), {
        "enabled": True,
        "mode": "full",
        "record_stage": lambda self, **event: events.append(event),
    })()
    result = run_auxiliary_inference_attempt(
        telemetry, action="auxiliary.embedding", model="fixture-model",
        operation=lambda: {"success": True, "text": "private model output"},
    )
    assert result["text"] == "private model output"
    assert events[0]["stage"] == "auxiliary_inference_attempt"
    assert events[0]["action"] == "auxiliary.embedding"
    assert events[0]["model"] == "fixture-model"
    assert events[0]["success"] is True
    assert not {"text", "prompt", "response"}.intersection(events[0])

    try:
        run_auxiliary_inference_attempt(
            telemetry, action="auxiliary.reranking", model="fixture-reranker",
            operation=lambda: (_ for _ in ()).throw(TimeoutError("private path")),
        )
    except TimeoutError:
        pass
    else:
        raise AssertionError("backend timeout must propagate")
    assert events[1]["success"] is False
    assert events[1]["error_type"] == "timeout"
    assert "private path" not in str(events[1])

    try:
        run_auxiliary_inference_attempt(
            telemetry, action="auxiliary.transcription", model="base",
            operation=lambda: (_ for _ in ()).throw(subprocess.TimeoutExpired("worker", 1)),
        )
    except subprocess.TimeoutExpired:
        pass
    else:
        raise AssertionError("subprocess timeout must propagate")
    assert events[2]["success"] is False
    assert events[2]["error_type"] == "timeout"

    disabled_mode = type("Telemetry", (), {
        "enabled": True, "mode": "minimal", "record_stage": lambda self, **event: events.append(event),
    })()
    run_auxiliary_inference_attempt(
        disabled_mode, action="auxiliary.transcription", model="base",
        operation=lambda: object(),
    )
    assert len(events) == 3


def test_auxiliary_attempt_report_is_separate_and_absence_remains_unknown(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        store.record_stage(
            stage="auxiliary_inference_attempt", action="auxiliary.embedding",
            model="fixture-model", success=True, created_at=time.time() + 0.1,
        )
        report = store.report(scope="process")
        item = report["auxiliary_by_model"][0]
        assert report["auxiliary_attempts_status"] == "observed"
        assert item["operation"] == "auxiliary.embedding"
        assert item["model"] == "fixture-model"
        assert item["attempts"] == 1
        assert item["last_attempt_status"] == "success"
        assert report["by_model"] == []
        realtime = store.realtime_summary(scope="process")
        assert realtime["auxiliary_by_model"] == report["auxiliary_by_model"]
        assert realtime["auxiliary_attempts_status"] == "observed"
    finally:
        store.close()

    empty = TelemetryStore(tmp_path / "empty", enabled=True)
    try:
        assert empty.report(scope="process")["auxiliary_attempts_status"] == "unknown"
        assert empty.realtime_summary(scope="process")["auxiliary_attempts_status"] == "unknown"
    finally:
        empty.close()

    minimal = TelemetryStore(tmp_path / "minimal", enabled=True, mode="minimal")
    try:
        assert minimal.report(scope="process")["auxiliary_attempts_status"] == "unavailable"
        assert minimal.realtime_summary(scope="process")["auxiliary_attempts_status"] == "unavailable"
    finally:
        minimal.close()

def _bare_ollama_runtime():
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {
        "ollama": {"enabled": True, "request_attempts": 2, "retry_delay_seconds": 0},
        "llama_cpp": {},
    }
    runtime.timeout = 3.0
    runtime.base_url = "http://127.0.0.1:11434"
    runtime.llama_cpp = None
    return runtime


def _successful_response():
    return io.BytesIO(b'{"response":"ok","done":true,"done_reason":"stop"}\n')


def _request(runtime, on_attempt):
    return runtime.request_stream(
        "/api/generate", {"model": "safe-model", "prompt": "private"}, None,
        timeout=2.0, on_request_attempt=on_attempt,
    )


def test_ollama_attempt_telemetry_records_one_successful_http_dispatch(monkeypatch):
    callback = Mock()
    dispatch = Mock(side_effect=lambda *_args, **_kwargs: _successful_response())
    monkeypatch.setattr(ollama_module, "required_inference_device", lambda: None)
    monkeypatch.setattr(ollama_module, "admit_transport", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(ollama_module, "urlopen", dispatch)

    before = time.time()
    result = _request(_bare_ollama_runtime(), callback)
    after = time.time()

    assert result["done"] is True
    dispatch.assert_called_once()
    callback.assert_called_once()
    started_at, success, error_type = callback.call_args.args
    assert before <= started_at <= after
    assert success is True and error_type == ""
    assert callback.call_args.kwargs == {}


def test_ollama_attempt_telemetry_records_failed_request_then_retry_success(monkeypatch):
    callback = Mock()
    dispatch = Mock(side_effect=[
        HTTPError("http://127.0.0.1:11434/api/generate", 500, "allocation failed", {}, io.BytesIO(b"CUDA out of memory")),
        _successful_response(),
    ])
    monkeypatch.setattr(ollama_module, "required_inference_device", lambda: None)
    monkeypatch.setattr(ollama_module, "admit_transport", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(ollama_module, "urlopen", dispatch)

    from local_ai_hub.model_policy import ModelExecutionPolicy
    runtime = _bare_ollama_runtime()
    runtime.model_policy = ModelExecutionPolicy(runtime.config)
    result = _request(runtime, callback)

    assert result["done"] is True
    assert dispatch.call_count == 2
    assert callback.call_count == 2
    first, second = [call.args for call in callback.call_args_list]
    assert first[1:] == (False, "http_500")
    assert second[1:] == (True, "")
    assert second[0] >= first[0]


def test_ollama_attempt_telemetry_records_terminal_http_failure(monkeypatch):
    callback = Mock()
    dispatch = Mock(side_effect=HTTPError(
        "http://127.0.0.1:11434/api/generate", 400, "bad request", {}, io.BytesIO(b"{}"),
    ))
    monkeypatch.setattr(ollama_module, "required_inference_device", lambda: None)
    monkeypatch.setattr(ollama_module, "admit_transport", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(ollama_module, "urlopen", dispatch)

    result = _request(_bare_ollama_runtime(), callback)

    assert "error" in result
    dispatch.assert_called_once()
    callback.assert_called_once()
    assert callback.call_args.args[1:] == (False, "http_400")


def test_ollama_attempt_telemetry_does_not_count_before_transport_admission(monkeypatch):
    callback = Mock()
    dispatch = Mock()
    monkeypatch.setattr(ollama_module, "required_inference_device", lambda: None)
    monkeypatch.setattr(ollama_module, "admit_transport", lambda *_args, **_kwargs: {
        "success": False, "request_not_sent": True, "error": "denied",
    })
    monkeypatch.setattr(ollama_module, "urlopen", dispatch)

    result = _request(_bare_ollama_runtime(), callback)

    assert result["request_not_sent"] is True
    dispatch.assert_not_called()
    callback.assert_not_called()


def test_ollama_attempt_telemetry_does_not_replay_generic_503(monkeypatch):
    callback = Mock()
    dispatch = Mock(side_effect=HTTPError(
        "http://127.0.0.1:11434/api/generate", 503, "busy", {}, io.BytesIO(b"busy"),
    ))
    monkeypatch.setattr(ollama_module, "required_inference_device", lambda: None)
    monkeypatch.setattr(ollama_module, "admit_transport", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(ollama_module, "urlopen", dispatch)
    result = _request(_bare_ollama_runtime(), callback)
    assert result["error_code"] == "provider_http_error"
    dispatch.assert_called_once()
    callback.assert_called_once()
    assert callback.call_args.args[1:] == (False, "http_503")
