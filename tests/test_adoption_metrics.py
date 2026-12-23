from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import inspect
from pathlib import Path
import threading
import urllib.request

import pytest

from local_ai_hub.adoption_metrics import AdoptionMetricsStore


def test_records_bucketed_daily_outcomes_and_reasons(tmp_path):
    store = AdoptionMetricsStore(tmp_path, retention_days=14)
    now = datetime(2026, 9, 17, 10, tzinfo=timezone.utc)

    store.record("local_ai_repo", "search", "repository", "used", duration_ms=18, output_size=80, now=now)
    store.record("local_ai_repo", "search", "repository", "blocked", fallback_reason="policy", duration_ms=310, output_size=1100, now=now)
    store.record("local_ai_task", "review", "validation", "failed", fallback_reason="timeout", now=now)
    store.record_explicit_bypass("local_ai_repo", "search", "repository", reason="explicit_client_signal", now=now)

    report = store.report(days=7, now=now)
    today = report["daily"][-1]
    assert today["used"] == 1
    assert today["blocked"] == 1
    assert today["failed"] == 1
    assert today["bypassed"] == 1
    assert report["blocked_reasons"] == [{"reason": "policy", "count": 1}]
    assert report["terminal_failures"] == [{"reason": "timeout", "count": 1}]
    assert report["latency_buckets"] == [{"bucket": "0-50ms", "count": 1}, {"bucket": "251-500ms", "count": 1}]
    assert report["output_size_buckets"] == [{"bucket": "0-255B", "count": 1}, {"bucket": "1-4KiB", "count": 1}]


def test_initialization_retries_transient_sqlite_lock(tmp_path, monkeypatch):
    import sqlite3
    import time
    from local_ai_hub import adoption_metrics

    store = adoption_metrics.AdoptionMetricsStore.__new__(adoption_metrics.AdoptionMetricsStore)
    store.path = tmp_path / "adoption_metrics.sqlite3"
    real_connect = store._connect
    attempts = 0
    delays = []

    def connect_once_locked(*, timeout_seconds=5.0):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise sqlite3.OperationalError("database is locked")
        return real_connect(timeout_seconds=timeout_seconds)

    monkeypatch.setattr(store, "_connect", connect_once_locked)
    monkeypatch.setattr(time, "sleep", delays.append)

    store._initialize()

    assert attempts == 2
    assert delays and 0 < delays[0] <= 0.1


def test_report_exposes_routing_adoption_aggregate_counts(tmp_path):
    store = AdoptionMetricsStore(tmp_path)
    now = datetime(2026, 9, 17, tzinfo=timezone.utc)
    store.record("local_ai_repo", "search", "repository", "recommended", now=now)
    store.record("local_ai_task", "delegate", "hub", "used", now=now)
    store.record("local_ai_repo", "search", "repository", "bypassed", fallback_reason="explicit_client_signal", now=now)
    store.record("local_ai_repo", "search", "repository", "fallback_used", fallback_reason="unavailable", now=now)

    report = store.report(days=1, now=now)

    assert report["routing_adoption"] == {
        "local_recommended": 1,
        "local_used": 1,
        "bypassed": 1,
        "fallback_used": 1,
    }


def test_routing_local_used_counts_only_local_task_usage(tmp_path):
    store = AdoptionMetricsStore(tmp_path)
    now = datetime(2026, 9, 17, tzinfo=timezone.utc)
    store.record("local_ai_repo", "search", "repository", "used", now=now)
    store.record("local_ai_task", "delegate", "hub", "used", now=now)

    report = store.report(days=1, now=now)

    assert report["totals"]["used"] == 2
    assert report["routing_adoption"]["local_used"] == 1


def test_activity_report_caps_rows_and_reports_truncation(tmp_path):
    store = AdoptionMetricsStore(tmp_path)
    now = datetime(2026, 9, 17, tzinfo=timezone.utc)
    for profile in ("cpu", "integrated", "low"):
        store.record(
            "local_ai_repo", "search", "repository", "used", now=now,
            client="codex", profile=profile, attempts=2, retries=1,
        )

    report = store.report(days=1, now=now, include_activity=True, activity_limit=2)

    assert len(report["mcp_activity"]) == 2
    assert report["mcp_activity_status"] == {
        "groups_returned": 2, "groups_total": 3, "row_limit": 2, "truncated": True,
    }
    assert all(row["attempts"] == 2 and row["retries"] == 1 for row in report["mcp_activity"])


def test_rejects_sensitive_or_path_bearing_input(tmp_path):
    store = AdoptionMetricsStore(tmp_path)

    with pytest.raises(ValueError, match="safe normalized"):
        store.record("local_ai_repo", "search", "C:" + "/" + "Users" + "/" + "Adam/project", "used")
    with pytest.raises(ValueError, match="safe normalized"):
        store.record("local_ai_repo", "search", "prompt", "used", prompt="secret")
    with pytest.raises(ValueError, match="safe fallback"):
        store.record("local_ai_repo", "search", "repository", "blocked", fallback_reason="token=secret")


def test_retention_and_dormant_actions(tmp_path):
    store = AdoptionMetricsStore(tmp_path, retention_days=2)
    now = datetime(2026, 9, 17, tzinfo=timezone.utc)
    store.record("local_ai_repo", "search", "repository", "used", now=now - timedelta(days=4))
    store.record("local_ai_repo", "context", "repository", "used", now=now - timedelta(days=3))
    store.record("local_ai_repo", "search", "repository", "used", now=now)

    report = store.report(days=2, now=now)
    assert report["totals"]["used"] == 1
    assert report["dormant_actions"] == ["local_ai_repo:context"]


def test_http_adoption_endpoint_preserves_7d_and_adds_bounded_30d_summary(tmp_path):
    from local_ai_hub import http_server
    from local_ai_hub.app import LocalAIApp

    state_dir = tmp_path / "state"
    cfg = tmp_path / "config.toml"
    cfg.write_text(f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind = "127.0.0.1"\nport = 11498\nstate_dir = "{state_dir.as_posix()}"\n', encoding="utf-8")
    app = LocalAIApp(str(cfg))
    now = datetime.now(timezone.utc)
    app.services.adoption_metrics.record("local_ai_repo", "search", "repository", "used", now=now)
    app.services.adoption_metrics.record(
        "local_ai_repo", "context", "repository", "used", now=now - timedelta(days=14),
    )
    app.services.adoption_metrics.record(
        "local_ai_repo", "search", "repository", "used", now=now,
        client="codex", profile="balanced", attempts=2, retries=1,
    )
    app.debug_traces.enabled = True
    previous = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # A query parameter cannot select detail: the server's diagnostic toggle does.
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_address[1]}/api/adoption?include_activity=false") as response:
            payload = json.loads(response.read().decode("utf-8"))
        assert payload["success"] is True
        assert payload["adoption"]["days"] == 7
        assert payload["adoption"]["totals"]["used"] == 2
        assert payload["adoption_30d"]["days"] == 30
        assert payload["adoption_30d"]["totals"]["used"] == 3
        assert payload["adoption_30d"]["action_adoption_status"]["truncated"] is False
        assert payload["measurement"] == {
            "collection_enabled_now": True,
            "historical_window_coverage": "unknown",
            "retention_days": app.services.adoption_metrics.retention_days,
            "zero_means_no_recorded_events": True,
            "traffic_classification": "client_profile_outcome_only",
            "opportunity_measurement": "unavailable_without_controlled_client_traces",
            "activity_detail_included": True,
        }
        assert payload["adoption"]["mcp_activity"][0]["client"] == "codex"
        assert payload["adoption"]["mcp_activity"][0]["attempts"] == 2
        assert payload["adoption_30d"]["mcp_activity"][0]["client"] == "codex"
        assert payload["adoption_30d"]["mcp_activity"][0]["profile"] == "balanced"
        assert payload["adoption_30d"]["mcp_activity"][0]["retries"] == 1
        assert '"events":' not in json.dumps(payload).lower()
        app.debug_traces.enabled = False
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_address[1]}/api/adoption?include_activity=true") as response:
            disabled_payload = json.loads(response.read().decode("utf-8"))
        assert disabled_payload["measurement"]["collection_enabled_now"] is False
        assert disabled_payload["measurement"]["activity_detail_included"] is False
        assert "mcp_activity" not in disabled_payload["adoption"]
        assert "mcp_activity" not in disabled_payload["adoption_30d"]
    finally:
        server.shutdown(); server.server_close(); http_server.APP = previous; app.close()


def test_removed_adoption_status_arguments_reject_before_fetch(monkeypatch):
    import inspect
    import pytest
    from local_ai_hub import mcp_server

    calls = []
    monkeypatch.setattr(mcp_server.CLIENT, "get", lambda *args, **kwargs: calls.append(args))
    signature = inspect.signature(mcp_server.local_ai_status)
    for name, value in (("adoption_signal", "bypassed"), ("target_tool", "local_ai_repo"), ("target_action", "search")):
        assert name not in signature.parameters
        with pytest.raises(TypeError):
            mcp_server.local_ai_status(**{name: value})
    assert calls == []
