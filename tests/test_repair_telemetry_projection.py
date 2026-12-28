from local_ai_hub.telemetry import TelemetryStore


def test_repair_projection_reuses_full_report_evidence_without_full_summary(tmp_path, monkeypatch):
    telemetry = TelemetryStore(tmp_path)
    try:
        telemetry.record_http(action="/api/status", duration_ms=3456, success=False)
        telemetry.record(event_type="inference", action="assist", success=False,
                         duration_ms=1550, queue_wait_ms=750, retry_count=12)
        telemetry.record_error("scheduler", "first", RuntimeError("timeout"))
        telemetry.record_error("scheduler", "second", ValueError("invalid"))
        telemetry.record_error("scheduler", "second", ValueError("invalid"))
        assert telemetry.flush(2.0)
        reports = [
            telemetry.report(7, recent_errors=1, _error_offset=offset)
            for offset in (0, 1)
        ]
        assert reports[0]["error_fingerprints_page"]["next_offset"] == 1
        assert reports[0]["http_tail_latency"]["by_action"]
        assert reports[0]["hotspots"]

        def unexpected(*args, **kwargs):
            raise AssertionError("repair priorities must not build the full summary")

        monkeypatch.setattr(telemetry, "summary", unexpected)
        for offset, full in enumerate(reports):
            subset = telemetry.report(7, recent_errors=1, _error_offset=offset, _repair_only=True)
            for key in ("error_fingerprints", "error_fingerprints_page", "hotspots", "evaluation"):
                assert subset[key] == full[key]
            assert subset["http_tail_latency"]["by_action"] == full["http_tail_latency"]["by_action"]
            assert "by_model" not in subset
            assert subset["flush_complete"]
        monkeypatch.setattr(telemetry, "flush", lambda *_: False)
        assert not telemetry.report(7, _repair_only=True)["flush_complete"]
    finally:
        telemetry.close()


def test_repair_projection_does_not_read_disabled_telemetry(tmp_path):
    telemetry = TelemetryStore(tmp_path, enabled=False)
    try:
        assert telemetry.report(7, _repair_only=True) == {"enabled": False}
    finally:
        telemetry.close()
