from local_ai_hub.mcp_server import _mcp_budget_payload


def test_inventory_budget_keeps_unreturned_rows_reachable():
    rows = [{"work_id": str(i), "root": "C:/repo", "state": "queued",
             "created_at": i, "updated_at": i} for i in range(120)]
    page = {"success": True, "kind": "work_orders", "items": rows[20:120],
            "count": 100, "returned_count": 100, "total": 120, "known_total": 120,
            "total_complete": True, "limit": 100, "offset": 20, "has_more": False,
            "next_offset": None, "scope": {"revision": "a" * 64, "partial": False}}
    _, result = _mcp_budget_payload("local_ai_coord",
        {"action": "operations_inventory", "max_response_tokens": 1024}, page)
    count = len(result["items"])
    assert 0 < count < 100
    assert result["items"] == rows[20:20 + count]
    assert result["next_offset"] == 20 + count
    assert result["has_more"] and result["returned_count"] == count
    assert result["scope"] == page["scope"] and result["total_complete"]
    assert result["known_total"] == 120


def test_catalog_budget_never_returns_a_truncated_cursor_page():
    page = {"success": True, "projects": [{"root": f"C:/repo/{i}", "plans": ["x" * 200]}
            for i in range(100)], "next_root_offset": 100, "registry_revision": "a" * 64}
    _, result = _mcp_budget_payload("local_ai_coord",
        {"action": "plan_catalog", "max_response_tokens": 1024}, page)
    assert result["success"] is False
    assert result["terminal"] and not result["retryable"]


def test_inventory_wire_preserves_http_offset_range():
    offset = 100_001
    rows = [{"work_id": str(i), "root": "C:/repo", "state": "queued"} for i in range(100)]
    page = {"success": True, "kind": "work_orders", "items": rows, "offset": offset,
            "limit": 100, "has_more": True, "next_offset": offset + 100,
            "total": offset + 200, "scope": {"revision": "a" * 64}}
    _, result = _mcp_budget_payload("local_ai_coord",
        {"action": "operations_inventory", "max_response_tokens": 1024}, page)
    count = len(result["items"])
    assert 0 < count < 100
    assert result["next_offset"] == offset + count
    assert result["pagination_limited"] is False
