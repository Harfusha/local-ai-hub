"""Synthetic benchmark producer, persisted profile and identity-bound routing."""

import json
import subprocess
import sys

from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.task_qualification import (
    BackendMemorySampler, persist_task_qualification, run_task_cases,
)
from test_task_qualification import process_api, runner, suite


def test_produced_profile_routes_only_matching_provider_after_restart(tmp_path, monkeypatch):
    from local_ai_hub import task_qualification

    monkeypatch.setattr(task_qualification, "BackendMemorySampler", lambda url, **kwargs:
                        BackendMemorySampler(url, psutil_module=process_api()))
    engine = runner(tmp_path)
    engine.runtime._supports_http_attempt_telemetry = True
    report = run_task_cases(engine, suite(20), model="small:1.5b", timeout_seconds=30, max_calls=20)
    cfg = {**engine.config, "server": {"state_dir": str(tmp_path)}}
    result = persist_task_qualification(ArtifactStore(tmp_path), cfg, report, reviewed=True, activate=True)
    assert result["host_qualified"] and result["effective_state"] == "green"
    config_path = tmp_path / "synthetic-config.json"
    config_path.write_text(json.dumps(cfg), encoding="utf-8")
    inventory_path = tmp_path / "synthetic-inventory.json"
    inventory_path.write_text(json.dumps(report["inventory"]), encoding="utf-8")
    script = """
import json, sys
from local_ai_hub.model_capability_matrix import load_execution_manifest, select_task_route
cfg = json.load(open(sys.argv[1], encoding="utf-8"))
identity = json.load(open(sys.argv[2], encoding="utf-8"))
manifest = load_execution_manifest(cfg)
options = dict(purpose="log_level", language="en", input_tokens=20, output_tokens=20, label_count=2)
route = select_task_route(manifest, "classify", execution=identity, **options)
changed = {**identity, "model_digest": "0" * 64}
invalid = select_task_route(manifest, "classify", execution=changed, **options)
wrong_provider = select_task_route(manifest, "classify", execution={**identity, "provider": "other"}, **options)
# Send the selected provider through the real Ollama transport to a loopback fake.
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace
from local_ai_hub.ollama import OllamaRuntime
calls = []
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass
    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        calls.append(["ollama", payload["model"]])
        body = b'{"response":"fixture","done":true,"eval_count":1}\\n'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
thread = Thread(target=server.serve_forever, daemon=True)
thread.start()
try:
    runtime = object.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}}
    runtime.base_url = f"http://127.0.0.1:{server.server_port}"
    runtime.timeout = 3
    runtime.loaded_model_inventory = lambda **kwargs: {
        "complete": True, "models": [{"name": "small:1.5b", "digest": "a" * 64}]}
    runtime.model_digest = lambda *args, **kwargs: "a" * 64
    runtime.basalt = SimpleNamespace(supports=lambda _: True,
        request_stream=lambda *a, **k: (_ for _ in ()).throw(AssertionError("wrong provider")))
    for selected in (route, invalid, wrong_provider):
        if selected is not None:
            assert selected["provider"] == "ollama"
            response = runtime.request_stream("/api/generate",
                {"model": selected["model"], "prompt": "fixture"}, None, force_ollama=True)
            assert response.get("response") == "fixture", response
    runtime.model_digest = lambda *args, **kwargs: "0" * 64
    stale = runtime.request_stream("/api/generate", {"model": route["model"], "prompt": "fixture"},
                                  None, force_ollama=True)
    assert stale["error_code"] == "model_identity_changed" and stale["request_not_sent"]
finally:
    server.shutdown()
    server.server_close()
    thread.join()
print(json.dumps(calls))
"""
    calls = json.loads(subprocess.check_output(
        [sys.executable, "-c", script, str(config_path), str(inventory_path)], text=True,
    ))
    assert calls == [["ollama", "small:1.5b"]]
