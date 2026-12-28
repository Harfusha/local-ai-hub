import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from local_ai_hub.projection import AgentProjector


_SERVER = r"""
import hashlib
import os
from pathlib import Path
from local_ai_hub import mcp_server

root = Path(os.environ["FIXTURE_ROOT"])
digest = hashlib.sha256((root / "source.py").read_bytes()).hexdigest()

def post(path, payload, **kwargs):
    if path == "/api/telemetry/tool-accounting":
        return {"success": True}
    if path != "/api/search":
        raise AssertionError(path)
    return {
        "success": True, "root": str(root), "offset": 0, "limit": 1,
        "total_matches": 1, "has_more": False,
        "results": [{
            "path": "source.py", "start_line": 1, "end_line": 100,
            "evidence_id": "e" * 64, "content_hash": digest, "snapshot_verified": True,
            "revision_verified": False, "read_at": 123.0, "partial": True,
            "truncated": True, "omitted_lines": 100, "requested_end_line": 200,
            "slice_recovery": {"path": "source.py", "start_line": 101, "end_line": 200,
                               "content_hash": digest, "repository_revision": None},
            "text": "source line " * 300,
        }],
    }

mcp_server.CLIENT.post = post
mcp_server.CLIENT.ensure_server = lambda **kwargs: True
mcp_server.main()
"""


def test_projection_marks_loss_and_keeps_distinct_snapshots():
    digest = "a" * 64
    hit = {"path": "a.py", "start_line": 1, "end_line": 20, "content_hash": digest,
           "snapshot_verified": True, "revision_verified": False, "text": "x" * 2000}
    other = {**hit, "content_hash": "b" * 64, "text": "other"}
    result = AgentProjector({}).project({"results": [hit, other]}, task_kind="search")["results"]
    assert len(result) == 2
    assert result[0]["partial"] and result[0]["projection_truncated"]
    assert result[0]["projection_recovery"]["content_hash"] == digest
    assert result[1]["content_hash"] == "b" * 64
    unverified = AgentProjector._trim_evidence({**hit, "snapshot_verified": False}, "search")
    assert unverified["partial"] and "projection_recovery" not in unverified


def test_mcp_search_retains_recovery_and_reauthorizes_source(tmp_path):
    root = Path(__file__).resolve().parents[1]
    repo = tmp_path / "repo"
    repo.mkdir()
    source = repo / "source.py"
    source.write_text("source line\n" * 200, encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    config = tmp_path / "config.toml"
    config.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n[server]\nauto_start_ollama = false\n'
        f'state_dir = {json.dumps((tmp_path / "state").as_posix())}\n'
        f'[security]\nallowed_roots = [{json.dumps(repo.as_posix())}]\n', encoding="utf-8",
    )
    env = {**os.environ, "LOCAL_AI_CONFIG": str(config), "PYTHONPATH": str(root / "src"),
           "LOCAL_AI_AGENT": "codex", "FIXTURE_ROOT": str(repo)}
    params = StdioServerParameters(command=sys.executable, args=["-B", "-c", _SERVER], cwd=str(root), env=env)

    async def exchange():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                for profile, budget in (("compact", 4096), ("minimal", 2048)):
                    response = await session.call_tool("local_ai_repo", {
                        "action": "search", "root": str(repo), "query": "source",
                        "limit": 1, "response_profile": profile, "max_response_tokens": budget,
                    })
                    data = response.structuredContent
                    assert data and data["success"], (profile, data)
                    hit = data["results"][0]
                    assert hit.get("partial") is True and hit.get("revision_verified") is False, (profile, hit)
                    assert hit["read_at"] == 123.0 and hit["slice_recovery"]["content_hash"] == digest
                    assert hit["slice_recovery"]["start_line"] == 101
                recovery = hit["slice_recovery"]
                args = {"action": "source", "root": str(repo), "path": recovery["path"],
                        "line_start": recovery["start_line"], "line_end": recovery["end_line"],
                        "expected_file_sha256": recovery["content_hash"]}
                response = await session.call_tool("local_ai_artifact", args)
                assert response.structuredContent and response.structuredContent["success"]
                source.write_text("changed", encoding="utf-8")
                response = await session.call_tool("local_ai_artifact", args)
                assert response.structuredContent and response.structuredContent["success"] is False
                response = await session.call_tool("local_ai_artifact", {**args, "root": str(tmp_path)})
                assert response.structuredContent and response.structuredContent["success"] is False

    asyncio.run(asyncio.wait_for(exchange(), timeout=40))
