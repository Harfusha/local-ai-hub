from __future__ import annotations

import asyncio
import copy
import json
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_fixture_support import bootstrap_project, task_contract
from local_ai_hub import mcp_server
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import TaskCheckpoint
from local_ai_hub.operation_contracts import TASK_FENCE_MUTATION_ACTIONS, validate_operation_arguments
from local_ai_hub.operational_mode import OperationalModeSnapshot
from local_ai_hub.token_accounting import json_tokens


def _fence(task_id: str = "task-1") -> dict:
    return {
        "resource": "/state/agent_state.sqlite", "work_id": task_id,
        "attempt_id": "a" * 32, "owner_id": "agent:client-1",
        "fencing_token": 1, "expires_at": 2000.0, "scope_id": "project:session-1",
    }


def _checkpoint() -> dict:
    return TaskCheckpoint(phase="implement", next_action="verify the task").to_dict()


@pytest.fixture
def active_mcp(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server.FEATURES, "agent_os", True)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda *_: OperationalModeSnapshot("active", 1, None))
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_: None)


def _call(arguments: dict) -> dict:
    raw = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", arguments))
    if isinstance(raw, tuple) and isinstance(raw[1], dict):
        return raw[1]
    contents = raw[0] if isinstance(raw, tuple) else raw
    return json.loads(next(item.text for item in contents if item.type == "text"))


@pytest.mark.parametrize("action", sorted(TASK_FENCE_MUTATION_ACTIONS))
def test_task_mutations_forward_explicit_session_and_fence(
    action: str, active_mcp, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    calls = []
    fence = _fence()
    renewed = {**fence, "expires_at": 2300.0}

    def coord(**arguments):
        calls.append(arguments)
        return {"success": True, "task_id": "task-1", "attempt_fence": renewed}

    def post(_path, arguments, **_kwargs):
        return coord(**arguments)

    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(coord=coord, post=post))
    arguments = {
        "action": action, "task_id": "task-1", "root": str(tmp_path),
        "session_id": "session-1", "attempt_fence": fence,
    }
    if action == "task_checkpoint":
        arguments["checkpoint"] = _checkpoint()
    response = mcp_server.local_ai_coord(**arguments)

    assert response["success"] is True, response
    assert len(calls) == 1
    assert calls[0]["session_id"] == "session-1"
    assert calls[0]["attempt_fence"] == fence
    assert response["attempt_fence"] == renewed


@pytest.mark.parametrize("field,value", [
    ("session_id", "other-session"),
    ("attempt_fence", {**_fence(), "fencing_token": 2}),
    ("expected_binding", {"goal": "same task", "session_id": "other-session"}),
])
def test_opencode_metadata_rejects_conflicting_explicit_identity(
    field: str, value, active_mcp, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    calls = []
    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(coord=lambda **args: calls.append(args)))
    monkeypatch.setitem(mcp_server._OPENCODE_TASK_ATTEMPT_FENCES, ("session-1", "task-1"), _fence())
    session = mcp_server._CURRENT_OPENCODE_SESSION_ID.set("session-1")
    instance = mcp_server._CURRENT_OPENCODE_CLIENT_INSTANCE_ID.set("client-1")
    try:
        result = mcp_server.local_ai_coord(
            action="task_resume", task_id="task-1", root=str(tmp_path), **{field: value},
        )
    finally:
        mcp_server._CURRENT_OPENCODE_CLIENT_INSTANCE_ID.reset(instance)
        mcp_server._CURRENT_OPENCODE_SESSION_ID.reset(session)
    assert result["success"] is False
    assert result["status_code"] == 409
    assert "conflicts" in result["error"]
    assert calls == []


def test_opencode_claim_rejects_conflicting_client_instance(active_mcp, monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(coord=lambda **args: calls.append(args)))
    session = mcp_server._CURRENT_OPENCODE_SESSION_ID.set("session-1")
    instance = mcp_server._CURRENT_OPENCODE_CLIENT_INSTANCE_ID.set("client-1")
    try:
        result = mcp_server.local_ai_coord(
            action="task_claim", task_id="task-1", root=str(tmp_path), client_instance_id="other-client",
        )
    finally:
        mcp_server._CURRENT_OPENCODE_CLIENT_INSTANCE_ID.reset(instance)
        mcp_server._CURRENT_OPENCODE_SESSION_ID.reset(session)
    assert result["success"] is False
    assert "conflicts" in result["error"]
    assert calls == []


@pytest.mark.parametrize("patch", [
    {"fencing_token": True}, {"expires_at": float("inf")}, {"attempt_id": "short"},
    {"unsupported": "value"}, {"scope_id": None},
])
def test_attempt_fence_schema_rejects_malformed_values(patch):
    error = validate_operation_arguments("local_ai_coord", "task_resume", {
        "root": "/project", "task_id": "task-1", "session_id": "session-1",
        "attempt_fence": {**_fence(), **patch},
    })
    assert error is not None
    assert "attempt_fence" in error


@pytest.mark.parametrize("field,value", [
    ("session_id", "session-1"), ("attempt_fence", _fence()), ("client_instance_id", "client-1"),
])
def test_task_create_does_not_accept_task_attempt_credentials(field, value, tmp_path):
    error = validate_operation_arguments("local_ai_coord", "task_create", {
        "root": str(tmp_path), "contract": task_contract("create task").to_dict(), field: value,
    })
    assert error is not None
    assert field in error


@pytest.fixture
def live_task_api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, active_mcp, request):
    from local_ai_hub import http_server
    from local_ai_hub.client import HubClient
    from local_ai_hub.http_server import LocalAIApp

    root = tmp_path / "project"
    root.mkdir()
    subprocess.run(["git", "init", "--quiet", str(root)], check=True, timeout=15)
    bootstrap_project(root)
    (root / "README.md").write_text("Explicit task fence fixture\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "."], check=True, timeout=15)
    subprocess.run([
        "git", "-C", str(root), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "--quiet", "-m", "bootstrap",
    ], check=True, timeout=15)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    config = tmp_path / "config.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nbind = "127.0.0.1"\n'
        f'port = {server.server_port}\nstate_dir = "{(tmp_path / "state").as_posix()}"\n'
        '\n[agent_state]\nenabled = true\n\n[code_intelligence]\nenabled = false\n'
        f'\n[security]\nallowed_roots = ["{root.as_posix()}"]\n'
        + ('\n[telemetry]\nmode = "full"\n' if getattr(request, "param", False) else ""), encoding="utf-8",
    )
    app = LocalAIApp(str(config))
    monkeypatch.setattr(http_server, "APP", app)
    client = HubClient(config_path=str(config), auto_start=False)
    client.agent = "agent"
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield app, client, root
    finally:
        client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        app.close()


def test_generic_mcp_create_and_verify_without_receipt(live_task_api, monkeypatch):
    app, _client, root = live_task_api
    posts = []
    original_post = mcp_server.CLIENT.post

    def record_post(path, *args, **kwargs):
        posts.append(path)
        return original_post(path, *args, **kwargs)

    monkeypatch.setattr(mcp_server.CLIENT, "post", record_post)
    contract = task_contract("Create and verify an isolated task")
    created = _call({
        "action": "task_create", "root": str(root), "task_id": "created-through-mcp",
        "contract": contract.to_dict(), "max_response_tokens": 4096,
    })
    assert created["success"] is True, created
    task = app.agent_tasks.get("created-through-mcp")
    assert task.contract.goal == contract.goal
    result = _call({
        "action": "verify_completion", "root": str(root), "task_id": task.task_id,
        "max_response_tokens": 4096,
    })
    assert result["success"] is True, result
    assert result["completion"]["complete"] is False, result
    assert result["completion"]["unsatisfied_criteria"], result
    assert "/api/agent-state/verification" in posts, posts
    assert app.agent_tasks.get(task.task_id).status == task.status


def test_generic_mcp_claim_checkpoint_and_stale_fence_rejection(live_task_api):
    app, _client, root = live_task_api
    task_id, session_id = "generic-mcp-task", "generic-mcp-session"
    contract = task_contract("Advance a session-bound task")
    app.agent_tasks.create(
        contract, ScopeContext(session_id=session_id, task_id=task_id),
        task_id=task_id, actor="agent", repo_root=str(root),
    )
    now = [1000.0]
    app.agent_tasks.fencing_store._clock = lambda: now[0]
    claim = _call({
        "action": "task_claim", "root": str(root), "task_id": task_id,
        "session_id": session_id, "client_instance_id": "generic-instance", "max_response_tokens": 2048,
    })
    assert claim["success"] is True, claim
    fence = claim["attempt_fence"]
    assert fence["scope_id"] == f"project:{session_id}"
    assert fence["owner_id"] == "agent:generic-instance"
    current = _call({
        "action": "task_get", "root": str(root), "task_id": task_id, "max_response_tokens": 2048,
    })
    assert current["success"] is True, current
    checkpoint = _checkpoint()
    checkpoint["state_data"]["memory_audit"] = {
        "used_ids": [], "not_used_reason": "No reusable memory is relevant to this fixture.",
    }
    arguments = {
        "action": "task_checkpoint", "root": str(root), "task_id": task_id,
        "session_id": session_id, "attempt_fence": fence, "checkpoint": checkpoint,
        "expected_revision": current["task"]["checkpoint_revision"],
        "expected_binding": {"goal": contract.goal, "session_id": session_id},
        "expected_root": str(root), "expected_criteria": list(contract.acceptance_criteria),
        "idempotency_key": "generic-checkpoint-1", "max_response_tokens": 2048,
    }
    now[0] += 10
    checkpointed = _call(arguments)
    assert checkpointed["success"] is True, checkpointed
    renewed = checkpointed["attempt_fence"]
    assert renewed["expires_at"] > fence["expires_at"]
    assert app.agent_tasks.get(task_id, repo_root=str(root)).checkpoint.phase == "implement"

    now[0] += 301
    stale = _call({
        "action": "task_heartbeat", "root": str(root), "task_id": task_id,
        "session_id": session_id, "attempt_fence": renewed, "max_response_tokens": 2048,
    })
    assert stale["success"] is False, stale
    assert stale["error_code"] == "task_fence_lost"
    assert stale["mutation_applied"] is False


def _memory_bound_task(app, root, *, task_id="generic-binding-task", criteria=("test",)):
    from local_ai_hub.agent_identity import AgentScope
    from local_ai_hub.agent_memory import MemoryKind, MemoryRecord

    app.agent_memory.record(MemoryRecord.create(
        kind=MemoryKind.FINDING, scope=AgentScope.GLOBAL,
        key="generic_binding_task", value="Review current sources before completing this generic binding task.",
    ))
    task = app.agent_tasks.create(
        task_contract("Complete a generic binding task", acceptance_criteria=criteria),
        ScopeContext(session_id="generic-binding-session", task_id=task_id),
        task_id=task_id, actor="agent", repo_root=str(root),
    )
    assert task.checkpoint.state_data.get("memory_context"), task.checkpoint
    claimed = _call({
        "action": "task_claim", "root": str(root), "task_id": task_id,
        "session_id": task.context.session_id, "client_instance_id": "generic-binding-client",
        "max_response_tokens": 4096,
    })
    assert claimed["success"] is True, claimed
    current = _call({"action": "task_get", "root": str(root), "task_id": task_id, "max_response_tokens": 4096})
    assert current["success"] is True, current
    assert "contract" not in current["task"]
    assert current["task"]["binding_revision"] == claimed["task"]["binding_revision"]
    return task, claimed["attempt_fence"], current["task"]


def _bound_checkpoint(root, task, fence, current, key):
    return {
        "action": "task_checkpoint", "root": str(root), "task_id": task.task_id,
        "session_id": task.context.session_id, "attempt_fence": fence,
        "expected_revision": current["checkpoint_revision"],
        "expected_binding_revision": current["binding_revision"],
        "idempotency_key": key, "max_response_tokens": 4096,
        "checkpoint": TaskCheckpoint(
            phase="verification", next_action="Verify current source",
            state_data={"memory_audit": {"used_ids": [], "not_used_reason": "The fixture verifies current source directly."}},
        ).to_dict(),
    }


def test_generic_memory_private_binding_claim_checkpoint_resume_and_complete(live_task_api):
    app, _client, root = live_task_api
    (root / ".local-ai.toml").write_text(
        '[commands]\ntest = "python -m pytest -q test_binding_flow.py"\n[verification_rules]\ntest = ["test"]\n',
        encoding="utf-8",
    )
    (root / "test_binding_flow.py").write_text("def test_binding_flow():\n    assert 2 + 2 == 4\n", encoding="utf-8")
    task, fence, current = _memory_bound_task(app, root)
    checkpointed = _call(_bound_checkpoint(root, task, fence, current, "generic-binding-checkpoint"))
    assert checkpointed["success"] is True, checkpointed
    resumed = _call({
        "action": "task_resume", "root": str(root), "task_id": task.task_id,
        "session_id": task.context.session_id, "attempt_fence": checkpointed["attempt_fence"],
        "expected_binding_revision": current["binding_revision"],
        "idempotency_key": "generic-binding-resume", "max_response_tokens": 4096,
    })
    assert resumed["success"] is True, resumed
    refreshed = _call({"action": "task_get", "root": str(root), "task_id": task.task_id, "max_response_tokens": 4096})
    assert refreshed["task"]["binding_revision"] == current["binding_revision"]
    audited = _call(_bound_checkpoint(root, task, resumed["attempt_fence"], refreshed["task"], "generic-binding-audit"))
    assert audited["success"] is True, audited
    validation = app.commands.run_project_command("test", str(root), task_id=task.task_id, criterion="test", timeout=30, force=True)
    assert validation["success"] is True and validation.get("verification_receipt"), validation
    completed = _call({
        "action": "task_complete", "root": str(root), "task_id": task.task_id,
        "session_id": task.context.session_id, "attempt_fence": audited["attempt_fence"],
        "expected_binding_revision": current["binding_revision"],
        "idempotency_key": "generic-binding-complete", "max_response_tokens": 4096,
    })
    assert completed["success"] is True, completed
    assert app.agent_tasks.get(task.task_id).status.value == "completed"


@pytest.mark.parametrize("timing", ["before_request", "before_persistence"])
def test_binding_digest_rejects_contract_edit_with_unchanged_checkpoint(live_task_api, monkeypatch, timing):
    from local_ai_hub.agent_task_binding import task_binding_revision
    from local_ai_hub.agent_task_mutation import _checkpoint_revision
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore

    app, _client, root = live_task_api
    task, fence, current = _memory_bound_task(app, root)
    before_events = len(app.agent_state.events(f"task:{task.task_id}"))

    def change_contract():
        canonical = RepoKnowledgeStore(root)
        saved = canonical.get("task", task.task_id, verify_sources=False)
        record = copy.deepcopy(saved["record"])
        record["payload"]["contract"]["description"] = "Operator revised the binding without changing progress."
        assert canonical.save(record, expected_revision=saved["revision"], owner="operator",
                              idempotency_key="external-contract-edit", authorize_write=lambda: True)["success"]
        changed = app.agent_tasks.get(task.task_id, repo_root=str(root))
        assert _checkpoint_revision(changed.checkpoint) == current["checkpoint_revision"]
        assert task_binding_revision(changed) != current["binding_revision"]

    if timing == "before_request":
        change_contract()
    else:
        checkpoint = app.agent_tasks.checkpoint
        def change_before_persistence(*args, **kwargs):
            change_contract()
            return checkpoint(*args, **kwargs)
        monkeypatch.setattr(app.agent_tasks, "checkpoint", change_before_persistence)
    result = _call(_bound_checkpoint(root, task, fence, current, "reject-changed-binding"))
    assert result["success"] is False, result
    if timing == "before_request":
        assert result["mutation_applied"] is False, result
    assert "binding" in result["error"]
    assert len(app.agent_state.events(f"task:{task.task_id}")) == before_events
    assert app.agent_tasks.get(task.task_id).checkpoint.phase != "verification"


def test_generic_binding_digest_cancellation_and_explicit_conflict(live_task_api):
    app, _client, root = live_task_api
    task, fence, current = _memory_bound_task(app, root)
    arguments = {
        "action": "task_transition", "status": "cancelled", "reason": "Operator stopped the task",
        "root": str(root), "task_id": task.task_id, "session_id": task.context.session_id,
        "attempt_fence": fence, "expected_binding_revision": current["binding_revision"],
        "idempotency_key": "generic-binding-cancel", "max_response_tokens": 4096,
    }
    rejected = _call({**arguments, "expected_criteria": ["different criteria"]})
    assert rejected["success"] is False and rejected["mutation_applied"] is False, rejected
    assert app.agent_tasks.get(task.task_id).status.value == "planned"
    cancelled = _call(arguments)
    assert cancelled["success"] is True, cancelled
    assert app.agent_tasks.get(task.task_id).status.value == "cancelled"


def test_binding_digest_is_rechecked_inside_same_status_replay(live_task_api, monkeypatch):
    from local_ai_hub.agent_tasks import ConcurrentTaskUpdateError, TaskStatus
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore

    app, _client, root = live_task_api
    task, _fence_value, current = _memory_bound_task(app, root)
    app.agent_tasks.transition(
        task.task_id, TaskStatus.CANCELLED, actor="agent", reason="Stop the task",
        idempotency_key="cancel-before-replay", expected_binding_revision=current["binding_revision"],
    )
    before_events = len(app.agent_state.events(f"task:{task.task_id}"))
    replay = app.agent_tasks._replay_same_status_transition

    def revise_before_serialized_replay(*args, **kwargs):
        canonical = RepoKnowledgeStore(root)
        saved = canonical.get("task", task.task_id, verify_sources=False)
        record = copy.deepcopy(saved["record"])
        record["payload"]["contract"]["description"] = "Operator revised the terminal task contract."
        assert canonical.save(record, expected_revision=saved["revision"], owner="operator",
                              idempotency_key="terminal-contract-edit", authorize_write=lambda: True)["success"]
        app.agent_tasks.get(task.task_id, repo_root=str(root))
        return replay(*args, **kwargs)

    monkeypatch.setattr(app.agent_tasks, "_replay_same_status_transition", revise_before_serialized_replay)
    with pytest.raises(ConcurrentTaskUpdateError, match="binding revision changed"):
        app.agent_tasks.transition(
            task.task_id, TaskStatus.CANCELLED, actor="agent", reason="Stop the task",
            idempotency_key="cancel-before-replay", expected_binding_revision=current["binding_revision"],
        )
    assert len(app.agent_state.events(f"task:{task.task_id}")) == before_events


@pytest.mark.parametrize("channel", ["explicit", "opencode"])
def test_claim_response_budget_rejection_does_not_acquire_or_adopt(
    live_task_api, monkeypatch: pytest.MonkeyPatch, channel: str,
) -> None:
    from contextlib import closing
    from mcp.server.lowlevel.server import request_ctx
    from local_ai_hub.sqlite_support import connect_sqlite

    app, client, root = live_task_api
    task_id = "bounded-claim-task"
    session_id = "s" * 256
    client_instance = "c" * (128 if channel == "explicit" else 32)
    client.agent = "actor-" + "a" * 256
    app.agent_tasks.create(
        task_contract("Retain ownership until the claim is deliverable"),
        ScopeContext(session_id=session_id, task_id=task_id),
        task_id=task_id, actor="previous-owner", repo_root=str(root),
    )
    before = app.agent_tasks.get(task_id, repo_root=str(root)).to_dict()
    state_file = root / ".local-ai-hub" / "agent-os" / "tasks" / f"{task_id}.json"
    before_bytes = state_file.read_bytes()
    fencing = app.agent_tasks.fencing_store

    def attempts():
        with closing(connect_sqlite(fencing.path, read_only=True)) as connection:
            return connection.execute("SELECT COUNT(*) FROM writer_fence_attempts").fetchone()[0]

    before_attempts = attempts()
    calls = []
    original_claim = fencing.claim_attempt

    def claim_attempt(*args, **kwargs):
        calls.append((args, kwargs))
        return original_claim(*args, **kwargs)

    monkeypatch.setattr(fencing, "claim_attempt", claim_attempt)
    arguments = {
        "action": "task_claim", "root": str(root), "task_id": task_id,
        "owner": client.agent, "max_response_tokens": 512,
    }
    context = None
    if channel == "explicit":
        arguments.update(session_id=session_id, client_instance_id=client_instance)
    else:
        context = request_ctx.set(SimpleNamespace(meta={
            "ai.opencode/sessionID": session_id,
            "ai.opencode/clientInstanceID": client_instance,
        }))
    try:
        rejected = _call(arguments)
    finally:
        if context is not None:
            request_ctx.reset(context)
    assert rejected["success"] is False, rejected
    assert rejected.get("mutation_applied") is False, rejected
    assert rejected.get("operation_not_started") is True, rejected
    assert rejected["next_action"] == "request_larger_response_budget"
    assert calls == []
    assert attempts() == before_attempts
    assert state_file.read_bytes() == before_bytes
    assert app.agent_tasks.get(task_id, repo_root=str(root)).to_dict() == before
    assert (session_id, task_id) not in mcp_server._OPENCODE_TASK_ATTEMPT_FENCES

    # Raising the budget uses the same task/session/client identities.
    arguments["max_response_tokens"] = 8192
    if channel == "opencode":
        context = request_ctx.set(SimpleNamespace(meta={
            "ai.opencode/sessionID": session_id,
            "ai.opencode/clientInstanceID": client_instance,
        }))
    try:
        accepted = _call(arguments)
    finally:
        if channel == "opencode":
            request_ctx.reset(context)
    assert accepted["success"] is True, accepted
    assert len(calls) == 1
    assert app.agent_tasks.get(task_id, repo_root=str(root)).owner == client.agent
    if channel == "explicit":
        assert accepted["attempt_fence"]["owner_id"] == f"{client.agent}:{client_instance}"
    else:
        retained = mcp_server._OPENCODE_TASK_ATTEMPT_FENCES[(session_id, task_id)]
        assert retained["work_id"] == task_id
        assert "attempt_fence" not in accepted
        monkeypatch.delitem(mcp_server._OPENCODE_TASK_ATTEMPT_FENCES, (session_id, task_id))


@pytest.mark.parametrize("profile", ["minimal", "compact", "delta", "debug"])
def test_budgeted_adoption_response_keeps_explicit_fence(active_mcp, monkeypatch, tmp_path, profile):
    fence = _fence()
    task = {
        "task_id": "task-1", "status": "planned", "checkpoint": {
            **_checkpoint(), "state_data": {"memory_context": {
                "schema_version": 2, "context": {"task_id": "task-1"},
                "items": [{"text": "large memory advice " * 1000}], "warnings": [],
            }},
        },
    }
    response = {"success": True, "task": task, "attempt_fence": fence}
    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(coord=lambda **_: copy.deepcopy(response)))
    raw = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "task_claim", "root": str(tmp_path), "task_id": "task-1",
        "session_id": "session-1", "client_instance_id": "client-1",
        "max_response_tokens": 512, "response_profile": profile, "reuse_key": f"explicit-fence-{profile}",
    }))
    contents, structured = raw if isinstance(raw, tuple) else (raw, None)
    public_text = next(item.text for item in contents if item.type == "text")
    result = json.loads(public_text)
    wire = {"content": [{"type": "text", "text": public_text}]}
    if structured is not None:
        wire.update(structuredContent=structured, isError=False)
    assert result["success"] is True, result
    assert result["attempt_fence"] == fence
    assert result["partial"] is True
    assert "response_budget" not in result
    if structured is not None:
        assert "response_budget" not in structured
        assert structured["attempt_fence"] == fence
    assert json_tokens(wire) <= 512


def test_mcp_session_checkpoint_forwards_checkpoint_revision_and_propagates_stale_conflict(
    active_mcp, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    checkpoint_revision = "a" * 64
    binding_revision = "b" * 64
    fence = _fence()
    calls = []

    def coord(**arguments):
        calls.append(arguments)
        if arguments["action"] == "task_get":
            return {
                "success": True,
                "task": {
                    "task_id": "task-1",
                    "status": "active",
                    "checkpoint_revision": checkpoint_revision,
                    "binding_revision": binding_revision,
                    "checkpoint": {"state_data": {}},
                },
            }
        return {
            "success": False,
            "status_code": 409,
            "error_code": "task_checkpoint_revision_mismatch",
            "error": "checkpoint revision conflict",
            "terminal": True,
            "retryable": False,
            "mutation_applied": False,
        }

    monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(coord=coord))
    root = str(tmp_path.resolve())
    task = _call({"action": "task_get", "task_id": "task-1", "root": root})
    returned_revision = task["task"]["checkpoint_revision"]
    assert returned_revision == checkpoint_revision

    response = _call({
        "action": "task_checkpoint",
        "task_id": "task-1",
        "root": root,
        "session_id": "session-1",
        "attempt_fence": fence,
        "checkpoint": _checkpoint(),
        "expected_revision": returned_revision,
        "expected_binding_revision": task["task"]["binding_revision"],
        "idempotency_key": "checkpoint-1",
    })

    assert len(calls) == 2
    assert calls[1]["expected_revision"] == returned_revision
    assert calls[1]["expected_binding_revision"] == binding_revision
    assert calls[1]["session_id"] == "session-1"
    assert calls[1]["attempt_fence"] == fence
    assert calls[1]["idempotency_key"] == "checkpoint-1"
    assert response["status_code"] == 409
    assert response["error_code"] == "task_checkpoint_revision_mismatch"
    assert response["mutation_applied"] is False
    assert response["terminal"] is True and response["retryable"] is False
