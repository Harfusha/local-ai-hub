from __future__ import annotations

import json
import sqlite3
import sys
import threading
import types
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from pathlib import Path

import pytest

from local_ai_hub import http_server
from local_ai_hub.agent_identity import AgentScope
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_memory import MemoryKind, MemoryRecord, MemoryStore
from local_ai_hub.app import LocalAIApp


def test_repository_memory_listing_maps_invalid_canonical_inventory_to_client_error(monkeypatch, tmp_path):
    from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError

    root = str(tmp_path.resolve())
    monkeypatch.setattr(http_server, "APP", types.SimpleNamespace(
        agent_memory=types.SimpleNamespace(state_store=types.SimpleNamespace(enabled=True)),
        config={"security": {"allowed_roots": [root]}},
    ))
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args: None)
    monkeypatch.setattr(http_server, "detailed_diagnostics_enabled", lambda *_args, **_kwargs: True)

    def invalid_inventory(*_args, **_kwargs):
        raise RepoPlanValidationError("incomplete canonical inventory")

    monkeypatch.setattr("local_ai_hub.http_post_memory._canonical_project_memory", invalid_inventory)
    handler = object.__new__(http_server.Handler)
    handler.path = f"/api/agent-state/memory?scope=repository&root={root}"
    handler.headers = {}
    handler._reject_identity_fields = lambda *_args: True
    handler._require_authorized = lambda: True
    handler._begin_trace = lambda *_args: None
    handler._memory_project_identity = lambda _root: (root, "repo-test")
    handler._bound_memory_scope_id = lambda _scope, scope_id, _task: scope_id
    handler._bind_memory_query = lambda _query: True
    responses = []
    handler._send = lambda status, payload, **_kwargs: responses.append((status, payload))

    handler.do_GET()

    assert len(responses) == 1
    status, payload = responses[0]
    assert status == 400
    assert payload["error"] == "incomplete canonical inventory"
    assert payload["terminal"] is True and payload["retryable"] is False


def test_http_memory_get_uses_scoped_git_authority(monkeypatch, tmp_path):
    root = str(tmp_path.resolve())
    store = MemoryStore(AgentStateStore(tmp_path / "agent-state.sqlite3"))
    provenance = {"root": root, "repository_id": "repo-test"}
    unpublished_fact = MemoryRecord.create(
        kind=MemoryKind.FACT, scope=AgentScope.TASK, scope_id="task-one",
        key="shared", value="unpublished", provenance=provenance,
    )
    store._save_record(unpublished_fact)
    finding = store.record(MemoryRecord.create(
        kind=MemoryKind.FINDING, scope=AgentScope.TASK, scope_id="task-one",
        key="shared", value="current finding", provenance=provenance,
    ), actor="user")
    store.record(MemoryRecord.create(
        kind=MemoryKind.FINDING, scope=AgentScope.SESSION, scope_id="session-one",
        key="shared", value="session finding",
    ), actor="user")
    canonical = {"record_id": "mem-task-policy", "value": "published"}

    def canonical_memory(_root, *, scope, record_id="", **_filters):
        if scope == "repository":
            return [{"record_id": "mem-repo-policy", "value": "project defaults"}]
        assert scope == "task"
        return [canonical] if not record_id or record_id == canonical["record_id"] else []

    monkeypatch.setattr("local_ai_hub.http_post_memory._canonical_project_memory", canonical_memory)
    monkeypatch.setattr(store, "_canonical_project_memory", lambda **_filters: [])
    monkeypatch.setattr(http_server, "APP", types.SimpleNamespace(agent_memory=store, config={}))
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args: None)
    handler = object.__new__(http_server.Handler)
    handler.headers = {}
    handler._require_authorized = lambda: True
    handler._begin_trace = lambda *_args: None
    handler._memory_project_identity = lambda requested: (root, "repo-test") if requested else ("", "")
    handler._bind_memory_query = lambda _query: True
    responses = []
    handler._send = lambda status, payload: responses.append((status, payload))

    def get(**filters):
        handler.path = "/api/agent-state/memory?" + urllib.parse.urlencode(filters)
        handler.do_GET()
        return responses.pop()

    identity = {"root": root, "scope": "task", "task_id": "task-one"}
    status, payload = get(**identity, key="shared")
    assert status == 200
    assert [row["record_id"] for row in payload["records"]] == [canonical["record_id"], finding.record_id]
    assert get(**identity, record_id=canonical["record_id"]) == (200, {"success": True, "record": canonical})
    assert get(**identity, record_id=unpublished_fact.record_id)[0] == 404
    assert get(key="shared") == (200, {"success": True, "records": []})


def test_http_repository_memory_is_git_owned_and_global_identity_stays_scoped(tmp_path, monkeypatch):
    state_dir = tmp_path / "state"
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    state_dir.mkdir()
    repo_a.mkdir()
    repo_b.mkdir()
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n\n'
        f'[server]\nbind = "127.0.0.1"\nport = 39131\nstate_dir = "{state_dir.as_posix()}"\n\n'
        "[agent_state]\nenabled = true\n",
        encoding="utf-8",
    )
    app = LocalAIApp(str(config_path))
    project_config = types.ModuleType("local_ai_hub.project_config")

    def resolve_project_context(root, configured_dir):
        resolved_root = Path(root).expanduser().resolve(strict=True)
        return types.SimpleNamespace(root=resolved_root, coordination_id=resolved_root.name)

    project_config.resolve_project_context = resolve_project_context
    monkeypatch.setitem(sys.modules, "local_ai_hub.project_config", project_config)
    global_record = MemoryRecord.create(
        kind=MemoryKind.FACT,
        scope=AgentScope.GLOBAL,
        key="global-http-owner-scope",
        value="shared global value",
        provenance={"root": str(repo_a), "repository_id": "repo-a"},
    )
    app.agent_memory.record(global_record, actor="user")
    session_record = MemoryRecord.create(
        kind=MemoryKind.FACT,
        scope=AgentScope.SESSION,
        scope_id="session-codex",
        key="session-http-private",
        value="private session value",
        provenance={},
    )
    app.agent_memory.record(session_record, actor="user")
    owned_global_record = MemoryRecord.create(
        kind=MemoryKind.FACT,
        scope=AgentScope.GLOBAL,
        key="repository-provenance-global-http",
        value="private global value",
        provenance={"root": str(repo_a), "repository_id": "repo-a"},
    )
    app.agent_memory.record(owned_global_record, actor="user")
    authenticated_global_record = MemoryRecord.create(
        kind=MemoryKind.FACT,
        scope=AgentScope.GLOBAL,
        key="authenticated-global-http-delete",
        value="repository-provenance global value",
        provenance={"root": str(repo_a), "repository_id": "repo-a"},
    )
    app.agent_memory.record(authenticated_global_record, actor="user")

    previous_app = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def post(payload):
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/memory",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Connection": "close",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, json.loads(exc.read().decode("utf-8"))

    try:
        with closing(sqlite3.connect(app.agent_memory.state_store.db_path)) as connection:
            before_invalid_record = connection.execute(
                "SELECT COUNT(*) FROM agent_memory_records"
            ).fetchone()[0]
        for malformed_record in (
            {"action": "record", "root": str(repo_a)},
            {"action": "record", "scope": "repository", "key": "missing-root", "value": "x"},
            {"action": "record", "root": str(repo_a), "scope": "repository", "query": "legacy-key", "value": "x"},
        ):
            status, invalid_record = post(malformed_record)
            assert status == 400
            assert invalid_record["success"] is False
        with closing(sqlite3.connect(app.agent_memory.state_store.db_path)) as connection:
            after_invalid_record = connection.execute(
                "SELECT COUNT(*) FROM agent_memory_records"
            ).fetchone()[0]
        assert after_invalid_record == before_invalid_record

        status, rejected_repository_write = post({
            "action": "record",
            "root": str(repo_a),
            "scope": "repository",
            "key": "prompt-101-session-provenance",
            "value": "writer-session-bound",
            "session_id": "session-prompt-101",
        })
        assert status == 409
        assert rejected_repository_write["terminal"] is True
        assert rejected_repository_write["retryable"] is False
        with closing(sqlite3.connect(app.agent_memory.state_store.db_path)) as connection:
            assert connection.execute(
                "SELECT COUNT(*) FROM agent_memory_records"
            ).fetchone()[0] == before_invalid_record

        global_payload = {
            "action": "get",
            "record_id": global_record.record_id,
            "scope": "global",
            "root": str(repo_a),
            "repository_id": "repo-a",
        }
        status, found = post(global_payload)
        assert status == 200
        assert found["record"]["record_id"] == global_record.record_id

        wrong_root = {**global_payload, "root": str(repo_b)}
        status, denied_root = post(wrong_root)
        assert status == 404
        assert denied_root["success"] is False

        session_payload = {
            "action": "get",
            "record_id": session_record.record_id,
            "scope": "session",
            "session_id": "session-codex",
        }
        status, found_session = post(session_payload)
        assert status == 200
        assert found_session["record"]["record_id"] == session_record.record_id

        owned_global_payload = {
            "record_id": owned_global_record.record_id,
            "scope": "global",
            "root": str(repo_a),
            "repository_id": "repo-a",
        }
        status, found_owned_global = post({**owned_global_payload, "action": "get"})
        assert status == 200
        assert found_owned_global["record"]["record_id"] == owned_global_record.record_id

        authenticated_delete = {
            "action": "delete",
            "record_id": authenticated_global_record.record_id,
            "scope": "global",
            "root": str(repo_a),
            "repository_id": "repo-a",
        }
        status, deleted_authenticated_global = post(authenticated_delete)
        assert status == 200
        assert deleted_authenticated_global["deleted"] is True

        delete_payload = {
            "action": "delete",
            "record_id": global_record.record_id,
            "scope": "global",
            "root": str(repo_a),
            "repository_id": "repo-a",
        }
        status, denied_delete = post({**delete_payload, "root": str(repo_b)})
        assert status == 404
        assert denied_delete["success"] is False
        with closing(sqlite3.connect(app.agent_memory.state_store.db_path)) as con:
            row = con.execute(
                "SELECT 1 FROM agent_memory_records WHERE record_id = ?",
                (global_record.record_id,),
            ).fetchone()
        assert row is not None

        original_delete = app.agent_memory.delete
        rewritten = False

        def reassign_identity_before_delete(*args, **kwargs):
            nonlocal rewritten
            if not rewritten and args[0] == global_record.record_id and kwargs.get("root") == str(repo_a):
                reassigned_provenance = dict(global_record.provenance)
                reassigned_provenance.update({"root": str(repo_b), "repository_id": "repo-b"})
                with closing(sqlite3.connect(app.agent_memory.state_store.db_path)) as con:
                    con.execute(
                        "UPDATE agent_memory_records SET provenance = ? WHERE record_id = ?",
                        (json.dumps(reassigned_provenance), global_record.record_id),
                    )
                    con.commit()
                rewritten = True
            return original_delete(*args, **kwargs)

        monkeypatch.setattr(app.agent_memory, "delete", reassign_identity_before_delete)
        status, stale_identity_delete = post(delete_payload)
        assert rewritten is True
        assert status == 404
        assert stale_identity_delete["success"] is False
        monkeypatch.setattr(app.agent_memory, "delete", original_delete)
        assert app.agent_memory.get(
            global_record.record_id,
            scope=AgentScope.GLOBAL,
            root=str(repo_b),
            repository_id="repo-b",
        ) is not None
        with closing(sqlite3.connect(app.agent_memory.state_store.db_path)) as con:
            con.execute(
                "UPDATE agent_memory_records SET provenance = ? WHERE record_id = ?",
                (json.dumps(global_record.provenance), global_record.record_id),
            )
            con.commit()

        status, deleted = post(delete_payload)
        assert status == 200
        assert deleted["deleted"] is True
        assert app.agent_memory.get(global_record.record_id) is None
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        http_server.APP = previous_app
        app.close()


def test_http_memory_rejects_retired_tenant_field(tmp_path, monkeypatch):
    state_dir = tmp_path / "state"
    repo = tmp_path / "repo"
    state_dir.mkdir()
    repo.mkdir()
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n\n'
        f'[server]\nbind = "127.0.0.1"\nport = 39132\nstate_dir = "{state_dir.as_posix()}"\n\n'
        "[agent_state]\nenabled = true\n",
        encoding="utf-8",
    )
    app = LocalAIApp(str(config_path))
    previous_app = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/agent-state/memory",
            data=json.dumps({"action": "find", "tenant": None}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Connection": "close"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request)
        with error.value:
            assert error.value.code in {400, 422}
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
        http_server.APP = previous_app
        app.close()
