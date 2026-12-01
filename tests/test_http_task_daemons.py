from __future__ import annotations

from types import SimpleNamespace
from urllib.parse import urlencode

import pytest

from local_ai_hub import http_server
from local_ai_hub.agent_task_models import TaskScopeSnapshot
from local_ai_hub.http_route_registry import TELEMETRY_SAFE_GET_ROUTE_LABELS, select_get_handler
from local_ai_hub.service_commands import ServiceCommandMixin
from local_ai_hub.service_repository import ServiceRepositoryMixin


class _DaemonService(ServiceRepositoryMixin, ServiceCommandMixin):
    def __init__(self):
        self.allowed = True
        self.policy_calls = []
        self.status_calls = []
        self.items = [{"daemon_id": "dmn_one", "running": True, "name": "worker"}]
        self.commands = SimpleNamespace(
            authorize_auxiliary_action=self._policy,
            daemon_status=self._status,
        )

    def _policy(self, action, **kwargs):
        self.policy_calls.append((action, kwargs))
        return {"allowed": self.allowed, "reason": "task policy denied"}

    def _status(self, daemon_id, *, task_id):
        self.status_calls.append((daemon_id, task_id))
        if daemon_id is None:
            return {"success": True, "daemons": self.items, "count": len(self.items)}
        if daemon_id == "dmn_one":
            return {"success": True, "daemon_id": daemon_id, "running": True, "log_tail": "latest output\n  continuation"}
        return {"success": False, "error": "daemon not found"}


@pytest.fixture
def daemon_app(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    scope = TaskScopeSnapshot.capture(str(root))
    task = SimpleNamespace(task_id="task-one", checkpoint=SimpleNamespace(state_data={
        "_agent_task_scope": {
            "version": 4, "repo_root": scope.root, "project_id": scope.project_id,
            "worktree_id": scope.worktree_id, "snapshot_id": scope.snapshot_id,
        },
    }))
    service = _DaemonService()
    task_reads = []

    def get_task(task_id, *, repo_root=None):
        task_reads.append((task_id, repo_root))
        # Intentionally do not filter root here: HTTP must enforce full scope.
        return task if task_id == task.task_id else None

    app = SimpleNamespace(
        config={"security": {"allowed_roots": [str(root), str(other)]}},
        debug_traces=SimpleNamespace(enabled=True), services=service,
        agent_tasks=SimpleNamespace(state_store=SimpleNamespace(enabled=True), get=get_task),
    )
    return app, root, other, task_reads


def _dispatch(monkeypatch, app, query, *, peer="127.0.0.1"):
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args: None)
    handler = object.__new__(http_server.Handler)
    handler.command = "GET"
    handler.path = "/api/agent-state/daemons?" + urlencode(query, doseq=True)
    handler.headers = {}
    handler.client_address = (peer, 12345)
    handler.server = SimpleNamespace(check_rate_limit=lambda: True)
    handler._validate_host_and_origin = lambda: True
    handler._begin_trace = lambda *_args: None
    handler._finish_debug_trace = lambda *_args, **_kwargs: None
    handler._close_trace_context = lambda: None
    responses = []
    handler._send = lambda status, payload, **_kwargs: responses.append((status, payload))
    handler.do_GET()
    assert len(responses) == 1
    return responses[0]


def test_task_daemons_list_uses_authorized_task_service_without_diagnostic_detail(monkeypatch, daemon_app):
    app, root, _, task_reads = daemon_app
    app.debug_traces.enabled = False
    status, body = _dispatch(monkeypatch, app, {"root": str(root), "task_id": "task-one"})
    assert status == 200
    assert body["task_id"] == "task-one"
    assert body["root"] == str(root)
    assert body["daemons"] == app.services.items
    assert body["count"] == body["total"] == body["returned_count"] == 1
    assert body["limit"] == 100
    assert body["offset"] == 0
    assert body["next_offset"] is None
    assert body["pagination_limited"] is False
    assert body["complete"] is True
    assert body["has_more"] is False
    assert app.services.status_calls == [(None, "task-one")]
    assert app.services.policy_calls == [("daemon_status", {"endpoint": "services.daemon_status", "task_id": "task-one"})]
    assert task_reads == [("task-one", None), ("task-one", str(root))]


def test_task_daemon_detail_uses_same_scope_and_preserves_service_tail(monkeypatch, daemon_app):
    app, root, _, _ = daemon_app
    status, body = _dispatch(monkeypatch, app, {"root": str(root), "task_id": "task-one", "daemon_id": "dmn_one"})
    assert status == 200
    assert body["daemon_id"] == "dmn_one"
    assert body["task_id"] == "task-one"
    assert body["log_tail"] == "latest output\n  continuation"
    assert app.services.status_calls == [("dmn_one", "task-one")]


def test_task_daemon_detail_is_gated_before_reading_log_tail(monkeypatch, daemon_app):
    app, root, _, _ = daemon_app
    app.debug_traces.enabled = False
    status, body = _dispatch(monkeypatch, app, {"root": str(root), "task_id": "task-one", "daemon_id": "dmn_one"})
    assert status == 409
    assert body["error_code"] == "detailed_diagnostics_disabled"
    assert app.services.policy_calls == []
    assert app.services.status_calls == []


@pytest.mark.parametrize("kind", ["foreign_root", "unknown_task", "disabled_state", "remote", "disallowed_root"])
def test_task_daemon_scope_cannot_be_bypassed(monkeypatch, daemon_app, kind, tmp_path):
    app, root, other, _ = daemon_app
    query = {"root": str(root), "task_id": "task-one"}
    peer = "127.0.0.1"
    if kind == "foreign_root":
        query["root"] = str(other)
    elif kind == "unknown_task":
        query["task_id"] = "foreign-task"
    elif kind == "disabled_state":
        app.agent_tasks.state_store.enabled = False
    elif kind == "disallowed_root":
        query["root"] = str(tmp_path)
    else:
        peer = "203.0.113.1"
    status, body = _dispatch(monkeypatch, app, query, peer=peer)
    assert status in {403, 404}
    assert body["success"] is False
    assert app.services.policy_calls == []
    assert app.services.status_calls == []


def test_task_daemon_service_policy_denial_is_preserved(monkeypatch, daemon_app):
    app, root, _, _ = daemon_app
    app.services.allowed = False
    status, body = _dispatch(monkeypatch, app, {"root": str(root), "task_id": "task-one"})
    assert status == 403
    assert body["policy_blocked"] is True
    assert body["error"] == "task policy denied"
    assert len(app.services.policy_calls) == 1
    assert app.services.status_calls == []


def test_task_daemon_list_exposes_its_bound_without_claiming_completeness(monkeypatch, daemon_app):
    app, root, _, _ = daemon_app
    app.services.items = [{"daemon_id": f"daemon-{index}"} for index in range(125)]
    status, body = _dispatch(monkeypatch, app, {"root": str(root), "task_id": "task-one"})
    assert status == 200
    assert len(body["daemons"]) == body["returned_count"] == body["limit"] == 100
    assert body["count"] == body["total"] == 125
    assert body["has_more"] is True
    assert body["complete"] is False
    assert body["next_offset"] == 100
    assert body["pagination_limited"] is False


def test_task_daemon_pages_reach_every_retained_record(monkeypatch, daemon_app):
    app, root, _, _ = daemon_app
    app.services.items = [{"daemon_id": f"daemon-{index}"} for index in range(125)]
    collected = []
    for offset, expected_size in ((0, 50), (50, 50), (100, 25), (150, 0)):
        status, body = _dispatch(monkeypatch, app, {
            "root": str(root), "task_id": "task-one", "limit": 50, "offset": offset,
        })
        assert status == 200
        assert body["offset"] == offset
        assert body["limit"] == 50
        assert body["count"] == body["total"] == 125
        assert body["returned_count"] == len(body["daemons"]) == expected_size
        assert body["next_offset"] == (offset + expected_size if offset < 100 else None)
        assert body["has_more"] == (offset < 100)
        assert body["complete"] is False
        assert body["pagination_limited"] is False
        collected.extend(body["daemons"])
    assert collected == app.services.items
    assert app.services.status_calls == [(None, "task-one")] * 4


def test_task_daemon_offset_safety_cap_reports_remaining_inventory(monkeypatch, daemon_app):
    app, root, _, _ = daemon_app
    app.services.items = [{"daemon_id": "retained"}] * 100102
    status, body = _dispatch(monkeypatch, app, {
        "root": str(root), "task_id": "task-one", "limit": 100, "offset": 100000,
    })
    assert status == 200
    assert body["returned_count"] == 100
    assert body["total"] == 100102
    assert body["has_more"] is True
    assert body["next_offset"] is None
    assert body["pagination_limited"] is True
    assert body["complete"] is False


@pytest.mark.parametrize("change", [
    {"limit": ""}, {"limit": 0}, {"limit": 101}, {"limit": -1}, {"limit": "1.5"},
    {"limit": " 1"}, {"limit": "١"}, {"limit": [1, 2]},
    {"offset": -1}, {"offset": 100001}, {"offset": ""}, {"offset": "true"}, {"offset": [0, 1]},
    {"daemon_id": "dmn_one", "offset": 0},
])
def test_task_daemon_invalid_paging_never_calls_service(monkeypatch, daemon_app, change):
    app, root, _, _ = daemon_app
    status, body = _dispatch(monkeypatch, app, {"root": str(root), "task_id": "task-one", **change})
    assert status == 400
    assert body["success"] is False
    assert app.services.policy_calls == []
    assert app.services.status_calls == []


@pytest.mark.parametrize("change", [
    {"task_id": ""}, {"task_id": ["task-one", "task-other"]}, {"task_id": " task-one"},
    {"daemon_id": ""}, {"daemon_id": ["dmn_one", "dmn_two"]}, {"daemon_id": " bad"},
    {"daemon_id": "bad\x00"}, {"action": "stop"}, {"task_id": "x" * 257},
])
def test_task_daemon_selectors_are_single_and_canonical(monkeypatch, daemon_app, change):
    app, root, _, _ = daemon_app
    status, body = _dispatch(monkeypatch, app, {"root": str(root), "task_id": "task-one", **change})
    assert status == 400
    assert body["success"] is False
    assert app.services.policy_calls == []
    assert app.services.status_calls == []


def test_task_daemons_require_explicit_root_and_task(monkeypatch, daemon_app):
    app, root, _, _ = daemon_app
    for query in ({"task_id": "task-one"}, {"root": str(root)}):
        status, _ = _dispatch(monkeypatch, app, query)
        assert status == 400
    assert app.services.status_calls == []


def test_unknown_daemon_never_falls_back_to_unscoped_listing(monkeypatch, daemon_app):
    app, root, _, _ = daemon_app
    status, body = _dispatch(monkeypatch, app, {"root": str(root), "task_id": "task-one", "daemon_id": "foreign-daemon"})
    assert status >= 400
    assert body["success"] is False
    assert "log_tail" not in body
    assert app.services.status_calls == [("foreign-daemon", "task-one")]


def test_task_daemon_route_preserves_task_read_and_mode_policies():
    path = "/api/agent-state/daemons"
    handler = SimpleNamespace(command="GET", path=path)
    assert http_server.Handler._required_permission(handler) == "agent_tasks:read"
    assert http_server._http_admin_action("GET", path) is None
    assert http_server._http_mode_policy("GET", path) == "gaming_read"
    assert path in http_server.MONITOR_PATHS
    assert path in TELEMETRY_SAFE_GET_ROUTE_LABELS
    assert select_get_handler(path) == "_handle_get_task_daemons"
