import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

from local_ai_hub import http_server_proxy, mcp_server
from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.client import HubClient
from local_ai_hub.http_api_post import HttpPostHelpersMixin


def test_artifact_missing_status_survives_http_and_mcp(tmp_path, monkeypatch):
    store = ArtifactStore(tmp_path)
    artifact_id = store.put("bounded evidence", kind="fixture")
    monkeypatch.setattr(http_server_proxy.services_module, "APP", SimpleNamespace(artifacts=store, config={}))
    monkeypatch.setattr(mcp_server, "ADOPTION_METRICS", None)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda *a, **k: None)

    class Handler(BaseHTTPRequestHandler, HttpPostHelpersMixin):
        def do_POST(self):
            assert self.path == "/api/artifact/get"
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self._handle_post_artifact_get(body)

        def _send(self, status, payload):
            data = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        client = HubClient(auto_start=False)
        client._http_port = server.server_address[1]
        client.base_url = f"http://127.0.0.1:{client._http_port}"
        monkeypatch.setattr(mcp_server, "CLIENT", client)
        try:
            async def get(id, *, binary=False):
                _, result = await mcp_server.mcp.call_tool(
                    "local_ai_artifact", {"action": "get", "artifact_id": id, "binary": binary}
                )
                return result

            present = asyncio.run(get(artifact_id))
            assert present["success"] is True and present["text"] == "bounded evidence"
            import base64
            image = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/l2cAAAAASUVORK5CYII=")
            image_id = store.put_bytes(image, kind="fixture-image", mime_type="image/png")
            metadata = asyncio.run(get(image_id, binary=True))
            assert metadata["success"] is True, metadata
            assert metadata["size_bytes"] == len(image)
            assert metadata["mime_type"] == "image/png" and "data_base64" not in metadata
            missing = asyncio.run(get("art_" + "0" * 24))
            assert missing["success"] is False
            assert missing["status_code"] == 404
            assert missing["terminal"] is True and missing["retryable"] is False
        finally:
            client.close()
            server.shutdown()
            worker.join(timeout=3)
        assert not worker.is_alive()
