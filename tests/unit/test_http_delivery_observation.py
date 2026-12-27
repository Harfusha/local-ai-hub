import sqlite3
from contextlib import closing

from local_ai_hub.telemetry_delivery import http_delivery_stage
from local_ai_hub.telemetry import TelemetryQueryMixin


def test_delivery_stage_requires_completed_work():
    path = "/api/review/diff"
    assert http_delivery_stage(path, "POST", 200, {"success": True}) == "sync_completed"
    assert http_delivery_stage(path, "POST", 200, {
        "success": True, "state": "queued", "delivery": {"mode": "async"},
    }) == "async_accepted"
    for marker, stage in (("idempotent_replay", "async_replayed"), ("coalesced", "async_coalesced")):
        assert http_delivery_stage(path, "POST", 200, {
            "success": True, marker: True, "delivery": {"mode": "async"},
        }) == stage
    assert http_delivery_stage(path, "POST", 200, {"success": True, "state": "queued"}) == ""
    assert http_delivery_stage(path, "POST", 500, {"success": False}) == ""
    assert http_delivery_stage(path, "GET", 200, {"success": True}) == ""
    assert http_delivery_stage("/api/status", "POST", 200, {"success": True}) == ""


def test_unresolved_success_is_not_a_latency_sample():
    for flag in ("outcome_unknown", "cleanup_unconfirmed", "in_progress", "_lah_partial_response",
                 "partial", "timed_out", "cancelled", "preempted", "output_truncated"):
        for delivery in ({}, {"delivery": {"mode": "async"}}):
            assert http_delivery_stage("/api/review/diff", "POST", 200,
                                       {"success": True, flag: True, **delivery}) == ""


def test_latency_estimate_excludes_queue_failures_and_unclassified_history(tmp_path):
    path = tmp_path / "events.sqlite"
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("CREATE TABLE events (id INTEGER PRIMARY KEY, created_at REAL DEFAULT 0, event_type TEXT, action TEXT, stage TEXT, success INTEGER, success_measured INTEGER DEFAULT 0, status_code INTEGER, duration_ms REAL, duration_measured INTEGER DEFAULT 1, cache_hit INTEGER DEFAULT 0, coalesced INTEGER DEFAULT 0, fallback_used INTEGER DEFAULT 0, degraded INTEGER DEFAULT 0)")
        con.executemany("INSERT INTO events (id, event_type, action, stage, success, status_code, duration_ms) VALUES (?, 'http', '/api/review/diff', ?, ?, ?, ?)", [
            (1, "sync_completed", 1, 200, 1200),
            (2, "async_accepted", 1, 200, 2),
            (3, "", 1, 200, 1),
            (4, "sync_completed", 0, 500, 3),
        ])
        con.execute("UPDATE events SET success_measured=1 WHERE id IN (1, 2, 3, 4)")
        con.execute("INSERT INTO events (id, event_type, action, stage, success, success_measured, status_code, duration_ms, cache_hit, coalesced, fallback_used, degraded) VALUES (5, 'http', '/api/review/diff', 'sync_completed', 1, 1, 200, 1, 1, 0, 0, 0)")
        con.execute("INSERT INTO events (id, event_type, action, stage, success, success_measured, status_code, duration_ms, cache_hit, coalesced, fallback_used, degraded) VALUES (6, 'http', '/api/review/diff', 'sync_completed', 1, 1, 200, 1, 0, 1, 0, 0)")

    class Queries(TelemetryQueryMixin):
        enabled = True
        mode = "full"

    queries = Queries()
    queries.path = path
    estimate = queries.http_latency_estimate("/api/review/diff")
    assert estimate["samples"] == 1
    assert estimate["p95_duration_ms"] == 1200


def test_send_records_delivery_stage(monkeypatch, tmp_path):
    from io import BytesIO
    from types import SimpleNamespace
    from local_ai_hub import http_server
    from local_ai_hub.http_api_post import HttpPostHelpersMixin
    from local_ai_hub.telemetry import TelemetryStore

    events = []
    store = TelemetryStore(tmp_path, flush_interval_seconds=0.05)

    def record_http(**event):
        events.append(event)
        store.record_http(**event)

    telemetry = SimpleNamespace(record_http=record_http)
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(config={}, telemetry=telemetry))

    class Handler(HttpPostHelpersMixin):
        path = "/api/review/diff"
        command = "POST"
        headers = {}

        def __init__(self):
            self.wfile = BytesIO()

        def _agent(self):
            return "test"

        def _finish_debug_trace(self, *args, **kwargs):
            pass

        def _close_trace_context(self):
            pass

        def _common_headers(self):
            pass

        def send_response(self, *args):
            pass

        def send_header(self, *args):
            pass

        def end_headers(self):
            pass

    try:
        Handler()._send(200, {"success": True, "delivery": {"mode": "async"}, "state": "queued"})
        Handler()._send(200, {"success": True, "review": "done"})
        response = {"success": True, "review": "done"}
        claim = {"state": "done", "status_code": 200, "response": response}
        recovery = SimpleNamespace(
            begin=lambda *args, **kwargs: claim,
            fingerprint_payload=lambda payload: "fixture",
            wait_for=lambda *args, **kwargs: claim,
        )
        monkeypatch.setattr(http_server.APP, "recovery", recovery, raising=False)
        handler = Handler()
        handler._trace_request_id = "fixture"
        assert handler._claim_recovery(handler.path, {}) is False
        recovery.begin = lambda *args, **kwargs: {"state": "running"}
        handler = Handler()
        handler._trace_request_id = "fixture"
        assert handler._claim_recovery(handler.path, {}) is False
        assert [event["stage"] for event in events] == [
            "async_accepted", "sync_completed", "journal_replayed", "journal_replayed",
        ]
        store.flush(2)
        assert store.http_latency_estimate("/api/review/diff")["samples"] == 1
    finally:
        store.close()


def test_delivery_keeps_missing_measurements_distinct_from_zero():
    from local_ai_hub.delivery import decide_delivery

    missing = decide_delivery("auto", latency_budget_ms=1000)
    measured = decide_delivery("auto", latency_budget_ms=1000, observed_p95_ms=0, samples=0)
    assert missing["observed_p95_ms"] is None
    assert missing["samples"] is None
    assert measured["observed_p95_ms"] == 0
    assert measured["samples"] == 0


def test_latency_estimate_reports_truncated_endpoint_window(tmp_path):
    path = tmp_path / "events.sqlite"
    with closing(sqlite3.connect(path)) as con, con:
        con.execute("""CREATE TABLE events (
            id INTEGER PRIMARY KEY, created_at REAL, event_type TEXT, action TEXT, stage TEXT,
            success INTEGER, success_measured INTEGER DEFAULT 0, status_code INTEGER, cache_hit INTEGER, coalesced INTEGER,
            fallback_used INTEGER, degraded INTEGER, duration_ms REAL, duration_measured INTEGER DEFAULT 0
        )""")
        con.execute("CREATE INDEX idx_events_action_created ON events(action, created_at)")
        con.execute("INSERT INTO events (id, created_at, event_type, action, stage, success, success_measured, status_code, cache_hit, coalesced, fallback_used, degraded, duration_ms) VALUES (1, 1, 'http', '/api/review', 'sync_completed', 1, 1, 200, 0, 0, 0, 0, 1000)")
        con.executemany("INSERT INTO events (id, created_at, event_type, action, stage, success, status_code, cache_hit, coalesced, fallback_used, degraded, duration_ms) VALUES (?, ?, 'http', '/api/review', 'async_accepted', 1, 200, 0, 0, 0, 0, 1)",
                        [(n, n) for n in range(2, 503)])

    class Queries(TelemetryQueryMixin):
        enabled = True
        mode = "full"

    queries = Queries()
    queries.path = path
    assert queries.http_latency_estimate("/api/review") == {
        "samples": 0, "p95_duration_ms": None, "p99_duration_ms": None,
        "state": "window_empty", "window_limited": True,
    }

    with closing(sqlite3.connect(path)) as con, con:
        con.execute(
            "INSERT INTO events (id, created_at, event_type, action, stage, success, success_measured, "
            "status_code, cache_hit, coalesced, fallback_used, degraded, duration_ms) "
            "VALUES (503, 503, 'http', '/api/review', 'sync_completed', 1, 0, 200, 0, 0, 0, 0, 500)"
        )
    estimate = queries.http_latency_estimate("/api/review")
    assert estimate == {
        "samples": 0, "p95_duration_ms": None, "p99_duration_ms": None,
        "state": "unknown", "window_limited": True,
    }
