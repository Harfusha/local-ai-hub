import logging
import threading
from types import SimpleNamespace

from local_ai_hub import client as client_module, http_server, mcp_server


def test_unavailable_vector_coverage_survives_loopback_http_and_mcp(tmp_path, monkeypatch):
    root = str((tmp_path / "project").resolve())
    calls = []
    project = {
        "root": root,
        "status": "complete",
        "rag_coverage_state": "unavailable",
        "rag_active_profile": "structural_e5",
        "rag_route_epoch": 3,
        "rag_indexed_files": None,
        "rag_chunked_files": None,
        "rag_chunks": None,
        "rag_read_uncertain_files": None,
        "rag_vector_chunks": None,
        "rag_empty_vector_chunks": None,
    }

    def status(requested_root=None, *, include_vector_coverage=False):
        calls.append((requested_root, include_vector_coverage))
        assert requested_root == root
        assert include_vector_coverage is True
        return {"success": True, "projects": [project], "rag_coverage_deferred": False}

    preprocessor = SimpleNamespace(status=status)

    def preprocess(payload, *, local_operator=False):
        return preprocessor.status(
            payload.get("root"),
            include_vector_coverage=payload.get("include_vector_coverage", False),
        )

    app = SimpleNamespace(
        config={"server": {"state_dir": str(tmp_path)}, "security": {}, "telemetry": {"mode": "off"}},
        logger=logging.getLogger(__name__),
        preprocessor=preprocessor,
        services=SimpleNamespace(preprocess=preprocess),
    )
    previous_app = http_server.APP
    http_server.APP = app
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    server.daemon_threads = True
    port = server.server_address[1]
    monkeypatch.setattr(client_module, "load_config", lambda *a, **k: {"server": {"port": port}})
    client = client_module.HubClient(auto_start=False)
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        result = mcp_server.local_ai_repo(
            action="preprocess_status", mode="vector_coverage", root=root,
        )
        assert result["success"] is True
        row = result["projects"][0]
        assert row["rag_coverage_state"] == "unavailable"
        assert row["rag_active_profile"] == "structural_e5" and row["rag_route_epoch"] == 3
        # Compact wire may omit unknown counts; it must never promote them to zero.
        assert all(row.get(field) is None for field in (
            "rag_indexed_files", "rag_chunked_files", "rag_chunks", "rag_read_uncertain_files",
            "rag_vector_chunks", "rag_empty_vector_chunks",
        ))
        assert calls == [(root, True)]
    finally:
        client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)
        http_server.APP = previous_app
    assert not thread.is_alive()
