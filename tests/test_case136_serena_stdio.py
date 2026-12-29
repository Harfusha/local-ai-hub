"""Opt-in CASE136 integration against an already provisioned local Serena."""
import asyncio
import os
from pathlib import Path

import pytest

from case_repo_stdio_support import index_fixture, repo_hub, repo_session
from tests.agent_fixture_support import bootstrap_project


@pytest.mark.skipif(os.environ.get("LOCAL_AI_HUB_RUN_SERENA_SMOKE") != "1",
                    reason="requires managed Serena and a locally cached Python language server")
def test_serena_symbol_and_pattern_search_on_indexed_project(tmp_path, monkeypatch):
    checkout = Path(__file__).resolve().parents[1]
    root = tmp_path / "alpha"
    bootstrap_project(root)
    path = "src/demo_core/consumer.py"
    source = (checkout / "docs/agent-evaluation/fixtures/alpha" / path).read_bytes()
    target = root / path
    target.parent.mkdir(parents=True)
    target.write_bytes(source)

    for name, value in {
        "SERENA_HOME": str(tmp_path / "serena-home"),
        "UV_OFFLINE": "1", "PIP_NO_INDEX": "1", "npm_config_offline": "true",
        "NO_PROXY": "localhost,127.0.0.1",
        "HTTP_PROXY": "http://127.0.0.1:9", "HTTPS_PROXY": "http://127.0.0.1:9",
    }.items():
        monkeypatch.setenv(name, value)

    async def exchange(config):
        async with repo_session(config) as call:
            symbol = await call("semantic", root, query="load_project", path=path)
            search = await call("intelligence", root, query="load_project", path=path)
            return symbol, search

    with repo_hub(tmp_path, monkeypatch, root, serena_root=checkout) as (app, config, _):
        index_fixture(app, root, [path])
        backend = app.external_tools
        assert backend.backend_available("serena")
        names = backend._serena_session(str(root)).tool_names()
        assert {"find_symbol", "search_for_pattern"} <= set(names)
        symbol, search = asyncio.run(exchange(config))
        assert backend.queries == 2 and backend.query_failures == 0

    for result in (symbol, search):
        assert result["backend"] == "serena" and not result.get("fallback_used"), result
    assert symbol["action"] == "find_symbol" and search["action"] == "search"
    hit, = symbol["result"]
    assert hit["name_path"] == "load_project" and hit["kind"] == "Function"
    assert hit["relative_path"] == path and hit["body_location"]["start_line"] == 3
    assert any("def load_project(" in line for line in search["result"][path])
    assert target.read_bytes() == source
