"""Regression tests for file-backed plan board MCP projections."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from local_ai_hub import mcp_server


class CoordBackend:
    def __init__(self, response):
        self.response = response

    def coord(self, **_payload):
        return self.response


def test_plan_board_view_keeps_all_cards_below_response_budget(monkeypatch, tmp_path):
    cards = [{"task_id": f"task_{index}", "title": f"Task {index}"} for index in range(60)]
    columns = {
        "planned": cards,
        "ready": [],
        "in_progress": [],
        "blocked": [],
        "source_ready": [],
        "done": [],
    }
    backend = CoordBackend({
        "success": True,
        "project_root": str(tmp_path),
        "git_branch": "master",
        "git_head": "abc123",
        "plan_filter": "plan_x",
        "columns": columns,
        "counts": {name: len(items) for name, items in columns.items()},
        "total_items": len(cards),
    })
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", backend)
    monkeypatch.setattr(
        mcp_server,
        "load_operational_mode",
        lambda *_args, **_kwargs: SimpleNamespace(mode="active", revision=1, degraded=False),
    )
    original_compact_result = mcp_server.compact_result
    compact_item_limits = []

    def capture_compact_limit(value, **kwargs):
        compact_item_limits.append(kwargs.get("max_items"))
        return original_compact_result(value, **kwargs)

    monkeypatch.setattr(mcp_server, "compact_result", capture_compact_limit)

    raw = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_board_view",
        "root": str(tmp_path),
        "plan_id": "plan_x",
        "max_response_tokens": 8192,
        "response_profile": "compact",
    }))
    content = raw[0][0] if isinstance(raw, tuple) else raw[0]
    result = json.loads(content.text)

    assert 60 in compact_item_limits, compact_item_limits
    assert result["success"] is True, result
    assert result["total_items"] == 60
    assert len(result["columns"]["planned"]) == 60
    assert "response_budget" not in result
    assert mcp_server.json_tokens({
        "content": [{"type": "text", "text": content.text}],
        "structuredContent": result,
        "isError": False,
    }) <= 8192


def test_board_cursor_does_not_skip_completed_cards(monkeypatch, tmp_path):
    monkeypatch.setattr(
        mcp_server, "load_operational_mode",
        lambda *_args, **_kwargs: SimpleNamespace(mode="active", revision=1, degraded=False),
    )
    cards = [{"task_id": f"done_{i}", "work_status": "completed"} for i in range(10)]
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", CoordBackend({
        "success": True, "project_root": str(tmp_path),
        "columns": {"done": cards}, "counts": {"done": 18},
        "offset": 5, "limit": 10, "total_items": 18, "returned_count": 10,
        "has_more": True, "next_offset": 15, "partial": True, "complete": False,
    }))
    _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_board_view", "root": str(tmp_path), "offset": 5, "limit": 10,
        "max_response_tokens": 8192, "response_profile": "compact",
    }))
    assert result["success"] is True, result
    rows = result["columns"]["done"]
    assert [row["task_id"] for row in rows] == [card["task_id"] for card in cards]
    assert len(rows) == result["returned_count"] == result["next_offset"] - result["offset"]


def test_board_walk_preserves_rich_cards_and_cursor(monkeypatch, tmp_path):
    class Board:
        def coord(self, *, offset, limit, **kwargs):
            end = min(offset + limit, 32)
            cards = [
                {"task_id": f"task_{i}", "work_status": "completed", "title": "Task " * 20,
                 "plan_file_revision": "a" * 64, "next_action": "next " * 48, "blocker": "x" * 240}
                for i in range(offset, end)
            ]
            return {
                "success": True, "project_root": str(tmp_path), "columns": {"done": cards},
                "counts": {"done": 32}, "offset": offset, "limit": limit, "total_items": 32,
                "returned_count": len(cards), "has_more": end < 32,
                "next_offset": end if end < 32 else None, "partial": end < 32, "complete": end == 32,
            }

    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", Board())
    monkeypatch.setattr(
        mcp_server, "load_operational_mode",
        lambda *_args, **_kwargs: SimpleNamespace(mode="active", revision=1, degraded=False),
    )
    seen = []
    while len(seen) < 32:
        _, page = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
            "action": "plan_board_view", "root": str(tmp_path), "limit": 50,
            "offset": len(seen), "max_response_tokens": 8192,
        }))
        assert page["success"] and page["returned_count"] > 0, page
        rows = page["columns"]["done"]
        assert len(rows) == page["returned_count"]
        seen.extend(row["task_id"] for row in rows)
        assert page["next_offset"] == (len(seen) if page["has_more"] else None)
    assert seen == [f"task_{i}" for i in range(32)]


def test_plan_board_view_marks_omitted_completed_cards(monkeypatch, tmp_path):
    cards = [{"task_id": f"done_{index}", "title": f"Completed {index}"} for index in range(10)]
    columns = {
        "planned": [],
        "ready": [],
        "in_progress": [],
        "blocked": [],
        "source_ready": [],
        "done": cards,
    }
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", CoordBackend({
        "success": True,
        "project_root": str(tmp_path),
        "git_branch": "master",
        "git_head": "abc123",
        "plan_filter": "plan_x",
        "columns": columns,
        "counts": {name: len(items) for name, items in columns.items()},
        "total_items": len(cards),
    }))
    monkeypatch.setattr(
        mcp_server,
        "load_operational_mode",
        lambda *_args, **_kwargs: SimpleNamespace(mode="active", revision=1, degraded=False),
    )

    raw = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_board_view",
        "root": str(tmp_path),
        "plan_id": "plan_x",
        "max_response_tokens": 8192,
        "response_profile": "compact",
    }))
    content = raw[0][0] if isinstance(raw, tuple) else raw[0]
    result = json.loads(content.text)

    assert result["success"] is True, result
    assert result["total_items"] == 10
    assert len(result["columns"]["done"]) == 8
    assert result["partial"] is True
    assert result["truncated"] is True
    assert result["complete"] is False
    assert result["omitted_fields"] == ["columns.done"]
    assert "exact task ID query" in result["next_action"]


def test_plan_list_does_not_report_omitted_fields_for_a_continuation_page(monkeypatch, tmp_path):
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", CoordBackend({
        "success": True,
        "plans": [{"id": "plan_0", "title": "Plan 0"}],
        "count": 1,
        "offset": 0,
        "limit": 1,
        "has_more": True,
        "next_offset": 1,
        "partial": True,
        "complete": False,
    }))
    _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_list",
        "root": str(tmp_path),
        "limit": 1,
        "offset": 0,
        "max_response_tokens": 1200,
        "response_profile": "minimal",
    }))

    assert result["success"] is True, result
    assert result["partial"] is True and result["has_more"] is True, result
    assert result["next_offset"] == 1
    assert "omitted_fields" not in result


@pytest.mark.parametrize("diagnostics_enabled", [False, True])
@pytest.mark.parametrize(("requested", "plan_count"), [(1200, 20), (4096, 50)])
def test_plan_list_returns_truthful_partial_page_within_response_budget(
    monkeypatch, tmp_path, requested, plan_count, diagnostics_enabled,
):
    plans = [
        {"id": f"plan_{index}", "title": f"Plan {index}", "description": "Plan details. " * 24}
        for index in range(plan_count)
    ]
    monkeypatch.setattr(mcp_server.FEATURES, "coord", True)
    monkeypatch.setattr(mcp_server, "CLIENT", CoordBackend({"success": True, "plans": plans}))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)
    monkeypatch.setattr(mcp_server, "agent_diagnostics_enabled", lambda _cfg, _args=None: diagnostics_enabled)
    content, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_list",
        "root": str(tmp_path),
        "limit": plan_count,
        "offset": 0,
        "max_response_tokens": requested,
        "response_profile": "minimal",
    }))
    assert result["success"] is True, result
    assert 0 < len(result["plans"]) <= plan_count
    assert result["has_more"] is (len(result["plans"]) < plan_count)
    assert result["partial"] is True and result["truncated"] is True
    if any("description" not in plan for plan in result["plans"]):
        assert result.get("omitted_fields") == ["plan descriptions and optional metadata"], result
    else:
        assert "omitted_fields" not in result
    assert result["offset"] == 0 and result["limit"] == plan_count
    assert result["count"] == len(result["plans"])
    assert result.get("next_offset") == (len(result["plans"]) if result["has_more"] else None)
    assert [item["id"] for item in result["plans"]] == [
        plan["id"] for plan in plans[:len(result["plans"])]]
    assert ("response_budget" in result) is diagnostics_enabled
    wire = {
        "content": [item.model_dump(mode="json", exclude_none=True) for item in content],
        "structuredContent": result,
        "isError": False,
    }
    assert mcp_server.json_tokens(wire) <= requested
