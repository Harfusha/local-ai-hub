from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from local_ai_hub.resilience import RecoveryJournal


def _race_claim(state, barrier, contender):
    journal = RecoveryJournal(state)
    try:
        barrier.wait(timeout=15)
        claim = journal.begin("race", action="/api/search", payload={})
        if not claim["claimed"]:
            assert claim["state"] == "running"
            with pytest.raises(ValueError, match="unowned"):
                journal.finish("race", False, status_code=409)
        barrier.wait(timeout=15)
        if claim["claimed"]:
            journal.finish("race", True, response={"owner": contender, "saved": True})
        return claim["claimed"]
    finally:
        journal.close()


def _child_claim(state, barrier, sender):
    with sender:
        sender.send(_race_claim(state, barrier, "child"))


def test_cross_process_claim_and_durable_conflict_replay(tmp_path):
    import multiprocessing

    state = tmp_path / "state"
    RecoveryJournal(state).close()
    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(2)
    receiver, sender = ctx.Pipe(duplex=False)
    child = ctx.Process(target=_child_claim, args=(state, barrier, sender))
    child.start()
    sender.close()
    try:
        parent_claimed = _race_claim(state, barrier, "parent")
        child.join(timeout=20)
        assert child.exitcode == 0
        assert receiver.recv() is not parent_claimed
    finally:
        receiver.close()
        if child.is_alive():
            child.terminate()
            child.join(timeout=5)

    journal = RecoveryJournal(state)
    try:
        winner = "parent" if parent_claimed else "child"
        response = {"saved": True, "owner": winner}
        journal.finish("race", True, response=response)
        with pytest.raises(ValueError, match="conflicting"):
            journal.finish("race", False, status_code=409)
        replay = journal.begin("race", action="/api/search", payload={})
        assert not replay["claimed"] and replay["state"] == "done"
        assert replay["response"] == response and replay["status_code"] == 200
        assert journal.begin("next", action="/api/search", payload={})["claimed"]
    finally:
        journal.close()


def test_zero_row_completion_does_not_repeat_update(tmp_path, monkeypatch):
    journal = RecoveryJournal(tmp_path / "state")
    original = journal._connect
    attempts = []

    def connect(**kwargs):
        con = original(**kwargs)
        con.create_function("attempt", 0, lambda: attempts.append(1))
        con.execute("""
            CREATE TEMP TRIGGER ignore_completion BEFORE UPDATE ON requests
            BEGIN SELECT attempt(); SELECT RAISE(IGNORE); END
        """)
        return con

    try:
        assert journal.begin("held", action="/api/search", payload={})["claimed"]
        monkeypatch.setattr(journal, "_connect", connect)
        with pytest.raises(ValueError, match="conflicting"):
            journal._write_completion_batch([("held", "done", 1.0, "", 200, "{}", 1)])
        assert attempts == [1]
        assert journal.begin("held", action="/api/search", payload={})["state"] == "running"
    finally:
        journal.close()


def test_journal_readiness_fails_closed_when_stat_fails(tmp_path, monkeypatch):
    journal = RecoveryJournal(tmp_path / "state")
    original = Path.is_file

    def failing_stat(path):
        if path == journal.path:
            raise OSError("resource unavailable")
        return original(path)

    try:
        monkeypatch.setattr(Path, "is_file", failing_stat)
        assert journal.available is False
    finally:
        journal.close()


def test_journal_claim_failure_logs_type_without_private_details(caplog):
    from local_ai_hub.http_server import _recovery_claim_failure_response

    response = _recovery_claim_failure_response(object(), sqlite3.DatabaseError("private payload"))
    assert response["error_code"] == "request_journal_error"
    assert response["outcome_unknown"] is False
    assert "DatabaseError" in caplog.text
    assert "private payload" not in caplog.text


def test_registration_call_shape_replays_identical_completed_request(tmp_path: Path) -> None:
    journal = RecoveryJournal(tmp_path / "state")
    payload = {"query": "same registration"}

    owner = journal.begin("request-1", action="/api/search", payload=payload)
    response = {"success": True, "value": "saved"}
    journal.finish("request-1", True, status_code=200, response=response)

    replay = journal.begin("request-1", action="/api/search", payload=payload)

    assert owner["claimed"] is True
    assert replay["claimed"] is False
    assert replay["state"] == "done"
    assert replay["status_code"] == 200
    assert replay["response"] == response
    assert replay["payload_fingerprint"] == owner["payload_fingerprint"]


@pytest.mark.parametrize(
    ("field", "unavailable_value"),
    [
        ("_journal_unavailable", True),
        ("_writer_error", OSError("writer failed")),
        ("_writer_overflowed", True),
        ("_writer_closing", True),
    ],
)
def test_available_is_metadata_only_and_covers_all_write_failures(
    tmp_path: Path,
    monkeypatch,
    field: str,
    unavailable_value: object,
) -> None:
    journal = RecoveryJournal(tmp_path / "state")
    monkeypatch.setattr(journal, "_connect", lambda: pytest.fail("availability must not read journal rows"))

    assert journal.available is True
    setattr(journal, field, unavailable_value)
    assert journal.available is False


def test_status_reports_unavailable_without_opening_or_creating_journal_database(
    tmp_path: Path,
    monkeypatch,
) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "recovery.unavailable").touch()
    journal = RecoveryJournal(state_dir)
    database = state_dir / "recovery.sqlite3"
    assert database.exists() is False
    monkeypatch.setattr(journal, "_connect", lambda: pytest.fail("unavailable status must not open the journal database"))

    status = journal.status()

    assert status["counts"] == {}
    assert status["recent"] == []
    assert status["journal_available"] is False
    assert status["journal_unavailable_reason"] == "request journal is unavailable"
    assert database.exists() is False


def test_status_preserves_existing_database_when_unavailable_marker_is_present(
    tmp_path: Path,
    monkeypatch,
) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    database = state_dir / "recovery.sqlite3"
    original = b"incomplete journal must remain untouched"
    database.write_bytes(original)
    (state_dir / "recovery.unavailable").touch()
    journal = RecoveryJournal(state_dir)

    def fail_if_opened():
        pytest.fail("unavailable status must not open the journal database")

    monkeypatch.setattr(journal, "_connect_status", fail_if_opened)

    status = journal.status()

    assert status["counts"] == {}
    assert status["recent"] == []
    assert status["journal_available"] is False
    assert status["journal_unavailable_code"] == "unavailable_marker_present"
    assert database.read_bytes() == original


def test_status_discards_rows_if_journal_becomes_unavailable_during_read(
    tmp_path: Path,
    monkeypatch,
) -> None:
    journal = RecoveryJournal(tmp_path / "state")
    journal.begin("request-1", action="/api/search", payload={"query": "safe"})
    connect = journal._connect_status

    def connect_then_mark_unavailable():
        connection = connect()
        journal._journal_unavailable = True
        return connection

    monkeypatch.setattr(journal, "_connect_status", connect_then_mark_unavailable)

    status = journal.status()

    assert status["counts"] == {}
    assert status["recent"] == []
    assert status["journal_available"] is False
    assert status["journal_unavailable_reason"] == "request journal is unavailable"


def test_missing_recovery_database_after_initialization_fails_closed_without_recreation(
    tmp_path: Path,
) -> None:
    journal = RecoveryJournal(tmp_path / "state")
    database = journal.path
    database.unlink()

    assert journal.available is False
    status = journal.status()
    assert status["counts"] == {}
    assert status["recent"] == []
    assert status["journal_available"] is False
    assert status["journal_unavailable_reason"] == "request journal is unavailable"
    assert database.exists() is False

    with pytest.raises(sqlite3.DatabaseError, match="refusing mutation dispatch"):
        journal.begin("request-after-loss", action="/api/search", payload={"query": "safe"})
    assert database.exists() is False


def test_status_handles_database_loss_between_availability_check_and_open(
    tmp_path: Path,
    monkeypatch,
) -> None:
    journal = RecoveryJournal(tmp_path / "state")
    database = journal.path
    connect = journal._connect_status

    def remove_database_then_open():
        database.unlink()
        return connect()

    monkeypatch.setattr(journal, "_connect_status", remove_database_then_open)

    status = journal.status()

    assert status["counts"] == {}
    assert status["recent"] == []
    assert status["journal_available"] is False
    assert status["journal_unavailable_reason"] == "request journal is unavailable"
    assert database.exists() is False


def test_missing_database_after_process_restart_is_not_treated_as_first_initialization(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / "state"
    first_process = RecoveryJournal(state_dir)
    database = state_dir / "recovery.sqlite3"
    initialized = state_dir / "recovery.initialized"
    assert database.is_file()
    assert initialized.is_file()

    database.unlink()
    next_process = RecoveryJournal(state_dir)

    assert next_process.available is False
    status = next_process.status()
    assert status["counts"] == {}
    assert status["recent"] == []
    assert status["journal_available"] is False
    assert status["journal_unavailable_reason"] == "request journal database is missing"
    assert status["journal_unavailable_code"] == "database_missing"
    from local_ai_hub.http_server import _recovery_claim_failure_response

    response = _recovery_claim_failure_response(next_process)
    assert response["journal_reason_code"] == "database_missing"
    assert response["terminal"] is True and response["retryable"] is False
    from local_ai_hub.response_protocol import project_response

    for profile in ("minimal", "compact", "standard"):
        projected = project_response(response, profile=profile, return_fields=["success"])
        assert projected["journal_reason_code"] == "database_missing"
        assert projected["error_code"] == "request_journal_unavailable"
        assert projected["terminal"] is True and projected["retryable"] is False
    with pytest.raises(sqlite3.DatabaseError, match="refusing mutation dispatch"):
        next_process.begin("request-after-restart", action="/api/search", payload={"query": "safe"})
    assert database.exists() is False


def test_existing_legacy_journal_is_marked_initialized_after_schema_validation(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / "state"
    first_process = RecoveryJournal(state_dir)
    initialized = state_dir / "recovery.initialized"
    assert initialized.is_file()
    initialized.unlink()

    upgraded_process = RecoveryJournal(state_dir)

    assert upgraded_process.available is True
    assert initialized.is_file()
    assert upgraded_process.path.is_file()


def test_initialization_marker_write_failure_keeps_journal_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state_dir = tmp_path / "state"
    initialized = state_dir / "recovery.initialized"
    original_touch = Path.touch

    def fail_initialized_marker(path: Path, *args: object, **kwargs: object) -> None:
        if path == initialized:
            raise OSError("marker storage unavailable")
        original_touch(path, *args, **kwargs)

    monkeypatch.setattr(Path, "touch", fail_initialized_marker)

    journal = RecoveryJournal(state_dir)

    assert journal.path.is_file()
    assert initialized.is_file() is False
    assert journal.available is False
    status = journal.status()
    assert status["journal_available"] is False
    assert status["journal_unavailable_reason"] == (
        "request journal initialization marker could not be persisted"
    )
    assert status["counts"] == {}
    assert status["recent"] == []
    with pytest.raises(sqlite3.DatabaseError, match="refusing mutation dispatch"):
        journal.begin("request-without-init-marker", action="/api/search", payload={})


def test_corrupt_database_is_preserved_in_backup_without_blank_replacement(
    tmp_path: Path,
) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    database = state_dir / "recovery.sqlite3"
    original = b"not a sqlite database"
    database.write_bytes(original)

    journal = RecoveryJournal(state_dir)

    assert journal.available is False
    assert database.exists() is False
    assert journal.status()["journal_available"] is False
    assert database.exists() is False
    backups = list(state_dir.glob("recovery.corrupt-*.sqlite3"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == original


@pytest.mark.parametrize(
    ("action", "payload_fingerprint"),
    [
        ("/api/other", None),
        ("/api/search", "different-fingerprint"),
    ],
)
def test_wait_for_rejects_action_or_fingerprint_conflict(
    tmp_path: Path,
    action: str,
    payload_fingerprint: str | None,
) -> None:
    journal = RecoveryJournal(tmp_path / "state")
    owner = journal.begin(
        "request-1",
        action="/api/search",
        payload={"query": "owner payload"},
    )

    replay = journal.wait_for(
        "request-1",
        action=action,
        timeout_seconds=0,
        payload_fingerprint=payload_fingerprint or owner["payload_fingerprint"],
    )

    assert replay == {
        "state": "conflict",
        "error": "request id already belongs to a different operation or payload",
    }


@pytest.mark.parametrize("retired_value", [None, "", False])
@pytest.mark.parametrize("retired_field", ["tenant", "identity"])
def test_begin_and_wait_for_reject_retired_inputs_by_presence(
    tmp_path: Path,
    retired_field: str,
    retired_value: object,
) -> None:
    journal = RecoveryJournal(tmp_path / "state")
    retired = {retired_field: retired_value}

    with pytest.raises(TypeError):
        journal.begin(
            "request-retired-begin",
            action="/api/search",
            payload={},
            **retired,
        )
    with pytest.raises(TypeError):
        journal.wait_for(
            "request-retired-wait",
            action="/api/search",
            timeout_seconds=0,
            payload_fingerprint=journal.fingerprint_payload({}),
            **retired,
        )
