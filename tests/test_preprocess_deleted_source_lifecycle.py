"""Verify deletion and recreation through the real isolated preprocessing pipeline."""
from contextlib import closing
from types import SimpleNamespace

from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.rag import RAGStore
from local_ai_hub.repo_tools import RepositoryTools


def test_deleted_source_leaves_all_indexes_and_can_be_recreated(tmp_path, monkeypatch):
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "features": {"rag": True},
        "preprocessing": {"enabled": False, "reject_temp_projects": False,
                          "fs_watcher_enabled": False, "disable_llm_card_synthesis": True,
                          "idle_diagnostics_enabled": False, "hot_queries_enabled": False},
        "ollama": {"enabled": False},
        "models": {"embedding": "fixture", "embedding_dimension": 3},
        "rag": {"dedup_near_duplicates": False},
    }

    class EmbeddingStub:
        def embed(self, texts, **_kwargs):
            return {"success": True, "space_id": "fixture", "embedding_space_id": "fixture",
                    "model": "fixture", "backend": "test", "device": "cpu",
                    "model_digest": "a" * 64, "embeddings": [[1.0, 0.0, 0.0] for _ in texts]}

    monkeypatch.setattr("local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
                        lambda _config, *, operation, language=None: {
                            "operation": operation, "language": language, "model": "fixture",
                            "backend": "test", "device": "cpu", "model_digest": "a" * 64})
    tools = RepositoryTools(config)
    deterministic = DeterministicEngine(config, tools)
    rag = RAGStore(config, services=EmbeddingStub())
    prep = ProjectPreprocessor(config, SimpleNamespace(repo_profile=lambda _root: {}, repo_map=lambda *_args: {}),
                               rag, SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
                               SimpleNamespace(), tools, deterministic=deterministic)
    root = tmp_path / "project"
    root.mkdir()
    source = root / "source.py"
    source.write_text("def calculate():\n    return 'olduniquemarker'\n", encoding="utf-8")
    try:
        prep.enabled = True
        monkeypatch.setattr(prep, "_background_work_allowed", lambda: True)
        monkeypatch.setattr(prep, "_yield", lambda: False)
        monkeypatch.setattr(prep, "_gpu_yield", lambda: False)
        assert prep.register(str(root))["success"]

        def finish():
            for _ in range(100):
                row = dict(prep._project_row(str(root)))
                if row["status"] == "complete":
                    return
                assert prep._step(row), (row["phase"], row["status"])
            raise AssertionError("Preprocessing did not complete")

        def search(marker):
            return rag.search(marker, workspace=rag.workspace_id(str(root)), lexical_only=True, use_reranker=False)

        finish()
        assert any("olduniquemarker" in item["text"] for item in search("olduniquemarker")["results"])
        # A partial restore may retain a complete registry but lose its card.
        with closing(prep._connect()) as con, con:
            con.execute("DELETE FROM project_cards WHERE root=?", (str(root),))
        assert prep._step_inventory(dict(prep._project_row(str(root))))
        assert prep._project_row(str(root))["phase"] == "project"
        finish()
        with closing(prep._connect()) as con:
            assert con.execute("SELECT 1 FROM project_cards WHERE root=?", (str(root),)).fetchone()
        # A metadata-only watcher event must also recover a missing card.
        with closing(prep._connect()) as con, con:
            con.execute("DELETE FROM project_cards WHERE root=?", (str(root),))
        assert prep.notify_path_changed(str(source), root_hint=str(root))
        assert prep._step_inventory(dict(prep._project_row(str(root))))
        assert prep._project_row(str(root))["phase"] == "project"
        finish()
        with closing(prep._connect()) as con:
            assert con.execute("SELECT 1 FROM project_cards WHERE root=?", (str(root),)).fetchone()
        source.write_text("def calculate():\n    return 'fastuniquemarker'\n", encoding="utf-8")
        assert prep.notify_path_changed(str(source), root_hint=str(root), fast_path=True)
        # A second editor event must not erase the pending downstream update.
        assert prep.notify_path_changed(str(source), root_hint=str(root), fast_path=True)
        finish()
        assert any("fastuniquemarker" in item["text"] for item in search("fastuniquemarker")["results"])
        assert not any("olduniquemarker" in item["text"] for item in search("olduniquemarker")["results"])
        source.unlink()
        assert prep.refresh(str(root))["success"]
        finish()
        with closing(prep._connect()) as con:
            assert con.execute("SELECT COUNT(*) FROM file_refs WHERE root=?", (str(root),)).fetchone()[0] == 0
        with closing(deterministic._connect()) as con:
            assert con.execute("SELECT COUNT(*) FROM files WHERE root=?", (str(root),)).fetchone()[0] == 0
        assert not any("olduniquemarker" in item["text"] for item in search("olduniquemarker")["results"])
        assert not any("fastuniquemarker" in item["text"] for item in search("fastuniquemarker")["results"])

        source.write_text("def calculate():\n    return 'newuniquemarker'\n", encoding="utf-8")
        assert prep.refresh(str(root))["success"]
        finish()
        assert any("newuniquemarker" in item["text"] for item in search("newuniquemarker")["results"])
        assert not any("olduniquemarker" in item["text"] for item in search("olduniquemarker")["results"])
    finally:
        prep.close()
        deterministic.close()
