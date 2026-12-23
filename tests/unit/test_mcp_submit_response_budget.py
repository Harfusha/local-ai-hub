import asyncio
from unittest.mock import patch

from mcp.shared.memory import create_connected_server_and_client_session

from local_ai_hub import mcp_server
from local_ai_hub.mcp_response_budget import _explicit_budget_rejection


def test_submit_budget_keeps_minimum_and_other_writes():
    assert _explicit_budget_rejection({"action": "submit", "max_response_tokens": 128}, "local_ai_task") is None
    assert _explicit_budget_rejection({"action": "submit", "max_response_tokens": 127}, "local_ai_task")["status_code"] == 400
    assert _explicit_budget_rejection({"action": "plan_create", "max_response_tokens": 128}, "local_ai_coord")["status_code"] == 413


def test_submit_returns_real_job_identity_at_small_budget(mcp_diagnostics_enabled, monkeypatch):
    monkeypatch.setattr(mcp_server.FEATURES, "async_jobs", True)
    response = {
        "success": True, "job_id": "123456789abcdef0123456789abcdef0",
        "trace_id": "abcdef0123456789abcdef0123456789", "task_id": "task_123456789abc",
        "state": "queued", "coalesced": False, "durability": "sqlite_committed",
        "admission": {"state": "accepted", "reason": "capacity_available"}, "admission_state": "accepted",
    }

    async def exercise():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            result = await session.call_tool("local_ai_task", {
                "action": "submit", "job_action": "reason", "task": "Compute 2 + 2",
                "max_response_tokens": 128,
            })
            assert result.structuredContent["success"] is True
            assert result.structuredContent["job_id"] == response["job_id"]
            assert result.structuredContent["state"] == "queued"
            assert result.structuredContent["coalesced"] is False
            assert result.structuredContent.get("durability") == "sqlite_committed", result.structuredContent

    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value=response) as post:
        asyncio.run(exercise())
    assert sum(call.args[0] == "/api/async-jobs" for call in post.call_args_list) == 1


def test_submit_replay_keeps_original_identity_without_resubmitting(mcp_diagnostics_enabled, monkeypatch):
    monkeypatch.setattr(mcp_server.FEATURES, "async_jobs", True)
    response = {"success": True, "job_id": "123456789abcdef0123456789abcdef0",
                "state": "running", "coalesced": True, "idempotent_replay": True,
                "durability": "sqlite_committed"}

    async def exercise():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            result = await session.call_tool("local_ai_task", {
                "action": "submit", "job_action": "reason", "task": "Compute 2 + 2",
                "request_id": "fixture-request", "max_response_tokens": 128,
            })
            payload = result.structuredContent
            assert payload["job_id"] == response["job_id"]
            assert payload["state"] == "running"
            assert payload["coalesced"] is True
            assert payload["idempotent_replay"] is True

    with patch("local_ai_hub.mcp_server.CLIENT.post", return_value=response) as post:
        asyncio.run(exercise())
    assert sum(call.args[0] == "/api/async-jobs" for call in post.call_args_list) == 1


def test_submit_conflict_and_unknown_are_not_reported_as_accepted(mcp_diagnostics_enabled, monkeypatch):
    monkeypatch.setattr(mcp_server.FEATURES, "async_jobs", True)
    for state, flag in (("conflict", "conflict"), ("outcome_unknown", "outcome_unknown")):
        response = {"success": False, "job_id": "123456789abcdef0123456789abcdef0",
                    "state": state, flag: True, "error": "Existing request cannot be replayed",
                    "terminal": True, "retryable": False}

        async def exercise():
            async with create_connected_server_and_client_session(mcp_server.mcp) as session:
                result = await session.call_tool("local_ai_task", {
                    "action": "submit", "job_action": "reason", "task": "Compute 2 + 2",
                    "request_id": "fixture-request", "max_response_tokens": 128,
                })
                payload = result.structuredContent
                assert payload["success"] is False
                assert payload["state"] == state and payload[flag] is True
                assert payload["retryable"] is False

        with patch("local_ai_hub.mcp_server.CLIENT.post", return_value=response) as post:
            asyncio.run(exercise())
        assert sum(call.args[0] == "/api/async-jobs" for call in post.call_args_list) == 1


def test_submit_ack_matches_persisted_queue_on_explicit_replay(tmp_path, monkeypatch, mcp_diagnostics_enabled):
    import sqlite3
    from contextlib import closing
    from types import SimpleNamespace

    from local_ai_hub.async_jobs import AsyncJobManager

    scheduler = SimpleNamespace(resource_status=lambda: {
        "available": True, "pressure_level": "nominal", "context_budget_factor": 1.0,
    })
    manager = AsyncJobManager(
        {"server": {"state_dir": str(tmp_path)}, "async_jobs": {"enabled": True}},
        scheduler=scheduler, artifacts=None, executor=lambda *_: {"success": True},
    )
    monkeypatch.setattr(manager, "_dispatch_background", lambda _job_id: None)
    monkeypatch.setattr(mcp_server.FEATURES, "async_jobs", True)

    def post(path, payload, **_kwargs):
        if path == "/api/async-jobs":
            return manager.submit(payload["job_action"], payload)
        return {"success": True}

    async def exercise():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            arguments = {"action": "submit", "job_action": "reason", "task": "Compute 2 + 2",
                         "request_id": "fixture-persisted-replay", "max_response_tokens": 128}
            first = (await session.call_tool("local_ai_task", arguments)).structuredContent
            replay = (await session.call_tool("local_ai_task", arguments)).structuredContent
            assert first["success"] is True and replay["success"] is True
            assert first["job_id"] == replay["job_id"]
            assert replay["idempotent_replay"] is True
            assert manager.status(first["job_id"])["state"] == "queued"
            with closing(sqlite3.connect(manager.path)) as db:
                assert db.execute("SELECT COUNT(*) FROM async_jobs").fetchone()[0] == 1

    try:
        with patch("local_ai_hub.mcp_server.CLIENT.post", side_effect=post):
            asyncio.run(exercise())
    finally:
        manager.close()
