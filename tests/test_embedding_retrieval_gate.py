from __future__ import annotations

from contextlib import closing
import json
import threading
import urllib.request

from local_ai_hub.model_capability_matrix import resolve_assist_manifest
from local_ai_hub.rag import RAGStore


class _ForbiddenEmbedder:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], bool]] = []

    def embed(self, texts, *, query=False, **_kwargs):
        self.calls.append((list(texts), bool(query)))
        raise AssertionError("unqualified embedding route must not dispatch")


def _config(state_dir):
    return {
        "server": {"state_dir": str(state_dir)},
        "features": {"rag": True, "local_models": True},
        "models": {
            "embedding": "example-embedding:latest",
            "embedding_backend": "ollama",
            "embedding_device": "cpu",
        },
        "rag": {"dedup_near_duplicates": False},
    }


def _index_snapshot(store, workspace):
    with closing(store._connect()) as con:
        return (
            con.execute(
                "SELECT path,chunk_no,content_hash,text,embedding,embedding_space FROM chunks WHERE workspace=? ORDER BY path,chunk_no",
                (workspace,),
            ).fetchall(),
            con.execute(
                "SELECT path,mtime_ns,size,content_hash FROM files WHERE workspace=? ORDER BY path",
                (workspace,),
            ).fetchall(),
            con.execute(
                "SELECT path,chunk_no,text FROM chunk_fts WHERE workspace=? ORDER BY path,chunk_no",
                (workspace,),
            ).fetchall(),
            con.execute(
                "SELECT key,value FROM rag_meta WHERE key LIKE ? ORDER BY key",
                ("%" + workspace + "%",),
            ).fetchall(),
        )


def _seed_vector(store, workspace, path, text="old indexed text"):
    with closing(store._connect()) as con:
        con.execute(
            "INSERT OR REPLACE INTO files(workspace,path,mtime_ns,size,content_hash) VALUES(?,?,?,?,?)",
            (workspace, path, 1, len(text), "old-file-hash"),
        )
        con.execute(
            "INSERT OR REPLACE INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) VALUES(?,?,?,?,?,?,?)",
            (workspace, path, 0, "old-hash", text, "[1.0,0.0]", "old-space"),
        )
        con.execute(
            "INSERT OR REPLACE INTO chunk_fts(workspace,path,chunk_no,text) VALUES(?,?,?,?)",
            (workspace, path, 0, text),
        )
        con.commit()


def _remove_indexed_path(store, workspace, path):
    with closing(store._connect()) as con:
        con.execute("DELETE FROM chunks WHERE workspace=? AND path=?", (workspace, path))
        con.execute("DELETE FROM files WHERE workspace=? AND path=?", (workspace, path))
        con.execute("DELETE FROM chunk_fts WHERE workspace=? AND path=?", (workspace, path))
        con.commit()


def test_embedding_retrieval_matrix_does_not_inherit_semantic_llm_evidence(tmp_path):
    config = _config(tmp_path)
    llm_receipt = {
        "task_kind": "reason", "purpose": "semantic.reason.v1", "language": "*",
        "model": "reasoner", "model_digest": "a" * 64, "suite_version": "v1",
        "dataset_hash": "b" * 64, "run_id": "r1", "evaluator_id": "e1",
        "output_schema_id": "semantic.reason.output.v1",
        "prompt_contract_id": "semantic.reason.v1.prompt.v1",
        "runtime_fingerprint": "c" * 64, "passed": True,
        "case_count": 20, "critical_failures": 0,
        "max_input_tokens": 1, "max_output_tokens": 1, "max_context_tokens": 2,
        "valid_until": "2099-01-01T00:00:00Z",
    }
    manifest = resolve_assist_manifest(
        config, installed=[], qualifications=[], host_results=[], semantic_qualifications=[llm_receipt],
    )
    cell = manifest["capabilities"]["embedding_retrieval"]
    assert cell == {
        "state": "grey", "reason": "embedding_retrieval_evidence_unavailable", "routes": [],
    }


def test_embedding_selector_rejects_auto_identity_and_missing_artifact_pin():
    from local_ai_hub.model_capability_matrix import select_embedding_retrieval_route

    digest = "a" * 64
    route = {
        "purpose": "embedding_retrieval.query.v1", "model": "embed-v1",
        "model_digest": digest, "backend": "sentence-transformers", "device": "cpu",
        "language": "en", "receipt_id": "receipt", "host_fingerprint": "host",
        "runtime_fingerprint": "runtime",
        "artifact_attestation": {
            "artifact_digest": digest, "pin_mode": "immutable_digest", "attestation_id": "pin-1",
        },
    }

    def select(candidate, *, backend=None, device=None, language="en"):
        manifest = {"capabilities": {"embedding_retrieval": {"state": "green", "routes": [candidate]}}}
        return select_embedding_retrieval_route(
            manifest, operation="query", model="embed-v1",
            backend=backend or candidate["backend"], device=device or candidate["device"],
            language=language,
        )

    assert select({**route, "backend": "auto"}, backend="auto") is None
    assert select({**route, "device": "auto"}, device="auto") is None
    assert select({**route, "backend": "ollama"}, backend="ollama") is None
    assert select({key: value for key, value in route.items() if key != "artifact_attestation"}) is None
    assert select(route) == route
    assert select(route, language=None) is None
    assert select(route, language="*") is None
    assert select(route, language=" auto ") is None


def test_current_embedding_route_rejects_auto_config_before_dispatch(monkeypatch):
    import local_ai_hub.model_capability_matrix as matrix

    digest = "a" * 64
    route = {
        "purpose": "embedding_retrieval.document.v1", "model": "embed-v1",
        "model_digest": digest, "backend": "sentence-transformers", "device": "cpu",
        "language": "en", "receipt_id": "receipt", "host_fingerprint": "host",
        "runtime_fingerprint": "runtime",
        "artifact_attestation": {
            "artifact_digest": digest, "pin_mode": "immutable_digest", "attestation_id": "pin-1",
        },
    }
    monkeypatch.setattr(matrix, "load_assist_manifest", lambda _config: {
        "capabilities": {"embedding_retrieval": {"state": "green", "routes": [route]}}
    })

    for key in ("embedding_backend", "embedding_device"):
        config = {"models": {"embedding": "embed-v1", "embedding_backend": "sentence-transformers",
                             "embedding_device": "cpu"}}
        config["models"][key] = "auto"
        assert matrix.current_embedding_retrieval_route(
            config, operation="document", language="en",
        ) is None
    config = {"models": {"embedding": "embed-v1", "embedding_backend": "sentence-transformers",
                         "embedding_device": "cpu"}}
    assert matrix.current_embedding_retrieval_route(config, operation="document") is None
    assert matrix.current_embedding_retrieval_route(config, operation="document", language="en") == route


def test_app_capabilities_projects_embedding_retrieval_once_as_grey(tmp_path):
    from types import SimpleNamespace

    from local_ai_hub.app import AppRuntimeMixin

    app = SimpleNamespace(config=_config(tmp_path), external_tools=SimpleNamespace(status=lambda: {}))
    capabilities = AppRuntimeMixin.capabilities(app)["model_capabilities"]["capabilities"]
    assert capabilities["embedding_retrieval"]["state"] == "grey"
    assert capabilities["embedding_retrieval"]["reason"] == "embedding_retrieval_evidence_unavailable"
    assert capabilities["embedding_retrieval"]["routes"] == []


def test_index_and_search_keep_fts_but_never_call_unqualified_embedder(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "guide.md").write_text("A lexical anchor for safety-aware retrieval.", encoding="utf-8")
    embedder = _ForbiddenEmbedder()
    store = RAGStore(_config(tmp_path / "state"), services=embedder)
    workspace = store.workspace_id(str(root))

    indexed = store.index(str(root), workspace=workspace)
    assert indexed["success"] is True
    assert indexed["retrieval_mode"] == "lexical_only"
    assert indexed["fallback"] == "embedding_qualification_unavailable"
    assert indexed["embedded_chunks"] == 0
    assert embedder.calls == []
    with closing(store._connect()) as con:
        chunk = con.execute(
            "SELECT embedding,embedding_space FROM chunks WHERE workspace=? AND path=?",
            (workspace, "guide.md"),
        ).fetchone()
        fts = con.execute(
            "SELECT text FROM chunk_fts WHERE workspace=? AND path=?",
            (workspace, "guide.md"),
        ).fetchone()
    assert chunk == ("", "")
    assert fts and "safety-aware retrieval" in fts[0]

    lexical = store.search("safety-aware retrieval", workspace=workspace, use_reranker=False)
    assert lexical["success"] is True
    assert lexical["degraded"] is True
    assert lexical["fallback"] == "embedding_qualification_unavailable"
    assert lexical["retrieval_mode"] == "lexical_fallback"
    assert lexical["results"]
    assert embedder.calls == []

    semantic = store.search(
        "safety-aware retrieval", workspace=workspace, use_reranker=False, semantic_only=True,
    )
    assert semantic["success"] is True
    assert semantic["results"] == []
    assert semantic["fallback"] == "embedding_qualification_unavailable"
    assert embedder.calls == []


def test_full_index_and_async_step_preserve_existing_vectors_without_embedding(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    source = root / "guide.md"
    source.write_text("Changed source must not replace the old vector.", encoding="utf-8")
    embedder = _ForbiddenEmbedder()
    store = RAGStore(_config(tmp_path / "state"), services=embedder)
    workspace = store.workspace_id(str(root))
    assert store.index(str(root), workspace=workspace)["success"] is True
    _seed_vector(store, workspace, "guide.md")

    before = _index_snapshot(store, workspace)
    rejected = store.index(str(root), workspace=workspace)
    assert rejected["success"] is False
    assert rejected["index_preserved"] is True
    assert rejected["error_code"] == "embedding_retrieval_unavailable_index_preserved"
    assert _index_snapshot(store, workspace) == before
    assert embedder.calls == []

    step = store.index_paths_step(
        str(root), workspace=workspace, paths=["guide.md"],
    )
    assert step["success"] is False
    assert step["index_preserved"] is True, step
    assert _index_snapshot(store, workspace) == before
    assert embedder.calls == []


def test_project_phase_disable_prunes_existing_vectors_before_embedding_fallback(tmp_path, monkeypatch):
    root = tmp_path / "repo-disabled"
    root.mkdir()
    (root / "guide.md").write_text("indexed then disabled", encoding="utf-8")
    store = RAGStore(_config(tmp_path / "state"), services=_ForbiddenEmbedder())
    workspace = store.workspace_id(str(root))
    assert store.index(str(root), workspace=workspace)["success"] is True
    _seed_vector(store, workspace, "guide.md")
    monkeypatch.setattr(store, "_project_phase_allowed", lambda *_args: False)

    result = store.index(str(root), workspace=workspace)

    assert result["skipped"] is True
    assert result["removed_paths"] >= 1
    assert _index_snapshot(store, workspace) == ([], [], [], [])


def test_policy_sync_prunes_vectors_before_full_and_incremental_fallback(tmp_path):
    for mode in ("full", "incremental"):
        root = tmp_path / mode
        root.mkdir()
        (root / ".local-ai.toml").write_text('exclude_paths = []\n', encoding="utf-8")
        (root / "guide.md").write_text("policy scoped document", encoding="utf-8")
        store = RAGStore(_config(tmp_path / f"state-{mode}"), services=_ForbiddenEmbedder())
        workspace = store.workspace_id(str(root))
        assert store.index(str(root), workspace=workspace)["success"] is True
        _seed_vector(store, workspace, "guide.md")
        (root / ".local-ai.toml").write_text('exclude_paths = ["guide.md"]\n', encoding="utf-8")

        if mode == "full":
            result = store.index(str(root), workspace=workspace)
        else:
            result = store.index_paths_step(str(root), workspace=workspace, paths=["guide.md"])

        assert result["success"] is True
        assert _index_snapshot(store, workspace) == ([], [], [], [])
        assert store.services.calls == []


def test_ingest_and_diagram_sync_scope_before_preserving_existing_vectors(tmp_path, monkeypatch):
    from local_ai_hub.rag_workspaces import _fragment_hash

    root = tmp_path / "repo"
    root.mkdir()
    image = root / "architecture.svg"
    image.write_text("<svg><text>Architecture</text></svg>", encoding="utf-8")
    store = RAGStore(_config(tmp_path / "state"), services=_ForbiddenEmbedder())
    workspace = store.workspace_id(str(root))
    assert store.index(str(root), workspace=workspace)["success"] is True

    for path, operation in (
        ("doc:fixture", lambda: store.ingest_document(
            root=str(root), workspace=workspace, content="replacement document", title="fixture",
        )),
        (f"doc:diagram_architecture_{_fragment_hash(str(image))[:16]}", lambda: store.ingest_diagram(
            root=str(root), workspace=workspace, image_path=str(image), caption="replacement diagram",
        )),
    ):
        _seed_vector(store, workspace, path)
        sync_calls = []

        def policy_sync(_root, current_workspace, _context):
            sync_calls.append(current_workspace)
            _remove_indexed_path(store, current_workspace, path)
            return 1

        monkeypatch.setattr(store, "_sync_workspace_project_policy_identity", policy_sync)
        result = operation()
        assert result["success"] is True
        assert sync_calls == [workspace]
        with closing(store._connect()) as con:
            row = con.execute(
                "SELECT embedding,embedding_space FROM chunks WHERE workspace=? AND path=?",
                (workspace, path),
            ).fetchone()
        assert row == ("", "")
        assert store.services.calls == []


def test_search_cache_does_not_reuse_semantic_result_after_route_revocation(tmp_path, monkeypatch):
    store = RAGStore(_config(tmp_path / "state"), services=None)
    route = {
        "purpose": "embedding_retrieval.query.v1", "model": "test-embedding",
        "model_digest": "a" * 64, "backend": "sentence-transformers", "device": "cpu",
        "language": "en", "receipt_id": "test-only-route", "host_fingerprint": "h" * 64,
        "runtime_fingerprint": "r" * 64,
    }
    available = True
    store._embedding_retrieval_route = lambda operation, *, language=None: (
        route if available and operation == "query" and language == "en" else None
    )
    monkeypatch.setattr(store, "_embedding_space_cache_identity_known", lambda: True)
    calls = []

    def search_uncached(*_args, **kwargs):
        mode = "lexical" if kwargs.get("lexical_only") else "semantic"
        calls.append(mode)
        return {"success": True, "results": [], "mode_marker": mode}

    monkeypatch.setattr(store, "_search_uncached", search_uncached)
    workspace = store.workspace_id("test-root")
    semantic = store.search("same query", workspace=workspace, use_reranker=False, language="en")
    available = False
    lexical = store.search("same query", workspace=workspace, use_reranker=False, language="en")

    assert semantic["mode_marker"] == "semantic"
    assert lexical["mode_marker"] == "lexical"
    assert calls == ["semantic", "lexical"]


def test_search_cache_isolated_by_explicit_language(tmp_path, monkeypatch):
    store = RAGStore(_config(tmp_path / "state"), services=None)
    def select_route(operation, *, language=None):
        return ({"purpose": "embedding_retrieval.query.v1", "language": language}
                if operation == "query" and language in {"en", "cs"} else None)

    store._embedding_retrieval_route = select_route
    monkeypatch.setattr(store, "_embedding_space_cache_identity_known", lambda: True)
    seen = []

    def search_uncached(*_args, **kwargs):
        seen.append(kwargs.get("embedding_language"))
        return {"success": True, "results": []}

    monkeypatch.setattr(store, "_search_uncached", search_uncached)
    workspace = store.workspace_id("test-root")
    store.search("same query", workspace=workspace, use_reranker=False, language="en")
    store.search("same query", workspace=workspace, use_reranker=False, language="cs")
    assert seen == ["en", "cs"]


def test_search_language_mismatch_falls_back_to_lexical(tmp_path, monkeypatch):
    store = RAGStore(_config(tmp_path / "state"), services=None)
    route = {"purpose": "embedding_retrieval.query.v1", "language": "en"}
    store._embedding_retrieval_route = lambda operation, *, language=None: (
        route if operation == "query" and language == route["language"] else None
    )
    monkeypatch.setattr(store, "_embedding_space_cache_identity_known", lambda: False)
    calls = []

    def search_uncached(*_args, **kwargs):
        calls.append(kwargs)
        return {"success": True, "results": []}

    monkeypatch.setattr(store, "_search_uncached", search_uncached)
    result = store.search("same query", workspace=store.workspace_id("test-root"),
                          use_reranker=False, language="cs")
    assert result["fallback"] == "embedding_qualification_unavailable"
    assert calls[0]["lexical_only"] is True


def test_direct_http_embed_cannot_supply_internal_qualification_operation(tmp_path, monkeypatch):
    from local_ai_hub.app import LocalAIApp
    from local_ai_hub import http_server

    config_path = tmp_path / "config.toml"
    config_path.write_text(
        "\n".join([
            "[local_ai_hub]", "config_schema_version = 1", "",
            "[server]", 'bind = "127.0.0.1"', "port = 11436",
            f'state_dir = "{(tmp_path / "state").as_posix()}"',
        ]),
        encoding="utf-8",
    )
    app = LocalAIApp(str(config_path))
    monkeypatch.setattr(http_server, "APP", app)
    calls = []
    monkeypatch.setattr(app.services.embeddings, "encode", lambda *a, **k: calls.append((a, k)))
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/embed",
            data=json.dumps({
                "texts": ["do not embed"], "query": False,
                "_embedding_operation": "document",
            }).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        try:
            response = urllib.request.urlopen(request)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            assert response.status == 409
            result = json.loads(response.read().decode("utf-8"))
        assert result["success"] is False
        assert result["error_code"] == "embedding_qualification_unavailable"
        assert result["request_not_sent"] is True
        assert calls == []
    finally:
        server.shutdown()
        server.server_close()
        app.close()


def test_internal_qualified_embedding_callers_use_explicit_query_or_document_purpose(tmp_path):
    class _CapturingEmbedder:
        space_id = "test-qualified-space"

        def __init__(self):
            self.calls = []

        def embed(self, texts, *, query=False, _embedding_operation=None, **_kwargs):
            self.calls.append((_embedding_operation, bool(query)))
            return {
                "success": True, "model": "test-embedding", "backend": "sentence-transformers",
                "device": "cpu", "model_digest": "a" * 64,
                "embedding_space_id": self.space_id,
                "embeddings": [[1.0, 0.0] for _ in texts],
            }

    root = tmp_path / "repo"
    root.mkdir()
    (root / "guide.md").write_text("A qualified test document for vector search.", encoding="utf-8")
    embedder = _CapturingEmbedder()
    store = RAGStore(_config(tmp_path / "state"), services=embedder)
    store._embedding_retrieval_route = lambda operation, *, language=None: {
        "purpose": f"embedding_{operation}", "model": "test-embedding",
        "model_digest": "a" * 64, "backend": "sentence-transformers", "device": "cpu",
        "language": language, "receipt_id": "test-only-route", "host_fingerprint": "h" * 64,
        "runtime_fingerprint": "r" * 64,
    } if language == "en" else None
    workspace = store.workspace_id(str(root))

    assert store.index(
        str(root), workspace=workspace, document_languages={"guide.md": "en"}
    )["success"] is True
    assert store.index_paths_step(
        str(root), workspace=workspace, paths=["guide.md"],
        content_overrides={"guide.md": "Changed via the incremental test path."},
        document_languages={"guide.md": "en"},
    )["success"] is True
    assert store.ingest_document(
        root=str(root), workspace=workspace, content="Ingested test document.", title="fixture",
        metadata={"language": "en"},
    )["success"] is True
    searched = store.search("qualified test document", workspace=workspace, use_reranker=False, language="en")
    assert searched["success"] is True
    assert embedder.calls[-1] == ("query", True), embedder.calls
    assert all(operation == ("query" if query else "document") for operation, query in embedder.calls)
    assert any(operation == "document" for operation, _query in embedder.calls)
