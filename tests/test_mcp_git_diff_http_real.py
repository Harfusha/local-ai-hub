import asyncio
import hashlib
import json
import subprocess
from urllib.parse import urlencode
from urllib.request import urlopen

import mcp.types as mcp_types

from local_ai_hub import mcp_server
from local_ai_hub.client import HubClient
from tests.test_http_route_operation_acceptance import running_http_hub


def test_mcp_git_diff_over_http_preserves_full_identity(running_http_hub, tmp_path, monkeypatch):
    base_url, _app = running_http_hub
    repo = tmp_path / "repo"
    repo.mkdir()
    target = repo / "example.txt"
    target.write_text("original\n", encoding="utf-8")
    subprocess.run(["git", "init", "--quiet", str(repo)], check=True, timeout=15)
    subprocess.run(["git", "-C", str(repo), "add", "example.txt"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.com",
                    "commit", "-qm", "fixture"], check=True, timeout=15)
    target.write_text("".join(f"changed {i}\n" for i in range(100)), encoding="utf-8")
    with urlopen(base_url + "/api/git/diff?" + urlencode({"root": str(repo), "path": "example.txt", "max_lines": 10}), timeout=15) as response:
        raw = json.load(response)
    assert isinstance(raw.get("diff_sha256"), str), repr((raw.get("success"), raw.get("diff_sha256"), list(raw)))
    assert "stats_complete" in raw and "paths_complete" in raw
    client = HubClient(config_path=str(tmp_path / "config.toml"), auto_start=False)
    client._http_port = int(base_url.rsplit(":", 1)[1])
    client.base_url = base_url
    client_raw = client.get('/api/git/diff?' + urlencode({"root": str(repo), "path": "example.txt", "max_lines": 10, "base": "HEAD"}))
    assert isinstance(client_raw.get("diff_sha256"), str), repr((client_raw.get("success"), list(client_raw)))
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)

    async def call():
        req = mcp_types.CallToolRequest(method="tools/call", params=mcp_types.CallToolRequestParams(
            name="local_ai_repo", arguments={"action": "git_diff", "root": str(repo), "path": "example.txt",
                                               "max_tokens": 10, "response_profile": "compact",
                                               "max_response_tokens": 1600}))
        return (await mcp_server.mcp._mcp_server.request_handlers[mcp_types.CallToolRequest](req)).root

    try:
        result = asyncio.run(call())
        assert result.isError is False
        data = result.structuredContent
        assert data["success"] is True, data
        assert data["truncated"] is True
        assert "diff_sha256" in data, sorted(data)
        full_diff = subprocess.check_output([
            "git", "-C", str(repo), "diff", "--no-ext-diff", "--no-textconv", "--unified=3", "--", ":(literal)example.txt",
        ], timeout=15)
        assert data["diff_sha256"] == hashlib.sha256(full_diff).hexdigest()
        assert "example.txt" in data["changed_files"]
        assert data["stats_complete"] is False
        assert data["paths_complete"] is True
        assert json.loads(result.content[0].text)["diff_sha256"] == data["diff_sha256"]
    finally:
        client.close()
