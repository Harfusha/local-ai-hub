import os
import pytest
from src.local_ai_hub.laya_training_collector import LayaTrainingCollector
from src.local_ai_hub.laya_unified_coordinator import LayaUnifiedCoordinator
from src.local_ai_hub.telemetry import TelemetryStore


def test_disabled_telemetry_does_not_create_storage(tmp_path):
    state_dir = tmp_path / "missing"
    store = TelemetryStore(state_dir, enabled=False, mode="off")
    try:
        assert not state_dir.exists()
    finally:
        store.close()
    assert not state_dir.exists()


def test_disabled_telemetry_rejects_recording_without_creating_storage(tmp_path):
    state_dir = tmp_path / "missing"
    store = TelemetryStore(state_dir, enabled=False, mode="full")
    try:
        assert store.mode == "off"
        assert store.record(event_type="inference", input_tokens=10) is False
        store.record_http(action="/api/status", success=True)
        assert store.summary()["enabled"] is False
        assert store._thread is None
    finally:
        store.close()
    assert not state_dir.exists()


def test_training_capture_disabled_zero_overhead(tmp_path):
    laya_file = tmp_path / "should_not_exist_laya.jsonl"
    dpo_file = tmp_path / "should_not_exist_dpo.jsonl"
    triplet_file = tmp_path / "should_not_exist_triplet.jsonl"

    # Default: enabled=False
    collector = LayaTrainingCollector(
        laya_inbox_path=laya_file,
        dpo_inbox_path=dpo_file,
        triplet_inbox_path=triplet_file,
        enabled=False,
    )
    assert collector.enabled is False

    # Recording must immediately return None without creating files
    res_laya = collector.record_laya_decision(
        category="routing",
        state={"test": 123},
        question_text="hello",
        expected_choice="fast",
    )
    assert res_laya is None

    res_dpo = collector.record_dpo_pair(
        category="code",
        prompt="prompt",
        chosen="chosen",
        rejected="rejected",
    )
    assert res_dpo is None

    res_trip = collector.record_retrieval_triplet(
        query="query",
        positive="pos",
        negative="neg",
    )
    assert res_trip is None

    # Verify zero disk I/O: no files created
    assert not laya_file.exists()
    assert not dpo_file.exists()
    assert not triplet_file.exists()

    stats = collector.get_stats()
    assert stats["total_samples"] == 0
    assert stats["laya_samples_collected"] == 0
    assert stats["dpo_pairs_collected"] == 0
    assert stats["retrieval_triplets_collected"] == 0


def test_coordinator_with_disabled_training_capture(tmp_path):
    coordinator = LayaUnifiedCoordinator(
        mode="advisory",
        training_capture_enabled=False,
    )
    assert coordinator.collector.enabled is False

    # Execute task analysis
    plan = coordinator.analyze_task(
        instruction="Refactor database queries for faster index scan",
        incoming_context_tokens=1500,
    )
    assert plan.model_recommendation is not None

    # Call verification receipt
    coordinator.record_verification_receipt(
        prompt="Refactor queries",
        chosen_code="select * from idx",
        rejected_code="select * from scan",
    )

    # 0 samples collected
    assert coordinator.collector.get_stats()["total_samples"] == 0


def test_minimal_counts_http_inference_and_attempts_separately(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True, mode="minimal")
    store.record_http(input_tokens=20, output_tokens=5)
    store.record_stage(stage="inference_attempt", input_tokens=20, output_tokens=5)
    store.record(event_type="inference", input_tokens=20, output_tokens=5)
    store.record(event_type="inference", cache_hit=True, input_tokens=20, output_tokens=5)
    store.record(event_type="inference", coalesced=True)
    store.record_system("startup")
    summary = store.summary()
    assert summary["requests_total"] == 1
    assert summary["events"] == 3
    assert summary["inference_attempts_observed"] == 1
    assert summary["cache_or_coalesced_events"] == 2
    assert summary["total_tokens"] == 50
    assert store.realtime_summary()["inference_attempts_observed"] == 1
    store.close()


def test_minimal_cache_and_retry_measurements_do_not_invent_zero(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True, mode="minimal")
    try:
        store.record(event_type="inference", cache_hit="false", coalesced=None)
        first = store.summary()
        assert first["cache_or_coalesced_events"] == 0
        assert first["cache_hit_measured_events"] == 0 and first["retries_observed"] is None
        store.record(event_type="inference", cache_hit=False, coalesced=True, retry_count=0)
        store.record(event_type="inference", cache_hit=True, coalesced=False, retry_count=2)
        for result in (store.summary(), store.realtime_summary()):
            assert result["cache_hit_events"] == 1 and result["coalesced_events"] == 1
            assert result["cache_hit_measured_events"] == 2
            assert result["retry_count_events"] == 2 and result["retries_observed"] == 2
    finally:
        store.close()


def test_cache_layer_does_not_prove_provider_calls(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True, mode="full")
    try:
        store.record(event_type="inference", cache_layer="ollama", cache_hit=False, success=True)
        assert store.flush(timeout=5)
        summary = store.summary()
        assert summary["cache_layers"]["ollama"] == 1
        assert summary["ollama_inference_calls"] is None
        assert summary["ollama_calls_avoided_est"] is None
    finally:
        store.close()


def test_telemetry_store_minimal_mode(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True, mode="minimal")
    assert store.enabled is True
    assert store.mode == "minimal"
    # In minimal mode, no background writer thread is spawned (zero thread overhead)
    assert store._thread is None
    # No sqlite db file initialized
    assert not (tmp_path / "telemetry.sqlite3").exists()

    # Fast in-memory recording
    assert store.record(event_type="inference", input_tokens=150, output_tokens=50) is True
    assert store.record(event_type="inference", input_tokens=100, output_tokens=25) is True
    err_res = store.record_error(component="http", operation="get", error=ValueError("Test err"))
    assert err_res == "minimal_err"

    # Flush is instantaneous
    assert store.flush(timeout=1.0) is True

    # Check summary reports atomic counters from RAM
    summ = store.summary()
    assert summ["enabled"] is True
    assert summ["mode"] == "minimal"
    assert summ["requests_total"] == 0
    assert summ["events"] == 2
    assert summ["errors_total"] == 1
    assert summ["input_tokens"] == 250
    assert summ["output_tokens"] == 75
    assert summ["total_tokens"] == 325
    assert "uptime_seconds" in summ
    report = store.report()
    assert report["status"] == "unavailable"
    assert report["reason"] == "telemetry_mode_minimal"
    assert report["summary"]["requests_total"] == 0
    assert report["summary"]["events"] == 2
    assert report["by_agent"] == []
    assert not (tmp_path / "telemetry.sqlite3").exists()


def test_telemetry_store_full_mode(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True, mode="full", batch_size=32, flush_interval_seconds=0.1)
    assert store.enabled is True
    assert store.mode == "full"
    # In full mode, background writer thread is running and SQLite is active
    assert store._thread is not None
    assert (tmp_path / "telemetry.sqlite3").exists()

    # Recording queues event
    assert store.record(event_type="inference", input_tokens=100, output_tokens=50, duration_ms=12.5) is True
    assert store.flush(timeout=2.0) is True

    summ = store.summary()
    assert summ["enabled"] is True
    assert summ.get("mode") != "minimal"
    assert summ["events"] >= 1
    assert summ["local_input_tokens_est"] >= 100
    assert summ["local_output_tokens_est"] >= 50
    store._stop.set()
    if store._thread and store._thread.is_alive():
        store._thread.join(timeout=1.0)


def test_minimal_attempt_status_distinguishes_reuse_from_unknown(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True, mode="minimal")
    try:
        def status():
            summary = store.summary()["inference_attempts_status"]
            assert store.realtime_summary()["inference_attempts_status"] == summary
            return summary

        assert status() == "unknown"
        store.record(event_type="inference", cache_hit=True)
        assert status() == "observed_zero"
        store.record(event_type="inference", coalesced=True)
        assert status() == "observed_zero"
        store.record(event_type="inference", cache_hit=False)
        assert status() == "unknown"
        store.record_stage(stage="inference_attempt")
        assert status() == "observed"
    finally:
        store.close()


@pytest.mark.parametrize(("config", "expected"), [
    ({}, ("", True, True)),
    ({"telemetry": {"mode": "off"}}, ("off", False, False)),
    ({"observability": {"enabled": False}, "telemetry": {"mode": "full"}}, ("off", False, False)),
    ({"observability": {"enabled": True}, "telemetry": {"mode": "off"}}, ("off", False, False)),
    ({"telemetry": {"mode": "minimal"}}, ("minimal", True, False)),
    ({"telemetry": {"mode": "full"}}, ("full", True, True)),
])
def test_shared_telemetry_mode_settings(config, expected):
    from local_ai_hub.telemetry_modes import telemetry_mode_settings

    assert telemetry_mode_settings(config) == expected


def test_mcp_accounting_does_not_queue_or_send_when_telemetry_is_off(monkeypatch):
    from unittest.mock import Mock
    from local_ai_hub import mcp_server
    from local_ai_hub.mcp_accounting import _ProtocolAccountingReporter

    monkeypatch.setattr(mcp_server, "CFG", {"observability": {"enabled": True}, "telemetry": {"mode": "off"}})
    client = Mock()
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    reporter = _ProtocolAccountingReporter()
    reporter._ensure_worker = Mock()
    reporter.record({"tool": "local_ai_repo"})
    reporter._send([{"tool": "local_ai_repo"}], client=client)
    assert reporter._queue.empty()
    reporter._ensure_worker.assert_not_called()
    client.post.assert_not_called()


def test_mcp_accounting_still_queues_minimal_mode(monkeypatch):
    from unittest.mock import Mock
    from local_ai_hub import mcp_server
    from local_ai_hub.mcp_accounting import _ProtocolAccountingReporter

    monkeypatch.setattr(mcp_server, "CFG", {"telemetry": {"mode": "minimal"}})
    reporter = _ProtocolAccountingReporter()
    reporter._ensure_worker = Mock()
    reporter.record({"tool": "local_ai_repo"})
    assert reporter._queue.get_nowait()[0] == {"tool": "local_ai_repo"}
    reporter._ensure_worker.assert_called_once()


@pytest.mark.parametrize("mode", ["minimal", "full"])
def test_malformed_counters_do_not_interrupt_recording(tmp_path, mode):
    store = TelemetryStore(tmp_path, enabled=True, mode=mode)
    try:
        assert store.record(event_type="inference", input_tokens="invalid",
                            output_tokens=float("inf"), net_cloud_token_delta=-12,
                            tool_calls=10 ** 100, created_at="invalid",
                            wait_duration_ms="invalid", load_duration_ms=float("inf")) is True
        assert store.record(event_type="inference", input_tokens=7, output_tokens=3) is True
        assert store.flush(timeout=2.0) is True
        summary = store.summary()
        if mode == "minimal":
            assert summary["total_tokens"] == 10
        else:
            assert summary["local_input_tokens_est"] == 7
            assert summary["local_output_tokens_est"] == 3
            import sqlite3
            from contextlib import closing
            with closing(sqlite3.connect(tmp_path / "telemetry.sqlite3")) as connection:
                rows = connection.execute(
                    "SELECT input_tokens, output_tokens, net_cloud_token_delta, tool_calls "
                    "FROM events ORDER BY id"
                ).fetchall()
            assert rows[0] == (0, 0, -12, 0)
    finally:
        store.close()
