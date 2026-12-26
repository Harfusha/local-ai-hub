from __future__ import annotations

from contextlib import closing
import re
import sqlite3
import pytest

from local_ai_hub import async_jobs as async_jobs_module
from local_ai_hub import rag as rag_module
from local_ai_hub import rag_storage as rag_storage_module
from local_ai_hub.rag import RAGStore


@pytest.fixture(autouse=True)
def _qualified_embedding_route_for_index_io_tests(monkeypatch):
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda _config, *, operation, language=None: {
            "operation": operation,
            "language": language,
            "model": "test-embedding-model",
            "backend": "test-backend",
            "device": "cpu",
            "model_digest": "a" * 64,
        },
    )


class _EmbeddingStub:
    space_id = "test-embedding-space"

    def embed(self, texts, **_kwargs):
        return {
            "success": True,
            "space_id": self.space_id,
            "embedding_space_id": self.space_id,
            "model": "test-embedding-model",
            "backend": "test-backend",
            "device": "cpu",
            "model_digest": "a" * 64,
            "embeddings": [[1.0, 0.0, 0.0] for _ in texts],
        }


def test_unstable_embedding_retry_preserves_existing_index(tmp_path):
    class ChangingEmbedding(_EmbeddingStub):
        changing = False
        calls = 0

        def embed(self, texts, **kwargs):
            result = super().embed(texts, **kwargs)
            if self.changing:
                self.calls += 1
                result["embedding_space_id"] = "space-b" if self.calls % 2 else "space-c"
            return result

    repo = tmp_path / "repo"
    repo.mkdir()
    for name in ("existing", "one", "two"):
        (repo / f"{name}.md").write_text((name + " document. ") * 20, encoding="utf-8")
    embedder = ChangingEmbedding()
    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")},
         "models": {"embedding": "test-embedding", "embedding_dimension": 3},
         "rag": {"dedup_near_duplicates": False}}, services=embedder,
    )
    workspace = store.workspace_id(str(repo))
    assert store.index_paths_step(str(repo), workspace=workspace, paths=["existing.md"])["success"]

    def snapshot():
        with closing(sqlite3.connect(store.db_path)) as con:
            return tuple(con.execute(
                f"SELECT * FROM {table} WHERE workspace=? ORDER BY rowid", (workspace,)
            ).fetchall() for table in ("files", "chunks"))

    before = snapshot()
    assert before[0] and before[1]
    embedder.changing = True
    result = store.index_paths_step(
        str(repo), workspace=workspace, paths=["one.md", "two.md"],
        document_languages={"one.md": "en", "two.md": "cs"},
    )
    assert result["error_code"] == "embedding_identity_changed"
    assert snapshot() == before


def test_settled_embedding_retry_tracks_existing_index_migration(tmp_path):
    class SwitchingEmbedding(_EmbeddingStub):
        switched = False
        calls = 0

        def embed(self, texts, **kwargs):
            result = super().embed(texts, **kwargs)
            if self.switched:
                self.calls += 1
                result["embedding_space_id"] = "space-b" if self.calls == 1 else "space-c"
            return result

    repo = tmp_path / "repo"
    repo.mkdir()
    for name in ("existing", "one", "two"):
        (repo / f"{name}.md").write_text((name + " document. ") * 20, encoding="utf-8")
    embedder = SwitchingEmbedding()
    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")},
         "models": {"embedding": "test-embedding", "embedding_dimension": 3},
         "rag": {"dedup_near_duplicates": False}}, services=embedder,
    )
    workspace = store.workspace_id(str(repo))
    assert store.index_paths_step(str(repo), workspace=workspace, paths=["existing.md"])["success"]
    embedder.switched = True
    result = store.index_paths_step(
        str(repo), workspace=workspace, paths=["one.md", "two.md"],
        document_languages={"one.md": "en", "two.md": "cs"},
    )
    assert result["success"]
    with closing(store._connect()) as con:
        assert store._stored_workspace_embedding_space(con, workspace) == "test-embedding-space"
        assert store._stored_workspace_reindex_target(con, workspace) == "space-c"
        assert {row[0] for row in con.execute(
            "SELECT DISTINCT embedding_space FROM chunks WHERE workspace=?", (workspace,)
        )} == {"test-embedding-space", "space-c"}

    assert store.index_paths_step(str(repo), workspace=workspace, paths=["existing.md"])["success"]
    with closing(store._connect()) as con:
        assert store._stored_workspace_embedding_space(con, workspace) == "space-c"
        assert not store._stored_workspace_reindex_target(con, workspace)


@pytest.mark.parametrize("stabilizes", [True, False])
def test_index_resolves_one_successful_embedding_identity_change(tmp_path, stabilizes):
    class ChangingEmbedding(_EmbeddingStub):
        calls = 0

        def embed(self, texts, **kwargs):
            self.calls += 1
            result = super().embed(texts, **kwargs)
            space = "space-b" if (self.calls > 1 if stabilizes else self.calls % 2 == 0) else "space-a"
            result["embedding_space_id"] = space
            return result

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "one.md").write_text("First document content. " * 20, encoding="utf-8")
    (repo / "two.md").write_text("Second document content. " * 20, encoding="utf-8")
    embedder = ChangingEmbedding()
    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")},
         "models": {"embedding": "test-embedding", "embedding_dimension": 3},
         "rag": {"dedup_near_duplicates": False}},
        services=embedder,
    )
    workspace = store.workspace_id(str(repo))
    result = store.index_paths_step(
        str(repo), workspace=workspace, paths=["one.md", "two.md"],
        document_languages={"one.md": "en", "two.md": "cs"},
    )
    assert embedder.calls == 4
    with closing(sqlite3.connect(store.db_path)) as con:
        spaces = {r[0] for r in con.execute(
            "SELECT DISTINCT embedding_space FROM chunks WHERE workspace=?", (workspace,)
        )}
    if stabilizes:
        assert result["success"] is True
        assert spaces == {"space-b"}
    else:
        assert result["error_code"] == "embedding_identity_changed"
        assert spaces == set()


@pytest.mark.parametrize("not_started", [True, False])
@pytest.mark.parametrize("background", [True, False])
def test_index_retries_only_confirmed_gpu_admission_rejection(tmp_path, not_started, background):
    class ContendedEmbedding(_EmbeddingStub):
        calls = 0

        def embed(self, texts, **kwargs):
            assert kwargs["background"] is background
            assert kwargs["priority"] == (0 if background else 2)
            self.calls += 1
            if self.calls == 1:
                return {"success": False, "error_code": "gpu_reserved",
                        "retryable": True, "operation_not_started": not_started}
            return super().embed(texts, **kwargs)

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "guide.md").write_text("A document for embedding. " * 30, encoding="utf-8")
    embedder = ContendedEmbedding()
    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")},
         "models": {"embedding": "test-embedding", "embedding_dimension": 3},
         "rag": {"dedup_near_duplicates": False}},
        services=embedder,
    )
    result = store.index(str(repo), should_yield=(lambda: False) if background else None)
    assert result["success"] is (not_started and not background)
    assert embedder.calls == (2 if not_started and not background else 1)
    if not not_started:
        assert result["outcome_unknown"] is True and result["retryable"] is False


def test_index_cancellation_during_file_preparation_preserves_snapshot(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    for number in range(4):
        (repo / f"guide{number}.md").write_text("Document content. " * 50, encoding="utf-8")
    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")},
         "models": {"embedding": "test-embedding", "embedding_dimension": 3},
         "rag": {"dedup_near_duplicates": False}},
        services=_EmbeddingStub(),
    )
    stopped = False

    def progress(_percent, stage):
        nonlocal stopped
        if stage.startswith("reading changed files"):
            stopped = True
        return True

    monkeypatch.setattr(async_jobs_module, "report_job_progress", progress)
    monkeypatch.setattr(async_jobs_module, "current_job_should_stop", lambda: stopped)
    result = store.index(str(repo))
    assert result["success"] is False
    assert "cancelled" in result["error"]
    assert store.indexed_paths(workspace=store.workspace_id(str(repo)), paths=["guide0.md"]) == set()


def test_indexed_paths_reports_only_persisted_workspace_files(tmp_path):
    store = RAGStore(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "models": {"embedding": "test-embedding", "embedding_dimension": 3},
            "rag": {"dedup_near_duplicates": False},
        },
        services=_EmbeddingStub(),
    )
    with closing(store._connect()) as con:
        route = store._embedding_retrieval_route("document", language="en")
        assert route is not None
        con.executemany(
            "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id,chunk_count) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            [
                ("ws", "guide.md", 1, 10, "hash", "hash", "en", store._document_route_id(route), 1),
                ("other", "else.md", 1, 10, "hash", "hash", "en", store._document_route_id(route), 1),
            ],
        )
        con.execute(
            "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
            "VALUES(?,?,?,?,?,?,?)",
            ("ws", "guide.md", 0, "hash", "persisted guide", "[1.0,0.0,0.0]", "test-embedding-space"),
        )
        con.commit()

    assert store.indexed_paths(
        workspace="ws", paths=["guide.md", "missing.py", "else.md"],
    ) == {"guide.md"}



def test_full_index_recovers_missing_chunks_with_unchanged_file_metadata(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "lost.md").write_text("A document whose chunk rows will be removed.\n", encoding="utf-8")
    (root / "stable.md").write_text("A separate document that remains indexed.\n", encoding="utf-8")
    store = RAGStore(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "models": {"embedding": "test-embedding", "embedding_dimension": 3},
            "rag": {"dedup_near_duplicates": False},
        },
        services=_EmbeddingStub(),
    )
    ws = store.workspace_id(str(root))
    languages = {"lost.md": "en", "stable.md": "en"}
    first = store.index(str(root), document_languages=languages)
    assert first["success"] is True
    query = "document whose chunk rows"
    assert store.search(
        query, use_reranker=False, workspace=ws, language="en"
    )["success"] is True
    cached = store.search(query, use_reranker=False, workspace=ws, language="en")
    assert cached["search_cache"]["hit"] is True
    with closing(store._connect()) as con:
        original_file = con.execute(
            "SELECT mtime_ns,size,content_hash FROM files WHERE workspace=? AND path=?",
            (ws, "lost.md"),
        ).fetchone()
        original_count = con.execute(
            "SELECT COUNT(*) FROM chunks WHERE workspace=? AND path=?", (ws, "lost.md"),
        ).fetchone()[0]
        assert original_count > 0
        con.execute("DELETE FROM chunks WHERE workspace=? AND path=?", (ws, "lost.md"))
        con.commit()

    repaired = store.index(str(root), document_languages=languages)
    assert repaired["success"] is True
    assert repaired["changed_files"] == 1
    assert repaired["unchanged_files"] == 1
    refreshed = store.search(query, use_reranker=False, workspace=ws, language="en")
    assert refreshed["success"] is True
    assert refreshed["search_cache"]["hit"] is False
    assert any("chunk rows" in item["text"] for item in refreshed["results"])
    with closing(store._connect()) as con:
        current_file = con.execute(
            "SELECT mtime_ns,size,content_hash FROM files WHERE workspace=? AND path=?",
            (ws, "lost.md"),
        ).fetchone()
        current_chunks = con.execute(
            "SELECT text FROM chunks WHERE workspace=? AND path=? ORDER BY chunk_no",
            (ws, "lost.md"),
        ).fetchall()
        stable_chunks = con.execute(
            "SELECT COUNT(*) FROM chunks WHERE workspace=? AND path=?",
            (ws, "stable.md"),
        ).fetchone()[0]
    assert tuple(current_file) == tuple(original_file)
    assert len(current_chunks) == original_count
    assert "whose chunk rows" in " ".join(str(row[0]) for row in current_chunks)
    assert stable_chunks > 0



def test_full_index_does_not_prune_deleted_file_restored_during_embedding(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    guide = root / "guide.md"
    guide.write_text("original searchable guide\n", encoding="utf-8")

    class RestoringEmbedding(_EmbeddingStub):
        restore_on_embed = False

        def embed(self, texts, **kwargs):
            if self.restore_on_embed:
                self.restore_on_embed = False
                guide.write_text("original searchable guide\n", encoding="utf-8")
            return super().embed(texts, **kwargs)

    embedder = RestoringEmbedding()
    store = RAGStore(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "models": {"embedding": "test-embedding", "embedding_dimension": 3},
            "rag": {"dedup_near_duplicates": False},
        },
        services=embedder,
    )
    ws = store.workspace_id(str(root))
    assert store.index(
        str(root), document_languages={"guide.md": "en"}
    )["success"] is True
    with closing(store._connect()) as con:
        original = [tuple(row) for row in con.execute(
            "SELECT path,text FROM chunks WHERE workspace=? ORDER BY path,chunk_no", (ws,),
        ).fetchall()]
    assert original and original[0][0] == "guide.md"

    guide.unlink()
    (root / "new.md").write_text("a newly discovered separate document\n", encoding="utf-8")
    embedder.restore_on_embed = True
    rejected = store.index(str(root), document_languages={"new.md": "en"})
    assert rejected["success"] is False
    assert rejected["retryable"] is True
    assert rejected["error"] == "source_changed_before_publish"
    assert rejected["stale_source_paths"] == ["guide.md"]
    with closing(store._connect()) as con:
        preserved = [tuple(row) for row in con.execute(
            "SELECT path,text FROM chunks WHERE workspace=? ORDER BY path,chunk_no", (ws,),
        ).fetchall()]
    assert preserved == original

    retry = store.index(str(root), document_languages={"guide.md": "en", "new.md": "en"})
    assert retry["success"] is True
    with closing(store._connect()) as con:
        current = [tuple(row) for row in con.execute(
            "SELECT path,text FROM chunks WHERE workspace=? ORDER BY path,chunk_no", (ws,),
        ).fetchall()]
    assert {row[0] for row in current} == {"guide.md", "new.md"}


def test_full_index_does_not_rebuild_legitimately_empty_chunk_document(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "whitespace.md").write_text("  \n\t\n", encoding="utf-8")
    store = RAGStore(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "models": {"embedding": "test-embedding", "embedding_dimension": 3},
            "rag": {"dedup_near_duplicates": False},
        },
        services=_EmbeddingStub(),
    )
    first = store.index(str(root))
    assert first["success"] is True
    second = store.index(str(root))
    assert second["success"] is True
    assert second["changed_files"] == 0
    assert second["unchanged_files"] == 1


def test_unchanged_index_does_not_read_all_embedding_blobs(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "guide.md").write_text("A short stable document for indexing.\n", encoding="utf-8")
    store = RAGStore(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "models": {"embedding": "test-embedding", "embedding_dimension": 3},
            "rag": {"dedup_near_duplicates": False},
        },
        services=_EmbeddingStub(),
    )

    first = store.index(str(repo))
    assert first["success"] is True

    statements = []
    original_connect = rag_module.connect_sqlite

    def traced_connect(*args, **kwargs):
        connection = original_connect(*args, **kwargs)
        connection.set_trace_callback(statements.append)
        return connection

    monkeypatch.setattr(rag_module, "connect_sqlite", traced_connect)
    second = store.index(str(repo))

    assert second["success"] is True
    embedding_reads = [
        statement.lower()
        for statement in statements
        if statement.lstrip().lower().startswith("select")
        and " from chunks " in statement.lower()
        and re.search(
            r"(?:^|,)\s*embedding\s*(?:,|$)",
            statement.lower().partition(" from chunks ")[0],
        )
    ]
    assert embedding_reads == []


def test_index_reports_monotonic_progress_through_publish(tmp_path, monkeypatch):
    progress = []
    monkeypatch.setattr(
        async_jobs_module,
        "report_job_progress",
        lambda percent, stage: progress.append((percent, stage)) or True,
    )
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "guide.md").write_text("A short document for progress reporting.\n", encoding="utf-8")
    store = RAGStore(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "models": {"embedding": "test-embedding", "embedding_dimension": 3},
            "rag": {"dedup_near_duplicates": False},
        },
        services=_EmbeddingStub(),
    )

    result = store.index(str(repo), document_languages={"guide.md": "en"})

    assert result["success"] is True
    assert progress
    percentages = [percent for percent, _stage in progress]
    assert percentages == sorted(percentages)
    stages = [stage for _percent, stage in progress]
    assert any(stage.startswith("scanning files") for stage in stages)
    assert any(stage.startswith("checking file metadata") for stage in stages)
    assert any(stage.startswith("embedding chunks") for stage in stages)
    assert "publishing index" in stages
    assert "index published" in stages
    assert percentages[-1] < 99


def test_index_progress_retry_phase_is_offset_and_monotonic(tmp_path, monkeypatch):
    progress = []
    monkeypatch.setattr(
        async_jobs_module,
        "report_job_progress",
        lambda percent, stage: progress.append((percent, stage)) or True,
    )
    repo = tmp_path / "repo"
    repo.mkdir()
    guide = repo / "guide.md"
    guide.write_text("Initial indexed content.\n", encoding="utf-8")
    store = RAGStore(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "models": {"embedding": "test-embedding", "embedding_dimension": 3},
            "rag": {"dedup_near_duplicates": False},
        },
        services=_EmbeddingStub(),
    )

    assert store.index(str(repo), document_languages={"guide.md": "en"})["success"] is True
    progress.clear()
    guide.write_text("Changed content for identity retry.\n", encoding="utf-8")

    result = store._index_locked(
        str(repo), store.workspace_id(str(repo)),
        _space_override="test-embedding-space", _identity_retry=True,
    )

    assert result["success"] is True
    percentages = [percent for percent, _stage in progress]
    stages = [stage for _percent, stage in progress]
    assert percentages == sorted(percentages)
    assert any(stage.startswith("identity retry:") for stage in stages)


def test_index_paths_step_preserves_sqlite_publish_timeout_detail(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "guide.md").write_text("A short document for timeout diagnostics.\n", encoding="utf-8")
    store = RAGStore(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "models": {"embedding": "test-embedding", "embedding_dimension": 3},
            "rag": {"dedup_near_duplicates": False},
        },
        services=_EmbeddingStub(),
    )
    original_write_transaction = rag_module.write_transaction
    timeout_message = "SQLite write transaction exceeded its duration budget (RAG batch index publish)"

    def fail_publish_transaction(connection, **kwargs):
        if kwargs.get("rollback_label") == "RAG batch index publish":
            raise TimeoutError(timeout_message)
        return original_write_transaction(connection, **kwargs)

    monkeypatch.setattr(rag_module, "write_transaction", fail_publish_transaction)

    result = store.index_paths_step(
        str(repo), workspace=store.workspace_id(str(repo)), paths=["guide.md"],
    )

    assert result["success"] is False
    assert result["error"] == "publish_failed"
    assert result["error_detail"] == timeout_message



def test_incremental_index_rejects_source_rewrite_during_embedding(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    guide = root / "guide.md"
    guide.write_text("original persisted content\n", encoding="utf-8")

    class MutatingEmbedding(_EmbeddingStub):
        on_embed = None

        def embed(self, texts, **kwargs):
            if self.on_embed is not None:
                callback, self.on_embed = self.on_embed, None
                callback()
            return super().embed(texts, **kwargs)

    backend = MutatingEmbedding()
    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")},
         "models": {"embedding": "test-embedding", "embedding_dimension": 3},
         "rag": {"dedup_near_duplicates": False}},
        services=backend,
    )
    ws = store.workspace_id(str(root))
    languages = {"guide.md": "en"}
    assert store.index_paths_step(
        str(root), workspace=ws, paths=["guide.md"], document_languages=languages
    )["success"]
    with closing(store._connect()) as con:
        previous = con.execute(
            "SELECT text FROM chunks WHERE workspace=? AND path=?",
            (ws, "guide.md"),
        ).fetchall()
    guide.write_text("second content to embed\n", encoding="utf-8")
    backend.on_embed = lambda: guide.write_text("third content after read\n", encoding="utf-8")

    rejected = store.index_paths_step(
        str(root), workspace=ws, paths=["guide.md"], document_languages=languages
    )
    assert rejected["success"] is False
    assert rejected["retryable"] is True
    assert rejected["error"] == "source_changed_before_publish"
    assert rejected["stale_source_paths"] == ["guide.md"]
    with closing(store._connect()) as con:
        assert con.execute(
            "SELECT text FROM chunks WHERE workspace=? AND path=?",
            (ws, "guide.md"),
        ).fetchall() == previous

    accepted = store.index_paths_step(
        str(root), workspace=ws, paths=["guide.md"], document_languages=languages
    )
    assert accepted["success"] is True
    with closing(store._connect()) as con:
        rows = con.execute(
            "SELECT text FROM chunks WHERE workspace=? AND path=?",
            (ws, "guide.md"),
        ).fetchall()
    assert "third content after read" in " ".join(str(row[0]) for row in rows)


def test_full_index_rejects_source_rewrite_during_embedding(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    guide = root / "guide.md"
    guide.write_text("original persisted content\n", encoding="utf-8")

    class MutatingEmbedding(_EmbeddingStub):
        on_embed = None

        def embed(self, texts, **kwargs):
            if self.on_embed is not None:
                callback, self.on_embed = self.on_embed, None
                callback()
            return super().embed(texts, **kwargs)

    backend = MutatingEmbedding()
    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")},
         "models": {"embedding": "test-embedding", "embedding_dimension": 3},
         "rag": {"dedup_near_duplicates": False}},
        services=backend,
    )
    languages = {"guide.md": "en"}
    assert store.index(str(root), document_languages=languages)["success"]
    ws = store.workspace_id(str(root))
    with closing(store._connect()) as con:
        previous = con.execute(
            "SELECT text FROM chunks WHERE workspace=? AND path=?",
            (ws, "guide.md"),
        ).fetchall()
    guide.write_text("second content to embed\n", encoding="utf-8")
    backend.on_embed = lambda: guide.write_text("third content after read\n", encoding="utf-8")

    rejected = store.index(str(root), document_languages=languages)
    assert rejected["success"] is False
    assert rejected["retryable"] is True
    assert rejected["error"] == "source_changed_before_publish"
    assert rejected["stale_source_paths"] == ["guide.md"]
    with closing(store._connect()) as con:
        assert con.execute(
            "SELECT text FROM chunks WHERE workspace=? AND path=?",
            (ws, "guide.md"),
        ).fetchall() == previous


def test_incremental_index_rejects_symlink_swap_during_embedding(tmp_path):
    import pytest

    root = tmp_path / "repo"
    root.mkdir()
    guide = root / "guide.md"
    guide.write_text("trusted content\n", encoding="utf-8")
    external = tmp_path / "external.md"
    external.write_text("external content\n", encoding="utf-8")
    probe = root / "probe"
    try:
        probe.symlink_to(external)
        probe.unlink()
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")

    class MutatingEmbedding(_EmbeddingStub):
        def embed(self, texts, **kwargs):
            guide.unlink()
            guide.symlink_to(external)
            return super().embed(texts, **kwargs)

    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")},
         "models": {"embedding": "test-embedding", "embedding_dimension": 3},
         "rag": {"dedup_near_duplicates": False}},
        services=MutatingEmbedding(),
    )
    workspace = store.workspace_id(str(root))
    rejected = store.index_paths_step(
        str(root), workspace=workspace, paths=["guide.md"], document_languages={"guide.md": "en"},
    )
    assert rejected["success"] is False
    assert rejected["error"] == "source_changed_before_publish"
    assert rejected["retryable"] is True
    assert store.indexed_paths(workspace=workspace, paths=["guide.md"]) == set()




def test_rag_bounded_read_rejects_symlink_file_and_parent(tmp_path):
    import pytest

    root = tmp_path / "repo"
    root.mkdir()
    actual = root / "actual.md"
    actual.write_bytes(b"ordinary source\n")
    assert rag_module._read_bounded_file(actual, 128, root=root) == b"ordinary source\n"
    alias = root / "alias.md"
    nested = root / "nested"
    nested.mkdir()
    (nested / "doc.md").write_bytes(b"nested source\n")
    directory_alias = root / "alias-directory"
    try:
        alias.symlink_to(actual)
        directory_alias.symlink_to(nested, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")
    assert rag_module._read_bounded_file(alias, 128, root=root) is None
    assert rag_module._read_bounded_file(directory_alias / "doc.md", 128, root=root) is None


def test_rag_bounded_read_rejects_replaced_descriptor(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    expected = root / "expected.md"
    other = root / "other.md"
    expected.write_bytes(b"trusted bytes\n")
    other.write_bytes(b"other bytes!\n")
    original_open = rag_module.os.open

    def redirect_open(path, flags, *args, **kwargs):
        if path == expected:
            return original_open(other, flags, *args, **kwargs)
        return original_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(rag_module.os, "open", redirect_open)
    assert rag_module._read_bounded_file(expected, 128, root=root) is None


def test_incremental_rag_never_embeds_an_in_root_symlink(tmp_path):
    import pytest

    root = tmp_path / "repo"
    root.mkdir()
    source = root / "source.md"
    source.write_text("original document\n", encoding="utf-8")
    alias = root / "alias.md"
    try:
        alias.symlink_to(source)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable")

    class CountingEmbedding(_EmbeddingStub):
        calls = 0

        def embed(self, texts, **kwargs):
            self.calls += 1
            return super().embed(texts, **kwargs)

    backend = CountingEmbedding()
    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")},
         "models": {"embedding": "test-embedding", "embedding_dimension": 3},
         "rag": {"dedup_near_duplicates": False}},
        services=backend,
    )
    ws = store.workspace_id(str(root))
    result = store.index_paths_step(str(root), workspace=ws, paths=["alias.md"])
    assert result["success"] is True
    assert result["processed_paths"] == []
    assert "alias.md" in result["read_uncertain_paths"]
    assert backend.calls == 0


def test_incremental_rag_reports_paths_excluded_by_project_policy(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "excluded.py").write_text("excluded by extension policy\n", encoding="utf-8")
    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")},
         "models": {"embedding": "test-embedding", "embedding_dimension": 3},
         "rag": {"extensions": [".md"], "dedup_near_duplicates": False}},
        services=_EmbeddingStub(),
    )
    ws = store.workspace_id(str(root))

    result = store.index_paths_step(str(root), workspace=ws, paths=["excluded.py"])

    assert result["success"] is True
    assert result["processed_paths"] == []
    assert result["policy_deleted_paths"] == ["excluded.py"]


def test_incremental_rag_resolves_project_root_policy_once_per_batch(tmp_path, monkeypatch):
    from local_ai_hub import project_config

    root = tmp_path / "repo"
    root.mkdir()
    (root / "one.md").write_text("first searchable document\n", encoding="utf-8")
    (root / "two.md").write_text("second searchable document\n", encoding="utf-8")
    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")},
         "models": {"embedding": "test-embedding", "embedding_dimension": 3},
         "rag": {"dedup_near_duplicates": False}},
        services=_EmbeddingStub(),
    )
    original_policy = project_config.ProjectPathPolicy
    constructed = 0

    def count_policy_construction(*args, **kwargs):
        nonlocal constructed
        constructed += 1
        return original_policy(*args, **kwargs)

    monkeypatch.setattr(project_config, "ProjectPathPolicy", count_policy_construction)
    result = store.index_paths_step(
        str(root), workspace=store.workspace_id(str(root)), paths=["one.md", "two.md"],
    )

    assert result["success"] is True
    assert set(result["processed_paths"]) == {"one.md", "two.md"}
    assert constructed == 1



@pytest.mark.parametrize("full_index", [False, True])
def test_sqlite_timeout_after_delete_preserves_previous_rag_snapshot(tmp_path, monkeypatch, full_index):
    root = tmp_path / "repo"
    root.mkdir()
    guide = root / "guide.md"
    guide.write_text("previous indexed document\n", encoding="utf-8")
    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")},
         "models": {"embedding": "test-embedding", "embedding_dimension": 3},
         "rag": {"dedup_near_duplicates": False}},
        services=_EmbeddingStub(),
    )
    ws = store.workspace_id(str(root))
    languages = {"guide.md": "en"}
    assert store.index_paths_step(
        str(root), workspace=ws, paths=["guide.md"], document_languages=languages
    )["success"]

    def snapshot():
        with closing(store._connect()) as con:
            return {
                "files": [tuple(row) for row in con.execute(
                    "SELECT path,content_hash FROM files WHERE workspace=? ORDER BY path", (ws,),
                ).fetchall()],
                "chunks": [tuple(row) for row in con.execute(
                    "SELECT path,chunk_no,text FROM chunks WHERE workspace=? ORDER BY path,chunk_no", (ws,),
                ).fetchall()],
            }

    previous = snapshot()
    guide.write_text("updated document for publication\n", encoding="utf-8")
    original_check = rag_module._check_rag_publish_budget

    def fail_after_delete(*, started_at, stage, budget_seconds):
        if stage == "delete_old_rows":
            raise TimeoutError("simulated publish timeout after deleting original chunks")
        return original_check(
            started_at=started_at, stage=stage, budget_seconds=budget_seconds,
        )

    monkeypatch.setattr(rag_module, "_check_rag_publish_budget", fail_after_delete)
    def index():
        if full_index:
            return store.index(str(root), workspace=ws, document_languages=languages)
        return store.index_paths_step(str(root), workspace=ws, paths=["guide.md"], document_languages=languages)

    rejected = index()
    assert rejected["success"] is False
    assert rejected["error"] == "publish_failed"
    assert rejected["timed_out"] is True
    assert rejected["error_code"] == "rag_publish_timeout"
    assert rejected["retryable"] is True
    if not full_index:
        assert "simulated publish timeout" in rejected["error_detail"]
    assert snapshot() == previous

    monkeypatch.setattr(rag_module, "_check_rag_publish_budget", original_check)
    recovered = index()
    assert recovered["success"] is True
    assert snapshot() != previous
    assert "updated document for publication" in str(snapshot()["chunks"])


def test_transient_sqlite_busy_retries_publish_without_reembedding(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    guide = root / "guide.md"
    guide.write_text("original version\n", encoding="utf-8")

    class CountingEmbedding(_EmbeddingStub):
        calls = 0

        def embed(self, texts, **kwargs):
            self.calls += 1
            return super().embed(texts, **kwargs)

    backend = CountingEmbedding()
    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")},
         "models": {"embedding": "test-embedding", "embedding_dimension": 3},
         "rag": {"dedup_near_duplicates": False}},
        services=backend,
    )
    ws = store.workspace_id(str(root))
    languages = {"guide.md": "en"}
    assert store.index_paths_step(
        str(root), workspace=ws, paths=["guide.md"], document_languages=languages
    )["success"]
    prior_calls = backend.calls
    guide.write_text("replacement after lock\n", encoding="utf-8")

    original_check = rag_module._check_rag_publish_budget
    injected = {"count": 0}

    def transient_busy(*, started_at, stage, budget_seconds):
        if stage == "delete_old_rows" and injected["count"] == 0:
            injected["count"] += 1
            raise sqlite3.OperationalError("database is locked")
        return original_check(
            started_at=started_at, stage=stage, budget_seconds=budget_seconds,
        )

    monkeypatch.setattr(rag_module, "_check_rag_publish_budget", transient_busy)
    result = store.index_paths_step(
        str(root), workspace=ws, paths=["guide.md"], document_languages=languages
    )
    assert result["success"] is True
    assert injected["count"] == 1
    assert backend.calls == prior_calls + 1
    with closing(store._connect()) as con:
        chunks = con.execute(
            "SELECT text FROM chunks WHERE workspace=? AND path=? ORDER BY chunk_no",
            (ws, "guide.md"),
        ).fetchall()
    assert "replacement after lock" in " ".join(str(row[0]) for row in chunks)



def test_sqlite_busy_retry_detects_source_change_before_second_publish(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    guide = root / "guide.md"
    guide.write_text("original indexed version\n", encoding="utf-8")
    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")},
         "models": {"embedding": "test-embedding", "embedding_dimension": 3},
         "rag": {"dedup_near_duplicates": False}},
        services=_EmbeddingStub(),
    )
    ws = store.workspace_id(str(root))
    assert store.index_paths_step(str(root), workspace=ws, paths=["guide.md"])["success"]
    with closing(store._connect()) as con:
        previous = [tuple(row) for row in con.execute(
            "SELECT content_hash,text FROM chunks WHERE workspace=? AND path=?",
            (ws, "guide.md"),
        ).fetchall()]

    guide.write_text("second text before publish\n", encoding="utf-8")
    initial_check = rag_module._check_rag_publish_budget
    injected = {"count": 0}

    def mutate_and_raise_busy(*, started_at, stage, budget_seconds):
        if stage == "delete_old_rows" and injected["count"] == 0:
            injected["count"] += 1
            guide.write_text("third text during busy retry\n", encoding="utf-8")
            raise sqlite3.OperationalError("database is locked")
        return initial_check(
            started_at=started_at, stage=stage, budget_seconds=budget_seconds,
        )

    monkeypatch.setattr(rag_module, "_check_rag_publish_budget", mutate_and_raise_busy)
    rejected = store.index_paths_step(str(root), workspace=ws, paths=["guide.md"])
    assert rejected["success"] is False
    assert rejected["retryable"] is True
    assert rejected["error"] == "source_changed_before_publish"
    assert rejected["stale_source_paths"] == ["guide.md"]
    assert injected["count"] == 1
    with closing(store._connect()) as con:
        after = [tuple(row) for row in con.execute(
            "SELECT content_hash,text FROM chunks WHERE workspace=? AND path=?",
            (ws, "guide.md"),
        ).fetchall()]
    assert after == previous


def test_changed_file_rejects_stale_content_override_at_index_boundary(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "guide.md").write_text("current and correct text\n", encoding="utf-8")
    store = RAGStore(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "models": {"embedding": "test-embedding", "embedding_dimension": 3},
            "rag": {"dedup_near_duplicates": False},
        },
        services=_EmbeddingStub(),
    )
    ws = store.workspace_id(str(repo))
    result = store.index_paths_step(
        str(repo), workspace=ws, paths=["guide.md"],
        content_overrides={"guide.md": "STALE TEXT"},
    )
    assert result["success"] is True
    assert result["processed_paths"] == []
    assert "guide.md" in result["read_uncertain_paths"]
    assert store.indexed_paths(workspace=ws, paths=["guide.md"]) == set()


def test_content_override_may_omit_one_terminal_newline(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "guide.md").write_text("current and correct text\n", encoding="utf-8")
    store = RAGStore(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "models": {"embedding": "test-embedding", "embedding_dimension": 3},
            "rag": {"dedup_near_duplicates": False},
        },
        services=_EmbeddingStub(),
    )
    ws = store.workspace_id(str(repo))

    result = store.index_paths_step(
        str(repo), workspace=ws, paths=["guide.md"],
        content_overrides={"guide.md": "current and correct text"},
    )

    assert result["success"] is True
    assert result["processed_paths"] == ["guide.md"]
    assert result["read_uncertain_paths"] == []
    assert store.indexed_paths(workspace=ws, paths=["guide.md"]) == {"guide.md"}
    # This helper reports only route-less rows; this document uses embedding route.
    assert store.indexed_lexical_paths(workspace=ws, paths=["guide.md"]) == set()
    with closing(store._connect()) as con:
        chunks = con.execute(
            "SELECT text FROM chunks WHERE workspace=? AND path=? ORDER BY chunk_no",
            (ws, "guide.md"),
        ).fetchall()
        fts_rows = con.execute(
            "SELECT text FROM chunk_fts WHERE workspace=? AND path=? ORDER BY chunk_no",
            (ws, "guide.md"),
        ).fetchall()
    assert [row[0] for row in chunks] == ["current and correct text\n"]
    assert [row[0] for row in fts_rows] == ["current and correct text\n"]


@pytest.mark.parametrize("disable_fts", [False, True], ids=["fts-enabled", "fts-unavailable"])
@pytest.mark.parametrize("incremental", [False, True], ids=["full", "incremental"])
def test_reindex_deletes_fts_paths_in_one_workspace_scan(tmp_path, monkeypatch, disable_fts, incremental):
    repo = tmp_path / "repo"
    repo.mkdir()
    paths = [f"doc-{index}.md" for index in range(3)]
    for path in paths:
        (repo / path).write_text("old text\n", encoding="utf-8")
    if disable_fts:
        original_sqlite_connect = rag_storage_module.connect_sqlite

        def connect_without_chunk_fts(*args, **kwargs):
            connection = original_sqlite_connect(*args, **kwargs)

            def deny_chunk_fts(action, table_name, _module_name, _database_name, _trigger_name):
                if action == sqlite3.SQLITE_CREATE_VTABLE and table_name == "chunk_fts":
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK

            connection.set_authorizer(deny_chunk_fts)
            return connection

        monkeypatch.setattr(rag_storage_module, "connect_sqlite", connect_without_chunk_fts)
    store = RAGStore(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "models": {"embedding": "test-embedding", "embedding_dimension": 3},
            "rag": {"dedup_near_duplicates": False},
        },
        services=_EmbeddingStub(),
    )
    assert store.index(str(repo))["success"] is True
    workspace = store.workspace_id(str(repo))
    with closing(store._connect()) as con:
        has_chunk_fts = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='chunk_fts'"
        ).fetchone() is not None
        if disable_fts:
            assert not has_chunk_fts
            con.executemany(
                "INSERT INTO chunk_fts_path_rows(fts_rowid,workspace,path) VALUES(?,?,?)",
                [(1, workspace, paths[0]), (2, "other-workspace", paths[0])],
            )
            con.commit()
    if not disable_fts and not has_chunk_fts:
        pytest.skip("SQLite build does not provide FTS5")

    delete_statements = []
    original_connect = store._connect

    def traced_connect(**kwargs):
        connection = original_connect(**kwargs)
        def capture_fts_delete(statement):
            normalized = statement.lstrip()
            if re.match(r"DELETE\s+FROM\s+CHUNK_FTS(?:\s|$)", normalized, re.IGNORECASE):
                delete_statements.append(statement)
            elif re.match(
                r"DELETE\s+FROM\s+CHUNK_FTS_PATH_ROWS(?:\s|$)",
                normalized,
                re.IGNORECASE,
            ):
                delete_statements.append(statement)

        connection.set_trace_callback(capture_fts_delete)
        return connection

    monkeypatch.setattr(store, "_connect", traced_connect)
    for path in paths:
        (repo / path).write_text("updated text\n", encoding="utf-8")

    if incremental:
        result = store.index_paths_step(str(repo), workspace=workspace, paths=paths)
    else:
        result = store.index(str(repo))
    assert result["success"] is True, result
    assert len(delete_statements) == 1 + int(has_chunk_fts)
    normalized_statements = [statement.upper() for statement in delete_statements]
    path_rows_delete = next(
        statement for statement in normalized_statements
        if statement.startswith("DELETE FROM CHUNK_FTS_PATH_ROWS ")
    )
    assert "WHERE WORKSPACE=" in path_rows_delete
    assert " PATH IN (" in path_rows_delete
    if has_chunk_fts:
        fts_delete = next(
            statement for statement in normalized_statements
            if statement.startswith("DELETE FROM CHUNK_FTS ")
        )
        assert "ROWID IN (SELECT FTS_ROWID FROM CHUNK_FTS_PATH_ROWS WHERE WORKSPACE=" in fts_delete
        assert " PATH IN (" in fts_delete
    assert all(f"WORKSPACE='{workspace.upper()}'" in statement for statement in normalized_statements)
    assert all(
        f"DOC-{index}.MD" in statement
        for statement in normalized_statements
        for index in range(3)
    )
    with closing(store._connect()) as con:
        chunk_texts = [row[0] for row in con.execute(
            "SELECT text FROM chunks WHERE workspace=? ORDER BY path,chunk_no", (workspace,)
        )]
        published_paths = {row[0] for row in con.execute(
            "SELECT path FROM chunk_fts_path_rows WHERE workspace=?", (workspace,)
        )}
        if has_chunk_fts:
            fts_texts = [row[0] for row in con.execute(
                "SELECT text FROM chunk_fts WHERE workspace=? ORDER BY path,chunk_no", (workspace,)
            )]
        else:
            other_paths = [row[0] for row in con.execute(
                "SELECT path FROM chunk_fts_path_rows WHERE workspace='other-workspace'"
            )]
    assert chunk_texts == ["updated text\n"] * 3
    if has_chunk_fts:
        assert published_paths == set(paths)
        assert fts_texts == ["updated text\n"] * 3
    else:
        assert not published_paths
        assert other_paths == [paths[0]]


@pytest.mark.parametrize("background", [True, False])
def test_incremental_embedding_uses_request_priority(tmp_path, background):
    class RecordingEmbedding(_EmbeddingStub):
        def embed(self, texts, **kwargs):
            assert kwargs["background"] is background
            assert kwargs["priority"] == (0 if background else 2)
            return super().embed(texts, **kwargs)

    root = tmp_path / "repo"
    root.mkdir()
    (root / "guide.md").write_text("A searchable document. " * 20, encoding="utf-8")
    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")},
         "models": {"embedding": "test-embedding", "embedding_dimension": 3},
         "rag": {"dedup_near_duplicates": False}},
        services=RecordingEmbedding(),
    )
    result = store.index_paths_step(
        str(root), workspace=store.workspace_id(str(root)), paths=["guide.md"],
        should_yield=(lambda: False) if background else None,
    )
    assert result["success"] is True


def test_index_wait_respects_independent_deadline_and_owner_scope(tmp_path, monkeypatch):
    import threading
    from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope

    root = tmp_path / "repo"
    root.mkdir()
    store = RAGStore({"server": {"state_dir": str(tmp_path / "state")}}, services=_EmbeddingStub())
    entered, release = threading.Event(), threading.Event()
    calls, results = [], []

    def index_locked(*args, **kwargs):
        calls.append(1)
        entered.set()
        assert release.wait(5)
        return {"success": True, "processed_paths": []}

    monkeypatch.setattr(store, "_index_locked", index_locked)
    owner = threading.Thread(target=lambda: results.append(store.index(str(root))))
    owner.start()
    try:
        assert entered.wait(3)
        with deadline_scope(MonotonicDeadline.from_timeout(0.1)):
            result = store.index(str(root))
        assert result["operation_not_started"] is True
        assert not result.get("coalesced")
        assert len(calls) == 1
    finally:
        release.set()
        owner.join(5)
    assert results[0]["success"] is True


def test_coalesced_index_wait_reports_still_running(tmp_path, monkeypatch):
    import threading

    root = tmp_path / "repo"
    root.mkdir()
    store = RAGStore({"server": {"state_dir": str(tmp_path / "state")}}, services=_EmbeddingStub())
    store._index_wait_timeout_seconds = 0.1
    entered, release = threading.Event(), threading.Event()

    def index_locked(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return {"success": True}

    monkeypatch.setattr(store, "_index_locked", index_locked)
    owner = threading.Thread(target=lambda: store.index(str(root)))
    owner.start()
    try:
        assert entered.wait(3)
        result = store.index(str(root))
        assert result["coalesced"] and result["in_progress"]
        assert result["outcome_unknown"] and not result["retryable"]
    finally:
        release.set()
        owner.join(5)


def test_zero_index_wait_still_runs_when_workspace_is_free(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    store = RAGStore({"server": {"state_dir": str(tmp_path / "state")}}, services=_EmbeddingStub())
    store._index_wait_timeout_seconds = 0
    monkeypatch.setattr(store, "_index_locked", lambda *args, **kwargs: {"success": True})
    assert store.index(str(root))["success"] is True


def test_incremental_workspace_lock_respects_caller_deadline(tmp_path):
    import threading
    from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope

    root = tmp_path / "repo"
    root.mkdir()
    (root / "guide.md").write_text("A searchable document.", encoding="utf-8")
    store = RAGStore({"server": {"state_dir": str(tmp_path / "state")}}, services=_EmbeddingStub())
    workspace = store.workspace_id(str(root))
    entered, release = threading.Event(), threading.Event()

    def hold_lock():
        with store._get_workspace_lock(workspace):
            entered.set()
            assert release.wait(5)

    owner = threading.Thread(target=hold_lock)
    owner.start()
    try:
        assert entered.wait(3)
        with deadline_scope(MonotonicDeadline.from_timeout(0.1)):
            result = store.index_paths_step(str(root), workspace=workspace, paths=["guide.md"])
        assert result["operation_not_started"] and not result["retryable"]
        assert store.indexed_paths(workspace=workspace, paths=["guide.md"]) == set()
    finally:
        release.set()
        owner.join(5)


@pytest.mark.parametrize("full_index", [False, True])
def test_cancelled_rag_publication_rolls_back(tmp_path, monkeypatch, full_index):
    import threading
    from local_ai_hub.client import CURRENT_REQUEST_CANCEL_EVENT

    root = tmp_path / "repo"
    root.mkdir()
    guide = root / "guide.md"
    guide.write_text("Original searchable document.", encoding="utf-8")
    store = RAGStore(
        {"server": {"state_dir": str(tmp_path / "state")},
         "models": {"embedding": "test-embedding", "embedding_dimension": 3},
         "rag": {"dedup_near_duplicates": False}}, services=_EmbeddingStub(),
    )
    ws = store.workspace_id(str(root))
    languages = {"guide.md": "en"}

    def index():
        if full_index:
            return store.index(str(root), workspace=ws, document_languages=languages)
        return store.index_paths_step(str(root), workspace=ws, paths=["guide.md"], document_languages=languages)

    def snapshot():
        with closing(store._connect()) as con:
            return [tuple(row) for row in con.execute(
                "SELECT path,chunk_no,text FROM chunks WHERE workspace=? ORDER BY path,chunk_no", (ws,),
            )]

    assert index()["success"]
    previous = snapshot()
    guide.write_text("Updated searchable document.", encoding="utf-8")
    cancel = threading.Event()
    check = rag_module._check_rag_publish_budget

    def cancel_after_delete(**kwargs):
        if kwargs["stage"] == "delete_old_rows":
            cancel.set()
        return check(**kwargs)

    monkeypatch.setattr(rag_module, "_check_rag_publish_budget", cancel_after_delete)
    token = CURRENT_REQUEST_CANCEL_EVENT.set(cancel)
    try:
        result = index()
    finally:
        CURRENT_REQUEST_CANCEL_EVENT.reset(token)
    assert result["cancelled"] and not result["retryable"]
    assert snapshot() == previous
