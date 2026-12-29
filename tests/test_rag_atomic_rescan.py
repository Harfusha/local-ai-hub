"""Concurrent source edits during long RAG builds."""
from contextlib import closing
from types import SimpleNamespace
import sqlite3

import pytest

from local_ai_hub.rag import RAGStore


@pytest.mark.parametrize("change", ["edit", "remove"])
def test_project_search_rechecks_returned_paths_after_publication(tmp_path, monkeypatch, change):
    root = tmp_path / "workspace"
    root.mkdir()
    target = root / "example.py"
    target.write_text("uniqueneedle = 10\n", encoding="utf-8")
    route = dict(model="fixture", backend="sentence-transformers", device="cpu", language="und")

    def embed(texts, **options):
        return dict(success=True, embeddings=[[1.0, 0.0] for _ in texts], **route)

    store = RAGStore({"server": {"state_dir": str(tmp_path / "state")}, "rag": {}, "models": {"embedding": "fixture"}},
                     SimpleNamespace(space_id="fixture-space", embed=embed))
    monkeypatch.setattr(store, "_embedding_retrieval_route", lambda *a, **k: route)
    assert store.index(str(root), workspace="test")["success"]
    options = dict(workspace="test", source_root=str(root), lexical_only=True)
    first = store.search("uniqueneedle", **options)
    assert first["results"] and first["fully_indexed"], first
    if change == "edit":
        target.write_text("replacement = 20000\n", encoding="utf-8")
    else:
        target.unlink()
    changed = store.search("uniqueneedle", **options)
    assert not changed["fully_indexed"] and changed["degraded"], changed
    assert changed["stale_reason"] == "source_metadata_changed"
    assert changed["results"] == []
    assert changed["retrieval_execution"]["retry_count"] == 0
    assert first["results"]


@pytest.mark.parametrize("unstable", [False, True])
@pytest.mark.parametrize("background", [False, True])
def test_one_rescan_reuses_exact_unchanged_vectors(tmp_path, monkeypatch, unstable, background):
    root = tmp_path / "workspace"
    root.mkdir()
    target = root / "f0.py"
    for i in range(70):
        (root / f"f{i}.py").write_text(f"value = {i}\n", encoding="utf-8")
    calls = []
    route = dict(model="fixture", backend="sentence-transformers", device="cpu", language="und")

    def embed(texts, **options):
        calls.extend(texts)
        if not target.read_text().startswith("replacement"):
            target.write_text("replacement = 70\n", encoding="utf-8")
        elif unstable and any("replacement" in text for text in texts):
            target.write_text("third = 80\n", encoding="utf-8")
        return dict(success=True, embeddings=[[1.0, 0.0] for _ in texts], **route)

    store = RAGStore({"server": {"state_dir": str(tmp_path / "state")}, "rag": {}, "models": {"embedding": "fixture"}},
                     SimpleNamespace(space_id="fixture-space", embed=embed))
    monkeypatch.setattr(store, "_embedding_retrieval_route", lambda *a, **k: route)
    original_chunks = store._chunks
    chunked = []

    def counted_chunks(text, *, path):
        chunked.append(path)
        return original_chunks(text, path=path)

    monkeypatch.setattr(store, "_chunks", counted_chunks)
    result = store.index(str(root), workspace="test", should_yield=(lambda: False) if background else None)
    assert chunked.count("f0.py") == 2
    assert len(chunked) == 71
    assert result["success"] is not unstable, result
    assert result["source_rescanned"] is True
    assert result["first_pass_embedded_chunks"] == 70
    assert len(calls) == 71, result
    with closing(sqlite3.connect(store.db_path)) as db:
        rows = db.execute("SELECT text FROM chunks WHERE workspace='test'").fetchall()
    if unstable:
        assert result["error"] == "source_changed_before_publish"
        assert not rows
    else:
        assert len(rows) == 70
        assert any("replacement" in text for text, in rows)


def test_background_rescan_honors_yield_before_publication(tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    root.mkdir()
    target = root / "f0.py"
    for i in range(70):
        (root / f"f{i}.py").write_text(f"value = {i}\n", encoding="utf-8")
    cancelled = False
    route = dict(model="fixture", backend="sentence-transformers", device="cpu", language="und")

    def embed(texts, **options):
        nonlocal cancelled
        if any("replacement" in text for text in texts):
            cancelled = True
        elif not target.read_text(encoding="utf-8").startswith("replacement"):
            target.write_text("replacement = 70\n", encoding="utf-8")
        return dict(success=True, embeddings=[[1.0, 0.0] for _ in texts], **route)

    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")}, "rag": {}, "models": {"embedding": "fixture"}},
        SimpleNamespace(space_id="fixture-space", embed=embed),
    )
    monkeypatch.setattr(store, "_embedding_retrieval_route", lambda *a, **k: route)
    result = store.index(str(root), workspace="test", should_yield=lambda: cancelled)
    assert cancelled
    assert result.get("preempted") is True or result["success"] is False, result
    assert result["source_rescanned"] is True, result
    with closing(sqlite3.connect(store.db_path)) as db:
        assert db.execute("SELECT COUNT(*) FROM chunks WHERE workspace='test'").fetchone()[0] == 0


def test_source_change_after_sqlite_staging_rolls_back_before_publish(tmp_path, monkeypatch):
    root = tmp_path / "workspace"
    root.mkdir()
    target = root / "f0.py"
    target.write_text("original = 1\n", encoding="utf-8")
    route = dict(model="fixture", backend="sentence-transformers", device="cpu", language="und")
    embedded = []

    def embed(texts, **_options):
        embedded.extend(texts)
        return dict(success=True, embeddings=[[1.0, 0.0] for _ in texts], **route)

    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")}, "rag": {}, "models": {"embedding": "fixture"}},
        SimpleNamespace(space_id="fixture-space", embed=embed),
    )
    monkeypatch.setattr(store, "_embedding_retrieval_route", lambda *a, **k: route)
    original_update = store._update_workspace_read_uncertainty
    source_changed = False

    def change_after_rows_are_staged(con, workspace, **kwargs):
        nonlocal source_changed
        result = original_update(con, workspace, **kwargs)
        staged = con.execute(
            "SELECT COUNT(*) FROM chunks WHERE workspace=? AND path='f0.py'", (workspace,)
        ).fetchone()[0]
        if kwargs.get("clear_paths") and staged and not source_changed:
            target.write_text("replacement = 70\n", encoding="utf-8")
            source_changed = True
        return result

    monkeypatch.setattr(store, "_update_workspace_read_uncertainty", change_after_rows_are_staged)
    result = store.index(str(root), workspace="test")
    assert source_changed
    assert target.read_text(encoding="utf-8") == "replacement = 70\n"
    assert result["success"] is False, result
    assert result["error"] == "source_changed_before_publish", result
    assert result["stale_source_paths"] == ["f0.py"], result
    assert any("original = 1" in text for text in embedded)

    with closing(sqlite3.connect(store.db_path)) as db:
        assert db.execute("SELECT COUNT(*) FROM chunks WHERE workspace='test'").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM files WHERE workspace='test'").fetchone()[0] == 0
        assert db.execute("SELECT COUNT(*) FROM project_file_owners WHERE workspace='test'").fetchone()[0] == 0

