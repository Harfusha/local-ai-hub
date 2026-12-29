"""Opt-in real OpenCode host with a local, deterministic streaming provider."""

from __future__ import annotations

import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import threading
import time

import pytest

from tests.test_opencode_goal_checkpoint import _isolate_hardware as _isolate_hardware, live_api as live_api


class _Provider(BaseHTTPRequestHandler):
    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert self.path == "/api/chat/completions" and data["model"] == "fixture" and data["stream"]
        self.server.roles.append([message["role"] for message in data["messages"]])
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for delta, reason in [({"role": "assistant", "content": "fixture output"}, None), ({}, "stop")]:
            chunk = {
                "id": "chatcmpl-fixture", "object": "chat.completion.chunk", "created": int(time.time()),
                "model": "fixture", "choices": [{"index": 0, "delta": delta, "finish_reason": reason}],
            }
            self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")


@pytest.mark.skipif(os.environ.get("HUB_TEST_OPENCODE_HOST") != "1", reason="opt-in OpenCode 2 host test")
def test_real_opencode_stops_at_turn_limit_without_receipts(live_api, tmp_path, monkeypatch):
    exe = shutil.which("opencode")
    assert exe, "OpenCode 2 required for host acceptance"
    app, _ = live_api
    stage = tmp_path / "host"
    project = tmp_path / "project"
    for folder, files in (
        ("tools/opencode_goal", ("index.js", "core.js", "transport.js", "package.json", "rpc.js", "tui.js")),
        ("plugins/opencode/local-ai-hub", ("index.js", "package.json")),
    ):
        (stage / folder).mkdir(parents=True)
        for name in files:
            shutil.copyfile(Path(__file__).resolve().parents[1] / folder / name, stage / folder / name)

    env = {key: os.environ[key] for key in ("SystemRoot", "WINDIR", "PATH", "PATHEXT", "COMSPEC") if key in os.environ}
    for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "TMPDIR",
                "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "XDG_CONFIG_HOME"):
        env[key] = str(stage)
    for feature in ("AUTOUPDATE", "TELEMETRY", "MODELS_FETCH", "DEFAULT_PLUGINS", "CLAUDE_CODE", "PROJECT_CONFIG"):
        env["OPENCODE_DISABLE_" + feature] = "1"
    # Subscribe through the real host RPC client. Capture only the terminal
    # adapter's toast boundary, without opening a user-facing terminal.
    observer = stage / "observer"
    observer.mkdir()
    (observer / "package.json").write_text('{"name":"goal-observer","type":"module"}', encoding="utf-8")
    (observer / "index.js").write_text("""
import { appendFileSync } from "node:fs"
import terminal from "../tools/opencode_goal/tui.js"
export default {
  id: "goal-observer",
  setup(ctx) {
    return terminal.setup({
      client: ctx,
      data: { session: { get: (id) => ({ id }) } },
      ui: { toast: { show(data) {
        appendFileSync(new URL("./events.jsonl", import.meta.url), JSON.stringify(data) + "\\n")
      } } },
    })
  },
}
""", encoding="utf-8")
    config_path = stage / "opencode.json"
    env.update(OPENCODE_PASSWORD=secrets.token_urlsafe(32), OPENCODE_CONFIG=str(config_path))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"

    def api(operation, *args):
        return subprocess.run(
            [exe, "api", operation, *args, "--server", url], cwd=project, env=env,
            capture_output=True, timeout=20, check=True,
        ).stdout

    checkpoint = app.agent_tasks.checkpoint
    terminal = threading.Event()

    def observe(*args, **kwargs):
        result = checkpoint(*args, **kwargs)
        state = result.checkpoint.state_data.get("_opencode_goal", {}).get("state", {})
        if state.get("turns") == 2:
            terminal.set()
        return result

    monkeypatch.setattr(app.agent_tasks, "checkpoint", observe)
    with ThreadingHTTPServer(("127.0.0.1", 0), _Provider) as provider:
        provider.roles = []
        config_path.write_text(json.dumps({
            "plugins": [{"package": str(stage / "tools/opencode_goal"),
                         "options": {"hubURL": f"http://127.0.0.1:{app.config['server']['port']}"}},
                        {"package": str(observer)}],
            "providers": {"local-ai-hub": {
                "name": "Local AI Hub", "package": "@opencode/ai/providers/openai-compatible",
                "settings": {"baseURL": f"http://127.0.0.1:{provider.server_port}/api"},
                "models": {"fixture": {
                    "name": "fixture", "modelID": "fixture",
                    "capabilities": {"tools": True, "input": ["text"], "output": ["text"]},
                    "limit": {"context": 32768, "output": 1024},
                }},
            }},
            "model": "local-ai-hub/fixture",
        }), encoding="utf-8")
        server = subprocess.Popen(
            [exe, "serve", "--hostname", "127.0.0.1", "--port", str(port)], cwd=project, env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        worker = threading.Thread(target=provider.serve_forever, daemon=True)
        worker.start()
        try:
            time.sleep(2.5)
            assert server.poll() is None
            # OpenCode starts workspace plugin registration on first use.
            api("command.list")
            time.sleep(3)
            commands = json.loads(api("command.list"))["data"]
            assert {"goal", "local-ai-goal"} <= {item["name"] for item in commands}
            session = json.loads(api("session.create", "--data", "{}"))["data"]["id"]
            api("session.command", "--param", "sessionID=" + session,
                "--data", json.dumps({"name": "local-ai-goal", "text": "status"}))
            assert not json.loads(api("session.context", "--param", "sessionID=" + session))["data"]
            assert not provider.roles
            spec = {"goal": "Isolated host verification", "criteria": ["verified"], "maxTurns": 2,
                    "verified_execution": {"version": 1, "units": {"verified": {"evidence_type": "test"}}}}
            api("session.command", "--param", "sessionID=" + session,
                "--data", json.dumps({"name": "goal", "text": json.dumps(spec)}))
            assert terminal.wait(30), "no final goal checkpoint"
            task = app.agent_tasks.get("goal-" + hashlib.sha256(session.encode()).hexdigest())
            state = task.checkpoint.state_data["_opencode_goal"]["state"]
            assert state["turns"] == state["maxTurns"] == len(set(state["eventIds"])) == 2
            assert state["status"] == "FAILED" and state["reason"] == "continuation limit reached"
            assert task.status.value != "completed"
            before = api("session.context", "--param", "sessionID=" + session)
            calls = len(provider.roles)
            api("session.command", "--param", "sessionID=" + session,
                "--data", json.dumps({"name": "goal", "text": "status"}))
            assert api("session.context", "--param", "sessionID=" + session) == before
            assert len(provider.roles) == calls
            events = (observer / "events.jsonl").read_text(encoding="utf-8").splitlines()
            assert [(event["sessionID"], event["message"]) for event in map(json.loads, events)] == [
                (session, "No goal for this session"),
                (session, "FAILED · 2/2 · continuation limit reached"),
            ]
            assert any(roles[-3:] == ["user", "assistant", "user"] for roles in provider.roles)
        finally:
            if server.poll() is None:
                server.terminate()
            server.wait(timeout=8)
            provider.shutdown()
            worker.join(timeout=3)
