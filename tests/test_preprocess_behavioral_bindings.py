"""Operation-specific preprocessing and code-index behavior over local HTTP/MCP."""
import json
from types import SimpleNamespace
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

import pytest

from local_ai_hub import client as client_module, mcp_server
from local_ai_hub.code_index import CodeIndex
from local_ai_hub.mcp_server import local_ai_repo
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools
from tests.test_http_route_operation_acceptance import running_http_hub


@pytest.fixture
def indexed_project(running_http_hub, tmp_path, monkeypatch):
    base, app = running_http_hub
    root = tmp_path / "project"
    root.mkdir()
    (root / "orders.py").write_text("def settle_order():\n    return True\n", encoding="utf-8")
    config = {
        "server": {"state_dir": str(tmp_path / "index-state")},
        "preprocessing": {"enabled": False, "fs_watcher_enabled": False,
                          "require_project_markers": False, "reject_temp_projects": False},
        "security": {"allowed_roots": [str(tmp_path)]},
    }
    tools = RepositoryTools(config)
    index = CodeIndex(config, tools)
    pre = ProjectPreprocessor(config, None, SimpleNamespace(workspace_id=str),
                              SimpleNamespace(background_allowed=lambda: False), None, tools)
    pre.enabled = True
    monkeypatch.setattr(app, "preprocessor", pre)
    monkeypatch.setattr(app.services, "preprocessor", pre)
    monkeypatch.setattr(app.services, "code_index", index)
    monkeypatch.setattr(client_module, "load_config", lambda *a, **k: {"server": {"port": urlsplit(base).port}})
    client = client_module.HubClient(auto_start=False)
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    try:
        yield root, base, pre, index
    finally:
        client.close()
        pre.close()
        index.close()


def _wire(result):
    return json.loads(json.dumps(result))


def test_mcp_preprocess_registers_real_project(indexed_project):
    root, _, pre, _ = indexed_project
    result = local_ai_repo(action="preprocess", root=str(root))
    assert _wire(result)["success"] is True
    assert pre._project_row(str(root)) is not None


def test_mcp_preprocess_status_reports_registered_root(indexed_project, monkeypatch):
    import asyncio

    from local_ai_hub.features import FeatureSet
    from local_ai_hub.operational_mode import OperationalModeSnapshot

    root, _, pre, _ = indexed_project
    assert pre.register(str(root))["success"] is True
    registered = pre._project_row(str(root))
    direct = local_ai_repo(action="preprocess_status", root=str(root))
    assert _wire(direct)["success"] is True
    assert any(project["root"] == str(root) for project in direct["projects"])
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({"features": {"repo": True, "preprocessing": True}}))
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _: OperationalModeSnapshot("active", 1, None))
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_: None)
    content, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
        "action": "preprocess_status", "root": str(root),
        "response_profile": "compact", "max_response_tokens": 950,
    }))
    wire = {"content": [item.model_dump(mode="json", exclude_none=True) for item in content],
            "structuredContent": result, "isError": False}
    assert mcp_server.json_tokens(wire) <= 950
    assert result["success"] is True
    assert len(result["projects"]) == 1
    project = result["projects"][0]
    assert project["root"] == str(root)
    assert project["workspace"] == registered["workspace"]
    assert isinstance(project["status"], str) and project["status"]
    assert isinstance(project["phase"], str) and project["phase"]


def test_mcp_preprocess_pause_persists_state(indexed_project):
    root, _, pre, _ = indexed_project
    assert pre.register(str(root))["success"] is True
    result = local_ai_repo(action="preprocess_pause", root=str(root))
    assert _wire(result)["success"] is True
    assert pre._project_row(str(root))["paused"] == 1


def test_mcp_preprocess_resume_clears_pause(indexed_project):
    root, _, pre, _ = indexed_project
    assert pre.register(str(root))["success"] is True
    assert pre.pause(str(root))["success"] is True
    result = local_ai_repo(action="preprocess_resume", root=str(root))
    assert _wire(result)["success"] is True
    assert pre._project_row(str(root))["paused"] == 0


def test_mcp_preprocess_refreshes_isolated_project(indexed_project, monkeypatch):
    import asyncio
    from local_ai_hub.features import FeatureSet
    from local_ai_hub.operational_mode import OperationalModeSnapshot

    root, _, pre, _ = indexed_project
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({"features": {"repo": True, "preprocessing": True}}))
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda _: OperationalModeSnapshot("active", 1, None))
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_: None)

    def call(action):
        _, result = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {"action": action, "root": str(root)}))
        return result

    assert pre.register(str(root))["success"]
    monkeypatch.setattr(pre, "_wake_all", lambda: None)
    refreshed = call("preprocess_refresh")
    assert _wire(refreshed)["success"], refreshed
    paused = call("preprocess_business_logic_refresh")
    assert not paused["success"] and paused["retryable"], paused

    def complete_project(con):
        resolved = pre._root(str(root))
        con.execute("UPDATE projects SET status='complete',phase='complete',paused=0 WHERE root=?", (resolved,))
        con.execute("INSERT OR REPLACE INTO project_cards(root,revision_hash,card_json,updated_at) VALUES(?,?,?,?)",
                    (resolved, "fixture-revision", json.dumps({"business_logic": {"status": "draft"}}), 1))

    pre._write_retry(complete_project)
    monkeypatch.setattr(pre, "_background_work_allowed", lambda: True)
    queued = call("preprocess_business_logic_refresh")
    assert _wire(queued)["queued"], queued
    assert pre._project_row(str(root))["phase"] == "project"


def test_mcp_preprocess_cancel_pauses_project(indexed_project):
    root, _, pre, _ = indexed_project
    assert pre.register(str(root))["success"] is True
    result = local_ai_repo(action="preprocess_cancel", root=str(root))
    assert _wire(result)["success"] is True
    assert pre._project_row(str(root))["paused"] == 1


def test_mcp_preprocess_unregister_removes_project(indexed_project):
    root, _, pre, _ = indexed_project
    assert pre.register(str(root))["success"] is True
    result = local_ai_repo(action="preprocess_unregister", root=str(root))
    assert _wire(result)["success"] is True
    assert pre._project_row(str(root)) is None


def test_mcp_code_index_returns_real_symbol(indexed_project):
    root, _, _, index = indexed_project
    assert index.update_file(str(root), "orders.py")["success"] is True
    result = local_ai_repo(action="code_index", root=str(root), query="settle_order")
    assert _wire(result)["success"] is True
    assert any(symbol["name"] == "settle_order" and symbol["path"] == "orders.py"
               for symbol in result["symbols"])


def test_http_code_index_returns_real_symbol(indexed_project):
    root, base, _, index = indexed_project
    assert index.update_file(str(root), "orders.py")["success"] is True
    req = Request(base + "/api/repo/code-index",
                  data=json.dumps({"root": str(root), "query": "settle_order"}).encode(),
                  headers={"Content-Type": "application/json"}, method="POST")
    with urlopen(req, timeout=15) as response:
        result = json.load(response)
    assert result["success"] is True
    assert any(symbol["name"] == "settle_order" and symbol["path"] == "orders.py"
               for symbol in result["symbols"])
