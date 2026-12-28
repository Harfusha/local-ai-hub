from contextlib import closing

import pytest

from local_ai_hub.rag import RAGStore


class _SyntheticEmbeddings:
    def embed(self, texts, **_kwargs):
        return {"success": True, "embedding_space_id": "ownership-test-v1", "model": "fixture",
                "backend": "fixture", "device": "cpu", "embeddings": [[1.0, 0.0] for _ in texts]}


def _store(tmp_path):
    return RAGStore({"server": {"state_dir": str(tmp_path / "state")},
                     "rag": {"db_path": str(tmp_path / "rag.sqlite3"), "extensions": [".py"]},
                     "models": {"embedding": "fixture"},
                     "features": {"reranker": False}}, _SyntheticEmbeddings())


def _text(store, workspace, path):
    with closing(store._connect()) as con:
        return [row[0] for row in con.execute(
            "SELECT text FROM chunks WHERE workspace=? AND path=? ORDER BY chunk_no", (workspace, path)
        )]


def test_document_cannot_overwrite_project_owned_path(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    store = _store(tmp_path)
    workspace = store.workspace_id(str(root))
    assert store.ingest_document(root=str(root), workspace=workspace, title="fixture.py", content="original text")["success"]
    with closing(store._connect()) as con:
        con.execute("INSERT INTO project_file_owners(workspace,root,path) VALUES(?,?,?)",
                    (workspace, str(root.resolve()), "doc:fixture.py"))
        con.commit()
    before = _text(store, workspace, "doc:fixture.py")
    result = store.ingest_document(root=str(root), workspace=workspace, title="fixture.py", content="replacement text")
    assert result["success"] is False and result["error_code"] == "rag_path_ownership_conflict"
    assert _text(store, workspace, "doc:fixture.py") == before


def test_project_cannot_overwrite_document_owned_path(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    source = root / "fixture.py"
    source.write_text("original_marker = 1\n", encoding="utf-8")
    store = _store(tmp_path)
    workspace = store.workspace_id(str(root))
    assert store.index(str(root), workspace=workspace)["success"]
    with closing(store._connect()) as con:
        con.execute("INSERT INTO rag_documents(workspace,path,content_hash) VALUES(?,?,?)",
                    (workspace, "fixture.py", "document-identity"))
        con.commit()
    before = _text(store, workspace, "fixture.py")
    source.write_text("replacement_marker = 2\n", encoding="utf-8")
    result = store.index_paths_step(str(root), workspace=workspace, paths=["fixture.py"])
    assert result["success"] is False and result["error_code"] == "rag_path_ownership_conflict"
    assert _text(store, workspace, "fixture.py") == before


@pytest.mark.parametrize("cleanup", ["prune", "project", "paths"])
def test_project_cleanup_preserves_preexisting_document_collision(tmp_path, cleanup):
    root = tmp_path / "project"
    root.mkdir()
    store = _store(tmp_path)
    workspace = store.workspace_id(str(root))
    path = "doc:fixture.py"
    assert store.ingest_document(root=str(root), workspace=workspace, title="fixture.py", content="retained text")["success"]
    before = _text(store, workspace, path)
    with closing(store._connect()) as con:
        con.execute("INSERT INTO project_file_owners(workspace,root,path) VALUES(?,?,?)",
                    (workspace, str(root.resolve()), path))
        con.commit()
    if cleanup == "prune":
        store.prune_missing(str(root), workspace, [])
    elif cleanup == "project":
        store.remove_project(str(root), workspace=workspace)
    else:
        store.remove_paths(workspace=workspace, paths=[path])
    assert _text(store, workspace, path) == before
    with closing(store._connect()) as con:
        assert con.execute("SELECT 1 FROM rag_documents WHERE workspace=? AND path=?", (workspace, path)).fetchone()
        assert not con.execute("SELECT 1 FROM project_file_owners WHERE workspace=? AND path=?", (workspace, path)).fetchone()
