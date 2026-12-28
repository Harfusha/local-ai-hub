from tools.surface_inventory import _scan_behavioral_test_links


def test_detail_only_tool_links_its_projected_action(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_status.py").write_text(
        "from local_ai_hub import mcp_server\n"
        "async def test_brief():\n"
        "    result = await mcp_server.mcp.call_tool('local_ai_status', {'detail': 'brief'})\n"
        "    assert result[1]['success']\n",
        encoding="utf-8",
    )
    inventory = {
        "mcp_tools": [{"name": "local_ai_status"}],
        "mcp_action_aliases": {},
        "mcp_actions": {"local_ai_status": ["brief"]},
        "mcp_variants": {"local_ai_status": {"detail": ["brief"]}},
        "client_methods": [], "client_targets": [], "http_routes": [], "cli_operations": [],
    }
    links = _scan_behavioral_test_links(tmp_path, inventory)
    assert links["MCP action local_ai_status::brief"] == ["tests/test_status.py::test_brief"]
    assert links["MCP detail local_ai_status::brief"] == ["tests/test_status.py::test_brief"]


def test_http_example_does_not_verify_entire_prefix(tmp_path):
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_http.py").write_text(
        "from urllib.request import urlopen\n"
        "def test_state():\n"
        "    response = urlopen('http://localhost/api/repo/state')\n"
        "    assert response.read()\n"
        "def test_prefix():\n"
        "    response = urlopen('http://localhost/api/repo/')\n"
        "    assert response.read()\n",
        encoding="utf-8",
    )
    inventory = {
        "mcp_tools": [], "mcp_action_aliases": {}, "mcp_actions": {},
        "client_methods": [], "client_targets": [], "cli_operations": [],
        "http_routes": [
            {"method": "GET", "path": "/api/repo/", "match": "prefix", "prefix": "/api/repo/"},
            {"method": "GET", "path": "/api/repo/state"},
        ],
    }
    links = _scan_behavioral_test_links(tmp_path, inventory)
    assert links["HTTP GET::/api/repo/state"] == ["tests/test_http.py::test_state"]
    assert "HTTP GET::/api/repo/" not in links
