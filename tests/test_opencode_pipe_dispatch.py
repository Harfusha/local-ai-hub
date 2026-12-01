import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest

from local_ai_hub import opencode_pipe_broker as pipe_broker
from local_ai_hub.opencode_pipe_broker import dispatch_managed_mcp_request
from tests.test_agent_task_query import live_api as live_api


def initialized_state():
    state = {}
    response = dispatch_managed_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "opencode", "version": "test"},
            },
        },
        lambda _: {},
        session_state=state,
    )
    assert response["result"]["protocolVersion"] == "2025-03-26"
    return state


def test_managed_mcp_dispatch_accepts_opencode_session_metadata_for_status():
    calls = []
    response = dispatch_managed_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "local_ai_status",
                "arguments": {"detail": "brief"},
                "_meta": {"ai.opencode/sessionID": "ses_opencode_123"},
            },
        },
        lambda args: calls.append(args) or {"success": True},
        session_state=initialized_state(),
    )

    assert response["result"]["isError"] is False
    assert calls == [{"detail": "brief", "response_profile": "minimal"}]


@pytest.mark.parametrize("metadata", [
    {"ai.opencode/sessionID": "  "},
    {"ai.opencode/clientInstanceID": "a" * 32},
    {"ai.opencode/sessionID": "ses_opencode_123", "ai.opencode/clientInstanceID": "A" * 32},
    {"ai.opencode/sessionID": "ses_opencode_123", "ai.opencode/clientInstanceID": None},
    {"ai.opencode/sessionID": "ses_opencode_123", "progressToken": 1},
])
def test_managed_mcp_dispatch_rejects_malformed_opencode_session_metadata(metadata):
    calls = []
    response = dispatch_managed_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "local_ai_status",
                "arguments": {"detail": "brief"},
                "_meta": metadata,
            },
        },
        lambda args: calls.append(args) or {"success": True},
        session_state=initialized_state(),
    )

    assert response["error"]["code"] == -32602
    assert calls == []


def test_managed_mcp_dispatch_exposes_task_lifecycle_only_with_fixed_root_handler():
    response = dispatch_managed_mcp_request(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        lambda _: {},
        session_state=initialized_state(),
        repo_status_handler=lambda _: {},
        repository_root=r"C:\workspace",
        goal_task_handler=lambda *_: {"success": True},
    )

    assert [tool["name"] for tool in response["result"]["tools"]] == [
        "local_ai_status", "local_ai_repo", "local_ai_goal_task",
    ]


GOAL_ROOT = r"C:\workspace"
GOAL_TASK_ID = "task-123"
GOAL_SESSION = "ses_opencode_123"
GOAL_CLIENT_ID = "a" * 32
GOAL_METADATA = {
    "ai.opencode/sessionID": GOAL_SESSION,
    "ai.opencode/clientInstanceID": GOAL_CLIENT_ID,
}
GOAL_FENCE = {
    "resource": r"C:\isolated\agent.sqlite", "work_id": GOAL_TASK_ID, "attempt_id": "f" * 32,
    "owner_id": f"opencode-local:{GOAL_CLIENT_ID}", "fencing_token": 1,
    "expires_at": 9_999_999_999.5, "scope_id": f"project:{GOAL_SESSION}",
}
GOAL_BINDING = {
    "expected_binding": {"goal": "Implement feature", "session_id": GOAL_SESSION},
    "expected_root": GOAL_ROOT, "expected_criteria": ["pytest-critical"],
    "idempotency_key": "test-key", "attempt_fence": GOAL_FENCE,
}


def _managed_goal_call(action, handler, *, root=GOAL_ROOT, metadata=GOAL_METADATA, fields=None):
    arguments = {"action": action, "root": root, "task_id": GOAL_TASK_ID, **(fields or {})}
    params = {"name": "local_ai_goal_task", "arguments": arguments}
    if metadata is not None:
        params["_meta"] = metadata
    return dispatch_managed_mcp_request(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": params},
        lambda _: {}, session_state=initialized_state(), repository_root=root, goal_task_handler=handler,
    )


def test_managed_mcp_dispatch_binds_goal_task_call_to_host_session_and_fixed_root():
    calls = []
    response = _managed_goal_call("get", lambda args, metadata: calls.append((args, metadata)) or {"success": True})

    assert response["result"]["isError"] is False
    assert response["result"]["structuredContent"] == {"success": True}
    assert json.loads(response["result"]["content"][0]["text"]) == response["result"]["structuredContent"]
    assert calls == [({"action": "get", "root": GOAL_ROOT, "task_id": GOAL_TASK_ID}, GOAL_METADATA)]


@pytest.mark.parametrize(("action", "metadata", "fields"), [
    ("get", None, {}),
    ("get", {"ai.opencode/sessionID": GOAL_SESSION}, {}),
    ("get", GOAL_METADATA, {"root": r"C:\another-checkout"}),
    ("get", GOAL_METADATA, {"session_id": "ses_someone_else"}),
    ("claim", GOAL_METADATA, {"same_owner_only": False}),
    ("claim", GOAL_METADATA, {"client_instance_id": "c" * 32}),
    ("transition", GOAL_METADATA, {**GOAL_BINDING, "status": "active", "reason": "not allowed"}),
    ("complete", GOAL_METADATA, {**GOAL_BINDING, "operator_waiver": True}),
    ("complete", GOAL_METADATA, {**GOAL_BINDING, "expected_binding": {"goal": "Implement feature", "session_id": "ses_other"}}),
    ("complete", GOAL_METADATA, {**GOAL_BINDING, "attempt_fence": {**GOAL_FENCE, "owner_id": f"opencode-local:{'b' * 32}"}}),
    ("complete", GOAL_METADATA, {**GOAL_BINDING, "attempt_fence": {**GOAL_FENCE, "work_id": "another-task"}}),
    ("checkpoint", GOAL_METADATA, {**GOAL_BINDING, "checkpoint": {}, "expected_revision": False}),
    ("checkpoint", GOAL_METADATA, {**GOAL_BINDING, "checkpoint": {}, "expected_revision": 23.5}),
    ("project_command", GOAL_METADATA, {"alias": "pytest; command", "request_id": "d" * 32, "attempt_fence": GOAL_FENCE}),
    ("project_command", GOAL_METADATA, {"alias": "pytest-critical", "attempt_fence": GOAL_FENCE}),
])
def test_managed_goal_dispatch_rejects_unscoped_or_invalid_arguments(action, metadata, fields):
    calls = []
    response = _managed_goal_call(
        action, lambda *args: calls.append(args), metadata=metadata, fields=fields,
    )

    assert response["error"]["code"] == -32602
    assert calls == []


def test_goal_task_handler_create_binds_task_to_host_session_and_fixed_root(monkeypatch, tmp_path):
    from local_ai_hub.agent_events import AgentStateStore
    from local_ai_hub.agent_identity import ScopeContext
    from local_ai_hub.agent_tasks import GoalContract, TaskStore
    from tests.agent_fixture_support import bootstrap_project

    repository = tmp_path / "repo"
    project_id = bootstrap_project(repository)
    root = str(repository.resolve())
    captured = []
    tasks = TaskStore(AgentStateStore(tmp_path / "state" / "agent_state.sqlite"))
    if os.name != "nt":
        monkeypatch.setattr(pipe_broker, "_is_local_absolute_windows_path", lambda value: value == root)

    def send(**kwargs):
        captured.append(kwargs)
        payload = kwargs["payload"]
        task = tasks.create(
            GoalContract.from_dict(payload["contract"]),
            ScopeContext(repository_id=project_id, **payload["context"]),
            task_id=payload["task_id"], actor=kwargs["actor"], repo_root=payload["root"],
            idempotency_key=payload["idempotency_key"],
        )
        return 200, {"success": True, "task": task.to_dict()}

    monkeypatch.setattr(pipe_broker, "_send_hub_goal_request", send)
    handler = pipe_broker._make_managed_goal_task_handler(
        hub_port=11435, repository_root=root, api_token=None, timeout=1,
    )
    execution = {"version": 1, "units": {
        "test passes": {"evidence_type": "test"},
        "inspect changes": {"evidence_type": "source_review"},
    }}
    contract = {"goal": "Implement feature", "acceptance_criteria": list(execution["units"])}
    response = _managed_goal_call("create", handler, root=root, fields={
        "contract": contract, "idempotency_key": "create-typed-task",
    })
    assert response["error"]["code"] == -32602
    assert captured == []

    response = _managed_goal_call("create", handler, root=root, fields={
        "contract": {**contract, "slo_profile": {"verified_execution": execution}},
        "idempotency_key": "create-typed-task",
    })
    result = response["result"]["structuredContent"]

    assert result["success"] is True, result
    assert captured[0]["route"] == "/api/agent-state/tasks"
    assert captured[0]["payload"]["root"] == root
    assert captured[0]["payload"]["task_id"] == GOAL_TASK_ID
    assert captured[0]["payload"]["context"] == {"session_id": GOAL_SESSION}
    assert captured[0]["actor"] == "opencode-local"
    saved = result["task"]["contract"]["slo_profile"]["verified_execution"]["units"]
    assert {criterion: unit["evidence_type"] for criterion, unit in saved.items()} == {
        "test passes": "test", "inspect changes": "source_review",
    }

    tasks.claim(GOAL_TASK_ID, "codex", actor="codex")
    with pytest.raises(PermissionError, match="still belong"):
        tasks.claim(GOAL_TASK_ID, "opencode-local", actor="opencode-local", same_owner_only=True)
    assert tasks.get(GOAL_TASK_ID, repo_root=root).owner == "codex"


def _bound_managed_goal_task(*, owner="opencode-local", session=GOAL_SESSION):
    return {
        "task_id": GOAL_TASK_ID, "owner": owner, "repo_root": GOAL_ROOT,
        "context": {"session_id": session},
        "contract": {"goal": "Implement feature", "acceptance_criteria": ["pytest-critical"]},
        "checkpoint": {"state_data": {"_agent_task_scope": {
            "version": 4, "repo_root": GOAL_ROOT, "project_id": "test-project",
            "worktree_id": "test-worktree", "snapshot_id": "test-snapshot",
        }}},
    }


@pytest.mark.parametrize(("owner", "session"), [("codex", GOAL_SESSION), ("opencode-local", "ses_other")])
def test_managed_goal_task_handler_never_exposes_foreign_task_or_receipts(monkeypatch, owner, session):
    calls = []
    task = _bound_managed_goal_task(owner=owner, session=session)

    def send(**kwargs):
        calls.append(kwargs["payload"]["action"])
        return 200, {"success": True, "task": task}

    monkeypatch.setattr(pipe_broker, "_send_hub_goal_request", send)
    handler = pipe_broker._make_managed_goal_task_handler(
        hub_port=11435, repository_root=GOAL_ROOT, api_token=None, timeout=1,
    )
    for action in ("get", "completion"):
        response = _managed_goal_call(action, handler)
        result = response["result"]["structuredContent"]
        assert result["success"] is False and result["status_code"] == 409
        assert "task" not in result and "attempt_fence" not in result
    assert calls == ["get", "get"]


def test_managed_goal_task_handler_rejects_returned_fence_for_another_client(monkeypatch):
    def send(**kwargs):
        result = {"success": True, "task": _bound_managed_goal_task()}
        if kwargs["payload"]["action"] == "claim":
            assert kwargs["payload"]["same_owner_only"] is True
            result["attempt_fence"] = {**GOAL_FENCE, "owner_id": f"opencode-local:{'b' * 32}"}
        return 200, result

    monkeypatch.setattr(pipe_broker, "_send_hub_goal_request", send)
    handler = pipe_broker._make_managed_goal_task_handler(
        hub_port=11435, repository_root=GOAL_ROOT, api_token=None, timeout=1,
    )
    result = _managed_goal_call("claim", handler)["result"]["structuredContent"]
    assert result["success"] is False and result["outcome_unknown"] is True
    assert "attempt_fence" not in result


def test_managed_goal_response_keeps_structured_result_when_text_mirror_does_not_fit():
    result = {"success": True, "detail": "data" * 10_000}
    rpc = _managed_goal_call("get", lambda *_: result)
    assert rpc["result"]["structuredContent"] == result
    assert not rpc["result"]["content"]
    assert len(json.dumps(rpc).encode("utf-8")) <= pipe_broker.MAX_MCP_RESPONSE_BYTES


def test_managed_listener_forwards_fixed_goal_routes_and_preserves_http_failures():
    requests = []

    class RecordingHub(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, dict(self.headers), payload))
            action = payload["action"]
            status = 200
            result = {"success": True, "task": _bound_managed_goal_task()}
            if payload["task_id"] == "missing":
                status, result = 404, {"success": False, "error": "task not found"}
            elif action == "claim":
                result["attempt_fence"] = GOAL_FENCE
            elif action in {"complete", "transition"}:
                result["task"]["status"] = "completed" if action == "complete" else "cancelled"
            elif action == "checkpoint":
                status, result = 409, {"success": False, "mutation_applied": False, "attempt_fence": GOAL_FENCE}
            elif action == "resume" and payload["reason"] == "reconcile":
                status, result = 500, {
                    "success": False, "mutation_applied": True, "terminal": True,
                    "retryable": False, "reconciliation_required": True,
                }
            elif action in {"completion", "project_command"}:
                result = {"success": True}
            data = json.dumps(result).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_):
            pass

    with HTTPServer(("127.0.0.1", 0), RecordingHub) as hub:
        worker = Thread(target=hub.serve_forever, daemon=True)
        worker.start()
        try:
            listener = pipe_broker.WindowsOpenCodePipeListener(
                session_id="a" * 32, appcontainer_sid="S-1-15-2-42", windows_session_id=1,
                secret=b"s" * 32, hub_port=hub.server_port, hub_api_token="test-operator-token",
                repository_root=GOAL_ROOT,
            )
            handler = listener.mcp_goal_task_handler

            def call(action, fields=None):
                rpc = _managed_goal_call(action, handler, fields=fields)
                assert rpc["result"]["isError"] is False
                return rpc["result"]["structuredContent"]

            assert call("get", {"task_id": "missing"})["status_code"] == 404
            assert call("claim")["attempt_fence"] == GOAL_FENCE
            conflict = call("checkpoint", {**GOAL_BINDING, "checkpoint": {}, "expected_revision": "c" * 64})
            assert conflict == {"success": False, "mutation_applied": False, "status_code": 409, "attempt_fence": GOAL_FENCE}
            assert call("completion")["success"] is True
            assert call("project_command", {
                "alias": "pytest-critical", "request_id": "d" * 32, "attempt_fence": GOAL_FENCE,
            })["success"] is True
            assert call("resume", {**GOAL_BINDING, "reason": "resume"})["success"] is True
            applied = call("resume", {**GOAL_BINDING, "reason": "reconcile"})
            assert applied == {
                "success": False, "status_code": 500, "mutation_applied": True,
                "outcome_unknown": False, "terminal": True, "retryable": False,
                "reconciliation_required": True,
            }
            assert call("complete", GOAL_BINDING)["success"] is True
            assert call("transition", {**GOAL_BINDING, "status": "cancelled", "reason": "stop"})["success"] is True
        finally:
            hub.shutdown()
            worker.join(timeout=3)

    assert [payload["action"] for _, _, payload in requests] == [
        "get", "claim", "checkpoint", "get", "completion", "project_command", "resume", "resume", "complete",
        "transition",
    ]
    for route, headers, payload in requests:
        action = payload["action"]
        assert route == (
            "/api/agent-state/verification" if action in {"completion", "project_command"} else "/api/agent-state/tasks"
        )
        assert headers["Authorization"] == "Bearer test-operator-token"
        assert headers["X-LocalAI-Agent"] == "opencode-local"
        assert payload["root"] == GOAL_ROOT and payload["session_id"] == GOAL_SESSION
        assert "operator_waiver" not in payload
        if action == "claim":
            assert payload["client_instance_id"] == GOAL_CLIENT_ID
            assert payload["owner"] == "opencode-local" and payload["same_owner_only"] is True
        if action == "project_command":
            assert headers["X-LocalAI-Request-ID"] == "d" * 32
            assert "request_id" not in payload
        if action in {"checkpoint", "resume", "complete", "transition"}:
            assert all(payload[key] == value for key, value in GOAL_BINDING.items())


def test_http_same_owner_claim_cannot_adopt_and_releases_rejected_attempt(live_api):
    from local_ai_hub.agent_identity import ScopeContext
    from local_ai_hub.project_identity import project_scope_id
    from tests.agent_fixture_support import task_contract

    app, client = live_api
    root = str(app.config["security"]["allowed_roots"][0])
    task_id = "same-owner-claim"
    client.agent = "opencode-local"
    app.agent_tasks.create(
        task_contract("Preserve owner"), ScopeContext(repository_id=project_scope_id(root), session_id=GOAL_SESSION),
        task_id=task_id, actor="codex", repo_root=root,
    )
    request = {
        "action": "claim", "root": root, "task_id": task_id, "owner": "opencode-local",
        "session_id": GOAL_SESSION, "client_instance_id": GOAL_CLIENT_ID,
    }

    rejected = client.post("/api/agent-state/tasks", {**request, "same_owner_only": True})
    assert rejected["success"] is False and rejected["error_code"] == "task_owner_mismatch", rejected
    assert rejected["mutation_applied"] is False
    assert "attempt_fence" not in rejected
    assert app.agent_tasks.get(task_id, repo_root=root).owner == "codex"

    adopted = client.post("/api/agent-state/tasks", request)
    assert adopted["success"] is True, adopted
    assert adopted["task"]["owner"] == "opencode-local"
    assert adopted["attempt_fence"]["owner_id"] == f"opencode-local:{GOAL_CLIENT_ID}"
