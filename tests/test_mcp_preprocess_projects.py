from local_ai_hub import mcp_server
from local_ai_hub.mcp_tools_repo import _preprocess_projects_page


def test_all_projects_status_pages_and_fences_inventory(monkeypatch):
    calls = []
    rows = [{"root": f"C:/projects/{i:02}", "status": "waiting"} for i in range(35)]

    def get(path, **kwargs):
        calls.append(path)
        return {"success": True, "projects": list(reversed(rows)), "rag_coverage_deferred": True}

    monkeypatch.setattr(mcp_server.CLIENT, "get", get)
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *args, **kwargs: {"success": True})
    first = mcp_server.local_ai_repo(action="preprocess_status", mode="all_projects", limit=20)
    assert first["total_projects"] == 35 and first["next_offset"] == 20
    second = mcp_server.local_ai_repo(action="preprocess_status", mode="all_projects", limit=20,
                                    offset=20, expected_revision=first["inventory_revision"])
    assert len(second["projects"]) == 15 and second["next_offset"] is None
    assert first["projects"] + second["projects"] == rows
    assert calls == ["/api/preprocess/projects"] * 2
    rows.pop()
    changed = mcp_server.local_ai_repo(action="preprocess_status", mode="all_projects", offset=20,
                                      expected_revision=first["inventory_revision"])
    assert changed["error_code"] == "inventory_changed"
    scoped = mcp_server.local_ai_repo(action="preprocess_status", mode="all_projects", root="C:/project")
    assert scoped["success"] is False


def test_projects_page_preserves_unknown_and_rejects_malformed_inventory():
    status = {"success": True, "projects": [{"root": "A", "phase_progress_counts": None}]}
    assert _preprocess_projects_page(status, 0, 1, None)["projects"][0]["phase_progress_counts"] is None
    assert not _preprocess_projects_page({"success": True, "projects": [None]}, 0, 1, None)["success"]
    assert not _preprocess_projects_page(status, 0, 101, None)["success"]


def test_projects_page_requires_membership_fence_and_unique_roots():
    status = {"success": True, "projects": [{"root": "A"}, {"root": "B"}]}
    first = _preprocess_projects_page(status, 0, 1, None)
    assert first["revision_scope"] == "registered_roots"
    assert _preprocess_projects_page(status, 1, 1, None)["error_code"] == "inventory_revision_required"
    assert _preprocess_projects_page(status, 1, 1, first["inventory_revision"])["projects"] == [{"root": "B"}]
    status["projects"].append({"root": "A"})
    assert not _preprocess_projects_page(status, 0, 1, None)["success"]
    status["projects"] = []
    assert _preprocess_projects_page(status, 1, 1, first["inventory_revision"])["error_code"] == "inventory_changed"


def test_project_inventory_wire_budget_preserves_continuation():
    from local_ai_hub.mcp_wire import _mcp_budget_payload, _mcp_wire_view
    from local_ai_hub.token_accounting import json_tokens

    status = {"success": True, "projects": [
        {"root": f"C:/projects/{i:02}", "active_detail": "diagnostic " * 35} for i in range(12)
    ]}
    page = _preprocess_projects_page(status, 0, 12, None)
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
    rest = _preprocess_projects_page(status, count, 12, projected["inventory_revision"])
    assert projected["projects"] + rest["projects"] == status["projects"]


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

    rows = [{"root": str(tmp_path / name), "status": "waiting", "phase_progress_counts": None}
            for name in ("one", "two")]
    app = SimpleNamespace(config={"server": {"state_dir": str(tmp_path)}, "security": {},
                                  "telemetry": {"mode": "off"}},
                          logger=logging.getLogger(__name__),
                          preprocessor=SimpleNamespace(status=lambda: {"success": True, "projects": rows}))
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
        assert first["projects"] == rows[:1] and first["next_offset"] == 1
        second = mcp_server.local_ai_repo(action="preprocess_status", mode="all_projects", limit=1,
                                         offset=1, expected_revision=first["inventory_revision"])
        assert second["projects"] == rows[1:] and second["next_offset"] is None
    finally:
        client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)
    assert not thread.is_alive()
