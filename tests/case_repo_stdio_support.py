"""Run source-backed MCP clients against a test-owned Hub."""
import asyncio
from contextlib import asynccontextmanager, closing, contextmanager
import json
import os
from pathlib import Path
import sys
import threading

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from local_ai_hub import http_server
from local_ai_hub.app import LocalAIApp
from tools.wheel_smoke import _write_smoke_config


@contextmanager
def repo_hub(tmp_path, monkeypatch, *roots, handler=http_server.Handler, serena_root=None):
    with http_server.LocalAIHTTPServer(("127.0.0.1", 0), handler) as server:
        config = _write_smoke_config(tmp_path, port=server.server_port)
        settings = config.read_text(encoding="utf-8")
        if serena_root is not None:
            settings = settings.replace(
                "[code_intelligence]\nenabled = false", "[code_intelligence]\nenabled = true\nserena_enabled = true",
            )
            settings += f"\n[setup]\ninstall_optional_tools=false\ninstall_dir={json.dumps(str(serena_root))}\n"
        allowed = json.dumps([str(root) for root in roots])
        config.write_text(settings.replace("[security]", f"[security]\nallowed_roots = {allowed}"), encoding="utf-8")
        with closing(LocalAIApp(str(config))) as app, monkeypatch.context() as patch:
            patch.setattr(http_server, "APP", app)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                yield app, config, server
            finally:
                server.shutdown()
                worker.join(timeout=5)
                assert not worker.is_alive()


def index_fixture(app, root, paths):
    """Populate both indexes and check every fixture path against its bytes."""
    paths = list(paths)
    facts = app.services.deterministic.update_files_batch(str(root), paths)
    assert facts["success"] and facts["updated"] == len(paths) and facts["failed"] == 0, facts
    index = app.code_index.update_files_batch(str(root), paths)
    assert index["success"] and index["files_processed"] == len(paths), index
    assert index["coverage_complete"] and index["parse_outcomes"]["complete"], index
    evidence = app.code_index.impact(str(root), paths, verify_freshness=True)
    assert evidence["coverage"]["complete"] and not evidence["truncated"], evidence
    freshness = app.code_index.verify_impact_freshness(str(root), paths, evidence)
    assert freshness["verified_count"] == len(paths) and not freshness["stale_count"], freshness
    assert freshness["unknown_count"] == 0, freshness


@asynccontextmanager
async def repo_session(config):
    package = Path(http_server.__file__).resolve().parent
    child = (
        "import sys, pathlib; package = pathlib.Path(sys.argv.pop(1)); "
        "sys.path.insert(0, str(package.parent)); from local_ai_hub import mcp_server as m; "
        "assert pathlib.Path(m.__file__).resolve() == package / 'mcp_server.py'; "
        "m.CLIENT.auto_start = False; m.main()"
    )
    params = StdioServerParameters(
        command=sys.executable, args=["-I", "-B", "-c", child, str(package)],
        cwd=str(config.parent), env={**os.environ, "LOCAL_AI_CONFIG": str(config)},
    )
    async with asyncio.timeout(45), stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            catalog = await session.list_tools()
            repo = next(tool for tool in catalog.tools if tool.name == "local_ai_repo")
            actions = repo.inputSchema["properties"]["action"]["enum"]

            async def call(action, root, **kwargs):
                assert action in actions
                reply = await session.call_tool(repo.name, {"action": action, "root": str(root), **kwargs})
                data = reply.structuredContent
                assert not reply.isError and data and data["success"], reply.content
                assert json.loads(reply.content[0].text) == data
                return data

            yield call
