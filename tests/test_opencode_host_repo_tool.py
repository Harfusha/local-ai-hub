"""Opt-in ordinary OpenCode plugin, stdio MCP and loopback Hub, without a model."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import threading
import time

import pytest

from local_ai_hub.client_adapters.adapters.opencode import OpenCodeAdapter
from tests.test_opencode_goal_checkpoint import _isolate_hardware as _isolate_hardware, live_api as live_api


@pytest.mark.skipif(os.environ.get("HUB_TEST_OPENCODE_HOST") != "1", reason="opt-in OpenCode 2 host test")
def test_real_opencode_reads_git_diff_through_hub_mcp(live_api, tmp_path):
    exe = shutil.which("opencode")
    assert exe, "OpenCode 2 required for host acceptance"
    app, _ = live_api
    project = tmp_path / "project"
    marker = f"evidence-{secrets.token_hex(12)}.txt"
    stage = tmp_path / "host"
    plugin = stage / "plugins/opencode/local-ai-hub"
    plugin.mkdir(parents=True)
    root = Path(__file__).resolve().parents[1]
    for name in ("index.js", "package.json"):
        shutil.copyfile(root / "plugins/opencode/local-ai-hub" / name, plugin / name)

    env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR", "PATH", "PATHEXT", "COMSPEC") if key in os.environ}
    for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "TMPDIR",
                "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME"):
        env[key] = str(stage)
    for feature in ("AUTOUPDATE", "TELEMETRY", "MODELS_FETCH", "DEFAULT_PLUGINS", "CLAUDE_CODE", "PROJECT_CONFIG"):
        env["OPENCODE_DISABLE_" + feature] = "1"
    config_path = stage / "opencode.json"
    env["OPENCODE_CONFIG"] = str(config_path)
    # Use the normal stdio integration, independent of the managed AppContainer launcher.
    server = OpenCodeAdapter().get_js_plugin_server_config(str(tmp_path), sys.executable, app.config["server"]["port"])
    config = tmp_path / "config.toml"
    with config.open("a", encoding="utf-8") as handle:
        handle.write('\n[hardware]\nprofile = "balanced"\n')
    server["environment"].update(LOCAL_AI_CONFIG=str(config), PYTHONPATH=str(root / "src"),
                                 PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1")

    requests = []
    errors = []
    call_id = "call_fixture_git_diff"
    answer = "Repository evidence confirmed"

    class Provider(BaseHTTPRequestHandler):
        def do_POST(self):
            try:
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                assert self.path == "/api/chat/completions" and request["model"] == "fixture" and request["stream"]
                messages = request["messages"]
                names = [tool["function"]["name"] for tool in request.get("tools", [])]
                if names:
                    requests.append([message["role"] for message in messages])
                if not names:
                    # The host can prompt for a session title without tools.
                    delta, reason = {"role": "assistant", "content": "Fixture session"}, "stop"
                elif len(requests) == 1:
                    assert "local_ai_repo" in names, names
                    # Publish the nonce only after the host has built its initial context.
                    assert marker not in json.dumps(messages)
                    (project / "README.md").write_text(marker + "\n", encoding="utf-8")
                    call = {"index": 0, "id": call_id, "type": "function", "function": {
                        "name": "local_ai_repo",
                        "arguments": json.dumps({"action": "git_diff", "root": str(project), "path": "README.md"}),
                    }}
                    delta, reason = {"role": "assistant", "tool_calls": [call]}, "tool_calls"
                else:
                    assert len(requests) == 2, requests
                    results = [m for m in messages if m["role"] == "tool" and m.get("tool_call_id") == call_id]
                    assert len(results) == 1, (requests, str(messages[-1])[-550:])
                    result = json.dumps(results[0]["content"])
                    assert marker in result, result[:1500]
                    delta, reason = {"role": "assistant", "content": answer}, "stop"
            except Exception as exc:
                errors.append(str(exc))
                self.send_error(400)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            parts = [delta]
            if reason == "tool_calls":
                arguments = call["function"]["arguments"]
                call["function"]["arguments"] = ""
                parts.append({"tool_calls": [{"index": 0, "function": {"arguments": arguments}}]})
            for part, finish in [*((part, None) for part in parts), ({}, reason)]:
                chunk = {
                    "id": f"chatcmpl-fixture-{len(requests)}", "object": "chat.completion.chunk",
                    "created": int(time.time()), "model": "fixture",
                    "choices": [{"index": 0, "delta": part, "finish_reason": finish}],
                }
                if finish:
                    chunk["usage"] = {"prompt_tokens": 1100, "completion_tokens": 40, "total_tokens": 1140}
                self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")

    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as provider:
        config_path.write_text(json.dumps({
            "plugins": [{"package": str(plugin), "options": {"server": server}}],
            "providers": {"local-ai-hub": {
                "name": "Local AI Hub", "package": "@opencode/ai/providers/openai-compatible",
                "settings": {"baseURL": f"http://127.0.0.1:{provider.server_port}/api"},
                "models": {"fixture": {
                    "name": "fixture", "modelID": "fixture",
                    "capabilities": {"tools": True, "input": ["text"], "output": ["text"]},
                    "limit": {"context": 131072, "output": 4096},
                }},
            }},
            "model": "local-ai-hub/fixture",
        }), encoding="utf-8")
        worker = threading.Thread(target=provider.serve_forever, daemon=True)
        worker.start()
        try:
            completed = subprocess.run(
                [exe, "run", "--standalone", "--model", "local-ai-hub/fixture", "Check the README diff."],
                cwd=project, env=env, capture_output=True, timeout=45,
            )
        finally:
            provider.shutdown()
            worker.join(timeout=3)
    output = (completed.stdout + completed.stderr).decode("utf-8", errors="replace")
    assert not errors, (errors, output[-1000:])
    assert completed.returncode == 0 and len(requests) == 2 and answer in output, (requests, output[-1500:])
