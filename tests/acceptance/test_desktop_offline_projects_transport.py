import json
import socket
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from contextlib import closing

from tools.desktop import HubControl


def test_offline_registry_redacts_unrecognized_metadata(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from tools import desktop_offline_projects

    root = tmp_path / "project"
    root.mkdir()
    database = tmp_path / "registry.sqlite3"
    with closing(sqlite3.connect(database)) as con:
        con.execute("CREATE TABLE projects(root TEXT, status TEXT, phase TEXT, paused INTEGER, "
                    "retry_after REAL, next_check_at REAL, updated_at REAL, last_error TEXT, registered_at REAL DEFAULT 1)")
        con.execute("INSERT INTO projects(root,status,phase,paused,retry_after,next_check_at,updated_at,last_error) VALUES (?,?,?,?,?,?,?,?)",
                    (str(root.resolve()), "token=private", "command=private", 0,
                     "retry=private", float("inf"), "timestamp=private", "error=private"))
        con.commit()
    registry = SimpleNamespace(_read_connection=lambda **_kwargs: sqlite3.connect(database))
    config = {"security": {"allowed_roots": [str(root)]}}
    monkeypatch.setattr(desktop_offline_projects, "_offline_registry", lambda _control: (config, registry, None))
    result = desktop_offline_projects.offline_projects(object())
    assert result["success"] is True and len(result["projects"]) == 1
    project = result["projects"][0]
    assert project["recorded_status"] == project["recorded_phase"] == "unknown"
    assert project["retry_after"] is project["next_check_at"] is project["updated_at"] is None
    assert "private" not in json.dumps(result)


def test_offline_registry_rejects_invalid_registration_epochs(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from tools import desktop_offline_projects
    from local_ai_hub.registered_project_snapshot import registered_project_roots
    import time

    good, bad = tmp_path / "good", tmp_path / "bad"
    good.mkdir()
    bad.mkdir()
    database = tmp_path / "registry.sqlite3"
    with closing(sqlite3.connect(database)) as con:
        con.execute("CREATE TABLE projects(root TEXT PRIMARY KEY, status TEXT, phase TEXT, paused INTEGER, "
                    "retry_after REAL, next_check_at REAL, updated_at REAL, last_error TEXT, registered_at REAL)")
        con.executemany("INSERT INTO projects VALUES (?,?,?,?,?,?,?,?,?)", [
            (str(good.resolve()), "ready", "complete", 0, 0, 0, 123, None, 1),
            (str(bad.resolve()), "ready", "complete", 0, 0, 0, 123, None, None),
        ])
        con.commit()
    registry = SimpleNamespace(_read_connection=lambda **kwargs: sqlite3.connect(database))
    config = {}
    monkeypatch.setattr(desktop_offline_projects, "_offline_registry", lambda _control: (config, registry, None))
    live = registered_project_roots(registry, deadline=time.monotonic() + 3)
    offline = desktop_offline_projects.offline_projects(object())
    assert [row.root for row in live.rows] == [str(good.resolve())]
    assert [row["root"] for row in offline["projects"]] == [str(good.resolve())]
    assert live.invalid_count == offline["invalid_count"] == 1
    config["security"] = {"allowed_roots": [str(good.resolve())]}
    assert desktop_offline_projects.offline_projects(object())["invalid_count"] is None


def test_offline_registry_streams_batches_and_closes_on_early_exit():
    import time
    from types import SimpleNamespace

    from tools.desktop_offline_projects import _registered_rows

    events = []

    class Connection:
        def execute(self, query):
            assert "ORDER BY root" in query
            return self

        def fetchmany(self, size):
            events.append(("fetch", size))
            return [("first",), ("second",)]

        def close(self):
            events.append(("close",))

    registry = SimpleNamespace(_read_connection=lambda **kwargs: Connection())
    with closing(_registered_rows(registry, time.monotonic() + 3)) as rows:
        assert next(rows) == ("first",)
        assert events == [("fetch", 256)]
    assert events == [("fetch", 256), ("close",)]


def test_desktop_replaces_partial_inventory_after_real_listener_loss(tmp_path, monkeypatch):
    from local_ai_hub.client import HubClient

    root, state = tmp_path / "allowed", tmp_path / "state"
    root.mkdir()
    state.mkdir()
    database = state / "preprocess.sqlite3"
    with closing(sqlite3.connect(database)) as con:
        con.execute("CREATE TABLE projects(root TEXT PRIMARY KEY, status TEXT, phase TEXT, paused INTEGER, "
                    "retry_after REAL, next_check_at REAL, updated_at REAL, last_error TEXT, registered_at REAL DEFAULT 1)")
        con.execute("INSERT INTO projects(root,status,phase,paused,retry_after,next_check_at,updated_at,last_error) VALUES (?,?,?,?,?,?,?,?)",
                    (str(root.resolve()), "paused", "inventory", 1, 0, 0, 123, None))
        con.commit()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            if self.path.startswith("/api/preprocess/projects?"):
                body = {"success": True, "scope": "all_projects", "offset": 0,
                        "inventory_revision": "a" * 64, "total_projects": 101, "next_offset": 8,
                        "projects": [{"root": f"/live/{i}", "status": "queued"} for i in range(8)],
                        "status_counts": {"queued": 8}}
            else:
                body = {"success": True, "ready": True, "hub_online": True, "status": "ready"}
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    original_get = HubClient.get

    def stop_after_first_page(client, path, **options):
        result = original_get(client, path, **options)
        if path.startswith("/api/preprocess/projects?") and "offset=0" in path:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)
        return result

    monkeypatch.setattr(HubClient, "get", stop_after_first_page)
    monkeypatch.setattr(HubClient, "ensure_server", lambda *_a, **_kw: pytest.fail("unexpected Hub startup"))
    config = tmp_path / "config.toml"
    config.write_text(
        f"[local_ai_hub]\nconfig_schema_version=1\n[server]\nport={server.server_port}\n"
        f"state_dir={json.dumps(str(state))}\n[security]\nallowed_roots=[{json.dumps(str(root))}]\n",
        encoding="utf-8",
    )
    try:
        result = HubControl(config=str(config)).read("Projects")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
    assert result["snapshot_stale"] is True
    assert result["desktop_read_source"] == "local_registry_hub_unavailable"
    assert [row["root"] for row in result["projects"]] == [str(root.resolve())]


def test_desktop_projects_use_stale_authorized_registry_after_real_refusal(tmp_path, monkeypatch):
    from local_ai_hub.client import HubClient

    allowed = tmp_path / "allowed"
    denied = tmp_path / "denied"
    state = tmp_path / "state"
    for path in (allowed, denied, state):
        path.mkdir()
    database = state / "preprocess.sqlite3"
    with closing(sqlite3.connect(database)) as con:
        con.execute("CREATE TABLE projects(root TEXT PRIMARY KEY, status TEXT, phase TEXT, paused INTEGER, "
                    "retry_after REAL, next_check_at REAL, updated_at REAL, last_error TEXT, registered_at REAL DEFAULT 1)")
        con.executemany("INSERT INTO projects(root,status,phase,paused,retry_after,next_check_at,updated_at,last_error) VALUES (?,?,?,?,?,?,?,?)", [
            (str(allowed.resolve()), "paused", "inventory", 1, 0, 0, 123, "secret=private"),
            (str(denied.resolve()), "running", "index", 0, 0, 0, 123, None),
        ])
        con.commit()
    original = database.read_bytes()

    def forbidden_start(*_args, **_kwargs):
        raise AssertionError("A read must not start the Hub")

    monkeypatch.setattr(HubClient, "ensure_server", forbidden_start)
    # Reserve a port without listening, so no other process can acquire it.
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        config = tmp_path / "config.toml"
        config.write_text(
            '[local_ai_hub]\nconfig_schema_version = 1\n'
            f'[server]\nport = {reserved.getsockname()[1]}\nstate_dir = {json.dumps(str(state))}\n'
            f'[security]\nallowed_roots = [{json.dumps(str(allowed))}]\n',
            encoding="utf-8",
        )
        result = HubControl(config=str(config)).read("Projects")

    assert result["snapshot_stale"] is True
    assert result["desktop_read_source"] == "local_registry_hub_unavailable"
    assert result["excluded_count"] == 1
    assert len(result["projects"]) == 1
    project = result["projects"][0]
    assert project["root"] == str(allowed.resolve())
    assert project["paused"] is True and project["status"] == "unavailable"
    assert project["recorded_phase"] == "inventory"
    assert "private" not in json.dumps(result) and str(denied) not in json.dumps(result)
    assert database.read_bytes() == original


def test_desktop_projects_do_not_fall_back_after_live_authorization_denial(tmp_path, monkeypatch):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            requests.append(self.path)
            ready = self.path == "/ready"
            body = json.dumps({"success": ready, "ready": ready, "hub_online": ready,
                               "error": None if ready else "access denied",
                               "terminal": True, "retryable": False}).encode()
            self.send_response(200 if ready else 403)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def forbidden_fallback(*_args, **_kwargs):
        raise AssertionError("A live authorization denial must not use the local registry")

    monkeypatch.setattr("tools.desktop_offline_projects.offline_projects", forbidden_fallback)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        config = tmp_path / "config.toml"
        config.write_text(f"[local_ai_hub]\nconfig_schema_version = 1\n[server]\nport = {server.server_port}\n",
                          encoding="utf-8")
        with pytest.raises(RuntimeError):
            HubControl(config=str(config)).read("Projects")
        assert requests[0] == "/ready"
        assert any(path.startswith("/api/preprocess/projects?") for path in requests[1:])
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        assert not thread.is_alive()
