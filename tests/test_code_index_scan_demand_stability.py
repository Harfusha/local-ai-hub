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

    # A changed completed file must be revisited; additions join the tail,
    # deletions disappear, and only unchanged deferred paths survive.
    state = pre._code_index_scan_cursors[root]
    pre._code_index_scan_cursors[root] = (
        state[0], state[1], state[2], (paths[0], paths[1], paths[2]), state[4], state[5])
    with closing(sqlite3.connect(database)) as con:
        con.execute("UPDATE file_refs SET content_hash='changed' WHERE root=? AND path=?",
                    (root, paths[0]))
        con.execute("DELETE FROM file_refs WHERE root=? AND path=?", (root, paths[1]))
        con.execute("INSERT INTO file_refs VALUES(?,?,?,?,?,0)", (root, "pkg/new.py", "new", 32, 1))
        con.commit()
    assert pre._step_code_index(row)
    state = pre._code_index_scan_cursors[root]
    assert state[2] == 6  # Four stable completed files, then two remaining files.
    assert state[3] == (paths[2],)
    assert paths[1] not in dict(state[1])
    assert set(state[1][-2:]) == {(paths[0], "changed"), ("pkg/new.py", "new")}
    assert pre._step_code_index(row)
    assert pages[-1] == state[1][-2:]
    assert pre._code_index_scan_cursors[root][2:4] == (0, ())


@pytest.mark.parametrize("change", ["deleted", "unchanged", "inaccessible"])
def test_zero_progress_reconciles_only_stale_inventory(tmp_path, monkeypatch, change):
    repo = tmp_path / "repo"
    repo.mkdir()
    source = repo / "source.py"
    source.write_text("value = 1\n", encoding="utf-8")
    stat = source.stat()
    root = str(repo)
    database = tmp_path / "index.sqlite"
    with closing(sqlite3.connect(database)) as con:
        con.execute("CREATE TABLE file_refs(root TEXT,path TEXT,content_hash TEXT,size INTEGER,"
                    "mtime_ns INTEGER,needs_hash INTEGER, PRIMARY KEY(root,path))")
        _ensure_file_refs_revision_tracking(con, allow_create=True)
        con.execute("INSERT INTO file_refs VALUES(?,?,?,?,?,0)",
                    (root, "source.py", "hash", stat.st_size, stat.st_mtime_ns))
        con.commit()

    def connect():
        con = sqlite3.connect(database)
        con.row_factory = sqlite3.Row
        return con

    def update_batch(_root, _refs):
        # Inventory was valid when the step began. Source disappears during indexing.
        if change == "deleted":
            source.unlink()
        elif change == "inaccessible":
            original_stat = type(source).stat

            def denied(path, *args, **kwargs):
                if path == source:
                    raise PermissionError("temporary read failure")
                return original_stat(path, *args, **kwargs)

            monkeypatch.setattr(type(source), "stat", denied)
        return {"success": True, "files_processed": 0, "cached": 0}

    updates = []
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
    pre._set_project = lambda _root, **values: updates.append(values)
    pre._record_progress = lambda *_: None
    pre.cfg = {"code_index_files_per_step": 8}
    pre.repo_tools = SimpleNamespace(ignore_dirs=set())
    pre.code_index = SimpleNamespace(
        prune=lambda *_: {"success": True},
        files_needing_reindex=lambda _root, refs: list(refs),
        update_files_batch=update_batch,
    )
    pre.services = SimpleNamespace(evidence_store=SimpleNamespace(recent_paths=lambda *_a, **_kw: []))
    monkeypatch.setattr(code_index_demand, "one_hop_related_files", lambda *_a, **_kw: [])
    monkeypatch.setattr(code_index_demand, "two_hop_related_files", lambda *_a, **_kw: [])

    assert pre._step_code_index({"root": root, "generation": 1})
    assert updates
    if change == "deleted":
        assert updates[-1]["phase"] == "inventory"
        assert updates[-1]["retry_after"] == 0
    else:
        assert updates[-1]["phase"] == "code_index"
        assert updates[-1]["last_error"] == "code_index_batch_made_no_progress"
