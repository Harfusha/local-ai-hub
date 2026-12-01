import json

import pytest

from local_ai_hub.opencode_pipe_broker import _call_local_ai_goal_task, dispatch_managed_mcp_request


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


def test_managed_mcp_dispatch_binds_goal_task_call_to_host_session_and_fixed_root():
    calls = []
    response = dispatch_managed_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "local_ai_goal_task",
                "arguments": {"action": "get", "task_id": "task-123"},
                "_meta": {"ai.opencode/sessionID": "ses_opencode_123"},
            },
        },
        lambda _: {},
        session_state=initialized_state(),
        repository_root=r"C:\workspace",
        goal_task_handler=lambda arguments, session_id, root, _client_instance_id: (
            calls.append((arguments, session_id, root)) or {"success": True}
        ),
    )

    assert response["result"]["isError"] is False
    assert calls == [(
        {"action": "get", "task_id": "task-123"},
        "ses_opencode_123",
        r"C:\workspace",
    )]


def test_managed_mcp_dispatch_rejects_goal_task_without_host_session_metadata():
    calls = []
    response = dispatch_managed_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "local_ai_goal_task",
                "arguments": {"action": "get", "task_id": "task-123"},
            },
        },
        lambda _: {},
        session_state=initialized_state(),
        repository_root=r"C:\workspace",
        goal_task_handler=lambda *args: calls.append(args) or {"success": True},
    )

    assert response["error"]["code"] == -32602
    assert calls == []


def test_managed_mcp_dispatch_rejects_shell_text_as_verification_alias():
    calls = []
    response = dispatch_managed_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "local_ai_goal_task",
                "arguments": {"action": "verify", "task_id": "task-123", "alias": "pytest; Remove-Item *"},
                "_meta": {"ai.opencode/sessionID": "ses_opencode_123", "ai.opencode/clientInstanceID": "a" * 32},
            },
        },
        lambda _: {},
        session_state=initialized_state(),
        repository_root=r"C:\workspace",
        goal_task_handler=lambda *args: calls.append(args) or {"success": True},
    )

    assert response["error"]["code"] == -32602
    assert calls == []


def test_managed_mcp_dispatch_requires_client_identity_for_task_mutation():
    response = dispatch_managed_mcp_request(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
            "name": "local_ai_goal_task", "arguments": {"action": "cancel", "task_id": "task-123"},
            "_meta": {"ai.opencode/sessionID": "ses_opencode_123"},
        }},
        lambda _: {}, session_state=initialized_state(), repository_root=r"C:\workspace",
        goal_task_handler=lambda *_: pytest.fail("mutation reached the handler without client identity"),
    )

    assert response["error"]["code"] == -32602


def _bound_task(root, session_id, *, status="active", goal="goal", criteria=None):
    return {
        "task_id": "task-123",
        "status": status,
        "owner": "opencode-local",
        "repo_root": root,
        "binding_revision": "b" * 64,
        "checkpoint_revision": "c" * 64,
        "context": {"session_id": session_id},
        "contract": {"goal": goal, "acceptance_criteria": criteria or ["criterion"]},
        "checkpoint": {"state_data": {"_agent_task_scope": {
            "version": 4, "repo_root": root, "project_id": "fixture-project",
            "worktree_id": "fixture-worktree", "snapshot_id": "fixture-snapshot",
        }}},
    }


def test_goal_task_handler_uses_no_autostart_client_and_enforces_session_binding(monkeypatch):
    from local_ai_hub import client as client_module

    root = r"C:\workspace"
    session_id = "ses_opencode_123"
    calls = []
    clients = []

    class FakeHubClient:
        def __init__(self, **kwargs):
            self.auto_start = kwargs["auto_start"]
            self.agent = "generic"
            self.max_request_timeout = 1800.0
            clients.append(self)

        def coord(self, action, **kwargs):
            calls.append((action, kwargs))
            return {"success": True, "task": _bound_task(root, session_id)}

        def close(self):
            self.closed = True

    monkeypatch.setattr(client_module, "HubClient", FakeHubClient)
    result = _call_local_ai_goal_task({"action": "get", "task_id": "task-123"}, session_id, root)

    assert result["success"] is True
    assert clients[0].auto_start is False
    assert clients[0].agent == "opencode-local"
    assert clients[0].closed is True
    assert calls == [("task_get", {"root": root, "task_id": "task-123", "response_budget_tokens": 3072})]


def test_goal_task_handler_create_binds_task_to_host_session_and_fixed_root(monkeypatch, tmp_path):
    from local_ai_hub import client as client_module, opencode_pipe_broker
    from local_ai_hub.agent_events import AgentStateStore
    from local_ai_hub.agent_identity import ScopeContext
    from local_ai_hub.agent_tasks import GoalContract, TaskStore
    from tests.agent_fixture_support import bootstrap_project

    repository = tmp_path / "repo"
    project_id = bootstrap_project(repository)
    root = str(repository.resolve())
    session_id = "ses_opencode_123"
    captured = []
    tasks = TaskStore(AgentStateStore(tmp_path / "state" / "agent_state.sqlite"))

    class FakeHubClient:
        def __init__(self, *, auto_start):
            assert auto_start is False
            self.agent = "generic"
            self.max_request_timeout = 1800.0

        def coord(self, action, **kwargs):
            captured.append((action, kwargs))
            task = tasks.create(
                GoalContract.from_dict(kwargs["contract"]),
                ScopeContext(repository_id=project_id, **kwargs["context"]),
                task_id=kwargs["task_id"], actor=self.agent, repo_root=kwargs["repo_root"],
                idempotency_key=kwargs["idempotency_key"],
            )
            return {"success": True, "task": task.to_dict()}

        def close(self):
            pass

    monkeypatch.setattr(client_module, "HubClient", FakeHubClient)
    monkeypatch.setattr(opencode_pipe_broker, "_is_local_absolute_windows_path", lambda value: value == root)
    execution = {"version": 1, "units": {
        "test passes": {"evidence_type": "test"},
        "inspect changes": {"evidence_type": "source_review"},
    }}
    arguments = {
        "action": "create", "task_id": "task-123", "goal": "Implement feature",
        "acceptance_criteria": list(execution["units"]),
    }
    assert _call_local_ai_goal_task(arguments, session_id, root, "a" * 32)["terminal"] is True
    assert captured == []

    response = dispatch_managed_mcp_request(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
            "name": "local_ai_goal_task", "arguments": {**arguments, "verified_execution": execution},
            "_meta": {"ai.opencode/sessionID": session_id, "ai.opencode/clientInstanceID": "a" * 32},
        }},
        lambda _: {}, session_state=initialized_state(), repository_root=root,
        goal_task_handler=_call_local_ai_goal_task,
    )
    result = json.loads(response["result"]["content"][0]["text"])

    assert result["success"] is True, result
    assert captured[0][0] == "task_create"
    assert captured[0][1]["root"] == root
    assert captured[0][1]["repo_root"] == root
    assert captured[0][1]["task_id"] == "task-123"
    assert captured[0][1]["context"] == {"session_id": session_id}
    saved = result["task"]["contract"]["slo_profile"]["verified_execution"]["units"]
    assert {criterion: unit["evidence_type"] for criterion, unit in saved.items()} == {
        "test passes": "test", "inspect changes": "source_review",
    }


def test_goal_task_handler_never_mutates_task_bound_to_another_session(monkeypatch):
    from local_ai_hub import client as client_module

    calls = []

    class FakeHubClient:
        max_request_timeout = 1800.0

        def __init__(self, **kwargs):
            self.agent = "generic"

        def coord(self, action, **kwargs):
            calls.append(action)
            return {"success": True, "task": _bound_task(kwargs["root"], "ses_someone_else")}

        def close(self):
            pass

    monkeypatch.setattr(client_module, "HubClient", FakeHubClient)
    result = _call_local_ai_goal_task(
        {"action": "cancel", "task_id": "task-123"}, "ses_opencode_123", r"C:\workspace",
        "a" * 32,
    )

    assert result["success"] is False
    assert result["error"] == "task/session binding did not match"
    assert calls == ["task_get"]


def test_goal_task_mutations_send_claimed_fence_and_current_revisions(monkeypatch):
    from local_ai_hub import client as client_module

    calls = []
    attempt = {"attempt_id": "d" * 32, "fencing_token": 7}

    class FakeHubClient:
        max_request_timeout = 1800.0

        def __init__(self, **kwargs):
            self.agent = "generic"

        def coord(self, action, **kwargs):
            calls.append((action, kwargs))
            if action in {"task_get", "task_claim"}:
                task = _bound_task(kwargs["root"], "ses_opencode_123")
            else:
                status = "cancelled" if action == "task_transition" else "completed"
                task = _bound_task(kwargs["root"], "ses_opencode_123", status=status)
            return {"success": True, "task": task, "attempt_fence": attempt}

        def close(self):
            pass

    monkeypatch.setattr(client_module, "HubClient", FakeHubClient)
    root = r"C:\workspace"
    session_id = "ses_opencode_123"
    checkpoint = {
        "phase": "working",
        "next_action": "continue",
        "affected_paths": [],
        "evidence_ids": [],
        "blockers": [],
        "state_data": {},
    }
    operations = (
        ({"action": "checkpoint", "task_id": "task-123", "checkpoint": checkpoint}, "task_checkpoint", None),
        ({"action": "resume", "task_id": "task-123"}, "task_resume", None),
        ({"action": "cancel", "task_id": "task-123"}, "task_transition", "cancelled"),
        ({"action": "complete", "task_id": "task-123"}, "task_complete", "completed"),
    )
    for arguments, api_action, status in operations:
        result = _call_local_ai_goal_task(arguments, session_id, root, "a" * 32)
        assert result["success"] is True
        assert "attempt_fence" not in result
        claim_action, claim = calls[-2]
        assert claim_action == "task_claim"
        assert claim["client_instance_id"] == "a" * 32
        assert claim["owner"] == "opencode-local"
        assert claim["session_id"] == session_id
        sent_action, payload = calls[-1]
        assert sent_action == api_action
        assert payload["expected_binding_revision"] == "b" * 64
        assert payload["session_id"] == session_id
        assert payload["attempt_fence"] == attempt
        assert payload["root"] == root
        assert payload["response_budget_tokens"] == 3072
        assert "operator_waiver" not in payload
        if api_action == "task_checkpoint":
            assert payload["expected_revision"] == "c" * 64
        if status is not None:
            assert result["task"]["status"] == status


def test_goal_task_verify_uses_fixed_alias_endpoint_and_checkpoint_scoped_request_id(monkeypatch):
    from local_ai_hub import client as client_module

    calls = []
    task = _bound_task(r"C:\workspace", "ses_opencode_123")
    attempt = {"attempt_id": "d" * 32, "fencing_token": 7}

    class FakeHubClient:
        max_request_timeout = 1800.0

        def __init__(self, **kwargs):
            self.agent = "generic"

        def coord(self, action, **kwargs):
            calls.append(("coord", action, kwargs))
            return {"success": True, "task": task, "attempt_fence": attempt}

        def post(self, path, payload, *, timeout, request_id):
            calls.append(("post", path, payload, timeout, request_id))
            return {"success": True, "receipt": {"criterion": "criterion", "passed": True}, "attempt_fence": attempt}

        def close(self):
            pass

    monkeypatch.setattr(client_module, "HubClient", FakeHubClient)
    arguments = {"action": "verify", "task_id": "task-123", "alias": "pytest-critical"}
    for _ in range(2):
        result = _call_local_ai_goal_task(arguments, "ses_opencode_123", r"C:\workspace", "a" * 32)
        assert result["success"] is True
        assert "attempt_fence" not in result

    posts = [call for call in calls if call[0] == "post"]
    assert len(posts) == 2
    assert posts[0][1] == "/api/agent-state/verification"
    assert posts[0][2] == {
        "action": "project_command", "root": r"C:\workspace", "task_id": "task-123",
        "session_id": "ses_opencode_123", "alias": "pytest-critical", "attempt_fence": attempt,
    }
    assert posts[0][4] == posts[1][4]
    assert len(posts[0][4]) == 32
