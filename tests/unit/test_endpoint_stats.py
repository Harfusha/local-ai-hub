from __future__ import annotations

from pathlib import Path
from contextlib import contextmanager
import pytest

import local_ai_hub.endpoint_stats as endpoint_stats_module
from local_ai_hub.endpoint_stats import (
    EndpointStatsStore,
    calculate_percentiles,
    get_latency_bucket_index,
    get_registered_surface_catalog,
)


def test_bucket_index():
    assert get_latency_bucket_index(2.0) == 0      # < 5ms
    assert get_latency_bucket_index(5.0) == 1      # 5 - 10ms
    assert get_latency_bucket_index(9.9) == 1
    assert get_latency_bucket_index(10.0) == 2     # 10 - 25ms
    assert get_latency_bucket_index(500.0) == 7    # 500 - 1000ms
    assert get_latency_bucket_index(1200.0) == 8   # 1000 - 2500ms
    assert get_latency_bucket_index(70000.0) == 13 # >= 60000ms


def test_endpoint_stats_read_failure_is_not_reported_as_zero(tmp_path, monkeypatch):
    import sqlite3
    store = EndpointStatsStore(tmp_path / "state")
    def fail_connect():
        raise sqlite3.OperationalError("unavailable")
    monkeypatch.setattr(store, "_connect", fail_connect)
    report = store.get_stats()
    assert report["success"] is False
    assert report["error"] == "endpoint stats unavailable"


def test_unknown_exact_stats_schema_fails_before_runtime_schema_writes(tmp_path):
    import sqlite3
    from contextlib import closing

    database = tmp_path / "endpoint_stats.sqlite3"
    with closing(sqlite3.connect(database)) as con:
        con.execute("CREATE TABLE endpoint_stats_exact(scope_root TEXT)")
        con.commit()
    before = database.read_bytes()

    with pytest.raises(RuntimeError, match="unsupported exact endpoint statistics schema"):
        EndpointStatsStore(tmp_path)

    assert database.read_bytes() == before
    with closing(sqlite3.connect(database)) as con:
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert tables == {"endpoint_stats_exact"}
        assert con.execute("PRAGMA journal_mode").fetchone() == ("delete",)


def test_open_ended_latency_bucket_does_not_invent_percentile_ceiling():
    buckets = [0] * endpoint_stats_module.NUM_BUCKETS
    buckets[-1] = 1

    p50, p95, p99 = calculate_percentiles(buckets, 1)

    assert (p50, p95, p99) == (60000.0, 60000.0, 60000.0)


def test_endpoint_stats_marks_open_latency_bucket_as_censored(tmp_path):
    store = EndpointStatsStore(tmp_path / "state")
    store.record_call(
        item_type="endpoint",
        item_name="/api/updates",
        duration_ms=120000.0,
    )

    item = next(row for row in store.get_stats()["items"] if row["name"] == "/api/updates")

    assert item["p95_ms"] == 60000.0
    assert item["latency_censored"] is True


def test_record_call_drops_write_quickly_when_sqlite_is_locked(tmp_path):
    import sqlite3
    import time

    store = EndpointStatsStore(tmp_path / "state")
    locker = sqlite3.connect(store.path, timeout=1.0)
    locker.execute("BEGIN IMMEDIATE")
    started = time.perf_counter()
    try:
        store.record_call(
            item_type="endpoint",
            item_name="/locked-write",
            duration_ms=100.0,
        )
    finally:
        elapsed = time.perf_counter() - started
        locker.rollback()
        locker.close()

    assert elapsed < 1.0
    report = store.get_stats()
    assert report["dropped_calls_since_process_start"] == 1
    item = next((row for row in report["items"] if row["name"] == "/locked-write"), None)
    assert item is None or item["calls"] == 0


def test_record_call_reuses_writer_connection_and_close_reopens(tmp_path, monkeypatch):
    store = EndpointStatsStore(tmp_path / "state")
    connect = store._connect
    connections = []

    def count_connect(*args, **kwargs):
        connection = connect(*args, **kwargs)
        if kwargs.get("check_same_thread") is False:
            connections.append(connection)
        return connection

    monkeypatch.setattr(store, "_connect", count_connect)
    store.record_call(item_type="mcp", item_name="tool", duration_ms=2)
    store.record_call(item_type="mcp", item_name="tool", duration_ms=3)
    assert len(connections) == 1
    assert store.get_stats(include_unused=False)["items"][0]["calls"] == 2

    store.close()
    import sqlite3
    with pytest.raises(sqlite3.ProgrammingError):
        connections[0].execute("SELECT 1")

    store.record_call(item_type="mcp", item_name="tool", duration_ms=4)
    assert len(connections) == 2
    assert store.get_stats(include_unused=False)["items"][0]["calls"] == 3
    store.close()


def test_record_call_uses_bounded_write_transaction_and_deduplicates(tmp_path, monkeypatch):
    store = EndpointStatsStore(tmp_path / "state")
    original = endpoint_stats_module.write_transaction
    labels = []

    @contextmanager
    def observed_transaction(connection, **kwargs):
        labels.append(kwargs.get("rollback_label"))
        with original(connection, **kwargs) as transaction:
            yield transaction

    monkeypatch.setattr(endpoint_stats_module, "write_transaction", observed_transaction)
    store.record_call(item_type="mcp", item_name="tool", duration_ms=2, event_id="unique-event")
    store.record_call(item_type="mcp", item_name="tool", duration_ms=2, event_id="unique-event")

    assert store.get_stats(include_unused=False)["items"][0]["calls"] == 1
    assert labels == ["endpoint stats update", "endpoint stats update"]
    store.close()


def test_exact_scopes_reject_basename_selectors_and_deduplicate_events_after_restart(tmp_path):
    import time
    from contextlib import closing

    state = tmp_path / "state"
    store = EndpointStatsStore(state)
    with closing(store._connect()) as con, con:
        con.execute("INSERT INTO endpoint_call_ids(event_id,created_at) VALUES(?,?)", ("legacy-event", time.time()))

    root = str(tmp_path / "a" / "shared")
    store.record_call(item_type="mcp", item_name="tool", duration_ms=1, root=root, event_id="legacy-event")
    store.record_call(item_type="mcp", item_name="tool", duration_ms=1, root=root, event_id="new-event")
    store.record_call(item_type="mcp", item_name="tool", duration_ms=1, root=root, event_id="new-event")
    store.record_call(item_type="mcp", item_name="tool", duration_ms=1, root="shared")

    reopened = EndpointStatsStore(state)
    assert reopened.get_stats(root=root, include_unused=False)["items"][0]["calls"] == 1
    assert reopened.get_stats(root="legacy:shared")["success"] is False
    assert reopened.get_stats(include_unused=False)["items"][0]["calls"] == 2
    assert reopened.get_stats(root="shared")["success"] is False


def test_project_stats_require_exact_roots_and_disclose_tool_call_semantics(tmp_path):
    from contextlib import closing

    store = EndpointStatsStore(tmp_path / "state")
    store.record_call(item_type="mcp", item_name="local_ai_task:review", duration_ms=1,
                      root="C:/one/shared")
    store.record_call(item_type="mcp", item_name="local_ai_task:review", duration_ms=1,
                      root="C:/two/shared")
    report = store.get_stats(root="C:/one/shared", include_unused=False)
    assert report["project_scope_precision"] == "exact_root"
    assert report["items"][0]["calls"] == 1
    other = store.get_stats(root="C:/two/shared", include_unused=False)
    assert other["root"] != report["root"] and other["items"][0]["calls"] == 1
    assert store.get_stats(root=report["root"], include_unused=False)["items"][0]["calls"] == 1
    assert store.get_stats(root="c:/ONE/shared/../shared", include_unused=False)["root"] == report["root"]
    assert store.get_stats(root="legacy:shared")["success"] is False
    global_report = store.get_stats(include_unused=False)
    assert global_report["items"][0]["calls"] == 2
    assert store.reset(root="C:/one/shared") is True
    assert store.get_stats(root="C:/two/shared", include_unused=False)["items"][0]["calls"] == 1
    assert store.get_stats(root="C:/one/shared", include_unused=False)["items"] == []
    assert store.get_stats(root="shared", include_unused=False)["success"] is False
    assert store.reset(root="shared") is False
    assert store.reset(root="legacy:shared") is False
    assert store.get_stats(root="C:/two/shared", include_unused=False)["items"][0]["calls"] == 1


def test_percentile_calculation():
    # Synthetic distribution: 100 calls in bucket 1 (5-10ms)
    b_counts = [0] * 14
    b_counts[1] = 100
    p50, p95, p99 = calculate_percentiles(b_counts, 100)
    assert 5.0 <= p50 <= 10.0
    assert 5.0 <= p95 <= 10.0
    assert 5.0 <= p99 <= 10.0

    # Half in bucket 0 (0-5ms), half in bucket 7 (500-1000ms)
    b_counts = [0] * 14
    b_counts[0] = 50
    b_counts[7] = 50
    p50, p95, p99 = calculate_percentiles(b_counts, 100)
    # p50 is at the boundary of b0 and b7
    assert p50 <= 500.0
    assert 500.0 <= p95 <= 1000.0
    assert 500.0 <= p99 <= 1000.0

    # The final bucket is open-ended at 60 seconds; its 120-second interval
    # ceiling is not a measured value.
    b_counts = [0] * 14
    b_counts[-1] = 100
    assert calculate_percentiles(b_counts, 100) == (60000.0, 60000.0, 60000.0)


def test_endpoint_stats_store_lifecycle(tmp_path: Path):
    store = EndpointStatsStore(tmp_path / "state")

    # Record calls for project-a
    store.record_call(item_type="endpoint", item_name="/api/search", duration_ms=45.0, success=True, root="C:/repo/project-a")
    store.record_call(item_type="endpoint", item_name="/api/search", duration_ms=120.0, success=True, root="C:/repo/project-a")
    store.record_call(item_type="endpoint", item_name="/api/search", duration_ms=1500.0, success=False, root="C:/repo/project-a")

    # Record calls for project-b
    store.record_call(item_type="mcp", item_name="local_ai_repo:context", duration_ms=80.0, success=True, root="C:/repo/project-b")

    # Query global stats
    global_stats = store.get_stats()
    assert global_stats["success"] is True
    assert global_stats["is_global"] is True
    assert any(p.endswith(":project-a") for p in global_stats["projects"])
    assert any(p.endswith(":project-b") for p in global_stats["projects"])

    items_by_name = {it["name"]: it for it in global_stats["items"]}
    assert "/api/search" in items_by_name
    search_item = items_by_name["/api/search"]
    assert search_item["calls"] == 3
    assert search_item["success_calls"] == 2
    assert search_item["fail_calls"] == 1
    assert round(search_item["success_rate"], 1) == 66.7
    assert search_item["p50_ms"] > 0
    assert search_item["status"] == "failing"  # < 90%

    mcp_item = items_by_name["local_ai_repo:context"]
    assert mcp_item["calls"] == 1
    assert mcp_item["success_rate"] == 100.0

    # Check uncalled catalog items have calls == 0
    catalog = get_registered_surface_catalog()
    assert len(catalog) > 10
    health_item = items_by_name.get("/health")
    assert health_item is not None
    assert health_item["calls"] == 0
    assert health_item["status"] == "unused"

    # Query project-a specific stats
    proj_a_stats = store.get_stats(root="C:/repo/project-a")
    assert proj_a_stats["is_global"] is False
    assert proj_a_stats["root"].endswith(":project-a")
    proj_a_items = {it["name"]: it for it in proj_a_stats["items"]}
    assert proj_a_items["/api/search"]["calls"] == 3
    assert proj_a_items["local_ai_repo:context"]["calls"] == 0

    # Reset project-a
    assert store.reset(root="C:/repo/project-a") is True
    after_reset_a = store.get_stats(root="C:/repo/project-a")
    assert {it["name"]: it for it in after_reset_a["items"]}["/api/search"]["calls"] == 0

    # project-b still has its stats
    proj_b_stats = store.get_stats(root="C:/repo/project-b")
    assert {it["name"]: it for it in proj_b_stats["items"]}["local_ai_repo:context"]["calls"] == 1

    # Global reset clears all
    assert store.reset() is True
    after_global_reset = store.get_stats()
    assert all(it["calls"] == 0 for it in after_global_reset["items"])


def test_endpoint_stats_compaction_options(tmp_path: Path):
    store = EndpointStatsStore(tmp_path / "state")
    store.record_call(item_type="endpoint", item_name="/api/status", duration_ms=15.0, success=True)

    # Default: include_unused=True, include_buckets=False
    stats_default = store.get_stats()
    assert stats_default["total_items"] > 10
    assert stats_default["unused_count"] > 10
    assert len(stats_default["items"]) == stats_default["total_items"]
    # Buckets omitted by default
    assert "bucket_counts" not in stats_default["items"][0]

    # Compact: include_unused=False
    stats_active = store.get_stats(include_unused=False)
    assert stats_active["total_items"] == stats_default["total_items"]
    assert stats_active["unused_count"] == stats_default["unused_count"]
    assert len(stats_active["items"]) == 1
    assert stats_active["items"][0]["name"] == "/api/status"
    assert "bucket_counts" not in stats_active["items"][0]

    # With buckets: include_buckets=True
    stats_with_buckets = store.get_stats(include_unused=False, include_buckets=True)
    assert len(stats_with_buckets["items"]) == 1
    assert "bucket_counts" in stats_with_buckets["items"][0]
    assert len(stats_with_buckets["items"][0]["bucket_counts"]) == 14


def test_open_ended_latency_bucket_reports_censored_lower_bound(tmp_path: Path) -> None:
    store = EndpointStatsStore(tmp_path / "state")
    store.record_call(
        item_type="endpoint",
        item_name="/api/slow",
        duration_ms=70000.0,
        success=True,
    )

    report = store.get_stats(include_unused=False, include_buckets=True)
    item = report["items"][0]

    assert item["p95_ms"] == 60000.0
    assert item["latency_censored"] is True
    assert item["latency_lower_bounds"] == ["p50_ms", "p95_ms", "p99_ms"]
    assert report["histogram_top_bucket_lower_bound_ms"] == 60000
    assert report["histogram_bucket_ceiling_ms"] == 120000



def test_only_percentiles_crossing_into_the_open_bucket_are_lower_bounds(tmp_path: Path) -> None:
    store = EndpointStatsStore(tmp_path / "state")
    for duration_ms in [59_999.0] * 19 + [70_000.0]:
        store.record_call(item_type="endpoint", item_name="/api/mixed", duration_ms=duration_ms, success=True)

    item = store.get_stats(include_unused=False)["items"][0]

    assert item["p95_ms"] == item["p99_ms"] == 60_000.0
    assert item["latency_lower_bounds"] == ["p99_ms"]


def test_unknown_outcomes_do_not_count_as_failures_or_successes(tmp_path: Path) -> None:
    store = EndpointStatsStore(tmp_path / "state")
    for outcome in (True, False, None, None):
        store.record_call(
            item_type="mcp", item_name="local_ai_task:review", duration_ms=10,
            success=outcome,
        )

    item = store.get_stats(include_unused=False)["items"][0]
    assert item["calls"] == 4
    assert item["success_calls"] == 1
    assert item["fail_calls"] == 1
    assert item["unknown_calls"] == 2
    assert item["success_rate"] == 50.0


def test_get_registered_surface_catalog_covers_safe_get_and_operation_contracts():
    from local_ai_hub.endpoint_stats import get_registered_surface_catalog
    from local_ai_hub.http_route_registry import POST_ROUTE_REGISTRY, TELEMETRY_SAFE_GET_ROUTE_LABELS
    from local_ai_hub.operation_contracts import OPERATION_CONTRACTS, _ADOPTION_TOOL_NAMES

    catalog = get_registered_surface_catalog()
    catalog_map = {(it["type"], it["name"]) for it in catalog}

    # Verify every telemetry-safe GET route label is present in catalog
    for route in TELEMETRY_SAFE_GET_ROUTE_LABELS:
        assert ("endpoint", route) in catalog_map, f"Missing GET route {route} in catalog"
    for rule in POST_ROUTE_REGISTRY:
        for route in rule.paths:
            assert ("endpoint", route) in catalog_map, f"Missing POST route {route} in catalog"

    # Verify every adoption tool name and its actions are present in catalog
    for tool in _ADOPTION_TOOL_NAMES:
        assert ("mcp", tool) in catalog_map, f"Missing tool {tool} in catalog"
        for action in OPERATION_CONTRACTS[tool]["actions"]:
            assert ("mcp", f"{tool}:{action}") in catalog_map, f"Missing action {tool}:{action} in catalog"


def test_slow_and_failing_endpoint_reports_both_dimensions(tmp_path: Path):
    store = EndpointStatsStore(tmp_path / "state")
    store.record_call(
        item_type="mcp",
        item_name="local_ai_repo:search",
        duration_ms=1500.0,
        success=False,
    )

    report = store.get_stats(include_unused=False)
    item = report["items"][0]

    assert item["status"] == "failing"
    assert item["issues"] == ["failing", "slow"]
    assert report["failing_count"] == 1
    assert report["slow_count"] == 1
