import http.client
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from local_ai_hub.operational_mode import set_operational_mode
from tests.test_http_route_operation_acceptance import running_http_hub


def test_restricted_database_query_is_read_only(running_http_hub):
    base_url, app = running_http_hub
    state_dir = Path(app.async_jobs.path).parent
    database = Path(app.config["server"]["state_dir"]) / "cache.sqlite"
    with closing(sqlite3.connect(database)) as con, con:
        con.execute("CREATE TABLE lah_test_fixture(value INTEGER)")
        con.execute("INSERT INTO lah_test_fixture VALUES (7)")
    address = urlsplit(base_url)

    def post(path, payload):
        connection = http.client.HTTPConnection(address.hostname, address.port, timeout=15)
        try:
            connection.request("POST", path, body=json.dumps(payload),
                               headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            return response.status, json.load(response)
        finally:
            connection.close()

    def query(sql):
        return post("/api/db/query", {"db": "cache", "query": sql})

    _, disabled = query("SELECT value FROM lah_test_fixture")
    assert disabled["error_code"] == "detailed_diagnostics_disabled"
    status, enabled = post("/api/config/update", {"settings": {"telemetry.mode": "full"}})
    assert status == 200 and enabled["success"], enabled
    for mode in ("gaming", "preprocessing"):
        set_operational_mode(state_dir, mode)
        status, result = query("SELECT value FROM lah_test_fixture")
        assert status == 200 and result["rows"] == [[7]], result
        _, rejected = query("DELETE FROM lah_test_fixture")
        assert rejected["success"] is False
        _, rejected = query("SELECT 1; DELETE FROM lah_test_fixture")
        assert rejected["success"] is False
        _, result = query("SELECT value FROM lah_test_fixture")
        assert result["rows"] == [[7]]
