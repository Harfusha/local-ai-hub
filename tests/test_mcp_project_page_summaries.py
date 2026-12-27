from collections import Counter

from local_ai_hub.mcp_wire import _mcp_budget_payload
from local_ai_hub.preprocess_status import _registered_content_summary


def _exercise_http_mcp_budgeted_pages(tmp_path, monkeypatch, *, network=False):
    import asyncio
    import logging
    import threading
    from types import SimpleNamespace

    from local_ai_hub import client as client_module, http_server, mcp_server, preprocess_status
    from local_ai_hub.preprocess import ProjectPreprocessor
    from local_ai_hub.repo_tools import RepositoryTools

    roots = [tmp_path / f"project-{i}" for i in range(3)]
    for root in roots:
        root.mkdir()
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "security": {"allowed_roots": [str(root) for root in roots]},
        "preprocessing": {"enabled": False, "fs_watcher_enabled": False,
                          "require_project_markers": False, "reject_temp_projects": False},
    }
    pre = ProjectPreprocessor(config, None, SimpleNamespace(workspace_id=str),
                              SimpleNamespace(background_allowed=lambda: False), None, RepositoryTools(config))
    pre.enabled = True
    for root in roots:
        assert pre.register(str(root))["success"]
    derive = preprocess_status._derive_preprocess_status

    def large_details(*args, **kwargs):
        result = derive(*args, **kwargs)
        for row in result["projects"]:
            row["raw_detail"] = "x" * 12000
        return result

    monkeypatch.setattr(preprocess_status, "_derive_preprocess_status", large_details)
    app = SimpleNamespace(config=config, logger=logging.getLogger(__name__), preprocessor=pre)
    monkeypatch.setattr(http_server, "APP", app)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    server.daemon_threads = True
    monkeypatch.setattr(client_module, "load_config", lambda *a, **k: {
        "server": {"port": server.server_address[1]}})
    client = client_module.HubClient(auto_start=False)
    monkeypatch.setattr(client, "post", lambda *a, **k: {"success": True})
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    from contextlib import asynccontextmanager, closing

    service = None
    if network:
        from local_ai_hub.mcp_http import HTTPMCPService

        service = HTTPMCPService(port=0)
        service.start()

    @asynccontextmanager
    async def connected_session():
        if not network:
            from mcp.shared.memory import create_connected_server_and_client_session

            async with create_connected_server_and_client_session(mcp_server.mcp) as session:
                yield session
            return

        import httpx

        async with httpx.AsyncClient(timeout=15, trust_env=False) as client:
            url = f"http://127.0.0.1:{service.port}/mcp"
            headers = {"Accept": "application/json, text/event-stream"}

            async def post(message):
                response = await client.post(url, headers=headers, json=message)
                response.raise_for_status()
                return response

            response = await post({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                   "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                                              "clientInfo": {"name": "inventory-test", "version": "1"}}})
            headers["Mcp-Session-Id"] = response.headers["mcp-session-id"]
            await post({"jsonrpc": "2.0", "method": "notifications/initialized"})
            rejected = await client.post(url, headers={**headers, "Origin": "https://example.com"},
                                         json={"jsonrpc": "2.0", "id": 2, "method": "ping"})
            assert rejected.status_code == 403

            class Session:
                async def call_tool(self, name, arguments):
                    response = await post({"jsonrpc": "2.0", "id": arguments["offset"] + 3,
                                           "method": "tools/call",
                                           "params": {"name": name, "arguments": arguments}})
                    result = response.json()["result"]
                    return SimpleNamespace(isError=result.get("isError", False),
                                           structuredContent=result.get("structuredContent"))

            try:
                yield Session()
            finally:
                await client.delete(url, headers=headers)

    async def read_pages():
        offset, revision, seen = 0, None, []
        async with connected_session() as session:
            while offset is not None:
                args = {"action": "preprocess_status", "mode": "all_projects", "limit": 3,
                        "offset": offset, "max_response_tokens": 3500, "response_profile": "minimal"}
                if revision:
                    args["expected_revision"] = revision
                result = await session.call_tool("local_ai_repo", args)
                assert not result.isError
                page = result.structuredContent
                assert page["success"] is True, page
                assert page["project_detail_level"] == "summary" and page.get("truncated") is True
                if offset == 0:
                    assert page["next_offset"] is not None
                assert page["next_offset"] is None or page["next_offset"] > offset
                rows = page["projects"]
                assert rows and page["queue_summary"]["registered_projects"] == len(rows)
                assert page["status_counts"] == dict(Counter(row["status"] for row in rows))
                assert page["registered_content_summary"]["registered_projects"] == len(rows)
                seen.extend(row["root"] for row in rows)
                revision = page["inventory_revision"]
                offset = page["next_offset"]
            # Exercise the count contract through the same MCP transport.
            # The invalid registration exists only in this temporary database.
            with closing(pre._connect()) as con:
                con.execute("UPDATE projects SET registered_at=? WHERE root=?", ("invalid", str(roots[-1])))
                con.commit()
            app.config = {key: value for key, value in config.items() if key != "security"}
            result = await session.call_tool("local_ai_repo", {
                "action": "preprocess_status", "mode": "all_projects", "limit": 3,
                "offset": 0, "max_response_tokens": 3500, "response_profile": "minimal",
            })
            assert not result.isError
            page = result.structuredContent
            assert page["success"] is True, page
            assert (page["registered_count"], page["invalid_count"], page["total_projects"]) == (3, 1, 2)
        return seen

    try:
        assert asyncio.run(read_pages()) == [str(root) for root in roots]
    finally:
        if service is not None:
            service.stop()
        client.close()
        pre.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


def test_http_mcp_budgeted_pages_keep_scoped_summaries(tmp_path, monkeypatch):
    _exercise_http_mcp_budgeted_pages(tmp_path, monkeypatch)


def test_http_mcp_budgeted_pages_over_loopback(tmp_path):
    import os
    from pathlib import Path
    import subprocess
    import sys

    # The MCP HTTP session manager has a single lifespan per server instance.
    # Isolate it from other tests using the shared tool registry.
    root = Path(__file__).resolve().parents[1]
    code = (
        "from pathlib import Path; import pytest; "
        "from tests.test_mcp_project_page_summaries import "
        "_exercise_http_mcp_budgeted_pages as exercise; "
        "patch = pytest.MonkeyPatch(); "
        "exercise(Path(__import__('sys').argv[1]), patch, network=True)"
    )
    env = {**os.environ, "PYTHONPATH": str(root / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
    result = subprocess.run([sys.executable, "-B", "-c", code, str(tmp_path)], cwd=root,
                            env=env, capture_output=True, text=True, timeout=45)
    assert result.returncode == 0, (result.stdout[-2000:], result.stderr[-4000:])


def test_compacted_last_project_page_reports_truncation():
    row = {"root": "C:/projects/large", "status": "running", "raw_detail": "x" * 50000}
    page = {"success": True, "scope": "all_projects", "projects": [row], "offset": 0,
            "next_offset": None, "total_projects": 1, "inventory_revision": "a" * 64}
    _, result = _mcp_budget_payload("local_ai_repo", {
        "action": "preprocess_status", "mode": "all_projects",
        "max_response_tokens": 1200, "response_profile": "minimal",
    }, page)
    assert result["project_detail_level"] == "summary"
    assert result["next_offset"] is None
    assert "raw_detail" not in result["projects"][0]
    assert result.get("truncated") is True


def test_budgeted_project_page_summaries_cover_only_returned_rows():
    rows = [
        {
            "root": f"C:/projects/{i:02}", "status": "running" if i % 2 else "queued",
            "paused": False, "waiting": False, "retry_in_seconds": 0, "next_check_in_seconds": 0,
            "step_activity": {"state": "executing" if i % 2 else "reserved"},
            "content_ready": False, "content_state": "unknown",
            "content_coverage": {"preprocessing_eligibility": "checkout_candidate",
                                 "inventory_state": "unknown", "configured_phases_complete": False},
            "large_detail": "x" * 1200,
        }
        for i in range(15)
    ]
    page = {
        "success": True, "scope": "all_projects", "summary_scope": "page",
        "projects": rows, "offset": 0, "next_offset": None, "total_projects": len(rows),
        "inventory_revision": "a" * 64, "status_counts": {"running": 7, "queued": 8},
        "queue_summary": {"scope": "page", "registered_projects": 15},
        "activity_snapshot": {"state": "observed", "sampled_at": 1, "executing_projects": 7,
                              "reserved_projects": 8},
        "registered_content_summary": _registered_content_summary(rows, scope="page"),
        "content_ready_projects": 0,
    }
    _, result = _mcp_budget_payload("local_ai_repo", {
        "action": "preprocess_status", "mode": "all_projects",
        "max_response_tokens": 3000, "response_profile": "minimal",
    }, page)
    selected = result["projects"]
    assert 0 < len(selected) < len(rows)
    assert result["next_offset"] == len(selected)
    assert result["status_counts"] == dict(Counter(row["status"] for row in selected))
    assert result["queue_summary"]["registered_projects"] == len(selected)
    assert result["queue_summary"]["running_slots"] == sum(row["status"] == "running" for row in selected)
    assert result["activity_snapshot"]["executing_projects"] == sum(
        row["step_activity"]["state"] == "executing" for row in selected
    )
    assert result["registered_content_summary"]["registered_projects"] == len(selected)
