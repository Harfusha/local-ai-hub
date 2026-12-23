import asyncio
from unittest.mock import patch

from mcp.shared.memory import create_connected_server_and_client_session

from local_ai_hub import mcp_server
from local_ai_hub.mcp_response_budget import _explicit_budget_rejection


def test_work_submit_allows_small_budget_without_relaxing_other_mutations():
    assert _explicit_budget_rejection({"action": "submit", "max_response_tokens": 128}, "local_ai_work") is None
    assert _explicit_budget_rejection({"action": "submit", "max_response_tokens": 127}, "local_ai_work")["status_code"] == 400
    assert _explicit_budget_rejection({"action": "continue", "max_response_tokens": 128}, "local_ai_work")["status_code"] == 413


def test_work_submit_keeps_real_acknowledgement_and_conflict(tmp_path, monkeypatch, mcp_diagnostics_enabled):
    monkeypatch.setattr(mcp_server.FEATURES, "bounded_work_enabled", True)
    work_id = "wo_0123456789abcdef0123"
    for response in (
        {"success": True, "status": "queued", "work_id": work_id, "summary": "whole task accepted"},
        {"success": False, "status": "conflict", "work_id": work_id, "conflict": True,
         "terminal": True, "retryable": False, "error": "Existing request differs"},
    ):
        async def exercise():
            async with create_connected_server_and_client_session(mcp_server.mcp) as session:
                result = await session.call_tool("local_ai_work", {
                    "action": "submit", "root": str(tmp_path), "task": "Update fixture",
                    "work_id": work_id, "max_response_tokens": 128,
                })
                payload = result.structuredContent
                assert payload["success"] is response["success"]
                assert payload["work_id"] == work_id
                assert payload["status"] == response["status"]
                if not response["success"]:
                    assert payload["conflict"] is True
                    assert payload["retryable"] is False

        with patch("local_ai_hub.mcp_server.CLIENT.post", return_value=response) as post:
            asyncio.run(exercise())
        assert sum(call.args[0] == "/api/work-orders" for call in post.call_args_list) == 1


def test_oversized_work_identity_is_rejected_before_dispatch(tmp_path, monkeypatch, mcp_diagnostics_enabled):
    monkeypatch.setattr(mcp_server.FEATURES, "bounded_work_enabled", True)
    work_id = chr(0x4e00) * 128
    async def exercise():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            result = await session.call_tool("local_ai_work", {
                "action": "submit", "root": str(tmp_path), "task": "Update fixture",
                "work_id": work_id, "max_response_tokens": 128,
            })
            assert result.structuredContent.get("success") is False, result.structuredContent
            assert result.structuredContent.get("status_code") == 413, result.structuredContent
            assert result.structuredContent["operation_not_started"] is True

    with patch("local_ai_hub.mcp_server.CLIENT.post") as post:
        asyncio.run(exercise())
    assert not any(call.args[0] == "/api/work-orders" for call in post.call_args_list)


def test_work_acknowledgement_matches_persisted_queue(tmp_path, monkeypatch, mcp_diagnostics_enabled):
    import sqlite3
    from contextlib import closing

    from local_ai_hub.work_orchestrator import WorkOrchestrator

    root = tmp_path / "project"
    root.mkdir()
    (root / "a.txt").write_text("fixture", encoding="utf-8")
    manager = WorkOrchestrator({"work_orchestrator": {"enabled": True}}, tmp_path / "state",
                               services=None, commands=None, leases=None, artifacts=None)
    monkeypatch.setattr(manager, "_ensure_workers", lambda: None)
    monkeypatch.setattr(mcp_server.FEATURES, "bounded_work_enabled", True)
    work_id = "wo_0123456789abcdef0123"
    def post(path, payload, **_kwargs):
        assert path == "/api/work-orders"
        return manager.submit(payload)
    async def exercise():
        async with create_connected_server_and_client_session(mcp_server.mcp) as session:
            for _ in range(2):
                result = await session.call_tool("local_ai_work", {
                    "action": "submit", "root": str(root), "task": "Inspect fixture",
                    "work_id": work_id, "allowed_paths": ["a.txt"],
                    "permissions": {"edit": False}, "max_response_tokens": 128,
                })
                assert result.structuredContent["success"] is True, result.structuredContent
                assert result.structuredContent["work_id"] == work_id
                assert result.structuredContent["status"] == "queued"
    try:
        with patch("local_ai_hub.mcp_server.CLIENT.post", side_effect=post):
            asyncio.run(exercise())
        with closing(sqlite3.connect(manager.path)) as db:
            assert db.execute("SELECT COUNT(*) FROM work_orders").fetchone()[0] == 1
        assert (root / "a.txt").read_text(encoding="utf-8") == "fixture"
    finally:
        manager.close()
