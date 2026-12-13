from __future__ import annotations

import sqlite3
import threading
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

        def executemany(self, sql: str, parameters: list[tuple[Any, ...]]):
            if sql.lstrip().upper().startswith("UPDATE REQUESTS SET STATE"):
                write_entered.set()
                assert release_write.wait(3)
            return self.connection.executemany(sql, parameters)

        def __getattr__(self, name: str) -> Any:
            return getattr(self.connection, name)

    monkeypatch.setattr(journal, "_connect", lambda: BlockedConnection(original_connect()))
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
            cursor = self.connection.execute(sql, parameters)
            if normalized == "COMMIT" and self.in_transaction and self.updates >= 2:
                self.in_transaction = False
                batch_committed.set()
            return cursor

        def executemany(self, sql: str, parameters: list[tuple[Any, ...]]):
            rows = list(parameters)
            if sql.lstrip().upper().startswith("UPDATE REQUESTS SET STATE"):
                self.updates += len(rows)
            return self.connection.executemany(sql, rows)

        def commit(self) -> None:
            self.connection.commit()
            if self.in_transaction and self.updates >= 2:
                batch_committed.set()

        def __getattr__(self, name: str) -> Any:
            return getattr(self.connection, name)

    monkeypatch.setattr(journal, "_connect", lambda: TracedConnection(original_connect()))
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

        def executemany(self, sql: str, parameters: list[tuple[Any, ...]]):
            if sql.lstrip().upper().startswith("UPDATE REQUESTS SET STATE"):
                write_entered.set()
                assert release_write.wait(3)
            return self.connection.executemany(sql, parameters)

        def __getattr__(self, name: str) -> Any:
            return getattr(self.connection, name)

    monkeypatch.setattr(journal, "_connect", lambda: BlockedConnection(original_connect()))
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
            cursor = self.connection.execute(sql, parameters)
            if sql.strip().upper() == "COMMIT" and not durable_commit.is_set():
                durable_commit.set()
                assert release_after_commit.wait(3)
            return cursor

        def __enter__(self) -> "BlockedConnection":
            return self

        def __exit__(self, *args: object) -> None:
            self.connection.close()

        def executemany(self, sql: str, parameters: list[tuple[Any, ...]]):
            if sql.lstrip().upper().startswith("UPDATE REQUESTS SET STATE"):
                write_entered.set()
                assert release_write.wait(3)
            return self.connection.executemany(sql, parameters)

        def __getattr__(self, name: str) -> Any:
            return getattr(self.connection, name)

    monkeypatch.setattr(journal, "_connect", lambda: BlockedConnection(original_connect()))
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


def test_durable_result_wins_over_late_pending_completion(tmp_path: Path, monkeypatch: Any) -> None:
    journal = RecoveryJournal(tmp_path / "state")
    _claimed(journal, "request-1")
    journal.finish("request-1", True, response={"value": "first"})
    with journal._changed:
        assert journal._changed.wait_for(lambda: not journal._writer_running, timeout=5)

    entered = threading.Event()
    release = threading.Event()
    original = journal._write_completion_batch

    def blocked(batch: Any) -> None:
        entered.set()
        assert release.wait(5)
        original(batch)

    monkeypatch.setattr(journal, "_write_completion_batch", blocked)
    try:
        journal.finish("request-1", False, status_code=500, response={"value": "second"})
        assert entered.wait(5)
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
        release.set()
        journal.close()
    assert journal._journal_unavailable is True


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

        def executemany(self, sql: str, parameters: list[tuple[Any, ...]]):
            if sql.lstrip().upper().startswith("UPDATE REQUESTS SET STATE"):
                write_entered.set()
                assert release_write.wait(3)
            return self.connection.executemany(sql, parameters)

        def __getattr__(self, name: str) -> Any:
            return getattr(self.connection, name)

    def finish_third() -> None:
        journal.finish("request-3", True, response={"id": 3})
        third_returned.set()

    caller = threading.Thread(target=finish_third)
    monkeypatch.setattr(journal, "_connect", lambda: BlockedConnection(original_connect()))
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

        def executemany(self, sql: str, parameters: list[tuple[Any, ...]]):
            write_failed.set()
            raise sqlite3.OperationalError("simulated journal disk failure")

        def __getattr__(self, name: str) -> Any:
            return getattr(self.connection, name)

    monkeypatch.setattr(journal, "_connect", lambda: FailingConnection(original_connect()))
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
