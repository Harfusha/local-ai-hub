"""Verify project source freshness through the HTTP search handler."""
from types import SimpleNamespace

import pytest

from test_http_post_repository_analysis_baseline import _post, public_http_hub

from local_ai_hub.rag import RAGStore


@pytest.mark.parametrize("stale_chunker", [False, True])
def test_missing_source_hash_preserves_independent_reindex_requirement(tmp_path, monkeypatch, stale_chunker):
    root = tmp_path / "project"
    root.mkdir()
    (root / "example.py").write_text("uniqueneedle = 10\n", encoding="utf-8")
    route = dict(model="fixture", backend="sentence-transformers", device="cpu", language="und")
    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")}, "rag": {}, "models": {"embedding": "fixture"}},
        SimpleNamespace(space_id="fixture-space", embed=lambda texts, **kw: dict(
            success=True, embeddings=[[1.0, 0.0] for _ in texts], **route)),
    )
    monkeypatch.setattr(store, "_embedding_retrieval_route", lambda *a, **k: route)
    assert store.index(str(root), workspace="test")["success"]
    from contextlib import closing
    with closing(store._connect()) as con:
        con.execute("UPDATE files SET source_hash=NULL WHERE workspace=?", ("test",))
        if stale_chunker:
            con.execute("UPDATE rag_meta SET value='obsolete' WHERE key=?",
                        (store._workspace_chunker_version_key("test"),))
        con.commit()
    result = store.search("uniqueneedle", workspace="test", source_root=str(root), lexical_only=True)
    assert result["results"] == []
    assert result["degraded"] and not result["fully_indexed"]
    assert result["reindex_required"] is stale_chunker
    assert result["index_state"] == ("stale" if stale_chunker else "unverified")
    assert result["stale_reason"] == ("chunker_version_mismatch" if stale_chunker else "source_verification_unavailable")


def test_http_rag_omits_changed_project_hit_without_lexical_retry(public_http_hub, monkeypatch, tmp_path):
    base_url, app, root = public_http_hub
    root = root / "project"
    root.mkdir()
    target = root / "freshness.py"
    target.write_text("uniqueneedle = 10\n", encoding="utf-8")
    route = dict(model="fixture", backend="sentence-transformers", device="cpu", language="und")

    def embed(texts, **options):
        return dict(success=True, embeddings=[[1.0, 0.0] for _ in texts], **route)

    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "source-check")}, "rag": {}, "models": {"embedding": "fixture"}},
        SimpleNamespace(space_id="fixture-space", embed=embed),
    )
    monkeypatch.setattr(store, "_embedding_retrieval_route", lambda *a, **k: route)
    workspace = app.rag.workspace_id(str(root))
    assert store.index(str(root), workspace=workspace)["success"]
    monkeypatch.setattr(app.services, "_touch_project", lambda *args: None)
    monkeypatch.setattr(app.rag, "search", store.search)
    payload = {"root": str(root), "workspace": workspace, "query": "uniqueneedle"}
    status, original = _post(base_url, "/api/rag/search", payload)
    assert status == 200 and any(hit["path"] == target.name for hit in original["results"]), original
    assert original["fully_indexed"] and not original.get("degraded"), original
    import os
    before = target.stat()
    target.write_bytes(target.read_bytes().replace(b"10", b"20"))
    os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))
    status, result = _post(base_url, "/api/rag/search", payload)
    assert status == 200 and result["degraded"] and not result["fully_indexed"], result
    assert result["stale_reason"] == "source_content_changed"
    assert all(hit["path"] != target.name for hit in result["results"])
    assert result["retrieval_execution"]["retry_count"] == 0
    assert not result.get("fallback_used")
