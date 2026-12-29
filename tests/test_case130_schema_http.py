"""CASE130 positive SQLite branches through the production loopback HTTP handlers."""

import json
import sqlite3
import threading
from contextlib import closing
from http.client import HTTPConnection

from local_ai_hub import http_server
from local_ai_hub.app import LocalAIApp


def test_case130_schema_and_indexed_select_plan_over_http(tmp_path, monkeypatch):
    root = tmp_path / "disposable"
    root.mkdir()
    database = root / "schema-fixture.sqlite3"
    with closing(sqlite3.connect(database)) as db:
        db.executescript("""
            CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT NOT NULL);
            CREATE UNIQUE INDEX idx_users_email ON users(email);
            CREATE TABLE orders (
                id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id),
                total INTEGER NOT NULL
            );
            CREATE INDEX idx_orders_user ON orders(user_id);
        """)
    before = database.read_bytes()
    config = tmp_path / "hub.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n'
        '[server]\nbind = "127.0.0.1"\nauto_start_ollama = false\n'
        f'state_dir = {json.dumps(str(tmp_path / "state"))}\n'
        f'[security]\nallowed_roots = {json.dumps([str(root)])}\n'
        '[hardware]\nprofile = "cpu"\n[setup]\ninstall_optional_tools = false\n'
        '[models]\nallow_hf_downloads = false\n'
        '[ollama]\nenabled = false\n[llama_cpp]\nenabled = false\n'
        '[background_gpu]\nenabled = false\n[prewarm]\nenabled = false\n'
        '[code_intelligence]\nenabled = false\n[preprocessing]\nenabled = false\n'
        '[laya]\nenabled = false\n',
        encoding="utf-8",
    )
    with closing(LocalAIApp(str(config))) as app, http_server.LocalAIHTTPServer(
        ("127.0.0.1", 0), http_server.Handler,
    ) as server:
        monkeypatch.setattr(http_server, "APP", app)

        def post(action, **fields):
            # MCP's path argument is named db_path on the HTTP wire.
            payload = {"root": str(root), "db_path": database.name, **fields}
            with closing(HTTPConnection("127.0.0.1", server.server_port, timeout=10)) as client:
                client.request("POST", f"/api/repo/{action}", json.dumps(payload),
                               {"Content-Type": "application/json", "Connection": "close"})
                with client.getresponse() as response:
                    body = json.loads(response.read())
                    assert response.status == 200 and body["success"] is True, body
                    assert body["db_path"] == database.name
                    assert not body.get("truncated") and body.get("complete", True) is True
                    return body

        query = "SELECT * FROM orders WHERE user_id = 7"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            schema = post("schema_inspect")
            plan = post("explain_query", query=query)
        finally:
            server.shutdown()
            thread.join(timeout=5)

    assert database.read_bytes() == before
    assert schema["table_count"] == 2
    primary = {"name": "id", "type": "INTEGER", "notnull": False, "pk": True}
    assert schema["tables"] == {
        "users": {
            "columns": [primary, {"name": "email", "type": "TEXT", "notnull": True, "pk": False}],
            "indexes": ["idx_users_email"],
            "foreign_keys": [],
        },
        "orders": {
            "columns": [
                primary,
                {"name": "user_id", "type": "INTEGER", "notnull": True, "pk": False},
                {"name": "total", "type": "INTEGER", "notnull": True, "pk": False},
            ],
            "indexes": ["idx_orders_user"],
            "foreign_keys": [{"from_col": "user_id", "to_table": "users", "to_col": "id"}],
        },
    }
    assert plan["query"] == query
    assert plan["uses_index"] is True
    assert plan["has_full_table_scan"] is False
    assert [step["detail"] for step in plan["plan"]] == ["SEARCH orders USING INDEX idx_orders_user (user_id=?)"]
