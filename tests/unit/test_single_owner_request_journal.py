"""Request-id journal contracts without tenant partitions."""

from __future__ import annotations

import inspect
import sqlite3
import time
from contextlib import closing

import pytest

from local_ai_hub.resilience import RecoveryJournal, _IncompatibleRecoveryJournalSchema
from local_ai_hub import http_server


def test_request_journal_api_rejects_retired_partition_arguments() -> None:
    for method_name in ("begin", "lookup", "lookup_metadata", "wait_for", "finish"):
        signature = inspect.signature(getattr(RecoveryJournal, method_name))
        assert "tenant" not in signature.parameters
        assert "identity" not in signature.parameters
        with pytest.raises(TypeError):
            signature.bind_partial(object(), tenant=None, identity="")


def test_request_id_conflicts_on_action_or_payload_and_replays_completion(tmp_path) -> None:
    journal = RecoveryJournal(tmp_path)
    try:
        first = journal.begin("request-1", action="write", payload={"value": 1})
        assert first["claimed"] is True

        duplicate = journal.begin("request-1", action="write", payload={"value": 1})
        assert duplicate["claimed"] is False
        assert duplicate["state"] == "running"

        assert journal.begin("request-1", action="delete", payload={"value": 1})["state"] == "conflict"
        assert journal.begin("request-1", action="write", payload={"value": 2})["state"] == "conflict"

        journal.finish("request-1", True, status_code=200, response={"ok": True})
        journal.close()
        replay = journal.lookup(
            "request-1",
            action="write",
            payload_fingerprint=journal.fingerprint_payload({"value": 1}),
        )
        assert replay is not None
        assert replay["state"] == "done"
        assert replay["response"] == {"ok": True}
    finally:
        journal.close()


def test_request_journal_inventory_filters_pages_and_hides_retained_responses(tmp_path) -> None:
    journal = RecoveryJournal(tmp_path)
    try:
        journal.begin("request-1", action="write", payload={"private": "request body"})
        journal.finish("request-1", False, "bounded failure detail", status_code=500, response={"private": "result"})
        journal.begin("request-2", action="read", payload={"query": "status"})
        journal.finish("request-2", True, "", status_code=200, response={"ok": True})
        journal.close()
        with closing(journal._connect()) as con:
            con.execute("UPDATE requests SET created_at=?,updated_at=? WHERE request_id='request-1'", (time.time() - 3600, time.time() - 3600))
            con.execute("UPDATE requests SET created_at=?,updated_at=? WHERE request_id='request-2'", (time.time() - 1800, time.time() - 1800))
            con.commit()

        page = journal.inventory(limit=1, offset=0, sort="created_at", descending=False)
        next_page = journal.inventory(limit=1, offset=1, sort="created_at", descending=False)
        failed = journal.inventory(state="failed", action="write", since_seconds=86400)

        assert page["total"] == 2
        assert page["has_more"] is True
        assert page["next_offset"] == 1
        assert page["requests"][0]["request_id"] == "request-1"
        assert next_page["requests"][0]["request_id"] == "request-2"
        assert failed["total"] == 1
        assert failed["requests"][0]["status_code"] == 500
        assert failed["requests"][0]["detail"] == "bounded failure detail"
        assert "response" not in failed["requests"][0]
        assert "payload" not in failed["requests"][0]
    finally:
        journal.close()


@pytest.mark.parametrize("kwargs", [
    {"state": "conflict"},
    {"since_seconds": True},
    {"limit": 0},
    {"offset": -1},
    {"sort": []},
    {"descending": 1},
])
def test_request_journal_inventory_rejects_invalid_filters(tmp_path, kwargs) -> None:
    journal = RecoveryJournal(tmp_path)
    try:
        with pytest.raises((TypeError, ValueError)):
            journal.inventory(**kwargs)
    finally:
        journal.close()


def test_recovery_journal_http_payload_is_closed_and_bounded() -> None:
    valid = {
        "action": "inventory", "state": "failed", "journal_action": "write",
        "since_seconds": 86400, "limit": 50, "offset": 25,
        "sort": "updated_at", "descending": True,
    }
    http_server.Handler._validate_payload("/api/recovery-journal", valid)
    for invalid in (
        {**valid, "action": "status"},
        {**valid, "unexpected": "request body"},
        {**valid, "journal_action": "write" * 33},
        {**valid, "limit": True},
        {**valid, "sort": ["updated_at"]},
    ):
        with pytest.raises(http_server.RequestBodyError):
            http_server.Handler._validate_payload("/api/recovery-journal", invalid)


def test_legacy_request_schema_is_rejected_read_only(tmp_path) -> None:
    database = tmp_path / "recovery.sqlite3"
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute(
            "CREATE TABLE requests("
            "request_id TEXT PRIMARY KEY, tenant TEXT NOT NULL, identity TEXT NOT NULL DEFAULT '', "
            "action TEXT NOT NULL, payload_fingerprint TEXT NOT NULL DEFAULT '', state TEXT NOT NULL, "
            "created_at REAL NOT NULL, updated_at REAL NOT NULL, detail TEXT NOT NULL DEFAULT '', "
            "status_code INTEGER NOT NULL DEFAULT 0, response_json TEXT NOT NULL DEFAULT '')"
        )
        connection.execute(
            "INSERT INTO requests(request_id,tenant,identity,action,payload_fingerprint,state,created_at,updated_at) "
            "VALUES('request-1','retired','credential','write','fingerprint','running',1,1)"
        )

    journal = RecoveryJournal.__new__(RecoveryJournal)
    journal.path = database
    with pytest.raises(_IncompatibleRecoveryJournalSchema,
                       match="application updates do not migrate this journal, and the original database is preserved"):
        journal._verify_existing_schema()

    with closing(sqlite3.connect(database)) as connection, connection:
        row = connection.execute(
            "SELECT tenant,identity,state FROM requests WHERE request_id='request-1'"
        ).fetchone()
    assert row == ("retired", "credential", "running")
