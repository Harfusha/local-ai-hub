"""Exercise registered projects through real preprocessing checkpoints without inference."""
from contextlib import closing
import hashlib
from types import SimpleNamespace

import pytest

from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.rag import RAGStore
from local_ai_hub.repo_tools import RepositoryTools


@pytest.mark.parametrize("rag_enabled", [False, True])
def test_registered_projects_finish_and_recheck_changed_source(tmp_path, monkeypatch, rag_enabled):
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "features": {"rag": rag_enabled},
        "preprocessing": {"enabled": False, "reject_temp_projects": False,
                          "fs_watcher_enabled": False, "disable_llm_card_synthesis": True,
                          "idle_diagnostics_enabled": False, "hot_queries_enabled": False},
        "ollama": {"enabled": False},
        "models": {"embedding": "test-embedding-model", "embedding_dimension": 3},
        "rag": {"dedup_near_duplicates": False},
    }
    tools = RepositoryTools(config)
    deterministic = DeterministicEngine(config, tools)
    services = SimpleNamespace(repo_profile=lambda _root: {}, repo_map=lambda *_args: {})
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    class EmbeddingStub:
        def embed(self, texts, **_kwargs):
            return {"success": True, "space_id": "test-embedding-space", "embedding_space_id": "test-embedding-space",
                    "model": "test-embedding-model", "backend": "test-backend", "device": "cpu",
                    "model_digest": "a" * 64, "embeddings": [[1.0, 0.0, 0.0] for _ in texts]}

    monkeypatch.setattr("local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
                        lambda _config, *, operation, language=None: {
                            "operation": operation, "language": language, "model": "test-embedding-model",
                            "backend": "test-backend", "device": "cpu", "model_digest": "a" * 64})
    rag = RAGStore(config, services=EmbeddingStub()) if rag_enabled else SimpleNamespace(
        index_reset=False, workspace_id=lambda _r: "test")
    prep = ProjectPreprocessor(config, services, rag,
                               scheduler, SimpleNamespace(), tools, deterministic=deterministic)
    roots = [tmp_path / "first", tmp_path / "second"]
    try:
        # Constructor stays offline. Drive the same bounded scheduler steps explicitly.
        prep.enabled = True
        monkeypatch.setattr(prep, "_background_work_allowed", lambda: True)
        monkeypatch.setattr(prep, "_yield", lambda: False)
        monkeypatch.setattr(prep, "_gpu_yield", lambda: False)
        for root in roots:
            root.mkdir()
            (root / "order.py").write_text(f"# {root.name}\ndef paid():\n    return 'originalmarker'\n", encoding="utf-8")
            assert prep.register(str(root))["success"]

        def finish(root):
            phases = []
            for _ in range(100):
                row = dict(prep._project_row(str(root)))
                phases.append(row["phase"])
                if row["status"] == "complete":
                    return phases
                assert prep._step(row), (row["phase"], row["status"])
            raise AssertionError(f"Project did not complete: {phases}")

        for root in roots:
            phases = finish(root)
            assert {"inventory", "hash", "deterministic", "project", "diagnostics"} <= set(phases)
        with closing(prep._connect()) as con:
            old_hashes = dict(con.execute("SELECT root,content_hash FROM file_refs WHERE path='order.py'"))
            con.executemany("INSERT INTO file_card_enrichment "
                            "(content_hash,model,pipeline_version,status,attempts,retry_after,lease_until,updated_at) "
                            "VALUES (?,'fixture','v',?,3,0,0,0)",
                            [(old_hashes[str(roots[0])], "outcome_unknown"),
                             (old_hashes[str(roots[1])], "terminal_failure")])
            con.commit()
        (roots[0] / "order.py").write_text("def paid():\n    return 'updatedmarker'\n", encoding="utf-8")
        assert prep.refresh(str(roots[0]))["success"]
        with closing(prep._connect()) as con:
            states = dict(con.execute("SELECT content_hash,status FROM file_card_enrichment"))
        assert states[old_hashes[str(roots[0])]] == "outcome_unknown"
        assert states[old_hashes[str(roots[1])]] == "terminal_failure"
        finish(roots[0])
        with closing(prep._connect()) as con:
            hashes = dict(con.execute("SELECT root,content_hash FROM file_refs WHERE path='order.py'"))
        for root in roots:
            expected = hashlib.sha256((root / "order.py").read_bytes()).hexdigest()
            assert hashes[str(root)] == expected
            with closing(deterministic._connect()) as con:
                indexed = con.execute("SELECT content_hash FROM files WHERE root=? AND path='order.py'", (str(root),)).fetchone()
            assert indexed[0] == expected
            if rag_enabled:
                marker = "updatedmarker" if root == roots[0] else "originalmarker"
                result = rag.search(marker, workspace=rag.workspace_id(str(root)), lexical_only=True, use_reranker=False)
                assert result["success"] and any(item["path"] == "order.py" and marker in item["text"] for item in result["results"])
        assert dict(prep._project_row(str(roots[1])))["status"] == "complete"
    finally:
        prep.close()
        deterministic.close()
