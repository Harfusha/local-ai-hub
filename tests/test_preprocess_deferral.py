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
            "(SELECT ? AS status, ? AS lease_until, ? AS retry_after, ? AS last_error, 1 AS attempts) e",
            (50, 50, status, 100, 100, error),
        ).fetchone()
    assert bool(row[0]) is blocked

@pytest.mark.parametrize("unknown", [False, True])
def test_legacy_qualification_denial_does_not_permanently_fence_work(unknown):
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("""CREATE TABLE file_card_enrichment (
            content_hash TEXT, model TEXT, pipeline_version TEXT, status TEXT,
            attempts INTEGER, retry_after REAL, lease_until REAL, claim_id TEXT,
            last_error TEXT, updated_at REAL)""")
        con.execute("INSERT INTO file_card_enrichment VALUES ('h','m','v','running',1,0,0,'c',NULL,0)")
        assert PreprocessCardStoreMixin._finish_file_card_claim(
            con, ("h", "m", "v", "c"), success=False, terminal_failure=True,
            outcome_unknown=unknown, error="model_task_not_qualified")
        status, error = con.execute("SELECT status,last_error FROM file_card_enrichment").fetchone()
        assert status == ("outcome_unknown" if unknown else "pending")
        assert error == "runtime_route_unavailable"
        attempts, retry_after, updated = con.execute(
            "SELECT attempts,retry_after,updated_at FROM file_card_enrichment"
        ).fetchone()
        assert attempts == (1 if unknown else 0)
        assert retry_after == (0 if unknown else updated + 60)


@pytest.mark.parametrize(("reason", "delay"), [
    ("system_memory_pressure", 60), ("vram_telemetry_unavailable", 300),
    ("target_vram_estimate_unavailable", 300), ("cpu_pressure", 60),
    ("invalid_request", None), (None, None),
])
def test_confirmed_unstarted_resource_rejections_can_be_deferred(reason, delay):
    result = {"terminal": True, "retryable": False, "operation_not_started": True,
              "last_admission_state": "rejected", "last_admission_reason": reason}
    assert PreprocessCardStoreMixin._file_card_deferral_delay(result) == delay
    assert PreprocessCardStoreMixin._file_card_deferral_delay({**result, "outcome_unknown": True}) is None
    assert PreprocessCardStoreMixin._file_card_deferral_delay({**result, "operation_not_started": False}) is None


def test_resource_deferral_releases_claim_without_spending_an_attempt():
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("""CREATE TABLE file_card_enrichment (
            content_hash TEXT, model TEXT, pipeline_version TEXT, status TEXT,
            attempts INTEGER, retry_after REAL, lease_until REAL, claim_id TEXT,
            last_error TEXT, updated_at REAL)""")
        con.execute("INSERT INTO file_card_enrichment VALUES ('h','m','v','running',1,0,100,'c',NULL,0)")
        result = {"terminal": True, "retryable": False, "operation_not_started": True,
                  "last_admission_state": "rejected", "last_admission_reason": "cpu_pressure"}
        delay = PreprocessCardStoreMixin._file_card_deferral_delay(result)
        assert delay == 60
        assert PreprocessCardStoreMixin._finish_file_card_claim(
            con, ("h", "m", "v", "c"), success=False, preempted=True,
            retry_after_seconds=delay)
        status, attempts, retry_after, updated, lease, claim = con.execute(
            "SELECT status,attempts,retry_after,updated_at,lease_until,claim_id FROM file_card_enrichment"
        ).fetchone()
        assert (status, attempts, lease, claim) == ("pending", 0, 0, None)
        assert retry_after == updated + 60
