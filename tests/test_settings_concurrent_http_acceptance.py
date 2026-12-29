from __future__ import annotations

import hashlib
import json
import multiprocessing
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

from local_ai_hub.config import load_config


def _serve_settings(config_path, journal_path, ready, stop):
    from local_ai_hub import agent_asset_sync, http_server

    http_server.APP = SimpleNamespace(
        config=load_config(config_path, probe_hardware=False, include_capability_evidence=False),
        telemetry=None, logger=None,
    )

    def record_refresh(_path, config):
        from local_ai_hub.generator import generate_skill_markdown

        entry = {"profile": config["hardware"]["profile"], "repo": config["features"]["repo"]}
        Path(journal_path).with_suffix(".md").write_text(generate_skill_markdown(config), encoding="utf-8")
        with open(journal_path, "a", encoding="utf-8") as journal:
            journal.write(json.dumps(entry) + "\n")
        return {"skipped": True}

    agent_asset_sync.refresh_agent_assets_after_config_change = record_refresh

    class Handler(http_server.Handler):
        def _begin_trace(self, *_args):
            return None

        def _validate_host_and_origin(self):
            return True

        def _require_authorized(self, *_args, **_kwargs):
            return True

        def _validate_payload(self, *_args):
            return None

        def log_message(self, _format, *_args):
            return None

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.timeout = 0.1
        ready.send(server.server_port)
        ready.close()
        while not stop.is_set():
            server.handle_request()


def _post(port, payload):
    connection = HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        connection.request("POST", "/api/config/update", json.dumps(payload),
                           {"Content-Type": "application/json"})
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def test_two_http_processes_serialize_settings_and_asset_refresh(tmp_path: Path):
    config = tmp_path / "config.toml"
    config.write_text('[local_ai_hub]\nconfig_schema_version = 1\n[hardware]\nprofile = "balanced"\n',
                      encoding="utf-8")
    journal = tmp_path / "assets.jsonl"
    context = multiprocessing.get_context("spawn")
    stop = context.Event()
    processes = []
    ports = []
    try:
        for _ in range(2):
            reader, writer = context.Pipe(duplex=False)
            process = context.Process(target=_serve_settings, args=(str(config), str(journal), writer, stop))
            process.start()
            writer.close()
            processes.append(process)
            assert reader.poll(15), "HTTP process failed to start"
            ports.append(reader.recv())
            reader.close()

        empty_revision = hashlib.sha256(b"").hexdigest()
        with ThreadPoolExecutor(max_workers=2) as pool:
            writes = [pool.submit(_post, port, {"action": "update", "expected_revision": empty_revision,
                                                "settings": {"hardware.profile": profile}})
                      for port, profile in zip(ports, ("low", "high"))]
            results = [write.result() for write in writes]
        assert sorted(status for status, _ in results) == [200, 409]
        revision = next(body["revision"] for status, body in results if status == 200)
        assert next(body["error_code"] for status, body in results if status == 409) == "revision_conflict"

        # A reset and update based on the same revision cannot both commit.
        with ThreadPoolExecutor(max_workers=2) as pool:
            reset = pool.submit(_post, ports[0], {"action": "reset", "expected_revision": revision})
            update = pool.submit(_post, ports[1], {"action": "update", "expected_revision": revision,
                                                  "settings": {"features.repo": False}})
            results = [reset.result(), update.result()]
        assert sorted(status for status, _ in results) == [200, 409]
        # Without a revision, independent patches must still merge in order.
        with ThreadPoolExecutor(max_workers=2) as pool:
            profile = pool.submit(_post, ports[0], {"action": "update", "settings": {"hardware.profile": "max"}})
            feature = pool.submit(_post, ports[1], {"action": "update", "settings": {"features.repo": True}})
            assert profile.result()[0] == 200
            assert feature.result()[0] == 200
        final = load_config(config, probe_hardware=False, include_capability_evidence=False)
        assert final["hardware"]["profile"] == "max"
        assert final["features"]["repo"] is True
        last = json.loads(journal.read_text(encoding="utf-8").splitlines()[-1])
        assert last == {"profile": final["hardware"]["profile"], "repo": final["features"]["repo"]}
        from local_ai_hub.generator import generate_skill_markdown

        assert journal.with_suffix(".md").read_text(encoding="utf-8") == generate_skill_markdown(final)
    finally:
        stop.set()
        for process in processes:
            process.join(10)
            if process.is_alive():
                process.terminate()
                process.join(5)
