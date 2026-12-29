"""CASE132 patch transport through real stdio, HTTP and Git, without a model."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from contextlib import closing

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from local_ai_hub import http_server
from local_ai_hub.app import LocalAIApp
from local_ai_hub.services import LocalAIServices
from tools.wheel_smoke import _write_smoke_config


def test_case132_patch_lf_stdio_http_git(tmp_path, monkeypatch):
    repo = tmp_path / "fixture"
    repo.mkdir()
    original = b"first = 0\nvalue = 1\nlast = 3\n"
    source = repo / "fixture.py"
    source.write_bytes(original)
    valid = (
        "diff --git a/fixture.py b/fixture.py\n"
        "--- a/fixture.py\n+++ b/fixture.py\n@@ -1,3 +1,3 @@\n"
        " first = 0\n-value = 1\n+value = 2\n last = 3\n"
    )
    malformed = valid.replace("@@ -1,3 +1,3 @@", "@@ -1,4 +1,4 @@")
    # Separate negative control beyond the two manifest cases.
    inapplicable = valid.replace("-value = 1", "-value = 9")
    patches = json.loads(json.dumps([valid, malformed, inapplicable]))
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True, timeout=10, creationflags=flags)
    for patch, expected in zip(patches, (True, False, False), strict=True):
        check = subprocess.run(
            ["git", "apply", "--check", "-"], cwd=repo, input=patch.encode(),
            capture_output=True, timeout=10, creationflags=flags,
        )
        assert (check.returncode == 0) is expected, check.stderr

    observed = []
    validate = LocalAIServices.validate_patch

    def observe(self, payload):
        observed.append(payload["patch"])
        return validate(self, payload)

    monkeypatch.setattr(LocalAIServices, "validate_patch", observe)

    async def exchange(config):
        params = StdioServerParameters(
            command=sys.executable,
            args=["-B", "-c", "from local_ai_hub import mcp_server as m; m.CLIENT.auto_start=False; m.main()"],
            cwd=str(tmp_path), env={**os.environ, "LOCAL_AI_CONFIG": str(config),
                                    "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
        )
        async with asyncio.timeout(35), stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                catalog = await session.list_tools()
                tool = next(t for t in catalog.tools if t.name == "local_ai_repo")
                assert "validate_patch" in tool.inputSchema["properties"]["action"]["enum"]
                for patch, expected, syntax in zip(
                    patches, (True, False, False), (True, False, True), strict=True,
                ):
                    result = await session.call_tool(tool.name, {
                        "action": "validate_patch", "root": str(repo), "query": patch,
                    })
                    data = result.structuredContent
                    assert not result.isError and data and data["success"], result.content
                    assert json.loads(result.content[0].text) == data
                    assert data["valid"] is expected and data["syntax_valid"] is syntax, data
                    assert data["applicability_checked"] is True
                    assert source.read_bytes() == original

    with http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler) as server:
        config = _write_smoke_config(tmp_path, port=server.server_port)
        with closing(LocalAIApp(str(config))) as app:
            monkeypatch.setattr(http_server, "APP", app)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                asyncio.run(exchange(config))
            finally:
                server.shutdown()
                worker.join(timeout=5)
            assert not worker.is_alive()
    assert observed == [valid, malformed, inapplicable]
    assert source.read_bytes() == original
