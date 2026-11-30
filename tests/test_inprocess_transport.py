from __future__ import annotations

import logging
import subprocess
import socket
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest


class _Telemetry:
    def __init__(self):
        self.live_events = []

    def record_live(self, **event):
        self.live_events.append(event)

    def record_http(self, **_event):
        return None

    def record_error(self, *_args, **_kwargs):
        return None


class _Recovery:
    def __init__(self):
        self.requests = []

    def lookup(self, request_id, action):
        return None

    def begin(self, request_id, action, **identity):
        self.requests.append((request_id, action, identity))
        return {"claimed": True}

    def finish(self, *_args, **_kwargs):
        return None


class _App:
    def __init__(self, state_dir: Path):
        self.config = {
            "_config_path": str(state_dir.parent / "config.toml"),
            "server": {
                "bind": "127.0.0.1",
                "port": 11435,
                "state_dir": str(state_dir),
                "request_body_timeout_seconds": 1.0,
                "max_request_body_bytes": 1024,
            },
            "security": {
                "allowed_roots": [str(state_dir.parent)],
                "rate_limit_requests": 600,
                "rate_limit_window_seconds": 60.0,
                "allowed_origins": [],
            },
            "observability": {"exclude_http_paths": []},
        }
        self.telemetry = _Telemetry()
        self.recovery = _Recovery()
        self.debug_traces = None
        self.deterministic = object()
        self.logger = logging.getLogger("test-inprocess-transport")
        self.closed = False
        self.topology_calls = []
        self.cancel_calls = []
        self.delegate_calls = []
        self.services = SimpleNamespace(
            repo_topology=self.repo_topology,
            delegate=self.delegate,
        )
        self.work_orchestrator = SimpleNamespace(enabled=True, cancel=self.cancel)

    def repo_topology(self, root):
        self.topology_calls.append(root)
        return {"success": True, "root": root, "source": "service"}

    def delegate(self, payload, **_kwargs):
        self.delegate_calls.append(dict(payload))
        return {"success": True, "task": payload.get("task", "")}

    def cancel(self, work_id):
        self.cancel_calls.append(work_id)
        return {"success": True, "cancelled": work_id}

    def close(self):
        self.closed = True


@pytest.fixture
def inprocess_client(tmp_path, monkeypatch):
    from local_ai_hub import http_server
    from local_ai_hub.client import HubClient
    from local_ai_hub.inprocess_transport import InProcessTransport
    from local_ai_hub.operational_mode import set_operational_mode
    from tools.state_migrations import run_state_migrations

    state_dir = tmp_path / "state"
    state_dir.mkdir()
    run_state_migrations(state_dir)
    config_path = tmp_path / "config.toml"
    config_path.write_text(
<<<<<<< HEAD
<<<<<<< HEAD
        "[local_ai_hub]\nconfig_schema_version = 1\n\n"
        "[server]\n"
=======
        '[local_ai_hub]\nconfig_schema_version = 1\n' + ("[server]\n"
>>>>>>> origin/feat/git-change-intelligence
=======
        ('[local_ai_hub]\nconfig_schema_version = 1\n\n' + ("[server]\n"
>>>>>>> origin/feat/verified-execution-engine
        'bind = "127.0.0.1"\n'
        "port = 11435\n"
        f'state_dir = "{state_dir.as_posix()}"\n'
        "[security]\n"
        f'allowed_roots = ["{tmp_path.as_posix()}"]\n'
        "rate_limit_requests = 600\n"
<<<<<<< HEAD
        "rate_limit_window_seconds = 60.0\n"),
=======
        "rate_limit_window_seconds = 60.0\n")),
>>>>>>> origin/feat/verified-execution-engine
        encoding="utf-8",
    )
    set_operational_mode(state_dir, "active")
    app = _App(state_dir)
    monkeypatch.setattr(http_server, "APP", None)
    transport = InProcessTransport(config_path=str(config_path))
    monkeypatch.setattr(transport, "_create_app", lambda: app)
    client = HubClient(
        config_path=str(config_path),
        auto_start=True,
        inprocess_transport=transport,
    )
    try:
        yield client, transport, app, state_dir
    finally:
        client.close()
        monkeypatch.setattr(http_server, "APP", None)


def test_inprocess_transport_routes_to_services_without_http_or_spawn(inprocess_client, monkeypatch):
    import http.client

    client, _transport, app, _state_dir = inprocess_client
    root = _state_dir.parent.as_posix()

    def forbidden(*_args, **_kwargs):
        raise AssertionError("in-process transport attempted HTTP or process startup")

    monkeypatch.setattr(http.client, "HTTPConnection", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(client, "ensure_server", forbidden)

    result = client.get(
        f"/api/repo/topology?root={root}",
        operational_action="repo_topology",
        requires_heavy_work=False,
    )

    assert result["success"] is True, result
    assert Path(result["root"]) == Path(root)
    assert result["source"] == "service"
    assert result["request_id"].startswith("req_")
    assert [Path(value) for value in app.topology_calls] == [Path(root)]
    event = app.telemetry.live_events[0]
    assert "tenant" not in event
    assert event["agent"] == client.agent
    assert event["request_id"].startswith("req_")


def test_registered_mcp_client_recovers_a_lost_snapshot_page(inprocess_client, tmp_path, monkeypatch):
    import asyncio
    import mcp.types as mcp_types

    from local_ai_hub import mcp_server
    from local_ai_hub.services import ServiceRepositoryMixin

    client, _transport, app, _state_dir = inprocess_client
    repo = tmp_path / "paged-repo"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    names = [f"module_{number:03d}.txt" for number in range(300)]
    name_indices = {path: index for index, path in enumerate(names)}
    snapshot_id = "a" * 64
    git_dir = str(repo / ".git")

    class PagedEngine:
        _change_summary_cache = None
        _extract_source_facts = None

        @staticmethod
        def cluster(path: str, index: int) -> dict:
            return {
                "cluster_id": index + 1, "group_key": f"group:{path}", "name": path,
                "category": "implementation", "files": [path], "risks": [],
                "changes": [{"path": path, "status": "??", "atoms": []}],
                "line_totals": {"untracked": {"added": 0, "deleted": 0, "non_text_files": 0}},
            }

        def split_changes(self, root: str, paths: list[str] | None, **kwargs) -> dict:
            metadata = {"git_dir": git_dir}
            if paths is None:
                clusters = [self.cluster(path, index) for index, path in enumerate(names)]
                result = {
                    "success": True, "root": root, "total_files": len(names),
                    "inventory_file_count": len(names), "snapshot_fingerprint": snapshot_id,
                    "git_snapshot_metadata": metadata, "clusters": clusters[:8],
                    "unavailable_patch_scopes": [],
                }
                start = kwargs.get("snapshot_session_start")
                if start is not None:
                    records = [
                        {"path": path, "cluster": self.cluster(path, index),
                         "unavailable_patch_scopes": [], "capture_pending": True,
                         "revalidation_pending": False}
                        for index, path in enumerate(names)
                    ]
                    return {**result, **start(result, records), "snapshot_session_started": True}
                return result
            return {
                "success": True, "root": root, "total_files": len(paths),
                "inventory_file_count": len(names), "snapshot_fingerprint": snapshot_id,
                "git_snapshot_metadata": metadata,
                "clusters": [self.cluster(path, name_indices[path]) for path in paths],
                "unavailable_patch_scopes": [],
            }

    service = object.__new__(ServiceRepositoryMixin)
    service.config = app.config
    service.deterministic = PagedEngine()
    service.artifacts = type("ArtifactStore", (), {
        "put_json": staticmethod(lambda *_args, **_kwargs: "artifact_page"),
    })()
    app.services.split_changes = service.split_changes
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server, "RESPONSE_BUDGET_ENABLED", True)
    monkeypatch.setattr(mcp_server, "_ACCOUNTING_REPORTER", type("Reporter", (), {
        "record": staticmethod(lambda _event: None),
    })())
    monkeypatch.setattr(mcp_server, "_REUSE_DIGESTS", __import__("collections").OrderedDict())
    monkeypatch.setattr(mcp_server, "_REUSE_VALUES", __import__("collections").OrderedDict())

    async def call(arguments: dict):
        request = mcp_types.CallToolRequest(method="tools/call", params=mcp_types.CallToolRequestParams(
            name="local_ai_repo", arguments=arguments,
        ))
        return (await mcp_server.mcp._mcp_server.request_handlers[mcp_types.CallToolRequest](request)).root

    common = {"action": "split_changes", "root": str(repo), "mode": "summary", "limit": 8}
    first = asyncio.run(call(common))
    assert first.isError is False
    first_page = first.structuredContent
    cursor = first_page["continuation_token"]
    assert first_page["continuation_sequence"] == 1

    next_page = asyncio.run(call({**common, "continuation_token": cursor}))
    replay = asyncio.run(call({**common, "continuation_token": cursor}))
    assert next_page.isError is False and replay.isError is False
    assert next_page.structuredContent["continuation_sequence"] == 2
    assert replay.structuredContent["continuation_recovered"] is True
    assert replay.structuredContent["continuation_sequence"] == 2
    assert replay.structuredContent["continuation_token"] == next_page.structuredContent["continuation_token"]

    cursor = replay.structuredContent["continuation_token"]
    sequences = [2]
    for _ in range(64):
        page = asyncio.run(call({**common, "continuation_token": cursor}))
        assert page.isError is False, page
        value = page.structuredContent
        assert value.get("success") is True, value
        sequences.append(value["continuation_sequence"])
        cursor = value.get("continuation_token")
        if cursor is None:
            assert value["continuation_state"] == "finalized"
            assert value["git_visible_observation_complete"] is True
            break
    else:
        raise AssertionError(f"MCP snapshot continuation did not finalize: {sequences[-4:]}; {value}")
    assert sequences == sorted(set(sequences))


def test_inprocess_transport_lazily_creates_app_without_http_or_process(inprocess_client, monkeypatch):
    import http.client
    import socket

    client, transport, _fake_app, _state_dir = inprocess_client
    from local_ai_hub import http_server
    from local_ai_hub.inprocess_transport import InProcessTransport

    created = []
    creation_errors = []
    create_app = InProcessTransport._create_app.__get__(transport, InProcessTransport)

    def create_real_app():
        try:
            app = create_app()
        except Exception as exc:
            creation_errors.append(f"{type(exc).__name__}: {exc}")
            raise
        app.services.repo_topology = lambda root: {
            "success": True,
            "root": root,
            "source": "real-app-service",
        }
        created.append(app)
        return app

    monkeypatch.setattr(transport, "_create_app", create_real_app)
    monkeypatch.setattr(http_server, "APP", None)

    def forbidden_http(*_args, **_kwargs):
        raise AssertionError("in-process app attempted HTTPConnection")

    def forbidden_socket(*_args, **_kwargs):
        raise AssertionError("in-process app attempted socket.create_connection")

    def forbidden_autostart(*_args, **_kwargs):
        raise AssertionError("HubClient attempted server autostart")

    original_popen = subprocess.Popen
    spawned_commands = []

    def guarded_popen(argv, *args, **kwargs):
        command = " ".join(str(part) for part in argv).lower()
        if "local_ai_hub.http_server" in command or "local_ai_hub.supervisor" in command:
            raise AssertionError("in-process app attempted to start a Hub process")
        spawned_commands.append(command)
        return original_popen(argv, *args, **kwargs)

    monkeypatch.setattr(http.client, "HTTPConnection", forbidden_http)
    monkeypatch.setattr(socket, "create_connection", forbidden_socket)
    monkeypatch.setattr(subprocess, "Popen", guarded_popen)
    monkeypatch.setattr(client, "ensure_server", forbidden_autostart)
    assert transport._app is None
    assert http_server.APP is None
    result = client.get(
        f"/api/repo/topology?root={_state_dir.parent.as_posix()}",
        operational_action="repo_topology",
        requires_heavy_work=False,
    )

    assert len(created) == 1, (result.get("error"), creation_errors)
    assert result["success"] is True, result
    assert Path(result["root"]) == _state_dir.parent
    assert result["source"] == "real-app-service"
    assert spawned_commands
    assert http_server.APP is created[0]
    client.close()
    assert created[0]._closed is True


def test_inprocess_transport_preserves_request_identity_and_cancel_route(inprocess_client):
    client, _transport, app, _state_dir = inprocess_client

    result = client.request(
        "/api/work-orders",
        {"action": "cancel", "work_id": "work-17"},
        request_id="stable-cancel-17",
        operational_action="work_orders",
    )

    assert result == {
        "success": True,
        "cancelled": "work-17",
        "request_id": "stable-cancel-17",
    }
    assert app.cancel_calls == ["work-17"]


def test_inprocess_transport_keeps_http_rate_limit_across_requests(inprocess_client):
    client, transport, _app, _state_dir = inprocess_client
    path = f"/api/repo/topology?root={_state_dir.parent.as_posix()}"
    transport._admission._rate_limit_requests = 1

    first = client.get(
        path,
        operational_action="repo_topology",
        requires_heavy_work=False,
    )
    second = client.get(
        path,
        operational_action="repo_topology",
        requires_heavy_work=False,
    )

    assert first["success"] is True, first
    assert second["status_code"] == 429
    assert second["retryable"] is True


def test_inprocess_transport_preserves_operational_mode_and_payload_validation(inprocess_client):
    client, _transport, _app, _state_dir = inprocess_client
    from local_ai_hub.operational_mode import set_operational_mode

    set_operational_mode(_state_dir, "gaming")
    blocked = client.get(
        "/api/repo/topology?root=fixture-root",
        operational_action="repo_topology",
    )
    assert blocked["success"] is False
    assert blocked["status_code"] in {403, 423, 503}

    set_operational_mode(_state_dir, "active")
    invalid_action = client.request(
        "/api/work-orders",
        {"action": "not-a-work-order-action"},
        operational_action="work_orders",
    )
    assert invalid_action["status_code"] == 400
    assert invalid_action["terminal"] is True
    assert "unsupported work-order action" in invalid_action["error"]


def test_inprocess_transport_fails_closed_in_restricted_operational_mode(inprocess_client, monkeypatch):
    client, _transport, app, state_dir = inprocess_client
    from local_ai_hub.operational_mode import set_operational_mode

    set_operational_mode(state_dir, "gaming")

    result = client.request(
        "/api/delegate",
        {"task": "heavy work"},
        operational_action="delegate",
    )

    assert app.delegate_calls == []
    assert result["error_code"] == "operational_mode_blocked"
    assert result["operational_mode"] == "gaming"
    assert result["action"] == "delegate"
    assert result["retryable"] is True


def test_inprocess_transport_keeps_deterministic_read_allowed_in_restricted_mode(inprocess_client):
    client, _transport, app, state_dir = inprocess_client
    from local_ai_hub.operational_mode import set_operational_mode

    set_operational_mode(state_dir, "gaming")
    result = client.get(
        f"/api/repo/topology?root={state_dir.parent.as_posix()}",
        operational_action="repo_topology",
        requires_heavy_work=False,
    )

    assert result["success"] is True, result
    assert Path(result["root"]) == state_dir.parent
    assert result["source"] == "service"
    assert [Path(value) for value in app.topology_calls] == [state_dir.parent]


def test_inprocess_timeout_reports_uncertain_result_but_does_not_cancel_service(inprocess_client):
    client, _transport, app, _state_dir = inprocess_client
    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()

    def slow_cancel(work_id):
        started.set()
        release.wait(2.0)
        finished.set()
        return {"success": True, "cancelled": work_id}

    app.work_orchestrator.cancel = slow_cancel

    try:
        result = client.request(
            "/api/work-orders",
            {"action": "cancel", "work_id": "timeout-probe"},
            timeout=0.2,
            operational_action="work_orders",
        )
        assert started.is_set()
        assert result["outcome_unknown"] is True
        assert result["request_id"]
    finally:
        release.set()
    assert finished.wait(1.0)


@pytest.mark.parametrize("interruption", ["cancel", "deadline"])
def test_inprocess_request_lifetime_interrupts_its_dispatched_handler(
    inprocess_client, interruption, monkeypatch
):
    from local_ai_hub import http_server

    client, _transport, app, state_dir = inprocess_client
    started = threading.Event()
    finished = threading.Event()
    cancel = threading.Event()
    result = {}
    lifetime = {}
    dispatches = []
    read_json = http_server.Handler._read_json

    def capture_lifetime(handler, *args, **kwargs):
        payload = read_json(handler, *args, **kwargs)
        if handler.path == "/api/work-orders":
            lifetime["cancel_event"] = handler._request_cancel_event
        return payload

    monkeypatch.setattr(http_server.Handler, "_read_json", capture_lifetime)

    def cancel_work(work_id):
        request_cancel_event = lifetime["cancel_event"]
        assert isinstance(request_cancel_event, threading.Event)
        dispatches.append(work_id)
        started.set()
        assert request_cancel_event.wait(2), "dispatched handler did not receive lifetime cancellation"
        finished.set()
        return {"success": False, "cancelled": True, "terminal": True, "retryable": False}

    app.work_orchestrator.cancel = cancel_work

    def request():
        result["value"] = client.request(
            "/api/work-orders",
            {"action": "cancel", "work_id": "lifetime-probe", "root": str(state_dir.parent)},
            timeout=0.3 if interruption == "deadline" else 2,
            operational_action="work_orders", cancel_event=cancel,
        )

    caller = threading.Thread(target=request, daemon=True)
    caller.start()
    try:
        assert started.wait(1)
        if interruption == "cancel":
            cancel.set()
        caller.join(1)
        assert not caller.is_alive()
        assert finished.wait(1)
        assert dispatches == ["lifetime-probe"]
        assert result["value"]["success"] is False
        if interruption == "cancel":
            assert result["value"]["cancelled"] is True
        else:
            assert result["value"].get("outcome_unknown") or result["value"].get("cancelled")
    finally:
        cancel.set()
        caller.join(2)


def test_inprocess_cancel_after_dispatch_reports_unknown_and_stops_waiting(inprocess_client):
    client, _transport, app, _state_dir = inprocess_client
    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    cancel = threading.Event()
    response = {}
    request_done = threading.Event()

    def slow_cancel(work_id):
        started.set()
        release.wait(2.0)
        finished.set()
        return {"success": True, "cancelled": work_id}

    def send_request():
        response["value"] = client.request(
            "/api/work-orders",
            {"action": "cancel", "work_id": "cancel-probe"},
            timeout=2.0,
            operational_action="work_orders",
            cancel_event=cancel,
        )
        request_done.set()

    app.work_orchestrator.cancel = slow_cancel
    worker = threading.Thread(target=send_request, daemon=True)
    worker.start()
    try:
        assert started.wait(1.0)
        cancel.set()
        assert request_done.wait(1.0)
        result = response["value"]
        assert result["cancelled"] is True
        assert result["outcome_unknown"] is True
        assert result.get("request_not_sent") is not True
    finally:
        release.set()
    assert finished.wait(1.0)


def test_inprocess_timeout_before_admission_does_not_dispatch_later(inprocess_client):
    client, transport, app, _state_dir = inprocess_client
    transport._overload_wait_seconds = 0.5
    transport._handler_slots = threading.BoundedSemaphore(1)
    assert transport._handler_slots.acquire(blocking=False)

    result = client.request(
        "/api/work-orders",
        {"action": "cancel", "work_id": "late-dispatch-probe"},
        timeout=0.2,
        operational_action="work_orders",
    )

    assert result["request_not_sent"] is True
    transport._handler_slots.release()
    with transport._condition:
        assert transport._condition.wait_for(lambda: not transport._active, timeout=1.0)
    assert app.cancel_calls == []
