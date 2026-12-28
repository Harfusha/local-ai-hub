"""Exercise transport evidence on real loopback sockets without starting a Hub."""

import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from local_ai_hub.client import HubClient


def _client_at(port):
    client = HubClient(auto_start=False)
    client.base_url = f"http://127.0.0.1:{port}"
    client._http_port = port
    return client


def test_refused_connection_allows_independently_authorized_local_read(tmp_path):
    source = tmp_path / "source.txt"
    source.write_text("local evidence", encoding="utf-8")
    # Keep the port reserved without listening, preventing another service
    # from accepting the connection during this test.
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        client = _client_at(reserved.getsockname()[1])
        try:
            result = client.post("/api/repo/search", {"root": str(tmp_path), "query": "local"}, timeout=2)
        finally:
            client.close()
    assert result["request_not_sent"] is True
    assert result["terminal"] is True and result["retryable"] is False
    assert result["outcome_unknown"] is False
    # This read is independently authorized by the test's local scope.
    assert source.read_text(encoding="utf-8") == "local evidence"


def test_lost_response_does_not_authorize_replay():
    received = []

    class DropResponse(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.close_connection = True

        def log_message(self, *_args):
            pass

    with HTTPServer(("127.0.0.1", 0), DropResponse) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        client = _client_at(server.server_port)
        try:
            result = client.post("/api/command", {"command": "echo test"}, timeout=2)
        finally:
            client.close()
            server.shutdown()
            thread.join(timeout=3)
    assert len(received) == 1
    assert result.get("outcome_unknown") is True
    assert result.get("request_not_sent") is not True
    assert result.get("retryable") is False


def test_desktop_projects_real_refused_listener_uses_scoped_registry(tmp_path, monkeypatch):
    from contextlib import closing
    import sqlite3

    from tools.desktop import HubControl

    allowed = tmp_path / "allowed"
    denied = tmp_path / "denied"
    state = tmp_path / "state"
    for directory in (allowed, denied, state):
        directory.mkdir()
    with closing(sqlite3.connect(state / "preprocess.sqlite3")) as con:
        con.execute("CREATE TABLE projects(root TEXT PRIMARY KEY, status TEXT, phase TEXT, paused INTEGER, "
                    "retry_after REAL, next_check_at REAL, updated_at REAL, last_error TEXT, registered_at REAL NOT NULL)")
        con.executemany("INSERT INTO projects VALUES (?,?,?,?,?,?,?,?,?)", [
            (str(allowed.resolve()), "paused", "inventory", 1, 0, 0, 123, "waiting", 123),
            (str(denied.resolve()), "running", "index", 0, 0, 0, 123, "private", 123),
        ])
        con.commit()
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        client = _client_at(reserved.getsockname()[1])
        monkeypatch.setattr("local_ai_hub.config.load_config", lambda *a, **k: {
            "server": {"state_dir": str(state)}, "security": {"allowed_roots": [str(allowed)]},
        })
        control = HubControl()
        monkeypatch.setattr(control, "_client", lambda: client)
        result = control.read("Projects")
    assert result["snapshot_stale"] is True
    assert result["desktop_read_source"] == "local_registry_hub_unavailable"
    assert result["excluded_count"] == 1
    assert [row["root"] for row in result["projects"]] == [str(allowed.resolve())]
    assert result["projects"][0]["paused"] is True
    assert result["projects"][0]["status"] == "unavailable"
    assert result["projects"][0]["recorded_phase"] == "inventory"
