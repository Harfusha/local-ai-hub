"""Exercise search projection over a real MCP stdio connection."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import pytest

from local_ai_hub.token_accounting import json_tokens


_SERVER = r'''
from local_ai_hub import mcp_server
import os
import atexit

app = None
if os.environ.get("TEST_REAL_SEARCH") == "1":
    from local_ai_hub.app import LocalAIApp
    app = LocalAIApp(os.environ["LOCAL_AI_CONFIG"])
    atexit.register(app.close)

def post(path, payload, **kwargs):
    if path == "/api/telemetry/tool-accounting":
        return {"success": True}
    if path != "/api/search":
        raise AssertionError(f"unexpected backend request: {path}")
    if app is not None:
        return app.services.repo_search(
            payload["root"], payload["query"], top_k=payload["top_k"],
            limit=payload["limit"], offset=payload["offset"], search_mode="lexical",
            path_hints=kwargs.get("path_hints"),
        )
    offset = payload.get("offset", 0)
    return {
        "success": True, "root": payload["root"], "search_mode": "lexical",
        "offset": offset, "limit": 1, "total_matches": 2, "has_more": offset == 0,
        "results": [{"path": "notes.py", "start_line": 10 + offset,
                     "end_line": 10 + offset, "evidence_id": str(offset + 1) * 64,
                     "text": "fixture needle " * 100}],
    }

mcp_server.CLIENT.post = post
mcp_server.CLIENT.ensure_server = lambda **kwargs: True
mcp_server.main()
'''


@pytest.mark.parametrize("real_backend", [False, True])
def test_search_stdio_preserves_page_identity_and_budget(tmp_path: Path, real_backend: bool) -> None:
    root = Path(__file__).resolve().parents[1]
    config = tmp_path / "config.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n[server]\nauto_start_ollama = false\n'
        f'state_dir = {json.dumps((tmp_path / "state").as_posix())}\n', encoding="utf-8",
    )
    repo = tmp_path / "repo"
    repo.mkdir()
    for name in ("alpha.py", "beta.py"):
        (repo / name).write_text("# fixture needle\n", encoding="utf-8")
    env = os.environ.copy()
    env.update(LOCAL_AI_CONFIG=str(config), PYTHONPATH=str(root / "src"), LOCAL_AI_AGENT="codex",
               TEST_REAL_SEARCH="1" if real_backend else "0")
    params = StdioServerParameters(command=sys.executable, args=["-B", "-c", _SERVER], cwd=str(root), env=env)

    async def exchange() -> None:
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                for offset in (0, 1):
                    result = await session.call_tool("local_ai_repo", {
                        "action": "search", "root": str(repo), "query": "fixture needle",
                        "search_mode": "lexical", "offset": offset, "limit": 1,
                        "response_profile": "minimal", "max_response_tokens": 768,
                    })
                    wire = result.model_dump(by_alias=True, exclude_none=True)
                    assert not wire.get("isError", False), wire.get("content")
                    data = wire.get("structuredContent")
                    assert data and data["success"] is True
                    assert json.loads(result.content[0].text) == data
                    assert "evidence_id" in data["results"][0], data
                    if real_backend:
                        assert data["results"][0]["path"] == ("alpha.py", "beta.py")[offset]
                        assert data["results"][0]["evidence_id"]
                        assert data["results"][0]["start_line"] == 1
                    else:
                        assert data["results"][0]["evidence_id"] == str(offset + 1) * 64
                        assert data["results"][0]["start_line"] == 10 + offset
                    assert data["offset"] == offset and data["total_matches"] == 2
                    assert data["has_more"] is (offset == 0)
                    assert json_tokens(wire) <= 768

    asyncio.run(asyncio.wait_for(exchange(), timeout=30))
