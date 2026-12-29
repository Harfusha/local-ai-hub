"""Checkpoint readback and replay across independent app instances."""

import asyncio
import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from local_ai_hub import http_server
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_task_models import TaskCheckpoint
from local_ai_hub.app import LocalAIApp
from tests.agent_fixture_support import task_contract
from tests.test_http_route_operation_acceptance import running_http_hub


def _task_request(base, payload):
    request = Request(
        base + "/api/agent-state/tasks", data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        response = urlopen(request, timeout=15)
    except HTTPError as exc:
        response = exc
    with response:
        return response.status, json.load(response)


def test_checkpoint_replay_after_app_reopen(running_http_hub, tmp_path, monkeypatch):
    base, app = running_http_hub
    app.agent_tasks.create(
        task_contract("Checkpoint recovery"),
        ScopeContext(repository_id=str(tmp_path), task_id="checkpoint-reopen", session_id="session-reopen"),
        task_id="checkpoint-reopen", repo_root=str(tmp_path),
    )
    scope = {"root": str(tmp_path), "task_id": "checkpoint-reopen"}
    status, claimed = _task_request(base, {
        **scope, "action": "claim", "session_id": "session-reopen", "client_instance_id": "fixture-client",
    })
    assert status == 200, claimed
    status, initial = _task_request(base, {**scope, "action": "get"})
    assert status == 200, initial
    request = {
        **scope, "action": "checkpoint", "idempotency_key": "checkpoint-once",
        "session_id": "session-reopen", "attempt_fence": claimed["attempt_fence"],
        "expected_binding_revision": initial["task"]["binding_revision"],
        "expected_revision": initial["task"]["checkpoint_revision"],
        "checkpoint": TaskCheckpoint(phase="review", next_action="verify", state_data={"step": 1}).to_dict(),
    }
    status, first = _task_request(base, request)
    assert status == 200, first

    reopened = LocalAIApp(str(tmp_path / "config.toml"))
    previous = http_server.APP
    try:
        http_server.APP = reopened
        status, recovered = _task_request(base, {**scope, "action": "get"})
        assert status == 200, recovered
        assert recovered["task"]["checkpoint"]["state_data"]["step"] == 1
        assert recovered["task"]["checkpoint"] == first["task"]["checkpoint"]
        status, replay = _task_request(base, request)
        assert status == 200, replay
        assert replay["task"]["updated_at"] == recovered["task"]["updated_at"]
        from local_ai_hub import mcp_server
        from local_ai_hub.client import HubClient
        from local_ai_hub.features import FeatureSet

        client = HubClient(config_path=str(tmp_path / "config.toml"), auto_start=False)
        client.base_url = base
        from urllib.parse import urlsplit
        client._http_port = urlsplit(base).port
        monkeypatch.setattr(mcp_server, "CLIENT", client)
        monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({"features": {"tasks": True}}))
        reply = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
            "action": "task_checkpoint", **scope, "idempotency_key": "checkpoint-once",
            "session_id": "session-reopen", "attempt_fence": replay["attempt_fence"],
            "expected_binding_revision": initial["task"]["binding_revision"],
            "expected_revision": request["expected_revision"], "checkpoint": request["checkpoint"],
        }))
        assert reply[1]["success"] is True, reply[1]
        status, conflict = _task_request(base, {
            **request, "attempt_fence": reply[1].get("attempt_fence", replay["attempt_fence"]),
            "idempotency_key": "different-key",
        })
        assert status == 409, conflict
    finally:
        http_server.APP = previous
        reopened.close()
