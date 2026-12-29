"""Loopback search through the real MCP adapter, HTTP handler and repository service."""

import asyncio
import json

from local_ai_hub import mcp_server
from local_ai_hub.client import HubClient
from local_ai_hub.mcp_client_adapter import _MCPHubClientAdapter
from local_ai_hub.token_accounting import json_tokens
from tests.test_http_route_operation_acceptance import running_http_hub


def test_search_pages_survive_http_and_mcp_budget(running_http_hub, tmp_path, monkeypatch):
    base, _app = running_http_hub
    root = tmp_path / "search-repo"
    root.mkdir()
    for index in range(9):
        (root / f"source_{index}.py").write_text(
            f"def needle_{index}():\n    return 'needle'\n", encoding="utf-8"
        )
    config = tmp_path / "client-config.toml"
    config.write_text(
        (tmp_path / "config.toml").read_text(encoding="utf-8").replace(
            "port = 11435", f"port = {base.rsplit(':', 1)[1]}"
        ),
        encoding="utf-8",
    )
    client = HubClient(config_path=str(config), auto_start=False)
    monkeypatch.setattr(mcp_server, "CLIENT", _MCPHubClientAdapter(client))
    monkeypatch.setattr(mcp_server, "_workspace", str(root))
    try:
        pages = []
        offset = 0
        while True:
            response = asyncio.run(mcp_server.mcp.call_tool("local_ai_repo", {
                "action": "search", "root": str(root), "query": "needle",
                "search_mode": "lexical", "limit": 3, "offset": offset,
                "response_profile": "compact", "max_response_tokens": 1800,
            }))
            contents, structured = response
            payload = json.loads(contents[0].text)
            assert payload == structured
            wire = {
                "content": [{"type": "text", "text": contents[0].text}],
                "structuredContent": structured, "isError": False,
            }
            assert json_tokens(wire) <= 1800
            assert payload["success"] is True, payload
            assert payload["count_exact"] is True
            assert payload["returned_count"] == len(payload["results"]) > 0
            pages.extend(hit["path"] for hit in payload["results"])
            if not payload["has_more"]:
                break
            next_offset = payload["next_offset"]
            assert next_offset == offset + len(payload["results"]) > offset
            assert next_offset <= 9
            offset = next_offset
        assert len(pages) == len(set(pages)) == 9
        assert set(pages) == {f"source_{index}.py" for index in range(9)}
    finally:
        client.close()
