from __future__ import annotations

import os
from contextlib import closing
from pathlib import Path

from local_ai_hub.rag import RAGStore


class _Services:
    def embed(self, texts, **_kwargs):
        return {
            "success": True,
            "embedding_space_id": "root-freshness-test-v1",
            "model": "test-embedding-model", "backend": "test-backend", "device": "cpu",
            "embeddings": [[1.0, 0.0] for _ in texts],
        }


def _store(tmp_path: Path) -> RAGStore:
    return RAGStore(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "models": {"embedding": "test-embedding-model"},
            "rag": {"extensions": [".py"], "chunk_chars": 4096, "chunk_overlap_chars": 0},
            "features": {"reranker": False},
        },
        _Services(),
    )


def _indexed_text(store: RAGStore, workspace: str, path: str) -> str:
    with closing(store._connect()) as con:
        rows = con.execute(
            "SELECT text FROM chunks WHERE workspace=? AND path=?",
            (workspace, path),
        ).fetchall()
    return " ".join(str(row[0]) for row in rows)


def test_prune_preserves_paths_retained_after_inventory_snapshot(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    source = root / "retained.py"
    source.write_text("retained_marker = 1\n", encoding="utf-8")
    store = _store(tmp_path)
    workspace = store.workspace_id(str(root))
    assert store.index(str(root), workspace=workspace)["success"] is True
    observed = []

    def still_excluded(path: str, absent: bool) -> bool:
        observed.append((path, absent))
        return False

    assert store.prune_missing(str(root), workspace, [], inventory_path_excluded=still_excluded) == 0
    assert observed == [("retained.py", False)]
    assert "retained_marker" in _indexed_text(store, workspace, "retained.py")
    source.unlink()
    checks = []

    def republished_reference(path: str, absent: bool) -> bool:
        checks.append((path, absent))
        return len(checks) == 1

    assert store.prune_missing(str(root), workspace, [], inventory_path_excluded=republished_reference) == 0
    assert checks == [("retained.py", True), ("retained.py", True)]
    assert "retained_marker" in _indexed_text(store, workspace, "retained.py")
    assert store.prune_missing(str(root), workspace, [], inventory_path_excluded=lambda _path, absent: absent) == 1
    assert not _indexed_text(store, workspace, "retained.py")


def test_same_named_files_remain_root_scoped_after_same_stat_edit_and_restart(tmp_path: Path) -> None:
    first_root = tmp_path / "project-alpha"
    second_root = tmp_path / "project-bravo"
    first_root.mkdir()
    second_root.mkdir()
    first_path = first_root / "same.py"
    second_path = second_root / "same.py"
    first_path.write_text("alpha_marker = 'alpha'  # unique A\n", encoding="utf-8")
    second_path.write_text("bravo_marker = 'bravo'  # unique B\n", encoding="utf-8")

    store = _store(tmp_path)
    first_workspace = store.workspace_id(str(first_root))
    second_workspace = store.workspace_id(str(second_root))
    assert first_workspace != second_workspace
    assert store.index(str(first_root), workspace=first_workspace)["success"] is True
    assert store.index(str(second_root), workspace=second_workspace)["success"] is True

    assert "alpha_marker" in _indexed_text(store, first_workspace, "same.py")
    assert "bravo_marker" not in _indexed_text(store, first_workspace, "same.py")
    assert "bravo_marker" in _indexed_text(store, second_workspace, "same.py")
    assert "alpha_marker" not in _indexed_text(store, second_workspace, "same.py")

    original_stat = first_path.stat()
    first_path.write_text("gamma_marker = 'gamma'  # unique A\n", encoding="utf-8")
    os.utime(first_path, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
    assert first_path.stat().st_size == original_stat.st_size
    assert first_path.stat().st_mtime_ns == original_stat.st_mtime_ns

    # New store instance retains the SQLite workspace index while rebuilding the edited snapshot.
    restarted_store = _store(tmp_path)
    updated = restarted_store.index(str(first_root), workspace=first_workspace)
    assert updated["success"] is True
    assert updated["changed_files"] == 1
    assert restarted_store.index(str(second_root), workspace=second_workspace)["success"] is True

    first_search = restarted_store.search("gamma_marker", top_k=5, workspace=first_workspace)
    second_search = restarted_store.search("bravo_marker", top_k=5, workspace=second_workspace)
    assert first_search["success"] is True and first_search["results"]
    assert second_search["success"] is True and second_search["results"]
    assert "gamma_marker" in _indexed_text(restarted_store, first_workspace, "same.py")
    assert "alpha_marker" not in _indexed_text(restarted_store, first_workspace, "same.py")
    assert "bravo_marker" in _indexed_text(restarted_store, second_workspace, "same.py")
    assert "gamma_marker" not in _indexed_text(restarted_store, second_workspace, "same.py")
