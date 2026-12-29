"""Silent SQLite row loss across a cold preprocessing restart."""

import sqlite3
from contextlib import closing, contextmanager
from unittest.mock import MagicMock

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.rag import RAGStore
from local_ai_hub.repo_tools import RepositoryTools


class _Embedding:
    identity = {"model": "fixture", "backend": "fixture", "device": "cpu", "model_digest": "a" * 64}

    def embed(self, texts, **kwargs):
        return {
            **self.identity, "success": True, "embedding_space_id": "fixture-space",
            "embeddings": [[1.0, 0.0] for _ in texts],
        }


@contextmanager
def _session(config):
    rag = RAGStore(config, services=_Embedding())
    prep = ProjectPreprocessor(
        config, services=MagicMock(), rag=rag, scheduler=MagicMock(),
        runtime=MagicMock(), repo_tools=RepositoryTools(config),
    )
    prep.enabled = True
    prep._yield = lambda: False
    try:
        yield prep, rag
    finally:
        prep.close()


def _reach_idle(prep, root):
    row = dict(prep._project_row(root))
    for _ in range(8):
        assert prep._step_rag(row)
        if root in prep._rag_inventory_digests:
            return row["workspace"]
    raise AssertionError("inventory did not converge")


@pytest.mark.parametrize("partial", [False, True], ids=["all", "partial"])
def test_cold_restart_repairs_chunk_loss_without_generation_bump(tmp_path, monkeypatch, partial):
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.current_embedding_retrieval_route",
        lambda config, *, operation, language=None, **kwargs: {
            **_Embedding.identity, "operation": operation, "language": language,
        },
    )
    config = {
        "server": {"state_dir": str(tmp_path / "state")},
        "models": {"embedding": "fixture", "embedding_dimension": 2},
        "rag": {"extensions": [".py"], "dedup_near_duplicates": False, "chunk_chars": 512, "chunk_overlap_chars": 0},
        "preprocessing": {"enabled": False},
    }
    project = tmp_path / "repo"
    project.mkdir()
    root = str(project)
    source = project / "invoice.py"
    body = "".join(f"def entry_{i}(): return {i}\n" for i in range(120))
    source.write_text("def invoiceledger(): return 42\n" + body, encoding="utf-8")
    before = source.stat()
    with _session(config) as (prep, rag):
        assert prep.register(root)["success"]
        assert prep._step_inventory(dict(prep._project_row(root)))
        for _ in range(2):
            assert prep._step_hash(dict(prep._project_row(root)))
        workspace = _reach_idle(prep, root)
        assert rag.indexed_paths(workspace=workspace, paths=[source.name]) == {source.name}
        generation = rag.workspace_stats([workspace])[workspace]["index_generation"]
        database = rag.db_path

    # Simulate lost chunk rows outside the writer. Leave file_refs, source,
    # files.chunk_count and the last published generation untouched.
    with closing(sqlite3.connect(database)) as con, con:
        params = (workspace, source.name)
        predicate = "workspace=? AND path=?"
        count = con.execute(f"SELECT count(*) FROM chunks WHERE {predicate}", params).fetchone()[0]
        assert count > 1
        if partial:
            predicate += " AND text LIKE '%invoiceledger%'"
        deleted = con.execute(f"DELETE FROM chunks WHERE {predicate}", params)
        assert deleted.rowcount == (1 if partial else count)

    with _session(config) as (prep, rag):
        assert rag.workspace_stats([workspace])[workspace]["index_generation"] == generation
        assert not rag.indexed_paths(workspace=workspace, paths=[source.name])
        assert _reach_idle(prep, root) == workspace
        assert rag.indexed_paths(workspace=workspace, paths=[source.name]) == {source.name}
        assert rag.workspace_stats([workspace])[workspace]["index_generation"] > generation
        result = rag.search("invoiceledger", workspace=workspace, lexical_only=True, use_reranker=False)
        assert result["success"] and [r["path"] for r in result["results"]] == [source.name]
        after = source.stat()
        assert (after.st_mtime_ns, after.st_size) == (before.st_mtime_ns, before.st_size)
