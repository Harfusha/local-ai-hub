from contextlib import closing
import hashlib
from types import SimpleNamespace

from local_ai_hub import code_index_demand
from local_ai_hub.code_index import CodeIndex
from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.rag import RAGStore
from local_ai_hub.repo_tools import RepositoryTools


PREPROCESS_ROOT_TABLES = (
    "projects",
    "file_refs",
    "source_index",
    "source_fts",
    "module_cards",
    "project_cards",
    "project_business_logic_pages",
    "project_business_logic_terms",
    "hot_query_state",
    "task_capsules",
    "external_index_state",
)


def _pipeline(tmp_path, monkeypatch):
    def unavailable(*_args, **_kwargs):
        raise OSError("optional dependency lookup unavailable in synthetic fixture")

    monkeypatch.setattr(code_index_demand, "one_hop_related_files", unavailable)
    monkeypatch.setattr(code_index_demand, "two_hop_related_files", unavailable)
    config = {
        "server": {"state_dir": str(tmp_path / "state"), "auto_start_ollama": False},
        "features": {"rag": True},
        "preprocessing": {
            "enabled": False,
            "reject_temp_projects": False,
            "require_project_markers": False,
            "fs_watcher_enabled": False,
            "disable_llm_card_synthesis": True,
            "idle_diagnostics_enabled": False,
            "hot_queries_enabled": False,
        },
        "ollama": {"enabled": False},
        "models": {"embedding": "test-embedding-model", "embedding_dimension": 3},
        "rag": {"dedup_near_duplicates": False},
    }
    tools = RepositoryTools(config)
    deterministic = DeterministicEngine(config, tools)
    code_index = CodeIndex(config, tools)
    services = SimpleNamespace(repo_profile=lambda _root: {}, repo_map=lambda *_args: {})
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)

    class EmbeddingStub:
        def embed(self, texts, **_kwargs):
            return {
                "success": True,
                "space_id": "test-embedding-space",
                "embedding_space_id": "test-embedding-space",
                "model": "test-embedding-model",
                "backend": "test-backend",
                "device": "cpu",
                "model_digest": "a" * 64,
                "embeddings": [[1.0, 0.0, 0.0] for _ in texts],
            }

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
    rag = RAGStore(config, services=EmbeddingStub())
    pre = ProjectPreprocessor(
        config,
        services,
        rag,
        scheduler,
        SimpleNamespace(),
        tools,
        deterministic=deterministic,
        code_index=code_index,
    )
    pre.enabled = True
    monkeypatch.setattr(pre, "_background_work_allowed", lambda: True)
    monkeypatch.setattr(pre, "_yield", lambda: False)
    monkeypatch.setattr(pre, "_gpu_yield", lambda: False)
    return pre, deterministic, code_index, rag


def _finish(pre, root):
    for _ in range(100):
        row = dict(pre._project_row(str(root)))
        if (row["status"] == "complete"
                and row["inventory_completed_generation"] >= row["inventory_request_generation"]):
            return
        assert pre._step(row), (row["phase"], row["status"])
    raise AssertionError(f"project did not finish: {pre._project_row(str(root))}")


def _root_counts(connect, tables, root):
    with closing(connect()) as con:
        return {
            table: con.execute(f"SELECT COUNT(*) FROM {table} WHERE root=?", (str(root),)).fetchone()[0]
            for table in tables
        }


def test_refresh_reindexes_files_and_symbols_without_watcher_delivery(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    source = root / "module.py"
    source.write_text('def before_refresh_symbol(): return "oldmarker"\n', encoding="utf-8")
    pre, deterministic, code_index, rag = _pipeline(tmp_path, monkeypatch)
    try:
        assert pre.register(str(root))["success"]
        assert not pre._watcher_active
        _finish(pre, root)

        source.write_text('def after_refresh_symbol(): return "updatedmarker"\n', encoding="utf-8")
        assert pre.refresh(str(root))["success"]
        _finish(pre, root)
        expected = hashlib.sha256(source.read_bytes()).hexdigest()

        with closing(pre._connect()) as con:
            file_ref = con.execute(
                "SELECT content_hash FROM file_refs WHERE root=? AND path='module.py'", (str(root),)
            ).fetchone()
        with closing(deterministic._connect()) as con:
            deterministic_file = con.execute(
                "SELECT content_hash FROM files WHERE root=? AND path='module.py'", (str(root),)
            ).fetchone()
        with closing(code_index._connect()) as con:
            code_file = con.execute(
                "SELECT content_hash FROM files WHERE root=? AND path='module.py'", (str(root),)
            ).fetchone()
            symbols = {row[0] for row in con.execute("SELECT name FROM symbols WHERE root=?", (str(root),))}

        assert file_ref[0] == deterministic_file[0] == code_file[0] == expected
        assert "after_refresh_symbol" in symbols
        assert "before_refresh_symbol" not in symbols
        result = rag.search(
            "updatedmarker", workspace=rag.workspace_id(str(root)), lexical_only=True, use_reranker=False,
        )
        assert result["success"] and any("updatedmarker" in item["text"] for item in result["results"])
    finally:
        pre.close()
        deterministic.close()


def test_unregister_purges_only_selected_root_indexes(tmp_path, monkeypatch):
    roots = [tmp_path / "remove-project", tmp_path / "keep-project"]
    pre, deterministic, code_index, rag = _pipeline(tmp_path, monkeypatch)
    try:
        for root, symbol, marker in (
            (roots[0], "removed_project_symbol", "removedprojectmarker"),
            (roots[1], "preserved_project_symbol", "preservedprojectmarker"),
        ):
            root.mkdir()
            (root / "module.py").write_text(f'def {symbol}(): return "{marker}"\n', encoding="utf-8")
            assert pre.register(str(root))["success"]
            _finish(pre, root)

        assert _root_counts(pre._connect, PREPROCESS_ROOT_TABLES, roots[0])["file_refs"] == 1
        assert _root_counts(code_index._connect, ("files", "symbols"), roots[0])["symbols"] > 0
        before_keep = {
            "preprocess": _root_counts(pre._connect, PREPROCESS_ROOT_TABLES, roots[1]),
            "deterministic": _root_counts(deterministic._connect, ("files", "facts"), roots[1]),
            "code_index": _root_counts(code_index._connect, ("files", "symbols"), roots[1]),
        }
        assert rag.search(
            "removedprojectmarker", workspace=rag.workspace_id(str(roots[0])), lexical_only=True, use_reranker=False,
        )["results"]
        assert rag.search(
            "preservedprojectmarker", workspace=rag.workspace_id(str(roots[1])), lexical_only=True, use_reranker=False,
        )["results"]

        result = pre.unregister(str(roots[0]), purge_data=True)
        assert result["success"] and result["purged"] is True
        assert all(value == 0 for value in _root_counts(pre._connect, PREPROCESS_ROOT_TABLES, roots[0]).values())
        assert all(value == 0 for value in _root_counts(deterministic._connect, ("files", "facts"), roots[0]).values())
        assert all(value == 0 for value in _root_counts(code_index._connect, ("files", "symbols"), roots[0]).values())
        assert _root_counts(pre._connect, PREPROCESS_ROOT_TABLES, roots[1]) == before_keep["preprocess"]
        assert _root_counts(deterministic._connect, ("files", "facts"), roots[1]) == before_keep["deterministic"]
        assert _root_counts(code_index._connect, ("files", "symbols"), roots[1]) == before_keep["code_index"]
        assert not rag.search(
            "removedprojectmarker", workspace=rag.workspace_id(str(roots[0])), lexical_only=True, use_reranker=False,
        )["results"]
        assert rag.search(
            "preservedprojectmarker", workspace=rag.workspace_id(str(roots[1])), lexical_only=True, use_reranker=False,
        )["results"]
    finally:
        pre.close()
        deterministic.close()
