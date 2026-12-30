"""Search freshness describes returned files, without certifying the checkout."""

import os
from types import SimpleNamespace

from local_ai_hub.rag import RAGStore


def make_store(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    target = root / "example.py"
    target.write_text("uniqueneedle = 10\n", encoding="utf-8")
    route = dict(model="fixture", backend="sentence-transformers", device="cpu", language="und")
    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")}, "rag": {}, "models": {"embedding": "fixture"}},
        SimpleNamespace(space_id="fixture-space", embed=lambda texts, **kw: dict(
            success=True, embeddings=[[1.0, 0.0] for _ in texts], **route)),
    )
    monkeypatch.setattr(store, "_embedding_retrieval_route", lambda *a, **k: route)
    assert store.index(str(root), workspace="test")["success"]
    return store, root, target


def test_workspace_unknown_even_when_returned_file_is_verified(tmp_path, monkeypatch):
    store, root, _ = make_store(tmp_path, monkeypatch)
    options = dict(workspace="test", source_root=str(root), lexical_only=True)
    for _ in range(2):
        result = store.search("uniqueneedle", **options)
        assert result["results"]
        assert result["source_freshness"] == {
            "workspace_state": "unknown", "verified_returned_paths": 1,
            "unverified_returned_paths": 0,
        }
    empty = store.search("absentuniqueword", **options)
    assert not empty["results"]
    assert empty["source_freshness"] == {
        "workspace_state": "unknown", "verified_returned_paths": 0,
        "unverified_returned_paths": 0,
    }


def test_changed_returned_file_is_filtered_on_cached_search(tmp_path, monkeypatch):
    store, root, target = make_store(tmp_path, monkeypatch)
    options = dict(workspace="test", source_root=str(root), lexical_only=True)
    assert store.search("uniqueneedle", **options)["results"]
    before = target.stat()
    target.write_bytes(target.read_bytes().replace(b"10", b"20"))
    os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))
    result = store.search("uniqueneedle", **options)
    assert not result["results"]
    assert result["source_freshness"] == {
        "workspace_state": "stale", "verified_returned_paths": 0,
        "unverified_returned_paths": 0,
    }
    assert result["reindex_required"]
