import pytest


def test_hybrid_pages_share_the_same_fusion_candidates():
    from types import SimpleNamespace
    from local_ai_hub.service_repo_search import repo_search

    lexical = [{"path": f"file{i:03}.py", "text": f"calibration {i}"} for i in range(200)]
    rag_rows = lexical[64:128] + [
        {"path": f"other{i:03}.py", "text": f"calibration other {i}"} for i in range(72)
    ] + lexical[:64]
    calls = []

    def lexical_search(_root, _query, *_args, limit, offset, **_kwargs):
        calls.append((limit, offset))
        return {"success": True, "results": lexical[offset:offset + limit],
                "total_matches": len(lexical), "count_exact": True}

    service = SimpleNamespace(
        config={"features": {"reranker": False}}, preprocessor=None,
        _repo_rag_search=lambda *_args: (rag_rows, {"success": True}),
        _repo_search_lexical=lexical_search,
    )

    def search(limit, offset):
        result = repo_search(service, "fixture", "why does calibration fail",
                             search_mode="hybrid", limit=limit, offset=offset)
        assert result["success"], result
        return [row["path"] for row in result["results"]]

    whole = search(128, 0)
    pages = search(64, 0) + search(64, 64)
    assert pages == whole
    assert len(set(pages)) == len(pages)
    assert calls == [(200, 0)] * 3


@pytest.mark.parametrize("rerank", [False, True])
def test_rag_repository_pagination_revalidates_current_sources(tmp_path, monkeypatch, rerank):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from local_ai_hub.services import LocalAIServices
    from test_rag_semantic_only import _Embeddings, _synthetic_admitted_route

    root = tmp_path / "repo"
    root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "models": {"embedding_dimension": 2},
              "features": {"rag": True, "reranker": rerank}}
    rag = RAGStore(config, _Embeddings())
    rerank_calls = []

    class Reranker:
        device = "cpu"

        def _cache_identity(self, **_kwargs):
            return "synthetic-reranker"

        def rerank(self, query, documents, *, top_k, **_kwargs):
            rerank_calls.append(len(documents))
            return {"success": True, "results": [
                {"index": i, "score": float(i)} for i in reversed(range(len(documents)))
            ][:top_k]}

    if rerank:
        rag.reranker = Reranker()
    monkeypatch.setattr(rag, "_embedding_retrieval_route",
                        lambda operation, *, language=None: _synthetic_admitted_route(operation, language))
    paths = [f"file{i:02}.txt" for i in range(40)]
    for i, path in enumerate(paths):
        (root / path).write_text(f"Saffron telescope calibration record {i}.", encoding="utf-8")
    duplicates = [f"duplicate{i:02}.txt" for i in range(6)]
    for path in duplicates:
        (root / path).write_text("Saffron telescope calibration record 0.", encoding="utf-8")
    workspace = rag.workspace_id(str(root))
    indexed = rag.index_paths_step(str(root), workspace=workspace, paths=paths + duplicates)
    assert indexed["success"], indexed
    services = LocalAIServices.__new__(LocalAIServices)
    services.config, services.rag = config, rag
    services.scheduler = SimpleNamespace(auxiliary_foreground=lambda _deadline: nullcontext(True))

    def search(offset):
        result = services.repo_search(str(root), "saffron telescope", search_mode="rag", limit=8, offset=offset)
        assert result["success"], result
        return result

    second_offset = 8 if rerank else 32
    first, second = search(0), search(second_offset)
    if rerank:
        assert first["reranker"]["used"] is True
        assert rerank_calls and max(rerank_calls) <= 16
        third = search(16)
        assert len(third["results"]) == 8
        assert {row["content_hash"] for row in first["results"] + second["results"]}.isdisjoint(
            row["content_hash"] for row in third["results"])
        assert third["rank_policy"] == "reranked_prefix_then_retrieval"
    assert len(first["results"]) == 8
    assert len(second["results"]) == 8
    assert {row["path"] for row in first["results"]}.isdisjoint(row["path"] for row in second["results"])
    assert len({row["content_hash"] for row in first["results"] + second["results"]}) == 16
    assert second["cache_hit"] is True
    assert first["next_offset"] == 8
    changed = second["results"][0]["path"]
    original = (root / changed).read_text(encoding="utf-8")
    (root / changed).write_text("Replacement header.\n" + original, encoding="utf-8")
    stale = search(second_offset)
    assert changed not in {row["path"] for row in stale["results"]}
    assert stale["stale_candidate_count"] > 0
    assert stale["cache_hit"] is True
    assert rag.index_paths_step(str(root), workspace=workspace, paths=[changed])["success"]
    updated = search(second_offset)
    assert updated["index_revision"] != second["index_revision"]
    assert all(row["path"] != changed or "Replacement" in row["text"] for row in updated["results"])
    from contextlib import closing

    owned = search(0)["results"][0]["path"]
    with closing(rag._connect()) as con, con:
        con.execute("DELETE FROM project_file_owners WHERE workspace=? AND path=?", (workspace, owned))
    unowned = search(0)
    assert owned not in {row["path"] for row in unowned["results"]}
    assert unowned["stale_candidate_reasons"]["source_provenance_unavailable"] > 0


@pytest.mark.parametrize("lexical_only", [True, False])
@pytest.mark.parametrize("duplicates,expected", [(2, 2), (30, 2), (70, 1)])
def test_lexical_search_fills_distinct_evidence_after_duplicate_files(tmp_path, duplicates, expected, lexical_only):
    root = tmp_path / "repo"
    root.mkdir()
    contents = {f"a{i:03}.txt": "Saffron telescope calibration." for i in range(duplicates)}
    contents["z.txt"] = "Saffron telescope calibration uses a carefully aligned optical lens."
    for path, content in contents.items():
        (root / path).write_text(content, encoding="utf-8")
    rag = RAGStore({"server": {"state_dir": str(tmp_path / "state")},
                    "features": {"rag": True, "local_models": False}})
    workspace = rag.workspace_id(str(root))
    result = rag.index_paths_step(str(root), workspace=workspace, paths=list(contents))
    assert result["success"], result
    found = rag.search("saffron telescope calibration", workspace=workspace,
                       top_k=2, lexical_only=lexical_only)
    assert len(found["results"]) == expected, found
    assert len({row["content_hash"] for row in found["results"]}) == expected
    assert bool(found.get("lexical_candidate_window_exhausted")) is (expected < 2)

from local_ai_hub.rag import RAGStore


def test_lexical_cache_is_workspace_scoped_and_invalidated_on_document_replacement(tmp_path):
    rag = RAGStore({"server": {"state_dir": str(tmp_path / "state")},
                    "features": {"rag": True, "local_models": False}})
    roots = [tmp_path / "one", tmp_path / "two"]
    for root in roots:
        root.mkdir()
    workspaces = [rag.workspace_id(str(root)) for root in roots]

    def ingest(index, content):
        result = rag.ingest_document(root=str(roots[index]), workspace=workspaces[index],
                                     title="Reference", content=content)
        assert result["success"], result

    def search(index):
        return rag.search("saffron telescope", workspace=workspaces[index],
                          lexical_only=True)

    ingest(0, "Saffron telescope calibration alpha.")
    ingest(1, "Saffron telescope calibration beta.")
    first, second, repeated = search(0), search(1), search(0)
    assert "alpha" in first["results"][0]["text"]
    assert "beta" in second["results"][0]["text"]
    assert repeated["search_cache"]["hit"] is True
    assert repeated["index_revision"] == first["index_revision"]
    ingest(0, "Saffron telescope calibration gamma.")
    updated = search(0)
    assert updated["index_revision"] != first["index_revision"]
    assert "gamma" in updated["results"][0]["text"]
    assert "beta" in search(1)["results"][0]["text"]
    foreign = rag.ingest_document(root=str(roots[1]), workspace=workspaces[0],
                                  title="Reference", content="Saffron telescope foreign.")
    assert foreign["error_code"] == "rag_workspace_binding_conflict"
    assert "gamma" in search(0)["results"][0]["text"]


@pytest.mark.parametrize("features,models", [
    ({"rag": True, "local_models": False}, {}),
    ({"rag": True}, {"embedding": "bad\0model"}),
    ({"rag": True}, {"embedding": "nomic-ai/nomic-embed-text-v2-moe",
                     "embedding_backend": "llama_cpp", "embedding_device": "cpu"}),
])
def test_disabled_embedding_route_never_dispatches_and_keeps_lexical_search(tmp_path, features, models):
    root = tmp_path / "project"
    root.mkdir()

    calls = []

    class Services:
        def embed(self, *args, **kwargs):
            calls.append((args, kwargs))
            raise AssertionError("disabled local models must not be called")

    rag = RAGStore({"server": {"state_dir": str(tmp_path / "state")},
                    "features": features, "models": models}, Services())
    workspace = rag.workspace_id(str(root))
    ingested = rag.ingest_document(root=str(root), workspace=workspace,
                                   content="Saffron telescope calibration reference.", title="Reference")
    assert ingested["success"], ingested
    result = rag.search("Saffron telescope", workspace=workspace)
    assert result["results"] and result["degraded"] is True
    assert result["embedding_error_code"] == "embedding_route_unavailable"
    semantic = rag.search("Saffron telescope", workspace=workspace, semantic_only=True)
    assert semantic["results"] == [] and semantic["degraded"] is True
    lexical = rag.search("Saffron telescope", workspace=workspace, lexical_only=True)
    assert lexical["results"] and lexical["degraded"] is False
    assert calls == []
