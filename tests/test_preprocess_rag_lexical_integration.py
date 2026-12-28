"""Exercise real preprocessing and SQLite RAG without loading any model."""

from contextlib import closing
from types import SimpleNamespace

from local_ai_hub.code_index import CodeIndex
from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.rag import RAGStore
from local_ai_hub.repo_tools import RepositoryTools


def test_preprocess_cold_warm_publishes_and_refreshes_lexical_rag(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    source = root / "invoice.py"
    source.write_text("def calculate_quasar_invoice():\n    return 'quasarledger'\n", encoding="utf-8")
    (root / "shipping.py").write_text("def dispatch_parcel():\n    return 'parcel'\n", encoding="utf-8")
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "features": {"rag": True, "local_models": False},
        "ollama": {"enabled": False},
        "preprocessing": {"enabled": False, "reject_temp_projects": False,
                          "require_project_markers": False, "fs_watcher_enabled": False,
                          "disable_llm_card_synthesis": True, "idle_diagnostics_enabled": False,
                          "hot_queries_enabled": False},
    }
    tools = RepositoryTools(config)
    rag = RAGStore(config, None)
    services = SimpleNamespace(repo_profile=lambda _: {}, repo_map=lambda *_: {})
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    pre = ProjectPreprocessor(config, services, rag, scheduler,
                              SimpleNamespace(index_reset=False, workspace_id=rag.workspace_id), tools,
                              code_index=CodeIndex(config, tools), deterministic=DeterministicEngine(config, tools))
    pre.enabled = True
    pre._background_work_allowed = lambda: True
    pre._yield = lambda: False
    pre._gpu_yield = lambda: False

    def finish(action):
        result = action(str(root))
        assert result["success"], result
        for _ in range(100):
            row = dict(pre._project_row(str(root)))
            assert row["status"] != "failed", row
            if (row["status"] == "complete" and
                    row["inventory_completed_generation"] >= row["inventory_request_generation"]):
                return row["workspace"]
            pre._step(row)
        raise AssertionError(f"preprocessing did not finish: {row}")

    try:
        workspace = finish(pre.register)
        cold = rag.search("quasarledger", workspace=workspace, lexical_only=True)
        assert cold["success"] and cold["results"][0]["path"] == "invoice.py", cold
        with closing(rag._connect()) as con:
            assert con.execute("SELECT count(*) FROM chunks WHERE workspace=?", (workspace,)).fetchone()[0] >= 2
        source.write_text("def calculate_nebula_invoice():\n    return 'nebulaledger'\n", encoding="utf-8")
        assert finish(pre.refresh) == workspace
        warm = rag.search("nebulaledger", workspace=workspace, lexical_only=True)
        assert warm["success"] and warm["results"][0]["path"] == "invoice.py", warm
        assert "nebulaledger" in warm["results"][0]["text"]
        old = rag.search("quasarledger", workspace=workspace, lexical_only=True)
        assert all("quasarledger" not in item["text"] for item in old["results"]), old
    finally:
        assert pre.close()
