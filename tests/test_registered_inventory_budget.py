import pytest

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


def test_catalog_budget_returns_complete_root_prefix_with_continuation():
    projects = [{"root": f"C:/repo/{i}", "state": "loaded", "has_more_plans": False,
                 "plans": [{"id": f"plan_{i}", "title": "bounded metadata " * 35}]}
                for i in range(6)]
    page = {"success": True, "scope": "all_projects", "projects": projects,
            "root_offset": 4, "page_root_count": 6, "registration_snapshot_complete": True,
            "registry_revision": "a" * 64, "next_root_offset": None,
            "next_plan_offset": None, "next_plan_revision": None, "checked_count": 6,
            "unavailable_count": 0, "excluded_count": 0, "unknown_count": 0}
    _, result = _mcp_budget_payload("local_ai_coord",
        {"action": "plan_catalog", "max_response_tokens": 1024}, page)
    count = len(result["projects"])
    assert 0 < count < len(projects)
    assert result["projects"] == projects[:count]
    assert result["next_root_offset"] == 4 + count
    assert result["next_plan_offset"] is None
    assert result["registry_revision"] == page["registry_revision"]
    assert result["checked_count"] == count and result["partial"] is True
    assert result["truncated"] is True
    assert result["next_root_offset"] is not None


@pytest.mark.parametrize("profile", ["compact", "minimal"])
def test_catalog_budget_continues_inside_a_root_at_observed_file_offsets(tmp_path, monkeypatch, profile):
    import asyncio
    import json
    from types import SimpleNamespace
    from local_ai_hub import mcp_server, project_config, registered_plan_catalog as catalog
    from local_ai_hub.registered_project_snapshot import RegisteredProjectRow, RegisteredProjectSnapshot

    root = tmp_path / "repo"
    plans = root / ".local-ai-hub" / "plans"
    plans.mkdir(parents=True)
    (plans / "000-invalid.plan.json").write_text("{", encoding="utf-8")
    for i in range(12):
        plan_id = f"plan_{i:02}"
        (plans / f"{plan_id}.plan.json").write_text(json.dumps({
            "schema_version": 1, "id": plan_id, "title": "word " * 48,
            "lifecycle": "active", "tasks": {},
        }), encoding="utf-8")
    (plans / "plan_04x-invalid.plan.json").write_text("{", encoding="utf-8")
    snapshot = RegisteredProjectSnapshot(1, (RegisteredProjectRow(str(root), 1.),), True, "a" * 64)
    monkeypatch.setattr(catalog, "registered_project_roots", lambda *a, **k: snapshot)
    monkeypatch.setattr(project_config, "_git_common_dir", lambda _root: None)
    config = {"security": {"allowed_roots": [str(tmp_path)]}}
    ids, offset, revision = [], 0, None
    for _ in range(15):
        status, page = catalog.build_plan_catalog(
            config, object(), registry_revision=snapshot.revision if offset else None,
            plan_offset=offset, plan_revision=revision,
        )
        assert status == 200
        monkeypatch.setattr(mcp_server, "CLIENT", SimpleNamespace(coord=lambda **kwargs: page))
        monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda *a, **k: None)
        _, wire = asyncio.run(mcp_server.mcp.call_tool("local_ai_coord", {
            "action": "plan_catalog", "max_response_tokens": 1024, "response_profile": profile,
        }))
        assert wire["success"], (offset, wire)
        row = wire["projects"][0]
        assert "_plan_cursors" not in row
        assert "_plan_directory_revision" not in row
        ids.extend(plan["id"] for plan in row["plans"])
        if wire["next_plan_offset"] is None:
            break
        assert wire["next_plan_offset"] > offset
        offset, revision = wire["next_plan_offset"], wire["next_plan_revision"]
    else:
        raise AssertionError("catalog did not finish")
    assert ids == [f"plan_{i:02}" for i in range(12)]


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
