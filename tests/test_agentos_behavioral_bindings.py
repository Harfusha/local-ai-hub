"""Domain assertions for isolated Agent OS planner and coordination operations."""
import asyncio
import json
from urllib.parse import urlsplit

import pytest

from local_ai_hub import mcp_server
from local_ai_hub.client import HubClient
from local_ai_hub.operational_mode import OperationalModeSnapshot
from tests.test_agent_os_surface_behavior import _request
from tests.test_http_route_operation_acceptance import running_http_hub
from tests.test_mcp_explicit_task_fencing import active_mcp as active_mcp, live_task_api as live_task_api


def test_http_git_coordination_on_isolated_repository(running_http_hub, tmp_path):
    import subprocess

    base, _app = running_http_hub

    def git(*args):
        return subprocess.run(
            ["git", "-C", str(tmp_path), "-c", "user.name=Fixture",
             "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false",
             "-c", "core.hooksPath=" + str(tmp_path / "no-hooks"), *args],
            check=True, capture_output=True, text=True, timeout=15,
        ).stdout.strip()

    git("init", "--quiet")
    target = tmp_path / "tracked.txt"
    target.write_text("first", encoding="utf-8")
    git("add", "tracked.txt")
    git("commit", "--quiet", "-m", "first")
    first = git("rev-parse", "HEAD")
    target.write_text("second", encoding="utf-8")
    git("add", "tracked.txt")
    git("commit", "--quiet", "-m", "second")
    head = git("rev-parse", "HEAD")
    root = {"root": str(tmp_path)}
    trees = _request(base, "/api/coord/worktrees", data=root)
    assert trees["success"] and trees["count"] == 1
    assert trees["worktrees"][0]["head"] == head
    merged = _request(base, "/api/coord/simulate_merge",
                      data={**root, "source_branch": first, "target_branch": head})
    assert merged["success"] and merged["mergeable"], merged
    pruned = _request(base, "/api/coord/worktree_prune", data=root)
    assert pruned["success"], pruned
    assert git("rev-parse", "HEAD") == head
    assert git("diff", "--cached", "--name-only") == ""
    assert target.read_text(encoding="utf-8") == "second"


def test_http_browser_capture_loopback(running_http_hub, tmp_path, monkeypatch):
    import functools
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
    import threading

    base, app = running_http_hub
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text("<html><title>Fixture</title><body>Local capture</body></html>", encoding="utf-8")
    handler = functools.partial(SimpleHTTPRequestHandler, directory=str(site))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/"
        from local_ai_hub import http_server

        client = HubClient(auto_start=False)
        parsed = urlsplit(base)
        client._http_host, client._http_port = parsed.hostname, parsed.port
        client.base_url = base
        monkeypatch.setattr(mcp_server, "CLIENT", client)
        monkeypatch.setattr(mcp_server, "CFG", app.config)
        monkeypatch.setattr(mcp_server.FEATURES, "task_tool_available", True)
        monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _: OperationalModeSnapshot("active", 1, None))
        monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_: None)
        paths = []
        original_post = http_server.Handler.do_POST

        def observe_post(handler):
            paths.append(handler.path)
            return original_post(handler)

        monkeypatch.setattr(http_server.Handler, "do_POST", observe_post)
        response = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {"action": "browser", "url": url}))
        contents = response[0] if isinstance(response, tuple) else response
        result = json.loads(next(item.text for item in contents if item.type == "text"))
        assert "/api/task/browser" in paths
        assert result["success"], result
        assert "Local capture" in result["dom_snapshot"]
        assert result["title"] == "Fixture"
        assert app.artifacts.kind(result["screenshot_artifact_id"]) is not None
        assert app.artifacts.kind(result["raw_dom_artifact_id"]) is not None
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_http_purge_browser_capture_preserves_shared_artifacts(running_http_hub):
    from local_ai_hub.browser_bridge import capture_to_artifacts
    from tests.test_browser_artifact_atomicity import _config, _payload

    base, app = running_http_hub
    first = capture_to_artifacts(_payload(), artifacts=app.artifacts, config=_config())
    second = capture_to_artifacts(_payload(), artifacts=app.artifacts, config=_config())
    assert first["success"] and second["success"]
    from local_ai_hub.browser_bridge import issue_capture_capability
    from tests.test_browser_bridge import config

    origin = "chrome-extension://fixture"
    capability = issue_capture_capability(config(), origin=origin, tab_id=7, window_id=3)
    result = _request(base, "/api/browser/capture/purge", data={
        "bundle_artifact_id": first["bundle_artifact_id"], "capability": capability,
        "origin": origin, "tab_id": 7, "window_id": 3,
    })
    assert result["success"] and result["retained_shared_count"] > 0
    assert app.artifacts.kind(first["bundle_artifact_id"]) is None
    assert app.artifacts.kind(second["bundle_artifact_id"]) == "frontend-review-bundle"


@pytest.fixture
def coord_call(running_http_hub, monkeypatch, tmp_path):
    base, _ = running_http_hub
    client = HubClient(auto_start=False)
    parsed = urlsplit(base)
    client._http_host, client._http_port = parsed.hostname, parsed.port
    client.base_url = base
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server.FEATURES, "agent_os", True)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _: OperationalModeSnapshot("active", 1, None))
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_: None)

    def call(action, **arguments):
        response = asyncio.run(mcp_server.mcp.call_tool(
            "local_ai_coord", {"action": action, "root": str(tmp_path), **arguments}
        ))
        contents = response[0] if isinstance(response, tuple) else response
        return json.loads(next(item.text for item in contents if item.type == "text"))

    return call


@pytest.mark.parametrize("live_task_api", [True], indirect=True)
def test_mcp_learning_candidate_lifecycle(live_task_api, monkeypatch):
    from tests.test_agent_learning import valid_candidate

    app, _client, _root = live_task_api
    monkeypatch.setattr(mcp_server, "CFG", app.config)
    posts = []
    original_post = mcp_server.CLIENT.post

    def record_post(path, *args, **kwargs):
        posts.append(path)
        return original_post(path, *args, **kwargs)

    monkeypatch.setattr(mcp_server.CLIENT, "post", record_post)

    def call(action, **arguments):
        raw = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {"action": action, **arguments}))
        if isinstance(raw, tuple) and isinstance(raw[1], dict):
            return raw[1]
        contents = raw[0] if isinstance(raw, tuple) else raw
        return json.loads(next(item.text for item in contents if item.type == "text"))

    created = call("candidate_create", candidate_data=valid_candidate().to_dict())
    assert created["success"] is True, created
    candidate_id = created["candidate"]["candidate_id"]
    skipped = call("candidate_advance", candidate=candidate_id, candidate_status="approved")
    assert skipped["success"] is False, skipped
    for status in ("replay_passed", "shadow_passed", "canary_passed", "approved"):
        result = call("candidate_advance", candidate=candidate_id, candidate_status=status)
        assert result["success"] is True, result
        assert result["candidate"]["status"] == status
    denied = call("candidate_promote", candidate=candidate_id, approval_receipt={"action": "promote"})
    assert denied["success"] is False, denied
    assert app.agent_learning.get(candidate_id).status.value == "approved"
    assert "/api/agent-state/learning" in posts, posts


def test_mcp_session_memory_lifecycle(coord_call):
    common = {"scope": "session", "session_id": "fixture-memory-session"}
    recorded = coord_call("memory_record", **common, kind="fact", key="fixture-memory-key", value="fixture value")
    assert recorded["success"] is True, recorded
    record_id = recorded["record"]["record_id"]
    loaded = coord_call("memory_get", **common, record_id=record_id)
    assert loaded["success"] is True and loaded["record"]["value"] == "fixture value", loaded
    found = coord_call("memory_find", **common, query="fixture-memory-key")
    assert found["success"] is True and any(item["record_id"] == record_id for item in found["records"]), found
    other = coord_call("memory_get", scope="session", session_id="other-session", record_id=record_id)
    assert not other.get("record"), other
    denied = coord_call("memory_promote", **common, record_id=record_id, target_scope="global")
    assert denied["success"] is False, denied
    deleted = coord_call("memory_delete", **common, record_id=record_id)
    assert deleted["success"] is True, deleted
    after = coord_call("memory_get", **common, record_id=record_id)
    assert after.get("record") is None or after["record"].get("status") == "deleted", after


def test_mcp_blackboard_lifecycle(live_task_api):
    from local_ai_hub.agent_identity import ScopeContext
    from tests.agent_fixture_support import task_contract
    from tests.test_mcp_explicit_task_fencing import _call

    app, _client, root = live_task_api
    task_id = "fixture-board"
    app.agent_tasks.create(
        task_contract("Verify blackboard"),
        ScopeContext(session_id="fixture-session", task_id=task_id),
        task_id=task_id, actor="agent", repo_root=str(root),
    )

    def coord_call(action, **arguments):
        return _call({"action": action, "root": str(root), **arguments})

    board = {"board_id": task_id, "task_id": task_id}
    saved = coord_call("blackboard_update", **board, section="architecture", content="event-driven", author="fixture")
    assert saved["success"] is True, saved
    loaded = coord_call("blackboard_get", **board, section="architecture")
    assert loaded["success"] is True and loaded["section"]["content"] == "event-driven", loaded
    remote = {"notes": {"content": "reviewed", "author": "peer", "clock": {"peer": 1},
                        "timestamp": 200.0, "version": 1}}
    merged = coord_call("blackboard_merge", **board, remote_sections=remote)
    assert merged["success"] is True, merged
    loaded = coord_call("blackboard_get", **board)
    assert loaded["sections"]["notes"]["content"] == "reviewed", loaded
    deleted = coord_call("blackboard_delete", **board, section="architecture")
    assert deleted["success"] is True, deleted
    loaded = coord_call("blackboard_get", **board)
    assert "architecture" not in loaded["sections"] and "notes" in loaded["sections"], loaded


def test_mcp_incident_preview_and_record(live_task_api):
    from tests.test_mcp_explicit_task_fencing import _call

    app, _client, root = live_task_api
    record = {
        "operation_class": "ValueError",
        "message": "fixture missing field",
        "root_cause": "required field omitted",
        "verified_fix": "validate required field before dispatch",
    }

    def call(action, **arguments):
        return _call({"action": action, "root": str(root), **arguments})

    import hashlib

    preview = call("negative_knowledge_preview", record={
        "operation_class": "tool", "error_class": "ValueError",
        "signature_hash": hashlib.sha256(b"fixture missing field").hexdigest(),
        "redacted_message": record["message"], "root_cause": record["root_cause"],
        "verified_fix": record["verified_fix"], "resolved": True,
    })
    assert preview["success"] is True, preview.get("error", preview)
    recorded = call("negative_knowledge_record", record=record)
    assert recorded["success"] is True, recorded
    found = call("negative_knowledge_find", query="fixture missing field", limit=10)
    assert found["success"] is True, found
    incident = next(item for item in found["incidents"] if "fixture missing field" in str(item))
    fingerprint = {key: incident[key] for key in ("error_class", "operation_class", "signature_hash")}
    decision = call("incident_decision", fingerprint=fingerprint, state_revision="fixture-revision")
    assert decision["success"] is True, decision
    assert decision["decision"]["action"] == "apply_verified_fix", decision


def test_mcp_pubsub_cursor_roundtrip(live_task_api):
    from tests.test_mcp_explicit_task_fencing import _call

    _app, _client, root = live_task_api

    def call(action, **arguments):
        return _call({"action": action, "root": str(root), **arguments})

    first = call("pubsub_publish", topic="fixture-events", message={"stage": "first"}, publisher="fixture")
    second = call("pubsub_publish", topic="fixture-events", message={"stage": "second"}, publisher="fixture")
    assert first["success"] and second["success"], (first, second)
    assert second["cursor"] > first["cursor"], (first, second)
    page = call("pubsub_poll", topic="fixture-events", after_seq=first["cursor"], limit=1)
    assert page["success"] and len(page["messages"]) == 1, page
    assert page["messages"][0]["payload"] == {"stage": "second"}, page
    assert page["messages"][0]["sender"] == "fixture", page
    empty = call("pubsub_poll", topic="fixture-events", after_seq=second["cursor"], limit=1)
    assert empty["success"] and empty["messages"] == [], empty
    other = call("pubsub_poll", topic="other-fixture", after_seq=0, limit=1)
    assert other["success"] and other["messages"] == [], other


def test_mcp_session_question_lifecycle(live_task_api):
    from tests.test_mcp_explicit_task_fencing import _call

    _app, _client, root = live_task_api

    def call(action, **arguments):
        return _call({"action": action, "root": str(root), **arguments})

    asked = call("ask", session_id="fixture-session", question="Which fixture option?")
    assert asked["success"] is True, asked
    question_id = asked["question"]["question_id"]
    loaded = call("ask", session_id="fixture-session", question_id=question_id)
    assert loaded["success"] and loaded["question"]["status"] == "pending", loaded
    other = call("ask", session_id="other-session", question_id=question_id)
    assert not other.get("question"), other
    answered = call("answer", question_id=question_id, answer="Use option A")
    assert answered["success"] is True, answered
    loaded = call("ask", session_id="fixture-session", question_id=question_id)
    assert loaded["question"]["status"] == "answered" and loaded["question"]["answer"] == "Use option A", loaded


def test_mcp_task_question_lifecycle(live_task_api):
    from local_ai_hub.agent_identity import ScopeContext
    from tests.agent_fixture_support import task_contract
    from tests.test_mcp_explicit_task_fencing import _call

    app, _client, root = live_task_api
    task_id = "fixture-question-task"
    app.agent_tasks.create(
        task_contract("Verify task question"),
        ScopeContext(session_id="fixture-session", task_id=task_id),
        task_id=task_id, actor="agent", repo_root=str(root),
    )

    def call(action, **arguments):
        return _call({"action": action, "root": str(root), "task_id": task_id, **arguments})

    asked = call("ask", question="Which task option?")
    assert asked["success"], asked
    question_id = asked["question"]["question_id"]
    answered = call("answer", question_id=question_id, answer="Task option A")
    assert answered["success"], answered
    loaded = call("ask", question_id=question_id)
    assert loaded["question"]["status"] == "answered", loaded
    assert loaded["question"]["answer"] == "Task option A", loaded


def test_mcp_semaphore_ownership_roundtrip(live_task_api):
    from tests.test_mcp_explicit_task_fencing import _call

    _app, _client, root = live_task_api

    def call(action, **arguments):
        return _call({"action": action, "root": str(root), **arguments})

    name = "fixture-capacity"
    acquired = call("semaphore_acquire", name=name, owner="first", capacity=1, timeout=0, ttl_seconds=60)
    assert acquired["success"] and acquired["acquired"], acquired
    lease_id = acquired["lease_id"]
    try:
        conflict = call("semaphore_acquire", name=name, owner="second", capacity=1, timeout=0)
        assert conflict["success"] and not conflict["acquired"], conflict
        wrong = call("semaphore_release", name=name, lease_id=lease_id, owner="second")
        assert not wrong["released"], wrong
        status = call("semaphore_status", name=name)
        assert status["semaphore"]["active_count"] == 1, status
        assert status["semaphore"]["active_holders"][0]["owner"] == "first", status
    finally:
        released = call("semaphore_release", name=name, lease_id=lease_id, owner="first")
        assert released["released"], released
    second = call("semaphore_acquire", name=name, owner="second", capacity=1, timeout=0)
    assert second["acquired"], second
    released = call("semaphore_release", name=name, lease_id=second["lease_id"], owner="second")
    assert released["released"], released


def test_mcp_wait_for_event_filters_and_times_out(live_task_api, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from local_ai_hub.agent_events import SwarmPubSub
    from tests.test_mcp_explicit_task_fencing import _call

    _app, _client, root = live_task_api
    subscribed = Event()
    subscribe = SwarmPubSub.subscribe

    def observe_subscribe(self, topic, *args, **kwargs):
        result = subscribe(self, topic, *args, **kwargs)
        if topic == "fixture-wait":
            subscribed.set()
        return result

    monkeypatch.setattr(SwarmPubSub, "subscribe", observe_subscribe)

    def call(action, **arguments):
        return _call({"action": action, "root": str(root), **arguments})

    with ThreadPoolExecutor(max_workers=1) as executor:
        waiting = executor.submit(call, "wait_for_event", topic="fixture-wait",
                                  timeout=15, filter_payload={"state": "ready"})
        assert subscribed.wait(10)
        assert call("pubsub_publish", topic="fixture-wait", message={"state": "ignored"})["success"]
        assert call("pubsub_publish", topic="fixture-wait", message={"state": "ready"})["success"]
        result = waiting.result(timeout=20)
    assert result["success"] and result["message"] == {"state": "ready"}, result
    expired = call("wait_for_event", topic="fixture-wait", timeout=0)
    assert not expired["success"] and expired["timed_out"], expired


def test_mcp_task_sync_scoped_export_and_import_denial(coord_call, running_http_hub, tmp_path, monkeypatch):
    from local_ai_hub.agent_events import AgentEvent
    from local_ai_hub.agent_identity import ScopeContext
    from tests.agent_fixture_support import task_contract

    posts = []
    original_post = mcp_server.CLIENT.post

    def record_post(path, *args, **kwargs):
        posts.append(path)
        return original_post(path, *args, **kwargs)

    monkeypatch.setattr(mcp_server.CLIENT, "post", record_post)
    _base, app = running_http_hub
    app.agent_tasks.create(
        task_contract("Sync fixture"), ScopeContext(session_id="sync-session", task_id="sync-fixture"),
        task_id="sync-fixture", actor="agent", repo_root=str(tmp_path),
    )
    stream = "task:sync-fixture"
    appended = app.agent_state.append(AgentEvent.create(stream, "task.updated", {"step": 1}, "sync-fixture-1"))
    assert appended.error is None
    exported = coord_call("task_sync", sync_action="export", stream_id=stream, after_seq=appended.seq - 1, limit=10)
    assert exported["success"] and exported["count"] == 1, exported
    assert exported["events"][0]["payload"] == {"step": 1}, exported
    imported = coord_call("task_sync", sync_action="import", events=exported["events"])
    assert imported["success"] is False and imported["status_code"] == 403, imported
    assert "import" in imported["error"]
    assert app.agent_state.export_delta(stream, after_seq=appended.seq - 1)["count"] == 1, imported
    assert "/api/agent-state/events/delta" in posts, posts


def test_http_operational_mode_rejects_invalid_and_keeps_active(running_http_hub):
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen
    from local_ai_hub.operational_mode import load_operational_mode

    base, app = running_http_hub
    state = app.async_jobs.path.parent
    before = load_operational_mode(state)
    assert before.mode == "active"

    def post(mode):
        request = Request(base + "/api/admin/mode", data=json.dumps({"mode": mode}).encode(),
                          headers={"Content-Type": "application/json"})
        try:
            response = urlopen(request, timeout=15)
        except HTTPError as exc:
            response = exc
        with response:
            return response.status, json.load(response)

    status, invalid = post("unknown")
    assert status == 400 and invalid["success"] is False, invalid
    assert load_operational_mode(state) == before
    status, active = post("active")
    assert status == 200 and active["success"] is True, active
    assert load_operational_mode(state).mode == "active"


def test_http_maintenance_purges_only_stale_fixture_cache(running_http_hub, monkeypatch, tmp_path):
    import sqlite3
    import time
    from contextlib import closing

    base, app = running_http_hub
    state = tmp_path / "maintenance-fixture"
    state.mkdir()
    monkeypatch.setattr(app.services, "config", {
        **app.services.config, "server": {**app.services.config["server"], "state_dir": str(state)},
    })
    cache = state / "cache.sqlite"
    with closing(sqlite3.connect(cache)) as connection:
        connection.execute("CREATE TABLE cache_entries (key TEXT, accessed_at REAL)")
        connection.executemany("INSERT INTO cache_entries VALUES (?, ?)", [
            ("old", time.time() - 10 * 86400), ("recent", time.time()),
        ])
        connection.commit()
    result = _request(base, "/api/maintenance/purge_cache", data={"days": 7})
    assert result["success"] and result["purged_entries"] == 1, result
    with closing(sqlite3.connect(cache)) as connection:
        assert connection.execute("SELECT key FROM cache_entries").fetchall() == [("recent",)]
    resolved = _request(base, "/api/maintenance/resolve_errors", data={})
    assert resolved["success"] is True and "resolved_incidents" in resolved, resolved
    assert app.telemetry.mode == "minimal"
    assert not app.telemetry.path.exists()


def test_http_database_maintenance_counts_success(running_http_hub, monkeypatch, tmp_path):
    import sqlite3
    from contextlib import closing
    from local_ai_hub import service_commands

    base, _app = running_http_hub
    database = tmp_path / "fixture.sqlite"
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("CREATE TABLE fixture (value INTEGER)")
        connection.execute("INSERT INTO fixture VALUES (1)")
        connection.commit()
    monkeypatch.setattr(service_commands, "_active_sqlite_databases", lambda _state: [database])
    result = _request(base, "/api/maintenance/optimize_db", data={})
    assert result["success"] is True, result
    assert result["databases_attempted"] == 1 and result["databases_optimized"] == 1, result
    assert result["databases_failed"] == 0 and result["details"][0]["success"] is True, result
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute("SELECT value FROM fixture").fetchone() == (1,)


def test_http_read_only_resources_and_method_guards(running_http_hub, monkeypatch, tmp_path):
    from urllib.error import HTTPError
    from urllib.parse import urlencode
    from urllib.request import urlopen

    base, app = running_http_hub
    monkeypatch.setitem(app.config, "ollama", {"url": None})
    (tmp_path / "unsafe.py").write_text("def run(value): return eval(value)\n", encoding="utf-8")

    def get(path):
        try:
            response = urlopen(base + path, timeout=15)
        except HTTPError as exc:
            response = exc
        with response:
            return response.status, json.load(response), response.headers

    status, resources, _ = get("/api/desktop/resources")
    assert status == 200 and resources["success"] and resources["process_count"] >= 1, resources
    status, preprocessing, _ = get("/api/preprocess?" + urlencode({"root": str(tmp_path)}))
    assert status == 200 and isinstance(preprocessing, dict), preprocessing
    status, audit, _ = get("/api/security_audit?" + urlencode({"root": str(tmp_path), "limit": 10}))
    assert status == 200 and audit["success"] and "unsafe.py" in json.dumps(audit), audit
    for path in ("/api/maintenance/optimize_db", "/api/maintenance/purge_cache", "/api/maintenance/resolve_errors"):
        status, denied, headers = get(path)
        assert status == 405 and headers["Allow"] == "POST" and not denied["success"], (path, denied)
    status, missing, _ = get("/favicon.ico")
    assert status == 404 and not missing["success"]


def test_mcp_fast_repo_context_and_pipeline(running_http_hub, monkeypatch, tmp_path):
    from local_ai_hub.features import FeatureSet

    base, app = running_http_hub
    root = tmp_path / "context-project"
    root.mkdir()
    (root / "orders.py").write_text("def settle_order():\n    return 'settled'\n", encoding="utf-8")
    monkeypatch.setitem(app.config, "features", {"repo": True, "tasks": True, "local_models": False})
    monkeypatch.setattr(mcp_server, "CFG", app.config)
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({"features": {"repo": True, "tasks": True}}))
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _: OperationalModeSnapshot("active", 1, None))
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_: None)
    client = HubClient(auto_start=False)
    parsed = urlsplit(base)
    client._http_host, client._http_port = parsed.hostname, parsed.port
    client.base_url = base
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    posts = []
    original_post = client.post

    def record_post(path, *args, **kwargs):
        posts.append(path)
        return original_post(path, *args, **kwargs)

    monkeypatch.setattr(client, "post", record_post)

    def call(action, **arguments):
        _, result = asyncio.run(mcp_server.mcp.call_tool(
            "local_ai_repo", {"action": action, "root": str(root), **arguments}
        ))
        return result

    try:
        context = call("context", mode="fast", query="settle_order", max_tokens=1024)
        assert context["success"] is True and "settle_order" in json.dumps(context), context
        pipeline = call("pipeline", steps=[{"action": "map"}, {"action": "profile"}])
        assert pipeline["success"] and pipeline["steps_completed"] == 2, pipeline
        assert "orders.py" in json.dumps(pipeline["results"]["map"]), pipeline
        scaffold = call("generate_tests", path="orders.py", query="settle_order", template_only=True)
        assert scaffold["success"] and scaffold["complete"] is False, scaffold
        assert scaffold["requires_review"] and "settle_order" in scaffold["test_code"], scaffold
        assert "/api/generate_tests" in posts, posts
    finally:
        client.close()


def test_http_coordination_semaphore_and_event(running_http_hub, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from local_ai_hub.agent_events import SwarmPubSub

    base, app = running_http_hub
    acquired = _request(base, "/api/coord/semaphore_acquire",
                        data={"name": "fixture-slot", "owner": "first", "capacity": 1})
    assert acquired["acquired"] is True, acquired
    blocked = _request(base, "/api/coord/semaphore_acquire",
                       data={"name": "fixture-slot", "owner": "second", "capacity": 1, "timeout": 0})
    assert blocked["acquired"] is False, blocked
    status = _request(base, "/api/coord/semaphore_status", data={"name": "fixture-slot"})
    assert status["semaphores"]["fixture-slot"]["active_count"] == 1, status
    released = _request(base, "/api/coord/semaphore_release", data={
        "name": "fixture-slot", "owner": "first", "lease_id": acquired["lease_id"],
    })
    assert released["success"] is True, released

    bus = SwarmPubSub.get_default(state_store=app.agent_state)
    subscribed = Event()
    subscribe = bus.subscribe

    def observe_subscription(*args, **kwargs):
        result = subscribe(*args, **kwargs)
        subscribed.set()
        return result

    monkeypatch.setattr(bus, "subscribe", observe_subscription)
    with ThreadPoolExecutor(max_workers=1) as pool:
        waiting = pool.submit(_request, base, "/api/coord/wait_for_event", data={
            "topic": "fixture-event", "timeout": 5, "filter_payload": {"ready": True},
        })
        assert subscribed.wait(5)
        published = _request(base, "/api/coord/pubsub_publish", data={
            "topic": "fixture-event", "message": {"ready": True}, "sender": "fixture",
        })
        assert published["success"] is True, published
        event = waiting.result(timeout=10)
    assert event["success"] is True and event["message"]["ready"] is True, event


def test_http_batch_replace_is_atomic(running_http_hub, monkeypatch, tmp_path):
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    base, app = running_http_hub
    monkeypatch.setitem(app.config, "features", {"repo": True, "batch_replacement": True})
    root = tmp_path / "project"
    root.mkdir()
    first, second = root / "first.py", root / "second.py"
    first.write_text("value = 1\n", encoding="utf-8")
    second.write_text("value = 2\n", encoding="utf-8")

    def post(edits, **options):
        request = Request(base + "/api/code/batch_replace", data=json.dumps({
            "root": str(root), "edits": edits, **options,
        }).encode(), headers={"Content-Type": "application/json"})
        try:
            response = urlopen(request, timeout=15)
        except HTTPError as exc:
            response = exc
        with response:
            return response.status, json.load(response)

    edits = [{"path": "first.py", "old": "value = 1", "new": "value = 3"},
             {"path": "second.py", "old": "value = 2", "new": "value = 4"}]
    status, preview = post(edits, dry_run=True)
    assert status == 200 and preview["success"], preview
    assert first.read_text(encoding="utf-8") == "value = 1\n"
    status, conflict = post([edits[0], {**edits[1], "old": "missing"}])
    assert status == 409 and not conflict["success"] and not conflict.get("applied"), (status, conflict)
    assert first.read_text(encoding="utf-8") == "value = 1\n"
    assert second.read_text(encoding="utf-8") == "value = 2\n"
    second.write_text("value = 2\nvalue = 2\n", encoding="utf-8")
    status, ambiguous = post(edits)
    assert status == 422 and ambiguous["error_code"] == "batch_replace_target_ambiguous", ambiguous
    assert first.read_text(encoding="utf-8") == "value = 1\n"
    second.write_text("value = 2\n", encoding="utf-8")
    status, cas = post([{**edits[0], "expected_sha256": "0" * 64}])
    assert status == 409 and cas["conflict"] is True, cas
    assert first.read_text(encoding="utf-8") == "value = 1\n"
    status, applied = post(edits)
    assert status == 200 and applied["success"] and applied["applied"], applied
    assert first.read_text(encoding="utf-8") == "value = 3\n"
    assert second.read_text(encoding="utf-8") == "value = 4\n"


def test_mcp_transcription_forwards_audio_and_language(running_http_hub, monkeypatch, tmp_path):
    import wave
    from local_ai_hub.features import FeatureSet

    base, app = running_http_hub
    audio = tmp_path / "fixture.wav"
    with wave.open(str(audio), "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        stream.writeframes(b"\x00\x00" * 160)
    received = []

    def transcribe(payload, **_kwargs):
        received.append(payload)
        return {"success": True, "text": "fixture transcript"}

    monkeypatch.setattr(app.services, "transcribe", transcribe)
    monkeypatch.setitem(app.config, "features", {"tasks": True, "local_models": True})
    monkeypatch.setitem(app.config, "transcription", {"enabled": True})
    monkeypatch.setattr(mcp_server, "CFG", app.config)
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({"features": {"tasks": True, "local_models": True}}))
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _: OperationalModeSnapshot("active", 1, None))
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_: None)
    client = HubClient(auto_start=False)
    parsed = urlsplit(base)
    client._http_host, client._http_port = parsed.hostname, parsed.port
    client.base_url = base
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    try:
        _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_task", {
            "action": "transcribe", "candidate": str(audio), "language": "cs",
        }))
        assert result["success"] is True and result["text"] == "fixture transcript", result
        assert len(received) == 1
        assert received[0]["audio_path"] == str(audio) and received[0]["language"] == "cs"
    finally:
        client.close()


def test_http_workspace_memory_lifecycle(running_http_hub, tmp_path):
    base, _app = running_http_hub
    root = tmp_path / "workspace"
    other = tmp_path / "other-workspace"
    root.mkdir()
    other.mkdir()

    def post(path, workspace=root, **payload):
        from urllib.error import HTTPError
        try:
            return _request(base, path, data={"root": str(workspace), **payload})
        except HTTPError as exc:
            if exc.code not in {404, 409}:
                raise
            with exc:
                return json.load(exc)

    saved = post("/api/memory/put", key="fixture", value="searchable note", expected_version=0)
    assert saved["success"] and saved["version"] == 1, saved
    conflict = post("/api/memory/put", key="fixture", value="overwrite", expected_version=0)
    assert conflict["version_conflict"] is True and conflict["error_code"] == "memo_version_conflict", conflict
    assert post("/api/memory/get", key="fixture")["value"] == "searchable note"
    assert post("/api/memory/get", workspace=other, key="fixture")["error_code"] == "memo_not_found"
    found = post("/api/memory/search", query="searchable")
    assert len(found["results"]) == 1, found
    deleted = post("/api/memory/delete", key="fixture")
    assert deleted["success"], deleted
    assert post("/api/memory/get", key="fixture")["success"] is False


def test_http_artifact_and_evidence_roundtrip(running_http_hub, tmp_path):
    import hashlib

    base, app = running_http_hub
    artifact_id = app.artifacts.put("fixture output", kind="fixture")
    listed = _request(base, "/api/artifact/list", data={"limit": 20})
    assert any(item["artifact_id"] == artifact_id for item in listed["artifacts"])
    artifact = _request(base, "/api/artifact/get", data={"artifact_id": artifact_id})
    assert artifact["text"] == "fixture output"

    source = tmp_path / "sample.py"
    source.write_text("value = 1\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    item = {"path": "sample.py", "file_sha256": digest, "start_line": 1, "end_line": 1, "text": "value = 1"}
    evidence_id = app.evidence.put(str(tmp_path), item)
    assert evidence_id
    evidence = _request(base, "/api/evidence/get", data={"evidence_id": evidence_id})
    assert evidence["source_verified"] is True
    verified = _request(base, "/api/evidence/verify", data={"root": str(tmp_path), "evidence": [item]})
    assert verified["checked"][0]["status"] == "current", verified
    source.write_text("value = 2\n", encoding="utf-8")
    stale = _request(base, "/api/evidence/verify", data={"root": str(tmp_path), "evidence": [item]})
    assert stale["checked"][0]["status"] == "stale", stale
    assert _request(base, "/api/evidence/get", data={"evidence_id": evidence_id})["source_verified"] is False


def test_mcp_async_retry_lifecycle(running_http_hub, monkeypatch, tmp_path):
    from contextlib import closing

    base, app = running_http_hub
    manager = app.async_jobs
    calls = []
    monkeypatch.setattr(manager, "executor", lambda action, _payload: calls.append(action) or {"success": True})
    monkeypatch.setattr(manager, "enabled", True)
    monkeypatch.setitem(app.config, "features", {"tasks": True})
    monkeypatch.setattr(mcp_server, "CFG", app.config)
    monkeypatch.setattr(mcp_server.FEATURES, "async_jobs", True)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _: OperationalModeSnapshot("active", 1, None))
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_: None)
    client = HubClient(auto_start=False)
    parsed = urlsplit(base)
    client._http_host, client._http_port = parsed.hostname, parsed.port
    client.base_url = base
    monkeypatch.setattr(mcp_server, "CLIENT", client)

    def seed(failure):
        original = manager.submit("review", {"root": str(tmp_path), "input": "fixture"}, dispatch_delay_seconds=30)
        job_id = original["job_id"]
        timer = manager._delayed_dispatch.pop(job_id, None)
        if timer is not None:
            timer.cancel()
        with closing(manager._connect()) as con:
            con.execute(
                "UPDATE async_jobs SET state='failed',result_json=?,lease_until=0 WHERE job_id=?",
                (json.dumps(failure), job_id),
            )
            con.commit()
        return job_id

    def retry(job_id, root):
        raw = asyncio.run(mcp_server.mcp.call_tool(
            "local_ai_task", {"action": "retry", "job_id": job_id, "root": str(root)}
        ))
        contents = raw[0] if isinstance(raw, tuple) else raw
        return json.loads(next(item.text for item in contents if item.type == "text"))

    original_id = seed({"success": False, "error_code": "scheduler_queue_full", "safe_to_retry": True})
    result = retry(original_id, tmp_path)
    assert result["retried_from_job_id"] == original_id, result
    assert result["job_id"] != original_id
    manager.wait(result["job_id"], 10)
    assert manager._row(result["job_id"])["state"] == "done"
    assert calls == ["review"]

    uncertain_id = seed({"success": False, "outcome_unknown": True, "safe_to_retry": True})
    rejected = retry(uncertain_id, tmp_path)
    assert rejected.get("success") is False, rejected
    assert manager._row(uncertain_id)["state"] == "failed"
    assert calls == ["review"]
    other_root = tmp_path / "other"
    other_root.mkdir()
    assert retry(original_id, other_root).get("success") is False
    assert calls == ["review"]


def test_mcp_swarm_lifecycle(coord_call, monkeypatch):
    import subprocess
    import sys

    posts = []
    original_post = mcp_server.CLIENT.post

    def record_post(path, *args, **kwargs):
        posts.append(path)
        return original_post(path, *args, **kwargs)

    monkeypatch.setattr(mcp_server.CLIENT, "post", record_post)
    dispatched = coord_call("swarm_dispatch", goal="Fixture review", target_paths=[], test_command="fixture check")
    assert dispatched["success"] and dispatched["state"] == "CODING", dispatched
    swarm_id = dispatched["swarm_id"]
    status = coord_call("swarm_status", swarm_id=swarm_id)
    assert status["success"] and status["version"] == dispatched["version"], status
    listed = coord_call("swarm_list", state="CODING")
    assert any(row["swarm_id"] == swarm_id for row in listed["swarms"]), listed
    denied = coord_call("swarm_step", swarm_id=swarm_id, role="Reviewer", swarm_action="approve", payload={})
    assert denied["success"] is False, denied
    coded = coord_call("swarm_step", swarm_id=swarm_id, role="Coder",
                       swarm_action="submit_patch", payload={"summary": "fixture change"})
    assert coded["success"] and coded["state"] == "TESTING", coded
    checked = subprocess.run([sys.executable, "-B", "-c", "assert 2 + 2 == 4"],
                             capture_output=True, timeout=10, check=False)
    assert checked.returncode == 0
    tested = coord_call("swarm_step", swarm_id=swarm_id, role="Tester",
                        swarm_action="submit_test", payload={"passed": checked.returncode == 0})
    assert tested["success"] and tested["state"] == "REVIEWING", tested
    reviewed = coord_call("swarm_step", swarm_id=swarm_id, role="Reviewer", swarm_action="approve", payload={})
    assert reviewed["success"] is False and reviewed["error_code"] == "trusted_swarm_evidence_required", reviewed
    assert reviewed["status_code"] == 409 and reviewed["retryable"] is False, reviewed
    final = coord_call("swarm_status", swarm_id=swarm_id)
    assert final["state"] == "REVIEWING" and not final.get("receipt_id"), final
    assert final["version"] == tested["version"], final
    assert coord_call("swarm_cancel", swarm_id=swarm_id, reason="untrusted fixture evidence")["success"]
    other = coord_call("swarm_dispatch", goal="Cancelled fixture", target_paths=[])
    cancelled = coord_call("swarm_cancel", swarm_id=other["swarm_id"], reason="fixture finished")
    assert cancelled["success"], cancelled
    assert coord_call("swarm_status", swarm_id=other["swarm_id"])["state"] == "FAILED"
    assert {"/api/agent-state/swarm/step", "/api/agent-state/swarm/cancel"} <= set(posts), posts


def _create(call):
    result = call("plan_create", plan_id="plan_binding", title="Binding plan",
                  tasks={"task_first": {"title": "First task", "work_status": "planned"}})
    assert result["success"] is True, result
    return result


def test_mcp_plan_create_persists_task(coord_call):
    result = coord_call("plan_create", plan_id="plan_binding", title="Binding plan",
                        tasks={"task_first": {"title": "First task", "work_status": "planned"}})
    assert result["success"] is True, result
    loaded = coord_call("plan_get", plan_id="plan_binding")
    assert loaded["plan"]["tasks"]["task_first"]["title"] == "First task"


def test_mcp_plan_get_returns_created_task(coord_call):
    _create(coord_call)
    result = coord_call("plan_get", plan_id="plan_binding")
    assert result["success"] is True, result
    assert result["plan"]["tasks"]["task_first"]["title"] == "First task"


def test_mcp_plan_list_filters_created_plan(coord_call):
    _create(coord_call)
    result = coord_call("plan_list", query="Binding plan")
    assert result["success"] is True, result
    assert [plan["id"] for plan in result["plans"]] == ["plan_binding"]


def test_mcp_plan_board_view_returns_task(coord_call):
    _create(coord_call)
    result = coord_call("plan_board_view", plan_id="plan_binding", query="task_first")
    assert result["success"] is True, result
    assert "First task" in json.dumps(result)


def test_mcp_plan_task_edit_advances_revision(coord_call):
    created = _create(coord_call)
    result = coord_call("plan_task_edit", plan_id="plan_binding", task_id="task_first",
                        expected_revision=created["file_revision"], task_data={"title": "Edited task"})
    assert result["success"] is True, result
    assert result["file_revision"] != created["file_revision"]
    loaded = coord_call("plan_get", plan_id="plan_binding")
    assert loaded["plan"]["tasks"]["task_first"]["title"] == "Edited task"


def test_mcp_plan_update_persists_title(coord_call):
    created = _create(coord_call)
    result = coord_call("plan_update", plan_id="plan_binding",
                        expected_revision=created["file_revision"], title="Updated plan")
    assert result["success"] is True, result
    loaded = coord_call("plan_get", plan_id="plan_binding")
    assert loaded["plan"]["title"] == "Updated plan"


def test_mcp_pubsub_publish_persists_message(coord_call):
    result = coord_call("pubsub_publish", topic="binding", message={"status": "ready"})
    assert result["success"] is True, result
    received = coord_call("pubsub_poll", topic="binding", after_seq=0)
    assert received["messages"][0]["payload"] == {"status": "ready"}


def test_mcp_pubsub_poll_returns_published_message(coord_call):
    assert coord_call("pubsub_publish", topic="binding", message="ready")["success"] is True
    result = coord_call("pubsub_poll", topic="binding", after_seq=0)
    assert result["success"] is True, result
    assert result["messages"][0]["payload"] == "ready"


def test_http_plan_create_persists_task(running_http_hub, tmp_path):
    base, _ = running_http_hub
    result = _request(base, "/api/coord/plan_create", data={
        "root": str(tmp_path), "plan_id": "plan_binding", "title": "Binding plan",
        "tasks": {"task_first": {"title": "First task", "work_status": "planned"}},
    })
    assert result["success"] is True, result
    assert result["plan"]["tasks"]["task_first"]["title"] == "First task"


def test_http_plan_board_view_returns_task(running_http_hub, tmp_path):
    base, _ = running_http_hub
    root = str(tmp_path)
    assert _request(base, "/api/coord/plan_create", data={
        "root": root, "plan_id": "plan_binding", "title": "Binding plan",
        "tasks": {"task_first": {"title": "First task", "work_status": "planned"}},
    })["success"] is True
    result = _request(base, "/api/coord/plan_board_view", data={"root": root, "plan_id": "plan_binding"})
    assert result["success"] is True, result
    assert "First task" in json.dumps(result)


def test_http_pubsub_publish_persists_message(running_http_hub):
    base, _ = running_http_hub
    result = _request(base, "/api/coord/pubsub_publish", data={"topic": "binding", "message": "ready"})
    assert result["success"] is True, result
    received = _request(base, "/api/coord/pubsub_poll", data={"topic": "binding", "after_seq": 0})
    assert received["messages"][0]["payload"] == "ready"


def test_http_pubsub_poll_returns_published_message(running_http_hub):
    base, _ = running_http_hub
    assert _request(base, "/api/coord/pubsub_publish", data={"topic": "binding", "message": "ready"})["success"] is True
    result = _request(base, "/api/coord/pubsub_poll", data={"topic": "binding", "after_seq": 0})
    assert result["success"] is True, result
    assert result["messages"][0]["payload"] == "ready"


def test_mcp_worktree_lease_rejects_non_repository(coord_call):
    result = coord_call("worktree_lease", branch="fixture-branch")
    assert result["success"] is False
    assert result["mutation_applied"] is False
    assert result["operation_not_started"] is True


def test_mcp_worktree_release_rejects_unavailable_checkout(coord_call, tmp_path):
    result = coord_call("worktree_release", worktree_id="worktree_missing",
                        worktree_path=str(tmp_path / "missing"), delete_branch=False)
    assert result["success"] is False
    assert "unavailable" in result["error"]
    assert not (tmp_path / "missing").exists()


def test_mcp_task_cleanup_rejects_unbound_session(coord_call):
    result = coord_call("task_cleanup_worktree", task_id="task-31")
    assert result["success"] is False, result
    assert result["error_code"] == "task_session_binding_mismatch"
    assert result["mutation_applied"] is False


def test_http_incident_record_and_find_are_scoped(running_http_hub, tmp_path):
    base, _ = running_http_hub
    path = "/api/agent-state/incidents"
    record = {"action": "record", "root": str(tmp_path), "operation_class": "test",
              "message": "Fixture reader timeout", "state_revision": "fixture",
              "root_cause": "Fixture reader exceeded its deadline", "exit_code": 1}
    saved = _request(base, path, data=record)
    assert saved["success"] is True, saved
    found = _request(base, path, data={"action": "find", "root": str(tmp_path),
                                     "query": "Fixture reader timeout"})
    assert found["success"] is True, found
    assert any(row["incident_id"] == saved["incident"]["incident_id"] for row in found["incidents"])


def test_http_blackboard_rejects_stale_version(running_http_hub, tmp_path):
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    base, _ = running_http_hub
    path = "/api/agent-state/blackboard"
    update = {"root": str(tmp_path), "task_id": "task-31", "board_id": "task-31",
              "action": "update", "section": "plan", "content": "First", "author": "fixture",
              "expected_version": 0}
    saved = _request(base, path, data=update)
    assert saved["success"] is True and saved["version"] == 1
    request = Request(base + path, data=json.dumps({**update, "content": "Stale"}).encode(),
                      headers={"Content-Type": "application/json"})
    try:
        response = urlopen(request, timeout=15)
    except HTTPError as exc:
        response = exc
    with response:
        assert response.status == 409
        conflict = json.load(response)
    assert conflict["version_conflict"] is True and conflict["current_version"] == 1


def test_http_event_page_returns_task_events(running_http_hub, tmp_path):
    from local_ai_hub.agent_events import AgentEvent

    base, app = running_http_hub
    stream = "task:task-31"
    for step in (1, 2):
        result = app.agent_state.append(AgentEvent.create(stream, "task.updated", {"step": step}, f"fixture-{step}"))
        assert result.error is None
    result = _request(base, "/api/agent-state/events", query={
        "root": str(tmp_path), "stream_id": stream, "after_seq": result.seq - 1, "limit": 1,
    })
    assert result["success"] is True
    assert result["events"][0]["payload"] == {"step": 2}


def test_mcp_task_get_returns_persisted_state(coord_call):
    result = coord_call("task_get", task_id="task-31")
    assert result["success"] is True, result
    assert result["task"]["task_id"] == "task-31"
    assert result["task"]["status"] == "planned"
    assert result["task"]["binding_revision"]


def test_mcp_task_list_filters_persisted_contract(coord_call):
    result = coord_call("task_list", query="HTTP route acceptance")
    assert result["success"] is True, result
    assert [task["task_id"] for task in result["tasks"]] == ["task-31"]
