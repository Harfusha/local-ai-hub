from contextlib import closing
from types import SimpleNamespace
import time

import pytest

from local_ai_hub.code_index import CodeIndex
from local_ai_hub.preprocess import _NonRetryablePreprocessingError
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.rag import RAGStore
from local_ai_hub.repo_tools import RepositoryTools


def test_local_inventory_hash_and_code_index_project_status(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    (root / "example.py").write_text("def answer():\n    return 42\n", encoding="utf-8")
    (root / "README.md").write_text("# Example\n", encoding="utf-8")
    cfg = {"server": {"state_dir": str(tmp_path / "state")},
           "preprocessing": {"enabled": False, "fs_watcher_enabled": False},
           "models": {}, "hardware": {"profile": "cpu"}}
    tools = RepositoryTools(cfg)
    index = CodeIndex(cfg, tools)
    route = {"language": "en", "model": "fixture", "backend": "fixture", "device": "cpu",
             "model_digest": "verified-fixture-v1"}

    class SyntheticEmbeddings:
        calls = 0
        unknown = False

        def embed(self, texts, **kwargs):
            self.calls += 1
            if self.unknown:
                return {"success": False, "outcome_unknown": True, "terminal": True,
                        "retryable": False, "error": "fixture response lost"}
            return {"success": True, "embedding_space_id": "fixture-space",
                    **{key: route[key] for key in ("model", "backend", "device", "model_digest")},
                    "embeddings": [[1.0, 0.0] for _ in texts]}

    embeddings = SyntheticEmbeddings()
    rag = RAGStore(cfg, embeddings)
    monkeypatch.setattr(rag, "_embedding_retrieval_route", lambda *a, **k: route)
    monkeypatch.setattr(rag, "_embedding_space_id", lambda *a, **k: "fixture-space")
    prep = ProjectPreprocessor(cfg, SimpleNamespace(), rag,
                               SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
                               SimpleNamespace(), tools, code_index=index)
    # Drive bounded CPU steps without starting the background scheduler.
    prep._background_work_allowed = lambda: True
    prep.cpu_runs_during_foreground = True
    resolved = prep._root(str(root))
    workspace = rag.workspace_id(resolved)

    def advance_to_lexical():
        phases = []
        for _ in range(20):
            row = dict(prep._project_row(resolved))
            phase = row["phase"]
            if phase == "lexical":
                return phases
            phases.append(phase)
            step = {"inventory": prep._step_inventory, "hash": prep._step_hash,
                    "code_index": prep._step_code_index, "deterministic": prep._step_deterministic}[phase]
            step(row)
        raise AssertionError(f"pipeline did not reach lexical phase: {phases}")

    try:
        now = time.time()
        with closing(prep._connect()) as con:
            con.execute("INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at) "
                        "VALUES(?,?,?,?,?,?)", (resolved, workspace, "running", "inventory", now, now))
            con.commit()
        phases = advance_to_lexical()
        assert "inventory" in phases and "hash" in phases and "code_index" in phases
        assert prep._project_row(resolved)["phase"] == "lexical"
        declaration = index.find_declaration(resolved, "answer", path="example.py")
        assert declaration["success"] is True, declaration
        assert declaration["declaration"]["body_status"] == "verified"
        prep._step_lexical(dict(prep._project_row(resolved)))
        prep._step_lexical(dict(prep._project_row(resolved)))
        with closing(prep._connect()) as con:
            rows = con.execute("SELECT path,content_hash FROM source_index WHERE root=?", (resolved,)).fetchall()
        assert {row["path"] for row in rows} == {"example.py", "README.md"}
        assert all(len(row["content_hash"]) == 64 for row in rows)
        prep._status_cache = {}
        status = prep.status(resolved)
        project = status["projects"][0]
        assert project["hashed_files"] == 2
        assert project["phase"] == "rag"
        assert project["content_ready"] is False
        def index_rag():
            prep._set_project(resolved, phase="rag")
            for _ in range(20):
                row = dict(prep._project_row(resolved))
                if row["phase"] != "rag":
                    return
                prep._step_rag(row)
            raise AssertionError("RAG phase did not finish")

        index_rag()
        calls = embeddings.calls
        assert calls > 0
        assert prep._project_row(resolved)["phase"] == "files"
        with closing(prep._connect()) as con:
            assert con.execute("SELECT 1 FROM file_refs WHERE root=? AND path=? AND rag_hash=content_hash",
                               (resolved, "example.py")).fetchone() is not None
        index_rag()
        assert embeddings.calls == calls
        found = rag.search("answer", workspace=workspace, lexical_only=True, use_reranker=False)
        assert any(row["path"] == "example.py" for row in found["results"])
        assert embeddings.calls == calls
        assert rag.remove_paths(workspace=workspace, paths=["example.py"]) == 1
        index_rag()
        repaired = rag.search("answer", workspace=workspace, lexical_only=True, use_reranker=False)
        assert any(row["path"] == "example.py" for row in repaired["results"])

        # Re-inventory an actual edit and verify the old declaration is gone.
        (root / "example.py").write_text("def replacement():\n    return 12345\n", encoding="utf-8")
        prep._set_project(resolved, phase="inventory", status="running")
        advance_to_lexical()
        assert prep._project_row(resolved)["phase"] == "lexical"
        prep._step_lexical(dict(prep._project_row(resolved)))
        assert index.find_declaration(resolved, "replacement", path="example.py")["success"] is True
        assert index.find_declaration(resolved, "answer", path="example.py")["success"] is False
        with closing(prep._connect()) as con:
            text = con.execute("SELECT text FROM source_index WHERE root=? AND path=?",
                               (resolved, "example.py")).fetchone()[0]
        assert "replacement" in text and "def answer" not in text
        prep._step_lexical(dict(prep._project_row(resolved)))
        index_rag()
        found = rag.search("replacement", workspace=workspace, lexical_only=True, use_reranker=False)
        assert any(row["path"] == "example.py" for row in found["results"])
        assert not rag.search("answer", workspace=workspace, lexical_only=True, use_reranker=False)["results"]

        (root / "example.py").unlink()
        prep._set_project(resolved, phase="inventory", status="running")
        advance_to_lexical()
        assert index.find_declaration(resolved, "replacement", path="example.py")["success"] is False
        with closing(prep._connect()) as con:
            assert con.execute("SELECT 1 FROM source_index WHERE root=? AND path=?",
                               (resolved, "example.py")).fetchone() is None
        index_rag()
        found = rag.search("replacement", workspace=workspace, lexical_only=True, use_reranker=False)
        assert not found["results"]

        (root / "uncertain.py").write_text("def uncertain_marker():\n    return 7\n", encoding="utf-8")
        prep._set_project(resolved, phase="inventory", status="running")
        advance_to_lexical()
        prep._step_lexical(dict(prep._project_row(resolved)))
        prep._step_lexical(dict(prep._project_row(resolved)))
        embeddings.unknown = True
        calls = embeddings.calls
        with pytest.raises(_NonRetryablePreprocessingError) as error:
            prep._step_rag(dict(prep._project_row(resolved)))
        assert error.value.error_code == "rag_outcome_unknown"
        assert embeddings.calls == calls + 1
        with closing(prep._connect()) as con:
            row = con.execute("SELECT content_hash,rag_hash FROM file_refs WHERE root=? AND path=?",
                              (resolved, "uncertain.py")).fetchone()
        assert row["content_hash"] and row["rag_hash"] != row["content_hash"]
        assert "uncertain.py" not in rag.indexed_paths(workspace=workspace, paths=["uncertain.py"])
        prep._record_project_step_failure(resolved, error.value, 1.0)
        row = prep._project_row(resolved)
        assert row["status"] == "error" and row["paused"] and not row["retry_after"]
        prep._status_cache = {}
        project = prep.status(resolved)["projects"][0]
        assert project["error_code"] == "rag_outcome_unknown"
        assert project["paused"]
        assert embeddings.calls == calls + 1
    finally:
        prep.close()
