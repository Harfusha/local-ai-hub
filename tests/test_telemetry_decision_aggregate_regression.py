from contextlib import closing

from local_ai_hub.telemetry import TelemetryStore


def _decision_grade(tmp_path, cutoff, events=()):
    store = TelemetryStore(tmp_path, enabled=False)
    store._init_db()
    statements = []
    with closing(store._connect()) as con:
        con.executemany(
            """INSERT INTO events(
                   created_at, terminal, retryable, receipt_count, cache_hit,
                   coalesced, bypass_reason, success
               ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)""",
            events,
        )
        con.set_trace_callback(statements.append)
        summary = store._decision_grade(con, cutoff)
    return summary, statements


def test_decision_grade_combines_scalar_metrics_without_changing_values(tmp_path):
    cutoff = 1_000.0
    events = [
        (cutoff, 1, 0, 2, 1, 0, "rate", 0),
        (cutoff + 1, 0, 1, 0, 0, 1, "", 1),
        (cutoff + 2, -1, -1, -3, 1, 0, "policy", 0),
        (cutoff + 3, 1, -1, 2, 0, 1, "", 1),
        (cutoff - 1, 1, 1, 100, 1, 1, "old", 0),
    ]

    summary, statements = _decision_grade(tmp_path, cutoff, events)

    assert summary["counts"] == {
        "events": 4,
        "cache_hits": 2,
        "bypasses": 2,
        "terminal": 2,
        "retryable": 1,
        "receipts": 1,
        "cache_hit_count": 2,
        "bypass_count": 2,
        "terminal_count": 2,
        "retryable_count": 1,
        "receipt_count": 1,
        "outcomes_observed": 0,
        "outcomes_unknown": 4,
    }
    assert summary["outcomes"] == {
        "terminal": 2,
        "retryable": 1,
        "terminal_known": 3,
        "retryable_known": 2,
    }
    assert summary["receipts"] == {"events": 2, "total": 1, "max_per_event": 2}
    assert summary["errors"] == {
        "failures": 0, "outcomes_observed": 0, "outcomes_unknown": 4,
    }
    assert summary["cache"] == [
        {"layer": "uncategorized", "events": 4, "hits": 2, "coalesced": 2,
         "cache_hit_observed_events": 2, "cache_hit_unknown_events": 2,
         "coalesced_observed_events": 2, "coalesced_unknown_events": 2, "hit_rate": 1.0}
    ]
    assert summary["bypass"] == [
        {"reason": "policy", "events": 1},
        {"reason": "rate", "events": 1},
    ]
    assert len(
        [
            statement
            for statement in statements
            if "FROM events WHERE created_at>=" in statement
            and "receipt_count" in statement
            and "terminal" in statement
            and "success" in statement
        ]
    ) == 1


def test_decision_grade_empty_database_returns_zero_aggregates(tmp_path):
    summary, statements = _decision_grade(tmp_path, cutoff=1_000.0)

    assert summary["counts"] == {
        "events": 0,
        "cache_hits": 0,
        "bypasses": 0,
        "terminal": 0,
        "retryable": 0,
        "receipts": 0,
        "cache_hit_count": 0,
        "bypass_count": 0,
        "terminal_count": 0,
        "retryable_count": 0,
        "receipt_count": 0,
        "outcomes_observed": 0,
        "outcomes_unknown": 0,
    }
    assert summary["outcomes"] == {
        "terminal": 0,
        "retryable": 0,
        "terminal_known": 0,
        "retryable_known": 0,
    }
    assert summary["receipts"] == {"events": 0, "total": 0, "max_per_event": 0}
    assert summary["errors"] == {
        "failures": 0, "outcomes_observed": 0, "outcomes_unknown": 0,
    }
    assert summary["routes"] == []
    assert summary["cache"] == []
    assert summary["bypass"] == []
    assert summary["_truncated"] is False
    assert len(
        [
            statement
            for statement in statements
            if "FROM events WHERE created_at>=" in statement
            and "receipt_count" in statement
            and "terminal" in statement
            and "success" in statement
        ]
    ) == 1


def test_decision_grade_excludes_events_without_cache_evidence_from_cache_rate(tmp_path):
    cutoff = 1_000.0
    events = [
        (cutoff, 1, 0, 0, 0, 0, "", 1),  # ordinary event, no cache signal
        (cutoff + 1, 0, 0, 0, 1, 0, "", 1),  # cache hit
        (cutoff + 2, 0, 0, 0, 0, 1, "", 1),  # coalesced cache result
    ]

    summary, _ = _decision_grade(tmp_path, cutoff, events)

    assert summary["counts"]["events"] == 3
    assert summary["cache"] == [
        {"layer": "uncategorized", "events": 2, "hits": 1, "coalesced": 1,
         "cache_hit_observed_events": 1, "cache_hit_unknown_events": 1,
         "coalesced_observed_events": 1, "coalesced_unknown_events": 1, "hit_rate": 1.0}
    ]


def test_decision_grade_cache_rate_keeps_measured_misses_and_coalescing_separate(tmp_path):
    store = TelemetryStore(tmp_path, enabled=False)
    store._init_db()
    with closing(store._connect()) as con:
        con.executemany(
            """INSERT INTO events(created_at, cache_layer, cache_hit, cache_hit_measured,
                                  coalesced, coalesced_measured)
               VALUES(?, ?, ?, ?, ?, ?)""",
            [
                (1000.0, "memory", 0, 1, 0, 1),  # measured cache miss and no coalescing
                (1001.0, "", 0, 0, 1, 1),  # unknown hit, measured coalesced dispatch
                (1002.0, "", 0, 0, 0, 0),  # no cache evidence; excluded
            ],
        )
        summary = store._decision_grade(con, 999.0)

    assert summary["cache"] == [
        {"layer": "uncategorized", "events": 1, "hits": 0, "coalesced": 1,
         "cache_hit_observed_events": 0, "cache_hit_unknown_events": 1,
         "coalesced_observed_events": 1, "coalesced_unknown_events": 0, "hit_rate": None},
        {"layer": "memory", "events": 1, "hits": 0, "coalesced": 0,
         "cache_hit_observed_events": 1, "cache_hit_unknown_events": 0,
         "coalesced_observed_events": 1, "coalesced_unknown_events": 0, "hit_rate": 0.0},
    ]


def test_decision_grade_route_average_ignores_unknown_but_keeps_measured_zero(tmp_path):
    store = TelemetryStore(tmp_path, enabled=False)
    store._init_db()
    with closing(store._connect()) as con:
        con.executemany(
            """INSERT INTO events(created_at, route, duration_ms, duration_measured)
               VALUES(?, 'local', ?, ?)""",
            [(1000.0, 0.0, 0), (1001.0, 0.0, 1), (1002.0, 80.0, 1)],
        )
        summary = store._decision_grade(con, 999.0)

    route = summary["routes"][0]
    assert route["events"] == 3
    assert route["duration_observed_events"] == 2
    assert route["duration_unknown_events"] == 1
    assert route["avg_ms"] == 40.0
