"""Small, offline relevance and freshness checks against the real SQLite index."""

import pytest

from local_ai_hub.rag import RAGStore


class _Embeddings:
    space_id = "golden-space-v1"
    identity = {"model": "fixture", "backend": "fixture", "device": "cpu", "model_digest": "a" * 64}

    def embed(self, texts, **kwargs):
        # Tied vectors deliberately leave relevance to lexical retrieval and reranking.
        return {
            **self.identity,
            "success": True,
            "embedding_space_id": self.space_id,
            "embeddings": [[1.0, 0.0] for _ in texts],
        }


class _Reranker:
    device = "cpu"

    def __init__(self):
        self.batches = []

    def rerank(self, query, texts, top_k=8, **kwargs):
        self.batches.append(list(texts))
        rows = [
            {"index": i, "score": float("restore_snapshot" in text)}
            for i, text in enumerate(texts)
        ]
        return {"success": True, "results": sorted(rows, key=lambda row: -row["score"])[:top_k]}


@pytest.mark.parametrize(
    "language,query,updated",
    [
        ("cs", "obnova zálohy", "kontrola konzistence archivu"),
        ("en", "backup recovery", "archive consistency check"),
    ],
)
def test_golden_retrieval_after_dirty_update_and_delete(tmp_path, monkeypatch, language, query, updated):
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda config, *, operation, language=None, **kwargs: {
            **_Embeddings.identity, "operation": operation, "language": language,
        },
    )
    root = tmp_path / "project"
    root.mkdir()
    ranker = _Reranker()
    store = RAGStore(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "models": {},
            "features": {"reranker": True},
            "rag": {"extensions": [".py"], "ignore_dirs": [], "chunk_chars": 4096, "chunk_overlap_chars": 0},
        },
        _Embeddings(),
        ranker,
    )
    workspace = store.workspace_id(str(root))
    target = root / "restore.py"
    noise = root / "catalog.py"
    noise.write_text(f"# {query} {query}\ndef list_snapshots(): pass\n", encoding="utf-8")
    target.write_text(f"# {query}\ndef restore_snapshot(): pass\n", encoding="utf-8")
    languages = {target.name: language, noise.name: language}
    initial = store.index_step(str(root), workspace=workspace, max_files=2, document_languages=languages)
    assert initial["success"] and initial["done"], initial

    def search(term, *, lexical=False):
        result = store.search(
            term, workspace=workspace, language=language, top_k=2,
            lexical_only=lexical, use_reranker=not lexical,
        )
        assert result["success"], result
        return result

    ranked = search(query)
    assert ranked["hybrid"] and ranked["reranked"], ranked
    assert len(ranker.batches[-1]) == 2
    assert [row["path"] for row in ranked["results"]] == [target.name, noise.name]
    assert search(query, lexical=True)["results"]
    assert search(query, lexical=True)["search_cache"]["hit"]

    # Alphabetically earlier change must wait behind an explicitly dirty path.
    noise.write_text("# pending unrelated modification\n", encoding="utf-8")
    target.write_text(f"# {updated}\ndef verify_archive(): pass\n", encoding="utf-8")

    def refresh_target():
        step = store.index_step(str(root), workspace=workspace, max_files=1, dirty_paths=[target.name])
        assert step["success"] and step["remaining_changed_files"] == 1, step
        return step

    assert refresh_target()["deleted_files"] == 0
    assert [row["path"] for row in search(query, lexical=True)["results"]] == [noise.name]
    assert updated in search(updated, lexical=True)["results"][0]["text"]
    assert all("restore_snapshot" not in row["text"] for row in search(query)["results"])

    target.unlink()
    assert refresh_target()["deleted_files"] == 1
    assert not search(updated, lexical=True)["results"]
    assert [row["path"] for row in search(query)["results"]] == [noise.name]
    final = store.index_step(str(root), workspace=workspace, max_files=1)
    assert final["success"] and final["done"], final
    assert not search(query, lexical=True)["results"]
