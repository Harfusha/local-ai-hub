import json
import sqlite3
from contextlib import closing

from local_ai_hub import diagnostics_export


def test_trace_redaction_respects_sqlite_variable_limit(tmp_path, monkeypatch):
    database = tmp_path / "debug_traces.sqlite3"
    with closing(sqlite3.connect(database)) as con, con:
        con.execute("CREATE TABLE traces(trace_id TEXT PRIMARY KEY, request_json TEXT)")
        con.execute("CREATE TABLE trace_events(trace_id TEXT, payload_json TEXT)")
        con.execute("CREATE TABLE trace_content_meta(trace_id TEXT, content_field TEXT)")
        con.execute("CREATE TABLE trace_content_chunks(trace_id TEXT, chunk_text TEXT)")
        for index in range(23):
            trace = f"private-{index}"
            payload = json.dumps({"laya_operation": {"action": "capture", "state": "private text"}})
            con.execute("INSERT INTO traces VALUES (?, ?)", (trace, payload))
            con.execute("INSERT INTO trace_events VALUES (?, ?)", (trace, payload))
            con.execute("INSERT INTO trace_content_meta VALUES (?, ?)", (trace, "request"))
            con.execute("INSERT INTO trace_content_chunks VALUES (?, ?)", (trace, "private text"))
        con.execute("INSERT INTO traces VALUES ('public', '{}')")

    connect = diagnostics_export.connect_sqlite

    def limited(*args, **kwargs):
        con = connect(*args, **kwargs)
        con.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 8)
        return con

    monkeypatch.setattr(diagnostics_export, "connect_sqlite", limited)
    removed = diagnostics_export._sanitize_laya_snapshot(
        database, redact_candidates=False, redact_traces=True
    )
    assert removed["trace_records"] == 23
    with closing(sqlite3.connect(database)) as con:
        assert con.execute("SELECT trace_id FROM traces").fetchall() == [("public",)]
        for table in ("trace_events", "trace_content_meta", "trace_content_chunks"):
            assert con.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
    assert b"private text" not in database.read_bytes()
