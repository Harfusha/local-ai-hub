from contextlib import closing
import sqlite3

from local_ai_hub.telemetry import TelemetryStore


def test_cache_observations_preserve_false_and_unknown(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        store.record(event_type="inference", action="unknown")
        store.record(event_type="inference", action="miss", cache_hit=False, coalesced=False)
        store.record(event_type="inference", action="shared", cache_hit=False, coalesced=True)
        store.record(event_type="inference", action="invalid", cache_hit="false")
        store.record(event_type="inference", action="layer-only", cache_layer="exact")
        rows = {r["action"]: r for r in store.get_timeline_page(event_type="inference")["timeline"]}
        assert rows["unknown"]["cache_hit"] is None
        assert rows["unknown"]["coalesced"] is None
        assert rows["miss"]["cache_hit"] is False
        assert rows["miss"]["coalesced"] is False
        assert rows["shared"]["coalesced"] is True
        assert rows["invalid"]["cache_hit"] is None
        assert rows["layer-only"]["cache_hit"] is None
        assert rows["layer-only"]["coalesced"] is None
        tail = {r["action"]: r for r in store.tail()}
        assert tail["miss"]["cache_hit"] is False
        assert tail["unknown"]["cache_hit"] is None
    finally:
        store.close()


def test_existing_telemetry_keeps_history_when_cache_flags_are_added(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True)
    store.record(event_type="inference", action="historical", cache_hit=False)
    store.record_stage(stage="inference_attempt", model="old", request_id="old", success=True)
    store.record_stage(stage="inference_attempt", model="old-unknown", request_id="old-unknown", success=False)
    store.close()
    with closing(sqlite3.connect(store.path)) as db:
        db.execute("ALTER TABLE events DROP COLUMN cache_hit_measured")
        db.execute("ALTER TABLE events DROP COLUMN coalesced_measured")
        db.execute("ALTER TABLE events DROP COLUMN success_measured")
        db.commit()
    reopened = TelemetryStore(tmp_path, enabled=True)
    try:
        reopened.record(event_type="inference", action="current", cache_hit=False)
        rows = {r["action"]: r for r in reopened.get_timeline_page(event_type="inference")["timeline"]}
        assert rows["historical"]["cache_hit"] is None
        assert rows["current"]["cache_hit"] is False
        old_rows = {row["model"]: row for row in reopened.get_timeline_page(event_type="stage")["timeline"]}
        assert old_rows["old"]["attempt_transport_success"] is True
        assert old_rows["old"]["attempt_status"] == "success"
        assert old_rows["old-unknown"]["attempt_transport_success"] is None
        assert old_rows["old-unknown"]["attempt_status"] == "unknown"
    finally:
        reopened.close()


def test_attempt_without_explicit_outcome_remains_unknown(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        store.record_stage(stage="inference_attempt", model="missing", request_id="req-missing")
        store.record_stage(stage="inference_attempt", model="none", request_id="req-none", success=None)
        store.record_stage(stage="inference_attempt", model="ok", request_id="req-ok", success=True)
        rows = {r["model"]: r for r in store.get_timeline_page(event_type="stage")["timeline"]}
        assert rows["missing"]["attempt_transport_success"] is None
        assert rows["missing"]["attempt_status"] == "unknown"
        assert rows["none"]["attempt_status"] == "unknown"
        assert rows["ok"]["attempt_transport_success"] is True
        assert store.request_metrics("req-missing")["last_attempt_status"] == "unknown"
        models = {r["model"]: r for r in store.report(scope="process")["by_model"]}
        assert models["missing"]["last_attempt_status"] == "unknown"
        assert models["ok"]["last_attempt_status"] == "success"
    finally:
        store.close()


def test_cache_rates_use_only_observed_events(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        store.session_start()
        store.record(event_type="inference", action="unknown", request_id="unknown")
        assert store.request_metrics("unknown")["cache_hit_rate"] is None
        store.record(event_type="inference", action="miss", request_id="mixed", cache_hit=False)
        store.record(event_type="inference", action="hit", request_id="mixed", cache_hit=True)
        store.record(event_type="inference", action="unmeasured", request_id="mixed")
        summary = store.report(scope="process")["summary"]
        assert summary["cache_observed_events"] == 2
        assert summary["cache_hit_rate"] == 0.5
        assert store.request_metrics("mixed")["cache_hit_rate"] == 0.5
        session = store.sessions()[0]
        assert session["cache_observed_events"] == 2
        assert session["cache_hit_rate"] == 0.5
        assert summary["cache_domains"]["generation"]["hit_rate"] == 0.5
    finally:
        store.close()


def test_timeline_does_not_invent_unreported_success(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        store.record(event_type="inference", action="unreported")
        store.record(event_type="inference", action="failed", success=False)
        store.record(event_type="inference", action="completed", success=True)
        rows = {r["action"]: r for r in store.get_timeline_page(event_type="inference")["timeline"]}
        assert rows["unreported"]["success"] is None
        assert rows["failed"]["success"] is False
        assert rows["completed"]["success"] is True
    finally:
        store.close()


def test_recent_http_does_not_invent_unreported_success(tmp_path):
    store = TelemetryStore(tmp_path, enabled=True)
    try:
        store.record_http(action="unreported")
        store.record_http(action="failed", success=False)
        store.record_http(action="completed", success=True)
        rows = {r["action"]: r for r in store.recent_http()}
        assert rows["unreported"]["success"] is None
        assert rows["failed"]["success"] is False
        assert rows["completed"]["success"] is True
    finally:
        store.close()


def test_request_metrics_distinguish_disabled_unknown_and_confirmed_reuse(tmp_path, monkeypatch):
    disabled = TelemetryStore(tmp_path / "disabled", enabled=False)
    try:
        metrics = disabled.request_metrics("request")
        assert metrics["telemetry_state"] == "disabled"
        assert metrics["inference_attempts"] is None
        assert metrics["input_tokens"] is None
    finally:
        disabled.close()

    store = TelemetryStore(tmp_path / "enabled", enabled=True)
    try:
        assert store.request_metrics("missing")["telemetry_state"] == "no_observations"
        store.record(event_type="inference", action="unknown", request_id="unknown")
        store.record(event_type="inference", action="cached", request_id="cached", cache_hit=True)
        store.record_stage(stage="inference_attempt", request_id="attempt", success=True)
        assert store.request_metrics("unknown")["inference_attempts"] is None
        assert store.request_metrics("cached")["inference_attempts"] == 0
        assert store.request_metrics("cached")["inference_attempts_status"] == "observed_zero"
        assert store.request_metrics("attempt")["inference_attempts"] == 1
        monkeypatch.setattr(store, "flush", lambda *_: False)
        assert store.request_metrics("unknown")["telemetry_state"] == "flush_incomplete"
    finally:
        store.close()
