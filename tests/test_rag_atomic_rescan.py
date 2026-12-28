"""Concurrent source edits during long RAG builds."""
from contextlib import closing
from types import SimpleNamespace
import sqlite3

import pytest

from local_ai_hub.rag import RAGStore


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

