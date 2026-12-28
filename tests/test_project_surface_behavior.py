"""Exercise cross-project results through HTTP and MCP with isolated index data."""

from contextlib import closing
from urllib.parse import urlencode

import pytest

from local_ai_hub import http_server, mcp_server
from local_ai_hub.code_index import CodeIndex
from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.features import FeatureSet
from tests.code_index_relation_fixtures import RelationFixtureConnection
from tests.test_http_settings_diagnostics_behavior import _handler, _post


@pytest.fixture
def projects(tmp_path, monkeypatch):
    backend, frontend = tmp_path / "backend", tmp_path / "frontend"
    backend.mkdir()
    frontend.mkdir()
    roots = [str(backend), str(frontend)]
    config = {"server": {"state_dir": str(tmp_path / "state")}}
    index = CodeIndex(config, repo_tools=None)
    with index._lock, closing(RelationFixtureConnection(index._connect())) as con:
        con.execute(
            "INSERT INTO symbols (root, path, name, kind, line, end_line, name_path) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (roots[0], "auth.py", "AuthenticateUser", "function", 10, 20, "AuthenticateUser"),
        )
        con.execute("INSERT INTO refs (root, path, name, line, kind) VALUES (?, ?, ?, ?, ?)",
                    (roots[1], "client.ts", "AuthenticateUser", 15, "call"))
        con.commit()
    engine = DeterministicEngine(config, repo_tools=None, code_index=index)
    with engine._lock, closing(engine._connect()) as con:
        con.executemany("INSERT INTO facts(root, path, kind, name, value, line) VALUES (?, ?, 'route', '', ?, 1)",
                        [(roots[0], "api.py", "/users"), (roots[1], "client.ts", "/users")])
        con.commit()
    handler, responses = _handler(monkeypatch, tmp_path)
    http_server.APP.deterministic = engine
    return handler, responses, roots


def _assert_graph(result):
    assert result["success"] is True
    assert any(edge["type"] == "shared_route" and (edge.get("label") == "/users" or "/users" in edge.get("labels", []))
               for edge in result["edges"])


def _assert_symbols(result, roots):
    assert result["success"] is True
    assert any(s["name"] == "AuthenticateUser" and s["path"] == "auth.py" for s in result["symbols"])
    assert roots[0] in result["repos"]


def _assert_impact(result, roots):
    assert result["success"] is True
    assert result["impacted_repos"] == [roots[1]]
    assert result["cross_boundary_references_count"] == 1
    assert result["suggested_order_of_edits"] == roots


def test_get_project_graph(projects):
    handler, responses, roots = projects
    handler.command = "GET"
    route = "/api/cross_project_graph"
    handler.path = route + "?" + urlencode({"roots": roots}, doseq=True)
    handler.do_GET()
    status, result = responses.pop()
    assert status == 200
    _assert_graph(result)


def test_post_project_graph(projects):
    handler, responses, roots = projects
    status, result = _post(handler, responses, "/api/cross_project_graph", {"roots": roots})
    assert status == 200
    _assert_graph(result)


def test_post_project_symbols(projects):
    handler, responses, roots = projects
    status, result = _post(handler, responses, "/api/cross_project_symbols",
                           {"roots": roots, "query": "AuthenticateUser"})
    assert status == 200
    _assert_symbols(result, roots)


def test_post_project_impact(projects):
    handler, responses, roots = projects
    status, result = _post(handler, responses, "/api/cross_project_impact",
                           {"roots": roots, "symbol": "AuthenticateUser"})
    assert status == 200
    _assert_impact(result, roots)


@pytest.fixture
def project_mcp(projects, monkeypatch, tmp_path):
    handler, responses, roots = projects
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({"features": {"agent_os": True}}))
    monkeypatch.setattr(mcp_server, "configured_state_dir", lambda *_a, **_kw: str(tmp_path))
    monkeypatch.setattr(mcp_server, "load_operational_mode",
                        lambda *_a, **_kw: mcp_server.OperationalModeSnapshot("active", 1, None))
    monkeypatch.setattr(mcp_server, "_record_tool_accounting", lambda **_kw: None)
    monkeypatch.setattr(mcp_server, "_record_adoption", lambda *_a, **_kw: None)
    monkeypatch.setattr(mcp_server, "_client_root", lambda root: root)

    class Client:
        def post(self, path, payload, **_kwargs):
            status, result = _post(handler, responses, path, payload)
            assert status == 200, result
            return result

    monkeypatch.setattr(mcp_server, "CLIENT", Client())
    return roots


def test_mcp_project_graph(project_mcp):
    roots = project_mcp
    result = mcp_server.local_ai_repo(action="cross_project_graph", root=roots[0], project_roots=roots)
    assert result["success"] is True
    _assert_graph(result)


def test_mcp_project_symbols(project_mcp):
    roots = project_mcp
    result = mcp_server.local_ai_repo(action="cross_project_symbols", root=roots[0],
                                      project_roots=roots, query="AuthenticateUser")
    assert result["success"] is True
    _assert_symbols(result, roots)


def test_mcp_project_impact(project_mcp):
    roots = project_mcp
    result = mcp_server.local_ai_repo(action="cross_project_impact", root=roots[0],
                                      project_roots=roots, query="AuthenticateUser")
    assert result["success"] is True
    _assert_impact(result, roots)
