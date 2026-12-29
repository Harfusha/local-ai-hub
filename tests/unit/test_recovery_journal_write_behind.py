from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import closing
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from local_ai_hub import http_server
from local_ai_hub.json_utils import dumps as json_dumps
from local_ai_hub.resilience import RecoveryJournal


def _claimed(journal: RecoveryJournal, request_id: str) -> None:
    result = journal.begin(
        request_id,
        action="/api/mutate",
        payload={"value": request_id},
    )
    assert result["claimed"] is True


def test_http_completion_is_sent_while_sqlite_journal_write_is_blocked(tmp_path: Path, monkeypatch: Any) -> None:
    journal = RecoveryJournal(tmp_path / "state")
    _claimed(journal, "request-1")
    write_entered = threading.Event()
    release_write = threading.Event()
    response_sent = threading.Event()
    original_connect = journal._connect

    class BlockedConnection:
        def __init__(self, connection: sqlite3.Connection):
            self.connection = connection

        def __enter__(self) -> "BlockedConnection":
            return self

        def __exit__(self, *args: object) -> None:
            self.connection.close()

        def execute(self, sql: str, parameters: Any = ()):
            if sql.lstrip().upper().startswith("UPDATE REQUESTS SET STATE"):
                write_entered.set()
                assert release_write.wait(3)
            return self.connection.execute(sql, parameters)

        def __getattr__(self, name: str) -> Any:
            return getattr(self.connection, name)

    monkeypatch.setattr(journal, "_connect", lambda **kwargs: BlockedConnection(original_connect(**kwargs)))
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(recovery=journal, config={}))

    class ResponseWriter(BytesIO):
        def write(self, data: bytes) -> int:
            result = super().write(data)
            response_sent.set()
            return result

    handler = http_server.Handler.__new__(http_server.Handler)
    handler.headers = {}
    handler.path = "/api/mutate"
    handler._request_path = "/api/mutate"
    handler._journal_request_id = "request-1"
    handler._journal_finished = False
    handler._debug_trace_finished = True
    handler._telemetry_finished = True
    handler.close_connection = False
    handler.wfile = ResponseWriter()
    handler._finish_debug_trace = lambda *args, **kwargs: None
    handler._close_trace_context = lambda: None
    handler._common_headers = lambda: None
    handler.send_response = lambda status: None
    handler.send_header = lambda *args: None
    handler.end_headers = lambda: None

    caller = threading.Thread(target=lambda: handler._send(200, {"success": True}))
    caller.start()
    try:
        assert write_entered.wait(2)
        assert response_sent.wait(2), "HTTP response waited for the SQLite write"
    finally:
        release_write.set()
        caller.join(3)
        journal.close()
    assert not caller.is_alive()


def test_completion_batch_commits_multiple_updates_in_one_transaction(tmp_path: Path, monkeypatch: Any) -> None:
    journal = RecoveryJournal(tmp_path / "state")
    _claimed(journal, "request-1")
    _claimed(journal, "request-2")
    batch_committed = threading.Event()
    original_connect = journal._connect

    class TracedConnection:
        def __init__(self, connection: sqlite3.Connection):
            self.connection = connection
            self.updates = 0
            self.in_transaction = False

        def __enter__(self) -> "TracedConnection":
            return self

        def __exit__(self, *args: object) -> None:
            self.connection.close()

        def execute(self, sql: str, parameters: tuple[Any, ...] = ()):
            normalized = sql.strip().upper()
            if normalized == "BEGIN IMMEDIATE":
                self.in_transaction = True
            if normalized.startswith("UPDATE REQUESTS SET STATE"):
                self.updates += 1
            cursor = self.connection.execute(sql, parameters)
            if normalized == "COMMIT" and self.in_transaction and self.updates >= 2:
                self.in_transaction = False
                batch_committed.set()
            return cursor

        def commit(self) -> None:
            self.connection.commit()
            if self.in_transaction and self.updates >= 2:
                batch_committed.set()

        def __getattr__(self, name: str) -> Any:
            return getattr(self.connection, name)

    monkeypatch.setattr(journal, "_connect", lambda **kwargs: TracedConnection(original_connect(**kwargs)))
    journal.finish("request-1", True, response={"id": 1})
    journal.finish("request-2", False, status_code=500, response={"id": 2})
    try:
        assert batch_committed.wait(3), "worker did not commit both completions together"
    finally:
        journal.close()


def test_byte_budget_covers_inflight_batch_and_refilled_queue(tmp_path: Path, monkeypatch: Any) -> None:
    journal = RecoveryJournal(tmp_path / "state")
    journal._max_retained_completion_bytes = 5_000
    for request_id in ("request-1", "request-2", "request-3"):
        _claimed(journal, request_id)
    write_entered = threading.Event()
    release_write = threading.Event()
    overflow_returned = threading.Event()
    original_connect = journal._connect

    class BlockedConnection:
        def __init__(self, connection: sqlite3.Connection):
            self.connection = connection

        def __enter__(self) -> "BlockedConnection":
            return self

        def __exit__(self, *args: object) -> None:
            self.connection.close()

        def execute(self, sql: str, parameters: Any = ()):
            if sql.lstrip().upper().startswith("UPDATE REQUESTS SET STATE"):
                write_entered.set()
                assert release_write.wait(3)
            return self.connection.execute(sql, parameters)

        def __getattr__(self, name: str) -> Any:
            return getattr(self.connection, name)

    monkeypatch.setattr(journal, "_connect", lambda **kwargs: BlockedConnection(original_connect(**kwargs)))
    detail = "detail-" * 40
    response1 = {"blob": "a" * 1_200}
    response2 = {"blob": "b" * 1_200}
    journal.finish("request-1", True, detail, response=response1)
    assert write_entered.wait(2)
    journal.finish("request-2", True, detail, response=response2)
    payload_floor = sum(
        len(detail.encode("utf-8")) + len(json_dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        for value in (response1, response2)
    )
    assert journal._retained_completion_bytes >= payload_floor

    def finish_overflow() -> None:
        journal.finish("request-3", True, detail, response={"blob": "c" * 1_200})
        overflow_returned.set()

    caller = threading.Thread(target=finish_overflow)
    caller.start()
    try:
        assert overflow_returned.wait(2), "byte overflow waited for the blocked SQLite writer"
        assert journal._retained_completion_bytes <= journal._max_retained_completion_bytes
        assert journal._retained_completion_bytes == sum(journal._completion_reservations.values())
        assert len(journal._in_flight_writes) == 1
        assert len(journal._pending_writes) == 1
        assert "request-3" not in journal._pending_completions
        assert journal._journal_unavailable is True
        with pytest.raises(sqlite3.DatabaseError, match="refusing mutation dispatch"):
            _claimed(journal, "request-4")
    finally:
        release_write.set()
        caller.join(3)
        journal.close()
    assert not caller.is_alive()
    assert journal._retained_completion_bytes == 0
    assert not journal._completion_reservations

    reopened = RecoveryJournal(tmp_path / "state")
    try:
        replay = reopened.begin(
            "request-3",
            action="/api/mutate",
            payload={"value": "request-3"},
        )
        assert replay["claimed"] is False
        assert replay["state"] == "abandoned"
        assert replay["outcome_unknown"] is True
    finally:
        reopened.close()


def test_conflicting_pending_completion_is_rejected_and_reservations_remain_bounded(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    journal = RecoveryJournal(tmp_path / "state")
    journal._max_retained_completion_bytes = 10_000
    _claimed(journal, "request-1")
    _claimed(journal, "request-2")
    write_entered = threading.Event()
    release_write = threading.Event()
    durable_commit = threading.Event()
    release_after_commit = threading.Event()
    original_connect = journal._connect

    class BlockedConnection:
        def __init__(self, connection: sqlite3.Connection):
            self.connection = connection

        def execute(self, sql: str, parameters: tuple[Any, ...] = ()):
            if sql.lstrip().upper().startswith("UPDATE REQUESTS SET STATE"):
                write_entered.set()
                assert release_write.wait(3)
            cursor = self.connection.execute(sql, parameters)
            if sql.strip().upper() == "COMMIT" and not durable_commit.is_set():
                durable_commit.set()
                assert release_after_commit.wait(3)
            return cursor

        def __enter__(self) -> "BlockedConnection":
            return self

        def __exit__(self, *args: object) -> None:
            self.connection.close()

        def __getattr__(self, name: str) -> Any:
            return getattr(self.connection, name)

    monkeypatch.setattr(journal, "_connect", lambda **kwargs: BlockedConnection(original_connect(**kwargs)))
    journal.finish("request-1", True, "first detail", response={"blob": "a" * 700, "extra": 1})
    assert write_entered.wait(2)
    first_reservation = journal._retained_completion_bytes
    journal.finish("request-1", True, "first detail", response={"extra": 1, "blob": "a" * 700})
    with pytest.raises(ValueError, match="conflicting completion"):
        journal.finish("request-1", False, "second detail", status_code=500, response={"blob": "b" * 900})
    journal.finish("request-2", True, "second detail", response={"blob": "b" * 900})
    try:
        assert len(journal._completion_reservations) == 2
        assert len(journal._in_flight_writes) == 1
        assert len(journal._pending_writes) == 1
        assert journal._retained_completion_bytes > first_reservation
        assert journal._retained_completion_bytes == sum(journal._completion_reservations.values())
        assert journal._pending_completions["request-1"][5].find("aaaa") >= 0
        release_write.set()
        assert durable_commit.wait(3)
        with journal._changed:
            assert journal._retained_completion_bytes == sum(journal._completion_reservations.values())
            assert len(journal._completion_reservations) == 2
    finally:
        release_write.set()
        release_after_commit.set()
        journal.close()
    assert journal._retained_completion_bytes == 0
    assert not journal._completion_reservations
    assert not journal._pending_completions
    with closing(sqlite3.connect(journal.path)) as connection:
        row = connection.execute(
            "SELECT response_json FROM requests WHERE request_id=?", ("request-1",)
        ).fetchone()
    assert row is not None and "aaaa" in str(row[0])


def test_completion_batch_keeps_first_terminal_result_across_batches(tmp_path: Path) -> None:
    journal = RecoveryJournal(tmp_path / "state")
    _claimed(journal, "request-1")
    first = ("request-1", "done", 1.0, "first", 200, '{"value":"first"}', 1)
    conflicting = ("request-1", "failed", 2.0, "second", 500, '{"value":"second"}', 2)
    journal._write_completion_batch([first, conflicting])
    with pytest.raises(ValueError, match="conflicting completion"):
        journal._write_completion_batch([conflicting])
    with closing(sqlite3.connect(journal.path)) as connection:
        row = connection.execute(
            "SELECT state,status_code,response_json FROM requests WHERE request_id=?", ("request-1",)
        ).fetchone()
    journal.close()
    assert row == ("done", 200, '{"value":"first"}')


def test_completion_batch_rolls_back_earlier_update_when_later_item_conflicts(tmp_path: Path) -> None:
    journal = RecoveryJournal(tmp_path / "state")
    _claimed(journal, "request-1")
    _claimed(journal, "request-2")
    stored = ("request-2", "done", 1.0, "stored", 200, '{"value":"stored"}', 1)
    journal._write_completion_batch([stored])
    first_update = ("request-1", "done", 2.0, "new", 200, '{"value":"new"}', 2)
    conflict = ("request-2", "failed", 3.0, "different", 500, '{"value":"different"}', 3)

    try:
        with pytest.raises(ValueError, match="conflicting completion"):
            journal._write_completion_batch([first_update, conflict])
        with closing(sqlite3.connect(journal.path)) as connection:
            rows = connection.execute(
                "SELECT request_id,state,detail,status_code,response_json FROM requests ORDER BY request_id"
            ).fetchall()
        assert rows == [
            ("request-1", "running", "", 0, ""),
            ("request-2", "done", "stored", 200, '{"value":"stored"}'),
        ]
    finally:
        journal.close()


def test_running_completion_uses_single_conditional_update_and_keeps_replay_check(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    journal = RecoveryJournal(tmp_path / "state")
    _claimed(journal, "request-1")
    original_connect = journal._connect
    statements: list[str] = []

    class TracedConnection:
        def __init__(self, connection: sqlite3.Connection):
            self.connection = connection

        def execute(self, sql: str, parameters: Any = ()):
            statements.append(" ".join(sql.split()).upper())
            return self.connection.execute(sql, parameters)

        def close(self) -> None:
            self.connection.close()

        def __getattr__(self, name: str) -> Any:
            return getattr(self.connection, name)

    monkeypatch.setattr(journal, "_connect", lambda **kwargs: TracedConnection(original_connect(**kwargs)))
    completion = ("request-1", "done", 1.0, "complete", 200, '{"value":"saved"}', 1)
    try:
        journal._write_completion_batch([completion])
        fast_path = list(statements)
        assert any(statement.startswith("UPDATE REQUESTS SET STATE=") for statement in fast_path)
        assert not any(statement.startswith("SELECT STATE,DETAIL,STATUS_CODE,RESPONSE_JSON") for statement in fast_path)

        journal._write_completion_batch([completion])
        assert any(
            statement.startswith("SELECT STATE,DETAIL,STATUS_CODE,RESPONSE_JSON")
            for statement in statements[len(fast_path):]
        ), "terminal replay must still read and compare the stored completion"
        with closing(sqlite3.connect(journal.path)) as connection:
            row = connection.execute(
                "SELECT state,detail,status_code,response_json FROM requests WHERE request_id=?",
                ("request-1",),
            ).fetchone()
        assert row == ("done", "complete", 200, '{"value":"saved"}')
    finally:
        journal.close()


def test_over_budget_completion_batch_retries_smaller_after_rollback(tmp_path: Path, monkeypatch: Any) -> None:
    from local_ai_hub.sqlite_support import BoundedWriteTransaction

    journal = RecoveryJournal(tmp_path / "state")
    _claimed(journal, "request-1")
    _claimed(journal, "request-2")
    first = ("request-1", "done", 1.0, "first", 200, '{"value":"first"}', 1)
    other = ("request-2", "done", 2.0, "other", 200, '{"value":"other"}', 2)
    duplicate = ("request-1", "failed", 3.0, "duplicate", 500, "", 3)
    attempts = 0
    original_commit = BoundedWriteTransaction.commit

    def commit(transaction: BoundedWriteTransaction) -> None:
        nonlocal attempts
        if transaction.rollback_label == "recovery journal completion":
            attempts += 1
            if attempts == 1:
                transaction.started -= 6.0
        original_commit(transaction)

    monkeypatch.setattr(BoundedWriteTransaction, "commit", commit)
    try:
        journal._write_completion_batch([first, other, duplicate])
        with closing(sqlite3.connect(journal.path)) as connection:
            rows = connection.execute(
                "SELECT request_id,state,status_code FROM requests ORDER BY request_id"
            ).fetchall()
        assert rows == [("request-1", "done", 200), ("request-2", "done", 200)]
        assert attempts == 3
    finally:
        journal.close()


def test_single_completion_survives_precommit_scheduler_pause(tmp_path: Path, monkeypatch: Any) -> None:
    from local_ai_hub.sqlite_support import BoundedWriteTransaction

    journal = RecoveryJournal(tmp_path / "state")
    _claimed(journal, "request-single")
    original_commit = BoundedWriteTransaction.commit
    attempts = 0

    def commit(transaction: BoundedWriteTransaction) -> None:
        nonlocal attempts
        if transaction.rollback_label == "recovery journal completion":
            attempts += 1
            if attempts == 1:
                transaction.started -= 6.0
        original_commit(transaction)

    monkeypatch.setattr(BoundedWriteTransaction, "commit", commit)
    try:
        journal._write_completion_batch([("request-single", "done", 1.0, "complete", 200, "", 1)])
        assert attempts == 1 and journal.available
        with closing(sqlite3.connect(journal.path)) as connection:
            assert connection.execute("SELECT state FROM requests WHERE request_id=?", ("request-single",)).fetchone() == ("done",)
    finally:
        journal.close()


def test_single_failed_completion_fails_closed_and_replays_unknown(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    from local_ai_hub.sqlite_support import BoundedWriteTransaction

    state_dir = tmp_path / "state"
    journal = RecoveryJournal(state_dir)
    _claimed(journal, "request-single")
    attempts = 0
    original_commit = BoundedWriteTransaction.commit

    def exceed_one_completion_budget(transaction: BoundedWriteTransaction) -> None:
        nonlocal attempts
        database_path = next(
            (str(row[2]) for row in transaction.con.execute("PRAGMA database_list") if row[1] == "main"),
            "",
        )
        if (
            transaction.rollback_label == "recovery journal completion"
            and database_path
            and Path(database_path).resolve() == journal.path.resolve()
        ):
            attempts += 1
            raise sqlite3.OperationalError("synthetic commit failure")
        original_commit(transaction)

    monkeypatch.setattr(BoundedWriteTransaction, "commit", exceed_one_completion_budget)
    try:
        journal.finish("request-single", True, response={"success": True, "value": "synthetic"})
        with journal._changed:
            assert journal._changed.wait_for(lambda: journal._journal_unavailable, timeout=3)

        assert attempts == 1, "an actual commit failure is not retried"
        assert journal._writer_error is not None
        assert isinstance(journal._writer_error, sqlite3.OperationalError)
        assert "synthetic commit failure" in str(journal._writer_error)
        assert not journal._journal_unavailable_marker.exists()
        pending = journal.lookup(
            "request-single",
            action="/api/mutate",
            payload_fingerprint=journal.fingerprint_payload({"value": "request-single"}),
        )
        assert pending is not None
        assert pending["state"] == "running"
        assert pending["response"] is None
    finally:
        journal.close()

    reopened = RecoveryJournal(state_dir)
    try:
        replay = reopened.begin(
            "request-single",
            action="/api/mutate",
            payload={"value": "request-single"},
        )
        assert replay["claimed"] is False
        assert replay["state"] == "abandoned"
        assert replay["outcome_unknown"] is True
        assert not reopened._journal_unavailable_marker.exists()
    finally:
        reopened.close()


def test_terminal_completion_replay_distinguishes_json_boolean_from_number(tmp_path: Path) -> None:
    journal = RecoveryJournal(tmp_path / "state")
    _claimed(journal, "request-1")
    first = ("request-1", "done", 1.0, "same", 200, '{"value":true}', 1)
    conflicting = ("request-1", "done", 2.0, "same", 200, '{"value":1}', 2)

    journal._write_completion_batch([first])
    with pytest.raises(ValueError, match="conflicting completion"):
        journal._write_completion_batch([conflicting])
    with closing(sqlite3.connect(journal.path)) as connection:
        row = connection.execute(
            "SELECT state,status_code,response_json FROM requests WHERE request_id=?", ("request-1",)
        ).fetchone()
    journal.close()

    assert row == ("done", 200, '{"value":true}')


def test_pending_replay_preserves_json_serialization_for_mixed_mapping_keys(tmp_path: Path, monkeypatch: Any) -> None:
    journal = RecoveryJournal(tmp_path / "state")
    _claimed(journal, "request-1")
    entered = threading.Event()
    release = threading.Event()
    original = journal._write_completion_batch

    def blocked(batch: Any) -> None:
        entered.set()
        assert release.wait(5)
        original(batch)

    monkeypatch.setattr(journal, "_write_completion_batch", blocked)
    try:
        journal.finish("request-1", True, response={"name": 1, 2: 3})
        assert entered.wait(5)
        journal.finish("request-1", True, response={2: 3, "name": 1})
        pending = journal._pending_completions["request-1"]
        assert journal._decode_response(pending[5]) == {"name": 1, "2": 3}
        assert len(journal._completion_reservations) == 1
    finally:
        release.set()
        journal.close()


def test_durable_result_rejects_late_conflicting_completion(tmp_path: Path) -> None:
    journal = RecoveryJournal(tmp_path / "state")
    _claimed(journal, "request-1")
    journal.finish("request-1", True, response={"value": "first"})
    with journal._changed:
        assert journal._changed.wait_for(lambda: not journal._writer_running, timeout=5)

    try:
        with pytest.raises(ValueError, match="conflicting"):
            journal.finish("request-1", False, status_code=500, response={"value": "second"})
        result = journal.lookup(
            "request-1", action="/api/mutate",
            payload_fingerprint=journal.fingerprint_payload({"value": "request-1"}),
        )
        assert result is not None and result["state"] == "done"
        assert result["response"] == {"value": "first"}
        replay = journal.begin("request-1", action="/api/mutate", payload={"value": "request-1"})
        assert replay["state"] == "done" and replay["response"] == {"value": "first"}
        metadata = journal.lookup_metadata("request-1", action="/api/mutate")
        assert metadata is not None and metadata["state"] == "done" and metadata["status_code"] == 200
    finally:
        journal.close()
    assert journal._journal_unavailable is False


def test_saturated_queue_keeps_http_completion_nonblocking_and_fails_closed(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    journal = RecoveryJournal(tmp_path / "state")
    journal._write_queue_capacity = 1
    for request_id in ("request-1", "request-2", "request-3"):
        _claimed(journal, request_id)
    write_entered = threading.Event()
    release_write = threading.Event()
    third_returned = threading.Event()
    original_connect = journal._connect

    class BlockedConnection:
        def __init__(self, connection: sqlite3.Connection):
            self.connection = connection

        def __enter__(self) -> "BlockedConnection":
            return self

        def __exit__(self, *args: object) -> None:
            self.connection.close()

        def execute(self, sql: str, parameters: Any = ()):
            if sql.lstrip().upper().startswith("UPDATE REQUESTS SET STATE"):
                write_entered.set()
                assert release_write.wait(3)
            return self.connection.execute(sql, parameters)

        def __getattr__(self, name: str) -> Any:
            return getattr(self.connection, name)

    def finish_third() -> None:
        journal.finish("request-3", True, response={"id": 3})
        third_returned.set()

    caller = threading.Thread(target=finish_third)
    monkeypatch.setattr(journal, "_connect", lambda **kwargs: BlockedConnection(original_connect(**kwargs)))
    journal.finish("request-1", True, response={"id": 1})
    assert write_entered.wait(2)
    journal.finish("request-2", True, response={"id": 2})

    caller.start()
    try:
        assert third_returned.wait(2), "HTTP completion waited for a blocked journal batch"
        assert not release_write.is_set()
        assert "request-3" not in journal._pending_completions
        assert journal._journal_unavailable is True
        with pytest.raises(sqlite3.DatabaseError, match="refusing mutation dispatch"):
            _claimed(journal, "request-4")
    finally:
        release_write.set()
        caller.join(3)
        journal.close()
    assert not caller.is_alive()
    reopened = RecoveryJournal(tmp_path / "state")
    try:
        replay = reopened.begin(
            "request-3",
            action="/api/mutate",
            payload={"value": "request-3"},
        )
        assert replay["claimed"] is False
        assert replay["state"] == "abandoned"
        assert replay["outcome_unknown"] is True
    finally:
        reopened.close()


def test_pending_completion_replays_immediately_and_close_flushes(tmp_path: Path) -> None:
    journal = RecoveryJournal(tmp_path / "state")
    _claimed(journal, "request-1")
    response = {"success": True, "value": "saved"}
    journal.finish("request-1", True, response=response)

    replay = journal.begin(
        "request-1",
        action="/api/mutate",
        payload={"value": "request-1"},
    )
    conflict = journal.begin(
        "request-1",
        action="/api/other",
        payload={"value": "request-1"},
    )
    journal.close()
    journal.close()

    assert replay["state"] == "done"
    assert replay["response"] == response
    assert replay["claimed"] is False
    assert conflict["state"] == "conflict"
    with closing(sqlite3.connect(journal.path)) as connection:
        row = connection.execute(
            "SELECT state,response_json FROM requests WHERE request_id=?", ("request-1",)
        ).fetchone()
    assert row is not None and row[0] == "done"
    assert journal._decode_response(str(row[1])) == response
    assert journal._writer_thread is None


def test_background_write_failure_preserves_unknown_boundary_and_blocks_new_claims(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    journal = RecoveryJournal(tmp_path / "state")
    _claimed(journal, "request-1")
    write_failed = threading.Event()
    original_connect = journal._connect

    class FailingConnection:
        def __init__(self, connection: sqlite3.Connection):
            self.connection = connection

        def __enter__(self) -> "FailingConnection":
            return self

        def __exit__(self, *args: object) -> None:
            self.connection.close()

        def execute(self, sql: str, parameters: Any = ()):
            if sql.lstrip().upper().startswith("UPDATE REQUESTS SET STATE"):
                write_failed.set()
                raise sqlite3.OperationalError("simulated journal disk failure")
            return self.connection.execute(sql, parameters)

        def __getattr__(self, name: str) -> Any:
            return getattr(self.connection, name)

    monkeypatch.setattr(journal, "_connect", lambda **kwargs: FailingConnection(original_connect(**kwargs)))
    journal.finish("request-1", True, response={"success": True})
    try:
        assert write_failed.wait(2)
        with journal._changed:
            assert journal._changed.wait_for(lambda: journal._journal_unavailable, timeout=2)
        with pytest.raises(sqlite3.DatabaseError, match="refusing mutation dispatch"):
            _claimed(journal, "request-2")
        pending = journal.lookup(
            "request-1",
            action="/api/mutate",
            payload_fingerprint=journal.fingerprint_payload({"value": "request-1"}),
        )
        assert pending is not None and pending["state"] == "running"
        assert pending["response"] is None
    finally:
        journal.close()
    assert journal._retained_completion_bytes == 0
    assert not journal._completion_reservations
    reopened = RecoveryJournal(tmp_path / "state")
    try:
        replay = reopened.begin(
            "request-1",
            action="/api/mutate",
            payload={"value": "request-1"},
        )
        assert replay["state"] == "abandoned"
        assert replay["outcome_unknown"] is True
    finally:
        reopened.close()


def test_claim_survives_scheduler_pause_and_preserves_exact_replay(tmp_path: Path, monkeypatch: Any) -> None:
    from local_ai_hub.sqlite_support import BoundedWriteTransaction

    journal = RecoveryJournal(tmp_path / "state")
    original_commit = BoundedWriteTransaction.commit

    def delayed_commit(transaction: BoundedWriteTransaction) -> None:
        if transaction.rollback_label == "recovery journal claim":
            transaction.started -= 6.0
        original_commit(transaction)

    monkeypatch.setattr(BoundedWriteTransaction, "commit", delayed_commit)
    try:
        first = journal.begin("request-delayed", action="/api/mutate", payload={"value": 1})
        assert first["claimed"] is True
        duplicate = journal.begin("request-delayed", action="/api/mutate", payload={"value": 1})
        assert duplicate["claimed"] is False
        conflict = journal.begin("request-delayed", action="/api/mutate", payload={"value": 2})
        assert conflict["state"] == "conflict"
    finally:
        journal.close()


def test_statement_deadline_interrupts_sql_and_clears_handler() -> None:
    from local_ai_hub.sqlite_support import SQLiteStatementTimeout, sqlite_statement_deadline

    with closing(sqlite3.connect(":memory:")) as connection:
        with pytest.raises(SQLiteStatementTimeout) as error:
            with sqlite_statement_deadline(connection, seconds=0.001):
                connection.execute(
                    "WITH RECURSIVE n(x) AS (VALUES(0) UNION ALL SELECT x+1 FROM n WHERE x<10000000) "
                    "SELECT sum(x) FROM n"
                ).fetchone()
        assert error.value.__cause__.sqlite_errorcode == sqlite3.SQLITE_INTERRUPT
        assert connection.execute("SELECT 1").fetchone() == (1,)


def test_interrupted_batch_splits_only_after_rollback(tmp_path: Path, monkeypatch: Any) -> None:
    from contextlib import contextmanager
    import local_ai_hub.resilience as resilience
    from local_ai_hub.sqlite_support import SQLiteStatementTimeout

    journal = RecoveryJournal(tmp_path / "state")
    _claimed(journal, "request-a")
    _claimed(journal, "request-b")
    original = resilience.sqlite_statement_deadline
    attempts = 0

    @contextmanager
    def interrupt_first(connection: sqlite3.Connection, *, seconds: float):
        nonlocal attempts
        attempts += 1
        with original(connection, seconds=seconds):
            yield
        if attempts == 1:
            raise SQLiteStatementTimeout("synthetic SQL deadline")

    monkeypatch.setattr(resilience, "sqlite_statement_deadline", interrupt_first)
    try:
        journal._write_completion_batch([
            ("request-a", "done", 1.0, "a", 200, "", 1),
            ("request-b", "done", 2.0, "b", 200, "", 2),
        ])
        assert attempts == 3
        with closing(sqlite3.connect(journal.path)) as connection:
            assert connection.execute("SELECT state FROM requests ORDER BY request_id").fetchall() == [
                ("done",), ("done",),
            ]
    finally:
        journal.close()


def test_single_completion_uses_statement_deadline_without_batch_budget(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    from contextlib import contextmanager
    import local_ai_hub.resilience as resilience

    journal = RecoveryJournal(tmp_path / "state")
    _claimed(journal, "request-single")
    transaction_budgets: list[float | None] = []
    statement_deadlines: list[float] = []
    busy_timeouts: list[int] = []
    original_transaction = resilience.write_transaction
    original_deadline = resilience.sqlite_statement_deadline

    @contextmanager
    def observe_transaction(connection: sqlite3.Connection, *, max_duration_seconds: float | None, rollback_label: str):
        transaction_budgets.append(max_duration_seconds)
        busy_timeouts.append(int(connection.execute("PRAGMA busy_timeout").fetchone()[0]))
        with original_transaction(
            connection,
            max_duration_seconds=max_duration_seconds,
            rollback_label=rollback_label,
        ):
            yield

    @contextmanager
    def observe_deadline(connection: sqlite3.Connection, *, seconds: float):
        statement_deadlines.append(seconds)
        with original_deadline(connection, seconds=seconds):
            yield

    monkeypatch.setattr(resilience, "write_transaction", observe_transaction)
    monkeypatch.setattr(resilience, "sqlite_statement_deadline", observe_deadline)
    try:
        journal._write_completion_batch([
            ("request-single", "done", 1.0, "single", 200, "{}", 1),
        ])

        assert transaction_budgets == [None]
        assert statement_deadlines == [3.0]
        assert busy_timeouts == [1000]
        with closing(sqlite3.connect(journal.path)) as connection:
            assert connection.execute(
                "SELECT state,detail,status_code FROM requests WHERE request_id=?",
                ("request-single",),
            ).fetchone() == ("done", "single", 200)
    finally:
        journal.close()


def test_slow_single_completion_is_not_rejected_by_batch_duration_budget(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    from local_ai_hub.sqlite_support import BoundedWriteTransaction

    journal = RecoveryJournal(tmp_path / "state")
    _claimed(journal, "request-slow-single")
    original_commit = BoundedWriteTransaction.commit

    def delayed_commit(transaction: BoundedWriteTransaction) -> None:
        transaction.started -= 6.0
        original_commit(transaction)

    monkeypatch.setattr(BoundedWriteTransaction, "commit", delayed_commit)
    try:
        journal._write_completion_batch([
            ("request-slow-single", "done", 1.0, "single", 200, "{}", 1),
        ])
        with closing(sqlite3.connect(journal.path)) as connection:
            assert connection.execute(
                "SELECT state,detail,status_code FROM requests WHERE request_id=?",
                ("request-slow-single",),
            ).fetchone() == ("done", "single", 200)
    finally:
        journal.close()


def test_completion_retry_uses_remaining_lock_budget(tmp_path: Path, monkeypatch: Any) -> None:
    from local_ai_hub import resilience

    journal = RecoveryJournal(tmp_path / "state")
    now = [10.0]
    waits = []

    def busy(*, timeout_seconds: float) -> None:
        waits.append(timeout_seconds)
        now[0] += 1.75
        raise sqlite3.OperationalError("database is locked")

    try:
        monkeypatch.setattr(resilience, "time", SimpleNamespace(monotonic=lambda: now[0]))
        monkeypatch.setattr(journal, "_connect", busy)
        with pytest.raises(sqlite3.OperationalError, match="database is locked"):
            journal._write_completion_batch([
                ("request-budget", "done", 1.0, "locked", 200, "{}", 1),
            ])
        assert waits == pytest.approx([1.0, 0.25])
    finally:
        journal.close()


def test_completion_lock_wait_is_bounded_before_request_deadline(tmp_path: Path) -> None:
    journal = RecoveryJournal(tmp_path / "state")
    _claimed(journal, "request-locked")
    locker = sqlite3.connect(journal.path, timeout=1.0)
    locker.execute("BEGIN IMMEDIATE")
    started = time.monotonic()
    try:
        with pytest.raises(sqlite3.OperationalError):
            journal._write_completion_batch([
                ("request-locked", "done", 1.0, "locked", 200, "{}", 1),
            ])
        elapsed = time.monotonic() - started
        assert 1.0 <= elapsed < 3.5
    finally:
        locker.rollback()
        locker.close()
        journal.close()


def test_slow_batch_rolls_back_then_persists_each_completion(tmp_path: Path, monkeypatch: Any) -> None:
    from local_ai_hub.sqlite_support import BoundedWriteTransaction

    journal = RecoveryJournal(tmp_path / "state")
    _claimed(journal, "request-a")
    _claimed(journal, "request-b")
    original_commit = BoundedWriteTransaction.commit
    commit_attempts = 0
    rollback_observed = False

    def delayed_first_batch_commit(transaction: BoundedWriteTransaction) -> None:
        nonlocal commit_attempts, rollback_observed
        commit_attempts += 1
        if commit_attempts == 1:
            transaction.started -= 6.0
        try:
            original_commit(transaction)
        except TimeoutError:
            rollback_observed = not transaction.active and not transaction.con.in_transaction
            raise

    monkeypatch.setattr(BoundedWriteTransaction, "commit", delayed_first_batch_commit)
    try:
        journal._write_completion_batch([
            ("request-a", "done", 1.0, "a", 200, "{}", 1),
            ("request-b", "done", 2.0, "b", 200, "{}", 2),
        ])

        assert rollback_observed is True
        assert commit_attempts == 3
        with closing(sqlite3.connect(journal.path)) as connection:
            assert connection.execute(
                "SELECT request_id,state FROM requests ORDER BY request_id",
            ).fetchall() == [("request-a", "done"), ("request-b", "done")]
    finally:
        journal.close()
