from __future__ import annotations

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

import pytest

from local_ai_hub.rag import RAGStore


class CountingEmbeddings:
    space_id = "unit-embedder:v1:384"

    def __init__(self) -> None:
        self.calls = 0
        self.embedded_items = 0
        self.route_identity = {}

    def embed(self, texts: list[str], **_kwargs):
        self.calls += 1
        self.embedded_items += len(texts)
        return {
            "success": True,
            "embedding_space_id": self.space_id,
            "embeddings": [[0.1] * 384 for _ in texts],
            **self.route_identity,
        }


@pytest.mark.parametrize("after_commit", [False, True])
def test_incremental_timeout_resumes_from_published_state(tmp_path, monkeypatch, after_commit):
    from local_ai_hub import rag_maintenance

    root = tmp_path / "repo"
    root.mkdir()
    (root / "one.py").write_text("value = 42\n", encoding="utf-8")
    services = CountingEmbeddings()
    rag = RAGStore({"server": {"state_dir": str(tmp_path / "state")}}, services)
    route = {"language": "en", "model": "fixture", "backend": "fixture",
             "device": "cpu", "model_digest": "verified-fixture-v1"}
    services.route_identity = {k: v for k, v in route.items() if k != "language"}
    monkeypatch.setattr(rag, "_embedding_retrieval_route", lambda *_a, **_kw: route)
    monkeypatch.setattr(rag, "_embedding_space_id", lambda *_a, **_kw: services.space_id)
    transaction = rag_maintenance.write_transaction
    injected = False

    @contextmanager
    def timeout_once(connection, **kwargs):
        nonlocal injected
        inject = not injected and kwargs.get("rollback_label") == "RAG batch index publish"
        with transaction(connection, **kwargs) as active:
            yield active
            if inject and not after_commit:
                injected = True
                raise TimeoutError("before commit")
        if inject:
            injected = True
            raise TimeoutError("after commit")

    monkeypatch.setattr(rag_maintenance, "write_transaction", timeout_once)
    scope = {"workspace": "fixture", "paths": ["one.py"]}

    def step():
        return rag.index_paths_step(str(root), **scope, document_languages={"one.py": "en"})

    result = step()
    assert injected and result["success"] is False
    assert result["timed_out"] is True and result["retryable"] is True
    assert rag.indexed_paths(**scope) == ({"one.py"} if after_commit else set())
    assert services.calls == 1
    assert step()["success"] is True
    assert rag.indexed_paths(**scope) == {"one.py"}
    if after_commit:
        assert services.calls == 1


@pytest.mark.parametrize("incremental", [False, True], ids=["full-index", "path-step"])
def test_rag_content_cas_survives_source_workspace_removal(tmp_path: Path, incremental: bool, monkeypatch):
    services = CountingEmbeddings()
    rag = RAGStore({"server": {"state_dir": str(tmp_path / "state")}}, services)
    route = {"language": "en", "model": "fixture", "backend": "fixture", "device": "cpu", "model_digest": "verified-fixture-v1"}
    services.route_identity = {key: route[key] for key in ("model", "backend", "device", "model_digest")}
    monkeypatch.setattr(rag, "_embedding_retrieval_route", lambda *_args, **_kwargs: route)
    monkeypatch.setattr(rag, "_embedding_space_id", lambda *_args, **_kwargs: services.space_id)
    root_a = tmp_path / "worktree-a"
    root_b = tmp_path / "worktree-b"
    root_a.mkdir()
    root_b.mkdir()
    source = "def shared():\n    return 'same content'\n"
    (root_a / "shared.py").write_text(source, encoding="utf-8")
    (root_b / "shared.py").write_text(source, encoding="utf-8")

    def index(root: Path, workspace: str):
        if incremental:
            return rag.index_paths_step(str(root), workspace=workspace, paths=["shared.py"], document_languages={"shared.py": "en"})
        return rag.index(str(root), workspace=workspace, document_languages={"shared.py": "en"})

    first = index(root_a, "workspace-a")
    assert first["success"] is True
    assert first["embedded_chunks"] == 1
    assert services.calls == 1

    with closing(sqlite3.connect(rag.db_path)) as con:
        row = con.execute(
            "SELECT content_hash, embedding_space, chunk_index, chunk_text, embedding_blob "
            "FROM content_rag_chunks"
        ).fetchone()
    assert row is not None and row[1] == services.space_id and row[2] == 0
    assert row[3] and row[4]

    assert rag.remove_paths(workspace="workspace-a", paths=["shared.py"]) == 1
    second = index(root_b, "workspace-b")
    assert second["success"] is True
    assert second["embedded_chunks"] == 0
    assert second["reused_chunks"] == 1
    assert services.calls == 1


def test_large_file_edit_line_shift_rename_delete_and_clean_rebuild_reuse_chunks(tmp_path: Path, monkeypatch):
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "rag": {"extensions": [".py"], "ignore_dirs": [], "chunk_chars": 64, "chunk_overlap_chars": 0},
    }
    root = tmp_path / "worktree"
    root.mkdir()
    source = root / "module.py"
    source.write_text("\n".join(f"def function_{index:02}():\n    return {index}\n" for index in range(20)), encoding="utf-8")
    embeddings = CountingEmbeddings()
    rag = RAGStore(config, embeddings)
    route = {"language": "en", "model": "fixture", "backend": "fixture", "device": "cpu", "model_digest": "verified-fixture-v1"}
    embeddings.route_identity = {key: route[key] for key in ("model", "backend", "device", "model_digest")}
    monkeypatch.setattr(rag, "_embedding_retrieval_route", lambda *_args, **_kwargs: route)
    monkeypatch.setattr(rag, "_embedding_space_id", lambda *_args, **_kwargs: embeddings.space_id)

    def index(store: RAGStore, workspace: str, paths: list[str]):
        return store.index_paths_step(
            str(root), workspace=workspace, paths=paths,
            document_languages={path: "en" for path in paths},
        )

    cold = index(rag, "incremental", ["module.py"])
    assert cold["success"] is True, cold
    assert cold["embedded_chunks"] == 20, cold
    assert embeddings.embedded_items == 20

    warm = index(rag, "incremental", ["module.py"])
    assert warm["success"] is True
    assert warm["embedded_chunks"] == 0
    assert embeddings.embedded_items == 20

    edited = source.read_text(encoding="utf-8").replace("return 10", "return 100", 1)
    source.write_text(edited, encoding="utf-8")
    changed = index(rag, "incremental", ["module.py"])
    assert changed["success"] is True
    assert changed["embedded_chunks"] == 1
    assert changed["reused_chunks"] == 19
    assert embeddings.embedded_items == 21

    source.write_text("# line shift\n" + edited, encoding="utf-8")
    shifted = index(rag, "incremental", ["module.py"])
    assert shifted["success"] is True
    assert shifted["embedded_chunks"] == 1
    assert shifted["reused_chunks"] == 20
    assert embeddings.embedded_items == 22

    renamed = root / "renamed.py"
    source.rename(renamed)
    assert rag.remove_paths(workspace="incremental", paths=["module.py"]) == 1
    moved = index(rag, "incremental", ["renamed.py"])
    assert moved["success"] is True
    assert moved["embedded_chunks"] == 0
    assert moved["reused_chunks"] == 21
    assert rag.indexed_paths(workspace="incremental", paths=["module.py"]) == set()

    clean_root = tmp_path / "clean"
    clean_root.mkdir()
    (clean_root / "renamed.py").write_text(renamed.read_text(encoding="utf-8"), encoding="utf-8")
    clean_embeddings = CountingEmbeddings()
    clean_embeddings.route_identity = dict(embeddings.route_identity)
    clean_store = RAGStore({"server": {"state_dir": str(tmp_path / "clean-state")}, "rag": config["rag"]}, clean_embeddings)
    monkeypatch.setattr(clean_store, "_embedding_retrieval_route", lambda *_args, **_kwargs: route)
    monkeypatch.setattr(clean_store, "_embedding_space_id", lambda *_args, **_kwargs: clean_embeddings.space_id)
    clean = clean_store.index_paths_step(
        str(clean_root), workspace="clean", paths=["renamed.py"], document_languages={"renamed.py": "en"},
    )
    assert clean["success"] is True
    with closing(sqlite3.connect(rag.db_path)) as current, closing(sqlite3.connect(clean_store.db_path)) as expected:
        actual_rows = current.execute(
            "SELECT content_hash,text,embedding,embedding_space FROM chunks WHERE workspace=? ORDER BY chunk_no",
            ("incremental",),
        ).fetchall()
        expected_rows = expected.execute(
            "SELECT content_hash,text,embedding,embedding_space FROM chunks WHERE workspace=? ORDER BY chunk_no",
            ("clean",),
        ).fetchall()
    assert actual_rows == expected_rows

    version_two = CountingEmbeddings()
    version_two.space_id = "unit-embedder:v2:384"
    changed_model = RAGStore(config, version_two)
    route_two = {**route, "model_digest": "verified-fixture-v2"}
    version_two.route_identity = {key: route_two[key] for key in ("model", "backend", "device", "model_digest")}
    monkeypatch.setattr(changed_model, "_embedding_retrieval_route", lambda *_args, **_kwargs: route_two)
    monkeypatch.setattr(changed_model, "_embedding_space_id", lambda *_args, **_kwargs: version_two.space_id)
    reindexed = changed_model.index_paths_step(
        str(root), workspace="incremental", paths=["renamed.py"], document_languages={"renamed.py": "en"},
    )
    assert reindexed["success"] is True
    assert reindexed["embedded_chunks"] == 21
    assert version_two.embedded_items == 21

    renamed.unlink()
    assert rag.remove_paths(workspace="incremental", paths=["renamed.py"]) == 1
    assert rag.indexed_paths(workspace="incremental", paths=["renamed.py"]) == set()
