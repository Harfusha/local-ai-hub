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
<<<<<<< HEAD
    monkeypatch.setattr(mcp_server, "agent_diagnostics_enabled", lambda _cfg, _args=None: diagnostics_enabled)
=======
    monkeypatch.setattr(mcp_server, "detailed_diagnostics_enabled", lambda _cfg: diagnostics_enabled)
    monkeypatch.setattr(mcp_server, "agent_diagnostics_enabled", lambda _cfg, _arguments: diagnostics_enabled)
>>>>>>> origin/feat/native-desktop-hub
    content, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
        "action": "plan_list",
        "root": str(tmp_path),
        "limit": plan_count,
        "offset": 0,
        "max_response_tokens": requested,
        "response_profile": "minimal",
    }))
<<<<<<< HEAD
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
=======

    assert result["success"] is False, result
    assert result.get("status_code") == 413, repr(result)
    assert "Reduce limit or narrow query" in result["error"]
    assert "plans" not in result
>>>>>>> origin/feat/native-desktop-hub
    budget = result["response_budget"]
    assert budget["requested_tokens"] == requested
    assert budget.get("rejected", False) is False
    if diagnostics_enabled:
        assert isinstance(budget["original_tokens"], int)
    else:
        assert "original_tokens" not in budget
    wire = {
        "content": [item.model_dump(mode="json", exclude_none=True) for item in content],
        "structuredContent": result,
        "isError": False,
    }
    assert budget["returned_tokens"] == mcp_server.json_tokens(wire) <= requested
