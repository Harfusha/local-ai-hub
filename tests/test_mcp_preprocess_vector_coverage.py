import logging
import threading
from contextlib import closing
from types import SimpleNamespace

from local_ai_hub import client as client_module, http_server, mcp_server
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.rag import RAGStore
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.service_review import ServiceReviewMixin


def test_scoped_vector_coverage_over_mcp_and_http(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
              "preprocessing": {"enabled": False, "reject_temp_projects": False, "fs_watcher_enabled": False}}
    rag = RAGStore(config)
    prep = ProjectPreprocessor(config, None, rag,
                               SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
                               None, RepositoryTools(config))
    services = ServiceReviewMixin()
    services.config, services.preprocessor = config, prep
    client = server = thread = None
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"]
        workspace = prep._project_row(str(root.resolve()))["workspace"]
        with closing(rag._connect()) as con:
            con.executemany(
                "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
                "VALUES(?,?,0,'hash','text',?,'space')",
                [(workspace, "vector.py", "[0.2,0.3]"), (workspace, "lexical.py", "[]")],
            )
            con.commit()
        calls = []
        original_stats = rag.workspace_stats

        def stats(*args, **kwargs):
            calls.append(kwargs.get("include_vector_coverage"))
            return original_stats(*args, **kwargs)

        monkeypatch.setattr(rag, "workspace_stats", stats)
        prep._invalidate_status_cache()
        app = SimpleNamespace(config={**config, "security": {}, "telemetry": {"mode": "off"}},
                              services=services, preprocessor=prep, logger=logging.getLogger(__name__))
        monkeypatch.setattr(http_server, "APP", app)
        server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
        server.daemon_threads = True
        monkeypatch.setattr(client_module, "load_config", lambda *a, **k: {"server": {"port": server.server_address[1]}})
        client = client_module.HubClient(auto_start=False)
        monkeypatch.setattr(mcp_server, "CLIENT", client)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        ordinary = mcp_server.local_ai_repo(action="preprocess_status", root=str(root))
        assert ordinary["projects"][0]["rag_vector_coverage_state"] == "not_requested"
        detailed = mcp_server.local_ai_repo(action="preprocess_status", root=str(root), mode="vector_coverage")
        project = detailed["projects"][0]
        assert project["rag_vector_coverage_state"] == "measured"
        assert project["rag_vector_coverage_scope"] == "workspace"
        assert project["rag_vector_chunks"] == 1 and project["rag_empty_vector_chunks"] == 1
        assert calls == [False, True]
        assert services.preprocess({"action": "status", "include_vector_coverage": True})["success"] is False
        assert services.preprocess({"action": "status", "root": str(root), "include_vector_coverage": "true"})["success"] is False
    finally:
        if client is not None:
            client.close()
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(timeout=5)
        prep.close()
