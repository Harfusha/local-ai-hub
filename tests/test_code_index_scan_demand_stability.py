from contextlib import closing
from types import SimpleNamespace
import sqlite3
import threading

import pytest

from local_ai_hub import code_index_demand, preprocess_code_index
from local_ai_hub.preprocess import ProjectPreprocessor, _ensure_file_refs_revision_tracking


@pytest.mark.parametrize("tracking", [True, False])
def test_changing_demand_does_not_restart_scan(tmp_path, monkeypatch, tracking):
    root = str(tmp_path / "repo")
    (tmp_path / "repo").mkdir()
    database = tmp_path / "index.sqlite"
    paths = [f"pkg/p{i}.py" for i in range(8)]
    with closing(sqlite3.connect(database)) as con:
        con.execute("CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,size INTEGER,"
                    "mtime_ns INTEGER,needs_hash INTEGER, PRIMARY KEY(root,path))")
        if tracking:
            _ensure_file_refs_revision_tracking(con, allow_create=True)
        con.executemany("INSERT INTO file_refs VALUES(?,?,?,?,?,0)",
                        [(root, path, f"hash-{i}", 32, 1) for i, path in enumerate(paths)])
        con.commit()

    def connect():
        con = sqlite3.connect(database)
        con.row_factory = sqlite3.Row
        return con

    demand = [paths[5]]
    pages = []
    index = SimpleNamespace(
        prune=lambda *_: {"success": True},
        files_needing_reindex=lambda _root, refs: pages.append(tuple(refs)) or [],
    )
    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre._db_lock = threading.RLock()
    pre._stats_lock = threading.RLock()
    pre._stats = {"code_index_files": 0}
    pre._connect = connect
    pre._code_index_allowed_cache_lock = threading.Lock()
    pre._code_index_allowed_cache = {}
    pre._code_index_demand_cache = {}
    pre._code_index_scan_cursors = {}
    pre._missing_refs_checked_generations = {(root, 1, 0)}
    pre._prune_missing_file_refs = lambda *_: 0
    pre._project_settings = lambda *_: None
    pre._project_path_allowed = lambda *_args, **_kwargs: True
    pre._proactive_git_seeds = lambda *_: []
    pre._set_project = lambda *_args, **_kwargs: None
    pre._record_progress = lambda *_: None
    pre.cfg = {"code_index_files_per_step": 8}
    pre.repo_tools = SimpleNamespace(ignore_dirs=set())
    pre.code_index = index
    pre.services = SimpleNamespace(evidence_store=SimpleNamespace(
        recent_paths=lambda *_args, **_kwargs: [{"path": path} for path in demand]))
    monkeypatch.setattr(preprocess_code_index, "_CODE_INDEX_SCAN_PAGE_SIZE", 2)
    monkeypatch.setattr(code_index_demand, "one_hop_related_files", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(code_index_demand, "two_hop_related_files", lambda *_args, **_kwargs: [])
    row = {"root": root, "generation": 1}
    assert pre._step_code_index(row)
    first = pre._code_index_scan_cursors[root][1]
    demand[:] = [paths[4]]
    assert pre._step_code_index(row)
    assert pre._code_index_scan_cursors[root][1] == first
    if tracking:
        assert pre._code_index_scan_cursors[root][1] is first
    assert pages == [first[:2], first[2:4]]
    demand[:] = [paths[3]]
    assert pre._step_code_index(row)
    assert pages[-1] == first[4:6]
    assert len({path for page in pages for path, _ in page}) == 6

    # A content change must invalidate the frozen plan even without a revision table.
    with closing(sqlite3.connect(database)) as con:
        con.execute("UPDATE file_refs SET content_hash='changed' WHERE root=? AND path=?",
                    (root, paths[0]))
        con.commit()
    assert pre._step_code_index(row)
    new_plan = pre._code_index_scan_cursors[root][1]
    assert ("pkg/p0.py", "changed") in new_plan
    assert new_plan is not first
