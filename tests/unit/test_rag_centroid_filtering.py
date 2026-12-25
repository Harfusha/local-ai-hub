import json
import math
from contextlib import closing

import pytest

import local_ai_hub.rag as rag_module
from local_ai_hub.rag import RAGStore


class _Embeddings:
    space_id = "centroid-test-space"
    route = {
        "model": "centroid-test-model",
        "backend": "sentence-transformers",
        "device": "cpu",
        "model_digest": "a" * 64,
        "receipt_id": "centroid-test-receipt",
        "host_fingerprint": "centroid-test-host",
        "runtime_fingerprint": "centroid-test-runtime",
        "artifact_attestation": {
            "artifact_digest": "a" * 64,
            "pin_mode": "immutable_digest",
            "attestation_id": "centroid-test-attestation",
        },
    }

    def embed(self, texts, **kwargs):
        return {
            "success": True,
            "embeddings": [[1.0, 0.0] for _ in texts],
            "embedding_space_id": self.space_id,
            **self.route,
        }


def _store(tmp_path):
    return _store_with_embeddings(tmp_path, _Embeddings())


def test_missing_capability_evidence_leaves_only_configured_selector(tmp_path):
    store = RAGStore(
        {"server": {"state_dir": str(tmp_path)}, "models": {"embedding_dimension": 2}},
        _Embeddings(),
    )
    route = store._embedding_retrieval_route("query", language="text")
    assert route["operation"] == "query"
    assert "receipt_id" not in route
    assert "model_digest" not in route


def _store_with_embeddings(tmp_path, embeddings):
    store = RAGStore(
        {"server": {"state_dir": str(tmp_path)}, "models": {"embedding_dimension": 2}},
        embeddings,
    )
    # Synthetic route evidence is injected at the store boundary for algorithm tests only.
    store._embedding_retrieval_route = lambda operation, language=None: {
        **embeddings.route,
        "purpose": f"embedding_retrieval.{operation}.v1",
        "language": language or "text",
    }
    root = tmp_path / "workspace-a-root"
    root.mkdir(exist_ok=True)
    (root / "binding.txt").write_text("", encoding="utf-8")
    indexed = store.index_paths_step(
        str(root), workspace="workspace-a", paths=["binding.txt"]
    )
    assert indexed["success"], indexed
    _register_chunk_paths(store, ["binding.txt"])
    return store


def _register_chunk_paths(store, paths):
    route = store._embedding_retrieval_route("document", language="text")
    route_id = store._document_route_id(route)
    with closing(store._connect()) as con:
        con.executemany(
            "INSERT OR REPLACE INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id,chunk_count) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (
                ("workspace-a", path, 0, 0, f"file-{path}", f"file-{path}", "text", route_id, 1)
                for path in paths
            ),
        )
        con.commit()


def _route_pairs(store):
    route = store._embedding_retrieval_route("document", language="text")
    return (("text", store._document_route_id(route)),)


def _seed_direction_clusters(store, cluster_count=200, rows_per_cluster=60, embedding_space=None, path_prefix="cluster"):
    paths = [
        f"{path_prefix}/cluster-{cluster:03d}/chunk-{row:03d}.txt"
        for cluster in range(cluster_count)
        for row in range(rows_per_cluster)
    ]
    with closing(store._connect()) as con:
        con.executemany(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                (
                    "workspace-a",
                    f"{path_prefix}/cluster-{cluster:03d}/chunk-{row:03d}.txt",
                    0,
                    f"hash-{cluster}-{row}",
                    f"cluster {cluster} item {row}",
                    json.dumps(
                        [math.cos(2 * math.pi * cluster / cluster_count),
                         math.sin(2 * math.pi * cluster / cluster_count)]
                    ),
                    embedding_space or _Embeddings.space_id,
                )
                for cluster in range(cluster_count)
                for row in range(rows_per_cluster)
            ),
        )
        con.commit()
    _register_chunk_paths(store, paths)


def test_centroid_filter_is_opt_in_and_preserves_fine_scoring(tmp_path, monkeypatch):
    store = _store(tmp_path)
    _seed_direction_clusters(store)
    total_chunks = 200 * 60
    fine_scored_rows = []
    build_count = []
    original_score = getattr(rag_module, "_fine_cosine_scores", None)
    assert callable(original_score), "search must expose the real fine-scoring stage"

    def count_fine_scores(matrix, query_vector):
        fine_scored_rows.append(len(matrix))
        return original_score(matrix, query_vector)

    original_build = store._build_centroid_index

    def count_build(*args, **kwargs):
        build_count.append(1)
        return original_build(*args, **kwargs)

    monkeypatch.setattr(rag_module, "_fine_cosine_scores", count_fine_scores)
    monkeypatch.setattr(store, "_build_centroid_index", count_build)
    exact_result = store.search("nearest vector exact", top_k=1, use_reranker=False, workspace="workspace-a")
    exact_scored = sum(fine_scored_rows)
    fine_scored_rows.clear()

    monkeypatch.setattr(rag_module, "_CENTROID_FILTER_ENABLED", True)
    result = store.search("nearest vector", top_k=1, use_reranker=False, workspace="workspace-a")
    first_scored = sum(fine_scored_rows)
    fine_scored_rows.clear()
    warm_result = store.search("nearest vector warm", top_k=1, use_reranker=False, workspace="workspace-a")

    assert exact_result["success"] is True
    assert exact_result["results"][0]["path"] == "cluster/cluster-000/chunk-000.txt"
    assert exact_scored == total_chunks
    assert result["success"] is True
    assert result["results"][0]["path"] == "cluster/cluster-000/chunk-000.txt"
    assert warm_result["success"] is True
    assert warm_result["results"][0]["path"] == "cluster/cluster-000/chunk-000.txt"
    assert first_scored <= total_chunks // 10
    assert sum(fine_scored_rows) <= total_chunks // 10
    assert len(build_count) == 1


@pytest.mark.parametrize("threshold", [9999, 10000, 10001])
def test_production_threshold_is_ten_thousand_chunks(threshold):
    assert rag_module._centroid_threshold_reached(threshold) is (threshold > 10000)


def test_small_workspace_keeps_exact_scoring(tmp_path, monkeypatch):
    monkeypatch.setattr(rag_module, "_CENTROID_FILTER_MIN_CHUNKS", 100)
    store = _store(tmp_path)
    _seed_direction_clusters(store, cluster_count=20, rows_per_cluster=5)
    scored_rows = []
    original_score = rag_module._fine_cosine_scores

    def count_scores(matrix, query_vector):
        scored_rows.append(len(matrix))
        return original_score(matrix, query_vector)

    monkeypatch.setattr(rag_module, "_fine_cosine_scores", count_scores)
    result = store.search("nearest vector", top_k=1, use_reranker=False, workspace="workspace-a")

    assert result["success"] is True
    assert sum(scored_rows) == 100


def test_unavailable_numpy_falls_back_to_exact_scoring(tmp_path, monkeypatch):
    monkeypatch.setattr(rag_module, "_CENTROID_FILTER_MIN_CHUNKS", 100)
    store = _store(tmp_path)
    _seed_direction_clusters(store, cluster_count=20, rows_per_cluster=6)
    original_import = rag_module.importlib.import_module
    scored_rows = []
    original_score = rag_module._fine_cosine_scores

    def unavailable_numpy(name, *args, **kwargs):
        if name == "numpy":
            raise ImportError("numpy unavailable for centroid build")
        return original_import(name, *args, **kwargs)

    def count_scores(matrix, query_vector):
        scored_rows.append(len(matrix))
        return original_score(matrix, query_vector)

    monkeypatch.setattr(rag_module.importlib, "import_module", unavailable_numpy)
    monkeypatch.setattr(rag_module, "_fine_cosine_scores", count_scores)
    result = store.search("nearest vector", top_k=1, use_reranker=False, workspace="workspace-a")

    assert result["success"] is True
    assert sum(scored_rows) == 120


def test_generation_change_rebuilds_cached_centroids(tmp_path, monkeypatch):
    monkeypatch.setattr(rag_module, "_CENTROID_FILTER_MIN_CHUNKS", 100)
    store = _store(tmp_path)
    _seed_direction_clusters(store, cluster_count=20, rows_per_cluster=6)
    route_pairs = _route_pairs(store)
    first = store._centroid_index_for_search("workspace-a", _Embeddings.space_id, [1.0, 0.0], route_pairs)
    assert first is not None
    generation_before = first[0]

    other_store = _store_with_embeddings(tmp_path, _Embeddings())
    with closing(other_store._connect()) as con:
        con.execute(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES(?,?,?,?,?,?,?)",
            ("workspace-a", "cluster-000/new.txt", 0, "new-hash", "new nearest", "[1.0,0.0]", _Embeddings.space_id),
        )
        generation_after = other_store._bump_workspace_index_generation(con, "workspace-a")
        con.commit()
    _register_chunk_paths(other_store, ["cluster-000/new.txt"])

    second = store._centroid_index_for_search("workspace-a", _Embeddings.space_id, [1.0, 0.0], route_pairs)
    assert second is not None
    assert generation_after > generation_before
    assert second[0] == generation_after
    assert ("cluster-000/new.txt", 0) in second[1]


def test_candidate_filter_keeps_embedding_space_and_scope_path_filters(tmp_path, monkeypatch):
    # Keep this security-boundary case on the exact path so it proves the normal
    # SQL filters remain in force independently of centroid candidate selection.
    monkeypatch.setattr(rag_module, "_CENTROID_FILTER_MIN_CHUNKS", 1000)
    embeddings = _Embeddings()
    embeddings.space_id = "space-a"
    store = _store_with_embeddings(tmp_path, embeddings)
    _seed_direction_clusters(store, cluster_count=20, rows_per_cluster=6, embedding_space="space-a")
    _seed_direction_clusters(
        store, cluster_count=20, rows_per_cluster=6,
        embedding_space="space-a", path_prefix="00-outside",
    )
    _seed_direction_clusters(
        store, cluster_count=20, rows_per_cluster=6,
        embedding_space="space-b", path_prefix="allowed/00-space-b",
    )
    with closing(store._connect()) as con:
        con.execute(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES(?,?,?,?,?,?,?)",
            ("workspace-a", "outside/best.txt", 0, "other-space", "outside best", "[1.0,0.0]", "space-b"),
        )
        con.execute(
            "UPDATE files SET path='allowed/' || path WHERE workspace=? AND language=? AND path LIKE 'cluster/%'",
            ("workspace-a", "text"),
        )
        con.execute(
            "UPDATE chunks SET path='allowed/' || path WHERE workspace=? AND embedding_space=? AND path LIKE 'cluster/%'",
            ("workspace-a", "space-a"),
        )
        con.commit()
    _register_chunk_paths(store, ["outside/best.txt"])

    result = store.search("nearest vector", top_k=1, use_reranker=False, scope_path="allowed", workspace="workspace-a")
    assert result["success"] is True
    assert result["results"][0]["path"] == "allowed/cluster/cluster-000/chunk-000.txt"
    assert "space-b" not in result["results"][0]["path"]


def test_large_scoped_query_keeps_nearest_outside_global_probe_buckets(tmp_path, monkeypatch):
    monkeypatch.setattr(rag_module, "_CENTROID_FILTER_MIN_CHUNKS", 1000)
    store = _store(tmp_path)
    _seed_direction_clusters(
        store, cluster_count=200, rows_per_cluster=60,
        path_prefix="a-outside",
    )
    with closing(store._connect()) as con:
        con.execute(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES(?,?,?,?,?,?,?)",
            ("workspace-a", "z-allowed/nearest.txt", 0, "allowed-nearest", "scoped nearest", "[-1.0,0.0]", _Embeddings.space_id),
        )
        con.commit()
    _register_chunk_paths(store, ["z-allowed/nearest.txt"])

    result = store.search("nearest vector", top_k=1, use_reranker=False, scope_path="z-allowed", workspace="workspace-a")
    assert result["success"] is True
    assert result["results"][0]["path"] == "z-allowed/nearest.txt"


def test_read_uncertainty_uses_exact_search_without_cold_centroid_build(tmp_path, monkeypatch):
    monkeypatch.setattr(rag_module, "_CENTROID_FILTER_MIN_CHUNKS", 1000)
    store = _store(tmp_path)
    _seed_direction_clusters(store, cluster_count=20, rows_per_cluster=60)
    with closing(store._connect()) as con:
        store._update_workspace_read_uncertainty(
            con, "workspace-a", uncertain_paths={"unrelated/missing.txt"},
        )
        con.commit()

    build_count = []
    original_build = store._build_centroid_index

    def count_build(*args, **kwargs):
        build_count.append(True)
        return original_build(*args, **kwargs)

    monkeypatch.setattr(store, "_build_centroid_index", count_build)
    result = store.search("nearest vector", top_k=1, use_reranker=False, workspace="workspace-a")
    assert result["success"] is True
    assert result["results"][0]["path"] == "cluster/cluster-000/chunk-000.txt"
    assert build_count == []


def test_corrupt_vectors_fall_back_to_exact_search(tmp_path, monkeypatch):
    monkeypatch.setattr(rag_module, "_CENTROID_FILTER_MIN_CHUNKS", 100)
    store = _store(tmp_path)
    _seed_direction_clusters(store, cluster_count=20, rows_per_cluster=6)
    scored_rows = []
    original_score = rag_module._fine_cosine_scores

    def count_scores(matrix, query_vector):
        scored_rows.append(len(matrix))
        return original_score(matrix, query_vector)

    monkeypatch.setattr(rag_module, "_fine_cosine_scores", count_scores)
    with closing(store._connect()) as con:
        con.execute(
            "UPDATE chunks SET embedding='not-json' WHERE path='cluster/cluster-000/chunk-000.txt'"
        )
        con.commit()

    result = store.search("nearest vector", top_k=1, use_reranker=False, workspace="workspace-a")
    assert result["success"] is True
    assert sum(scored_rows) == 120

@pytest.mark.parametrize(("scope_path", "literal", "neighbor"), [
    ("src/foo_bar", "src/foo_bar", "src/fooXbar"),
    ("src/percent%", "src/percent%", "src/percentXYZ"),
    ("src/bang!_literal", "src/bang!_literal", "src/bang!Xliteral"),
    ("src\\mixed_%!/","src/mixed_%!","src/mixed_AX!"),
    ("src/plain","src/plain","src/plain-adjacent"),
])
def test_literal_scope_is_shared_by_vector_fts_and_token_overlap(tmp_path, monkeypatch, scope_path, literal, neighbor):
    monkeypatch.setattr(rag_module, "_CENTROID_FILTER_MIN_CHUNKS", 1000)
    store = _store(tmp_path)
    paths = [literal, literal + "/child.txt", neighbor + "/outside.txt", literal + "-adjacent/other.txt"]
    with closing(store._connect()) as con:
        con.executemany(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) VALUES(?,?,?,?,?,?,?)",
            [("workspace-a", path, 0, f"hash-{i}", "scope marker", "[1.0,0.0]", _Embeddings.space_id)
             for i, path in enumerate(paths)],
        )
        con.executemany(
            "INSERT INTO chunk_fts(workspace,path,chunk_no,text) VALUES(?,?,?,?)",
            [("workspace-a", path, 0, "scope marker") for path in paths],
        )
        con.commit()
    _register_chunk_paths(store, paths)
    expected = {literal, literal + "/child.txt"}
    vector = store.search("scope marker", workspace="workspace-a", top_k=10,
                          scope_path=scope_path, use_reranker=False, semantic_only=True)
    assert vector["success"] is True
    assert {row["path"] for row in vector["results"]} == expected
    fts = store._search_fts_candidates("scope marker", "workspace-a", limit=10, scope_path=scope_path)
    assert fts["status"] == "MATCHES_FOUND"
    assert {row["path"] for row in fts["candidates"]} == expected
    overlap = store._search_token_overlap("scope marker", "workspace-a", limit=10, scope_path=scope_path)
    assert {row["path"] for row in overlap} == expected
