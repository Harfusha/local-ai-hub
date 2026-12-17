import sqlite3
from contextlib import closing

import pytest

from local_ai_hub.preprocess_card_store import FILE_CARD_ENRICHMENT_BLOCKED, PreprocessCardStoreMixin


@pytest.mark.parametrize(
    ("result", "delay"),
    [
        ({"preempted": True, "terminal": True}, 0),
        ({"preempted": True, "retry_after_seconds": 12}, 12),
        ({"preempted": True, "outcome_unknown": True}, None),
        ({"preempted": True, "cleanup_unconfirmed": True}, None),
        ({"preempted": True, "in_progress": True}, None),
        ({"preempted": True, "waiting": True}, None),
        ({"retryable": True, "state": "queued"}, None),
        ({"retryable": True, "state": "running"}, None),
        ({"preempted": True, "_lah_partial_response": True}, None),
        ({"terminal": True, "retryable": True}, None),
        ({"retryable": True}, 60),
    ],
)
def test_file_card_deferral_only_reschedules_confirmed_preemption(result, delay):
    assert PreprocessCardStoreMixin._file_card_deferral_delay(result) == delay


@pytest.mark.parametrize(
    ("status", "error", "blocked"),
    [
        ("failed", "model_task_not_qualified", False),
        ("failed", "no_qualified_route_within_envelope", False),
        ("failed", "runtime_route_unavailable", True),
        ("running", "model_task_not_qualified", True),
        ("outcome_unknown", "model_task_not_qualified", True),
    ],
)
def test_obsolete_qualification_does_not_block_but_live_work_still_does(status, error, blocked):
    with closing(sqlite3.connect(":memory:")) as con:
        row = con.execute(
            f"SELECT {FILE_CARD_ENRICHMENT_BLOCKED} FROM "
            "(SELECT ? AS status, ? AS lease_until, ? AS retry_after, ? AS last_error) e",
            (50, 50, status, 100, 100, error),
        ).fetchone()
    assert bool(row[0]) is blocked
