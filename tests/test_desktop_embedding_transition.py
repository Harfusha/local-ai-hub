from contextlib import closing

from local_ai_hub.rag import RAGStore


class _TransitionEmbedder:
    # Deliberately remains stale: configured/service identity alone must not
    # authorize a workspace migration target.
    space_id = "space-a"

    def __init__(self, identity):
        self.identity = identity
        self.calls = 0

    def embed(self, texts, **_kwargs):
        self.calls += 1
        identity = self.identity
        vector = [1.0, 0.0, 0.0] if identity["space"] == "space-a" else [0.0, 1.0, 0.0]
        return {
            "success": True,
            "embedding_space_id": identity["space"],
            "model": identity["model"],
            "backend": identity["backend"],
            "device": identity["device"],
            "model_digest": identity["model_digest"],
            "embeddings": [vector for _ in texts],
        }


def test_incremental_reindex_pins_observed_target_until_all_old_vectors_are_replaced(
    tmp_path, monkeypatch,
):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "one.md").write_text("First document with stable content.\n", encoding="utf-8")
    (root / "two.md").write_text("Second document with stable content.\n", encoding="utf-8")
    identity = {
        "model": "model-a", "backend": "test-backend", "device": "cpu",
        "model_digest": "digest-a", "space": "space-a",
    }
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _config, *, operation, language=None: {
            "operation": operation,
            "language": language,
            **{key: identity[key] for key in ("model", "backend", "device", "model_digest")},
        },
    )
    store = RAGStore(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "models": {"embedding": "model-a", "embedding_dimension": 3},
            "rag": {"dedup_near_duplicates": False},
        },
        services=_TransitionEmbedder(identity),
    )
    workspace = store.workspace_id(str(root))
    languages = {"one.md": "en", "two.md": "en"}

    first = store.index_paths_step(
        str(root), workspace=workspace, paths=["one.md", "two.md"],
        document_languages=languages,
    )
    assert first["success"] is True

    identity.update(model="model-b", model_digest="digest-b", space="space-b")
    one = store.index_paths_step(
        str(root), workspace=workspace, paths=["one.md"], document_languages=languages,
    )
    assert one["success"] is True
    assert store.indexed_paths(workspace=workspace, paths=["one.md", "two.md"]) == {"one.md"}
    with closing(store._connect()) as con:
        assert store._stored_workspace_embedding_space(con, workspace) == "space-a"
        assert store._stored_workspace_reindex_target(con, workspace) == "space-b"
        old = con.execute(
            "SELECT embedding,embedding_space FROM chunks WHERE workspace=? AND path='two.md'",
            (workspace,),
        ).fetchone()
    assert old is not None and old[0] and old[1] == "space-a"

    # Simulate a missing migration marker after one valid B batch. Reusing the
    # persisted B vector must restore the target without another model call.
    embed_calls = store.services.calls
    store.services.space_id = "space-b"
    with closing(store._connect()) as con:
        con.execute(
            "DELETE FROM rag_meta WHERE key=?",
            (store._workspace_reindex_target_key(workspace),),
        )
        con.commit()
    repeated = store.index_paths_step(
        str(root), workspace=workspace, paths=["one.md"], document_languages=languages,
    )
    assert repeated["success"] is True
    assert store.services.calls == embed_calls
    with closing(store._connect()) as con:
        assert store._stored_workspace_embedding_space(con, workspace) == "space-a"
        assert store._stored_workspace_reindex_target(con, workspace) == "space-b"

    two = store.index_paths_step(
        str(root), workspace=workspace, paths=["two.md"], document_languages=languages,
    )
    assert two["success"] is True
    assert store.indexed_paths(workspace=workspace, paths=["one.md", "two.md"]) == {"one.md", "two.md"}
    with closing(store._connect()) as con:
        assert store._stored_workspace_embedding_space(con, workspace) == "space-b"
        assert store._stored_workspace_reindex_target(con, workspace) is None
        spaces = {
            row[0] for row in con.execute(
                "SELECT DISTINCT embedding_space FROM chunks WHERE workspace=?", (workspace,),
            ).fetchall()
        }
    assert spaces == {"space-b"}
