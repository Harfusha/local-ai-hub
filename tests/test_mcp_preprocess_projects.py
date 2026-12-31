from local_ai_hub import mcp_server
from local_ai_hub.mcp_tools_repo import _preprocess_projects_page


def page_for(rows, offset, limit):
    import hashlib
    import json

    rows = sorted(rows, key=lambda row: row["root"])
    revision = hashlib.sha256(json.dumps([row["root"] for row in rows]).encode()).hexdigest()
    end = min(offset + limit, len(rows))
    return {"success": True, "scope": "all_projects", "projects": rows[offset:end],
            "inventory_revision": revision, "revision_scope": "registered_roots",
            "total_projects": len(rows), "offset": offset, "next_offset": end if end < len(rows) else None}


def test_scoped_status_preserves_explicit_empty_projects_only(tmp_path, monkeypatch):
    import asyncio
    import json

    from local_ai_hub.features import FeatureSet
    from local_ai_hub.operational_mode import OperationalModeSnapshot

    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({"features": {"repo": True, "preprocessing": True}}))
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _: OperationalModeSnapshot("active", 1, None))
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_: None)
    payload = {"success": True, "enabled": False}
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *_a, **_kw: dict(payload))
    for enabled in (False, True):
        for profile in ("compact", "minimal", "delta"):
            for explicit in (True, False):
                payload.clear()
                payload.update(success=True, enabled=enabled)
                if explicit:
                    payload["projects"] = []
                content, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
                    "action": "preprocess_status", "root": str(tmp_path),
                    "response_profile": profile, "max_response_tokens": 950,
                }))
                assert json.loads(content[0].text) == result
                assert result["success"] is True and result["enabled"] is enabled
                if explicit:
                    assert result["projects"] == []
                else:
                    assert "projects" not in result


def test_scoped_project_recovery_survives_wire_pressure(tmp_path, monkeypatch):
    import asyncio
    import json
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.operational_mode import OperationalModeSnapshot

    root = str(tmp_path)
    row = {
        "root": root, "workspace": "fixture", "phase": "inventory", "status": "error",
        "error_code": "inventory_incomplete", "recovery_action": "wait_for_retry",
        "retry_in_seconds": 21, "paused": False, "root_available": True, "files": 0,
        "inventory_size_gap": True,
        "waiting_reason": "Inventory incomplete (time_limit); automatic retry scheduled",
        "stats": {"other": "private_fixture" * 1000},
    }
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({"features": {"repo": True, "preprocessing": True}}))
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _: OperationalModeSnapshot("active", 1, None))
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_: None)
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *_a, **_kw: {
        "success": True, "enabled": True, "projects": [row], "request_id": "req_fixture",
        "queue_summary": {"other": "private_fixture" * 1000},
    })
    for profile, limit in (("compact", 950), ("minimal", 950), ("compact", 512), ("compact", 128)):
        content, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
            "action": "preprocess_status", "root": root,
            "response_profile": profile, "max_response_tokens": limit,
        }))
        wire = {"content": [item.model_dump(mode="json", exclude_none=True) for item in content],
                "structuredContent": result, "isError": False}
        assert mcp_server.json_tokens(wire) <= limit
        assert "private_fixture" not in json.dumps(wire)
        if limit == 128:
            assert result["success"] is False
            continue
        assert json.loads(content[0].text) == result
        assert result["success"] is True and result["truncated"] is True
        assert result["request_id"] == "req_fixture"
        assert len(result["projects"]) == 1
        project = result["projects"][0]
        for field in ("root", "workspace", "phase", "status", "error_code", "recovery_action",
                      "retry_in_seconds", "paused", "root_available", "inventory_size_gap"):
            assert project[field] == row[field]
        if limit == 950:
            assert project["files"] == 0 and project["waiting_reason"] == row["waiting_reason"]


def test_inventory_rejects_inconsistent_registration_counts():
    page = page_for([{"root": "C:/project", "status": "ready"}], 0, 100)
    assert _preprocess_projects_page({**page, "registered_count": 3, "invalid_count": 2}, 0, 100, None)["success"]
    for counts in ({"registered_count": 3}, {"invalid_count": 2},
                   {"registered_count": 3, "invalid_count": 1},
                   {"registered_count": True, "invalid_count": 0},
                   {"registered_count": 0, "invalid_count": -1}):
        assert _preprocess_projects_page({**page, **counts}, 0, 100, None)["error_code"] == "invalid_inventory_summary"


def test_all_projects_status_pages_and_fences_inventory(monkeypatch):
    calls = []
    rows = [{"root": f"C:/projects/{i:02}", "status": "waiting"} for i in range(35)]

    def get(path, **kwargs):
        from urllib.parse import parse_qs, urlsplit

        calls.append(path)
        query = parse_qs(urlsplit(path).query)
        return page_for(list(reversed(rows)), int(query["offset"][0]), int(query["limit"][0]))

    monkeypatch.setattr(mcp_server.CLIENT, "get", get)
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *args, **kwargs: {"success": True})
    first = mcp_server.local_ai_repo(action="preprocess_status", mode="all_projects", limit=20)
    assert first["total_projects"] == 35 and first["next_offset"] == 20
    second = mcp_server.local_ai_repo(action="preprocess_status", mode="all_projects", limit=20,
                                    offset=20, expected_revision=first["inventory_revision"])
    assert len(second["projects"]) == 15 and second["next_offset"] is None
    assert first["projects"] + second["projects"] == rows
    assert len(calls) == 2 and all(path.startswith("/api/preprocess/projects?page=1&") for path in calls)
    rows.pop()
    changed = mcp_server.local_ai_repo(action="preprocess_status", mode="all_projects", offset=20,
                                      expected_revision=first["inventory_revision"])
    assert changed["error_code"] == "inventory_changed"
    scoped = mcp_server.local_ai_repo(action="preprocess_status", mode="all_projects", root="C:/project")
    assert scoped["success"] is False


def test_projects_page_preserves_unknown_and_rejects_malformed_inventory():
    status = page_for([{"root": "A", "phase_progress_counts": None}], 0, 1)
    assert _preprocess_projects_page(status, 0, 1, None)["projects"][0]["phase_progress_counts"] is None
    assert not _preprocess_projects_page({"success": True, "projects": [None]}, 0, 1, None)["success"]
    assert not _preprocess_projects_page(status, 0, 101, None)["success"]


def test_projects_page_rejects_boolean_and_missing_cursor_fields():
    rows = [{"root": "A"}, {"root": "B"}]
    first = page_for(rows, 0, 1)
    assert _preprocess_projects_page(first, 0, 1, None)["success"] is True
    for malformed in ({**first, "offset": False}, {**first, "next_offset": True},
                      {key: value for key, value in first.items() if key != "next_offset"}):
        assert _preprocess_projects_page(malformed, 0, 1, None)["success"] is False
    last = page_for(rows, 1, 1)
    del last["next_offset"]
    assert _preprocess_projects_page(last, 1, 1, first["inventory_revision"])["success"] is False


def test_projects_page_requires_membership_fence_and_unique_roots():
    rows = [{"root": "A"}, {"root": "B"}]
    status = page_for(rows, 0, 1)
    first = _preprocess_projects_page(status, 0, 1, None)
    assert first["revision_scope"] == "registered_roots"
    second = page_for(rows, 1, 1)
    assert _preprocess_projects_page(second, 1, 1, None)["error_code"] == "inventory_revision_required"
    assert _preprocess_projects_page(second, 1, 1, first["inventory_revision"])["projects"] == [{"root": "B"}]
    status["projects"].append({"root": "A"})
    assert not _preprocess_projects_page(status, 0, 1, None)["success"]
    assert _preprocess_projects_page(page_for([], 0, 1), 0, 1, first["inventory_revision"])["error_code"] == "inventory_changed"


def test_project_inventory_wire_budget_preserves_continuation():
    from local_ai_hub.mcp_wire import _mcp_budget_payload, _mcp_wire_view
    from local_ai_hub.token_accounting import json_tokens

    rows = [
        {"root": f"C:/projects/{i:02}", "active_detail": "diagnostic " * 35} for i in range(12)
    ]
    page = _preprocess_projects_page(page_for(rows, 0, 12), 0, 12, None)
    _, projected = _mcp_budget_payload("local_ai_repo", {
        "action": "preprocess_status", "mode": "all_projects",
        "max_response_tokens": 1200, "response_profile": "minimal",
    }, page)
    assert projected["success"] is True
    count = len(projected["projects"])
    assert 0 < count < 12
    assert projected["next_offset"] == count
    assert projected["inventory_revision"] == page["inventory_revision"]
    assert json_tokens(_mcp_wire_view(projected, structured=True)) <= 1200
    rest = _preprocess_projects_page(page_for(rows, count, 12), count, 12, projected["inventory_revision"])
    assert projected["projects"] + rest["projects"] == rows


def test_realistic_project_summary_fits_tight_wire_budget():
    from local_ai_hub.mcp_wire import _mcp_budget_payload, _mcp_wire_view
    from local_ai_hub.token_accounting import json_tokens

    row = {
        "root": "C:/projects/example", "project": "example", "workspace": "example",
        "status": "waiting", "phase": "file_cards", "paused": False, "waiting": True,
        "inventory_size_gap": True,
        "index_progress_pct": 75, "rag_indexed_files": 12, "rag_chunked_files": 9, "rag_chunks": 34,
        "error_code": "backend_outcome_unknown", "recovery_action": "inspect_unknown_outcome",
        "content_coverage": {f"coverage_{i}": "not_measured" for i in range(24)},
        "phase_progress_counts": {"done": 12, "total": 20, "measured": True},
        "step_activity": {"state": "reserved", "phase": "file_cards"},
        "code_index_coverage": {"state": "unknown", "indexed": None},
    }
    page = page_for([row], 0, 100)
    page.update(registered_count=3, invalid_count=2, status_counts={"waiting": 1}, phases=["inventory", "file_cards", "code", "rag"],
                registered_content_summary={f"count_{i}": i for i in range(20)},
                queue_summary={f"count_{i}": i for i in range(12)},
                activity_snapshot={"state": "observed", "executing_projects": 0, "reserved_projects": 1})
    _, projected = _mcp_budget_payload("local_ai_repo", {
        "action": "preprocess_status", "mode": "all_projects",
        "max_response_tokens": 1200, "response_profile": "minimal",
    }, page)
    assert projected["success"] is True
    assert projected["summary_scope"] == "omitted_for_wire_budget"
    assert projected["summary_omitted"] is True
    assert (projected["registered_count"], projected["invalid_count"]) == (3, 2)
    assert "status_counts" not in projected
    assert projected["projects"][0]["recovery_action"] == "inspect_unknown_outcome"
    assert projected["projects"][0]["inventory_size_gap"] is True
    assert projected["projects"][0]["rag_chunks"] == 34
    assert json_tokens(_mcp_wire_view(projected, structured=True)) <= 1200
    assert _preprocess_projects_page(projected, 0, 100, None)["success"] is True

    rows = [{**row, "root": f"C:/projects/example-{i}"} for i in range(5)]
    offset, revision, collected = 0, None, []
    while offset < len(rows):
        page = page_for(rows, offset, 100)
        page.update(status_counts={"waiting": len(page["projects"])},
                    registered_content_summary={f"count_{i}": i for i in range(20)})
        _, part = _mcp_budget_payload("local_ai_repo", {
            "action": "preprocess_status", "mode": "all_projects",
            "max_response_tokens": 1200, "response_profile": "minimal",
        }, page)
        assert _preprocess_projects_page(part, offset, 100, revision)["success"] is True
        collected.extend(r["root"] for r in part["projects"])
        revision = part["inventory_revision"]
        next_offset = part["next_offset"]
        if next_offset is None:
            break
        assert next_offset > offset
        offset = next_offset
    assert collected == [r["root"] for r in rows]


def test_project_inventory_wire_budget_compacts_single_oversize_project():
    from local_ai_hub.mcp_wire import _mcp_budget_payload, _mcp_wire_view
    from local_ai_hub.token_accounting import json_tokens

    row = {
        "root": "C:/projects/large",
        "status": "running",
        "phase": "file_cards",
        "index_progress_pct": 75,
        "rag_indexed_files": 12,
        "rag_chunked_files": 9,
        "rag_chunks": 34,
        "active_detail": "diagnostic " * 10000,
        "raw_project_payload": "x" * 50000,
    }
    page = _preprocess_projects_page(page_for([row], 0, 1), 0, 1, None)
    _, projected = _mcp_budget_payload("local_ai_repo", {
        "action": "preprocess_status", "mode": "all_projects",
        "max_response_tokens": 1200, "response_profile": "minimal",
    }, page)

    assert projected["success"] is True
    assert projected["project_detail_level"] == "summary"
    assert projected["projects"][0]["root"] == row["root"]
    assert projected["projects"][0]["status"] == "running"
    assert projected["projects"][0]["phase"] == "file_cards"
    assert projected["projects"][0]["index_progress_pct"] == 75
    assert projected["projects"][0]["rag_indexed_files"] == 12
    assert projected["projects"][0]["rag_chunked_files"] == 9
    assert projected["projects"][0]["rag_chunks"] == 34
    assert len(projected["projects"][0]["active_detail"]) == 256
    assert "raw_project_payload" not in projected["projects"][0]
    assert projected["next_offset"] is None
    assert json_tokens(_mcp_wire_view(projected, structured=True)) <= 1200


def test_all_projects_is_in_public_tool_schema():
    from jsonschema import Draft202012Validator

    schema = mcp_server.mcp._tool_manager._tools["local_ai_repo"].parameters
    validator = Draft202012Validator(schema)
    assert not list(validator.iter_errors({"action": "preprocess_status", "mode": "all_projects",
                                           "offset": 4, "limit": 4, "expected_revision": "a" * 64}))


def test_all_projects_through_real_loopback_http(tmp_path, monkeypatch):
    import logging
    import threading
    from types import SimpleNamespace

    from local_ai_hub import client as client_module, http_server
    from local_ai_hub.preprocess import ProjectPreprocessor
    from local_ai_hub import preprocess_project_page as pages
    from local_ai_hub.repo_tools import RepositoryTools

    roots = [tmp_path / name for name in ("one", "two")]
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "fs_watcher_enabled": False,
                                 "require_project_markers": False, "reject_temp_projects": False}}
    pre = ProjectPreprocessor(config, None, SimpleNamespace(workspace_id=str),
                              SimpleNamespace(background_allowed=lambda: False), None, RepositoryTools(config))
    pre.enabled = True
    for root in roots:
        root.mkdir()
        assert pre.register(str(root))["success"]
    projected_roots = []
    from local_ai_hub import preprocess_status

    derive = preprocess_status._derive_preprocess_status

    def record_projection(preprocessor, **kwargs):
        if "selected_roots" in kwargs:
            projected_roots.append(kwargs["selected_roots"])
        return derive(preprocessor, **kwargs)

    monkeypatch.setattr(preprocess_status, "_derive_preprocess_status", record_projection)
    app = SimpleNamespace(config={"server": {"state_dir": str(tmp_path)}, "security": {},
                                  "telemetry": {"mode": "off"}},
                          logger=logging.getLogger(__name__),
                          preprocessor=pre)
    monkeypatch.setattr(http_server, "APP", app)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    server.daemon_threads = True
    port = server.server_address[1]
    monkeypatch.setattr(client_module, "load_config", lambda *a, **k: {"server": {"port": port}})
    client = client_module.HubClient(auto_start=False)
    monkeypatch.setattr(client, "post", lambda *a, **k: {"success": True})  # telemetry only
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        first = mcp_server.local_ai_repo(action="preprocess_status", mode="all_projects", limit=1)
        assert [p["root"] for p in first["projects"]] == [str(roots[0])] and first["next_offset"] == 1
        second = mcp_server.local_ai_repo(action="preprocess_status", mode="all_projects", limit=1,
                                         offset=1, expected_revision=first["inventory_revision"])
        assert [p["root"] for p in second["projects"]] == [str(roots[1])] and second["next_offset"] is None
        assert projected_roots == [(str(roots[0]),), (str(roots[1]),)]
        third = tmp_path / "three"
        third.mkdir()
        assert pre.register(str(third))["success"]
        status, changed = pages.preprocessing_projects_page(pre, config=app.config, offset=1, limit=1, revision=first["inventory_revision"])
        assert status == 409 and changed["error_code"] == "inventory_changed"
        stale = mcp_server.local_ai_repo(action="preprocess_status", mode="all_projects", limit=1,
                                         offset=1, expected_revision=first["inventory_revision"])
        assert stale["success"] is False and stale["error_code"] == "inventory_changed", stale
    finally:
        client.close()
        pre.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)
    assert not thread.is_alive()
