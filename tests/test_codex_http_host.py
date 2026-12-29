"""Opt-in Codex marketplace refresh and discovery against a disposable Hub transport."""

import json
import os
from pathlib import Path
from queue import Queue
import secrets
import shutil
import subprocess
import threading
import time

import pytest


def _inventory(executable, cwd):
    with subprocess.Popen(
        [executable, "app-server"], cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
    ) as process:
        messages = Queue()

        def reader():
            for line in process.stdout:
                messages.put(line)
            messages.put(None)

        def send(method, params, number=None):
            message = {"method": method, "params": params}
            if number is not None:
                message["id"] = number
            process.stdin.write(json.dumps(message) + "\n")
            process.stdin.flush()

        def result(number):
            deadline = time.monotonic() + 15
            while True:
                line = messages.get(timeout=max(0, deadline - time.monotonic()))
                assert line is not None, "Codex exited before answering"
                response = json.loads(line)
                if response.get("id") == number:
                    assert "error" not in response, response.get("error")
                    return response["result"]

        worker = threading.Thread(target=reader, daemon=True)
        worker.start()
        try:
            send("initialize", {"clientInfo": {"name": "hub_validation", "version": "1.0"}}, 1)
            result(1)
            send("initialized", {})
            send("mcpServerStatus/list", {"detail": "toolsAndAuthOnly"}, 2)
            return result(2)["data"]
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
                raise
            worker.join(timeout=2)


@pytest.mark.skipif(os.environ.get("HUB_TEST_CODEX_HOST") != "1", reason="opt-in Codex CLI test")
def test_codex_refreshes_stdio_to_http_and_discovers_fresh_catalog(tmp_path, monkeypatch):
    from mcp.server.fastmcp import FastMCP
    from local_ai_hub.generator import CODEX_PLUGIN_MCP_ASSET, codex_plugin_transport_bytes, write_all_generated
    from local_ai_hub.mcp_http import HTTPMCPService
    from tests.test_codex_transport_generation import CFG
    from tools.setup import refresh_codex_hub_plugin_cache

    codex = shutil.which("codex")
    assert codex, "Codex CLI required"
    for key in list(os.environ):
        if key.upper() not in {"PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "SYSTEMDRIVE"}:
            monkeypatch.delenv(key)
    for key in ("CODEX_HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "HOME", "TEMP", "TMP"):
        (tmp_path / key).mkdir()
        monkeypatch.setenv(key, str(tmp_path / key))
    monkeypatch.chdir(tmp_path)
    source = Path(__file__).resolve().parents[1]
    install = tmp_path / "marketplace"
    plugin = Path(CODEX_PLUGIN_MCP_ASSET).parent
    shutil.copytree(source / plugin, install / plugin, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    marketplace = Path(".agents/plugins/marketplace.json")
    (install / marketplace).parent.mkdir(parents=True)
    for asset in (marketplace, Path("pyproject.toml")):
        shutil.copyfile(source / asset, install / asset)
    write_all_generated(CFG, install, portable_root=source, installed_codex_transport=codex_plugin_transport_bytes())
    subprocess.run([codex, "plugin", "marketplace", "add", str(install)], check=True, timeout=20)
    initial = subprocess.run(
        [codex, "plugin", "add", "local-ai-hub@local-ai-hub", "--json"], check=True, timeout=20, capture_output=True,
    )
    home = tmp_path / "CODEX_HOME"
    cached = Path(json.loads(initial.stdout)["installedPath"]).resolve() / "mcp.json"
    assert cached.is_relative_to(home.resolve())
    assert cached.read_bytes() == codex_plugin_transport_bytes()
    server = FastMCP("host-fixture")
    name = "fixture_" + secrets.token_hex(8)

    @server.tool(name=name)
    def marker() -> str:
        return "fixture"

    service = HTTPMCPService(port=0, server=server)
    service.start()
    try:
        route = codex_plugin_transport_bytes(f"http://127.0.0.1:{service.port}/mcp")
        write_all_generated(CFG, install, portable_root=source, installed_codex_transport=route)
        ok, detail = refresh_codex_hub_plugin_cache(home / "config.toml", install)
        assert ok, detail
        assert cached.read_bytes() == route
        inventory = _inventory(codex, tmp_path)
        assert any(row["name"] == "local-ai" and name in row["tools"] for row in inventory)
    finally:
        service.stop()
