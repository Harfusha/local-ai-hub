import json
import sqlite3
from contextlib import closing
from urllib import error, request

from tests.test_http_route_operation_acceptance import running_http_hub


def test_http_db_query_readonly_with_special_state_path(running_http_hub, tmp_path, monkeypatch):
    base_url, app = running_http_hub
    state = tmp_path / "state # 100%"
    state.mkdir()
    database = state / "cache.sqlite"
    with closing(sqlite3.connect(database)) as con:
        con.execute("CREATE TABLE fixture (value TEXT)")
        con.execute("INSERT INTO fixture VALUES ('original')")
        con.commit()
    monkeypatch.setitem(app.config["server"], "state_dir", str(state))
    monkeypatch.setattr(app.debug_traces, "enabled", True)

    def query(sql, db="cache"):
        req = request.Request(base_url + "/api/db/query", data=json.dumps({"db": db, "query": sql}).encode(),
                              headers={"Content-Type": "application/json"})
        try:
            response = request.urlopen(req, timeout=15)
        except error.HTTPError as exc:
            response = exc
        with response:
            return json.load(response)

    result = query("SELECT value FROM fixture")
    assert result["success"] is True and result["rows"] == [["original"]], result
    for sql in ("DELETE FROM fixture", "SELECT value FROM fixture; DELETE FROM fixture", "PRAGMA user_version=1"):
        assert query(sql)["success"] is False
    assert query("SELECT 1", "../cache.sqlite")["success"] is False
    with closing(sqlite3.connect(database)) as con:
        assert con.execute("SELECT value FROM fixture").fetchall() == [("original",)]
