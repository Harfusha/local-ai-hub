from contextlib import closing
import hashlib
from pathlib import Path
import threading
from types import SimpleNamespace

from local_ai_hub.code_index import CodeIndex
from local_ai_hub.mcp_response_budget import _code_index_prefix_fitting
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def test_rebuild_reports_existing_queue_after_concurrent_claim(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {"enabled": False}}
    prep = ProjectPreprocessor(config, services=None, rag=None, scheduler=SimpleNamespace(),
                               runtime=None, repo_tools=RepositoryTools(config), code_index=None)
    prep._init_db()
    with closing(prep._connect()) as con, con:
        con.execute(
            "INSERT INTO projects(root,workspace,status,phase,last_error,registered_at,updated_at) "
            "VALUES(?,?,'complete','complete','code_index_evicted',0,0)", (str(root), "workspace"),
        )
    write_retry = prep._write_retry
    def claim_before_write(operation, **kwargs):
        with closing(prep._connect()) as con, con:
            con.execute("UPDATE projects SET status='queued',phase='code_index' WHERE root=?", (str(root),))
        return write_retry(operation, **kwargs)
    monkeypatch.setattr(prep, "_write_retry", claim_before_write)
    try:
        assert prep.request_code_index_rebuild(str(root)) == {"evicted": True, "queued": True, "available": True}
    finally:
        prep.close()


def test_lru_eviction_is_reported_and_rebuilt_on_symbol_demand(tmp_path: Path, monkeypatch):
    current_root = tmp_path / "current"
    evicted_root = tmp_path / "evicted"
    current_root.mkdir()
    evicted_root.mkdir()
    (evicted_root / "module.py").write_text("def old_symbol(): return 1\n", encoding="utf-8")
    index = CodeIndex(
        {
            "server": {"state_dir": str(tmp_path / "index-state")},
            "code_index": {"max_index_bytes": 4096},
        },
        RepositoryTools({}),
    )
    with closing(index._connect()) as con, con:
        con.execute(
            "INSERT INTO files(root,path,content_hash,analyzer_version,language,updated_at,mtime_ns,size_bytes) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (str(evicted_root), "module.py", "hash", "test-analyzer", "python", 1.0, 0, 28),
        )
        con.execute(
            "INSERT INTO symbols(root,path,name,kind,line,end_line,container,name_path,signature,access,docstring) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (str(evicted_root), "module.py", "old_symbol", "function", 1, 1, "", "old_symbol", "", "public", ""),
        )

    prep_cfg = {
        "server": {"state_dir": str(tmp_path / "preprocess-state")},
        "preprocessing": {
            "enabled": False,
            "startup_delay_seconds": 0,
            "poll_seconds": 0.2,
            "fs_watcher_enabled": False,
            "exclusive": {"max_projects": 1},
        },
    }
    prep = ProjectPreprocessor(
        prep_cfg, services=None, rag=None,
        scheduler=SimpleNamespace(
            background_allowed=lambda: True,
            foreground_busy=lambda: False,
            note_background_yield=lambda: None,
        ),
        runtime=None,
        repo_tools=RepositoryTools(prep_cfg), code_index=index,
    )
    prep._init_db()
    prep._rebalance_processing_slots = lambda _con, preferred_root=None: None
    with closing(prep._connect()) as con, con:
        con.execute(
            "INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at) "
            "VALUES(?,?,'complete','complete',0,0)",
            (str(evicted_root), "workspace"),
        )
        source = evicted_root / "module.py"
        content_hash = hashlib.sha256(source.read_bytes()).hexdigest()
        con.execute(
            "INSERT INTO file_refs(root,path,content_hash,size,needs_hash,generation,updated_at) "
            "VALUES(?,?,?, ?,0,1,1.0)",
            (str(evicted_root), "module.py", content_hash, source.stat().st_size),
        )

    index.set_active_roots_provider(lambda: (str(current_root),))
    index.set_eviction_callback(prep.note_code_index_evictions)
    index.set_evicted_root_request_callback(prep.request_code_index_rebuild)
    eviction = index._reconcile_post_write_budget([])
    index._notify_code_index_evictions(eviction)

    assert (str(evicted_root), "module.py") in eviction["evicted_paths"]
    with closing(index._connect()) as con:
        assert con.execute("SELECT COUNT(*) FROM files WHERE root=?", (str(evicted_root),)).fetchone()[0] == 0
    with closing(prep._connect()) as con:
        state = con.execute(
            "SELECT status,phase,last_error FROM projects WHERE root=?", (str(evicted_root),),
        ).fetchone()
    assert tuple(state) == ("complete", "complete", "code_index_evicted")

    # Pausing a project must prevent requeue without hiding its missing index.
    with closing(prep._connect()) as con, con:
        con.execute("UPDATE projects SET paused=1 WHERE root=?", (str(evicted_root),))
    paused = index.indexed_skeleton(str(evicted_root), "module.py")
    assert paused["coverage"] == {
        "complete": False, "scope": "persisted_index",
        "reason": "lru_eviction", "reindex_queued": False,
    }
    with closing(prep._connect()) as con, con:
        con.execute("UPDATE projects SET paused=0 WHERE root=?", (str(evicted_root),))

    skeleton = index.indexed_skeleton(str(evicted_root), "module.py")
    assert skeleton["success"] is False
    assert skeleton["coverage"] == {
        "complete": False,
        "scope": "persisted_index",
        "reason": "lru_eviction",
        "reindex_queued": True,
    }
    with closing(prep._connect()) as con:
        state = con.execute(
            "SELECT status,phase,last_error FROM projects WHERE root=?", (str(evicted_root),),
        ).fetchone()
    assert tuple(state) == ("queued", "code_index", "code_index_evicted")

    result = index.find_symbol(str(evicted_root), "old_symbol")
    assert result["success"] is True and result["symbols"] == []
    assert result["coverage"] == {
        "complete": False,
        "scope": "persisted_index",
        "reason": "lru_eviction",
        "reindex_queued": True,
    }
    with closing(prep._connect()) as con:
        state = con.execute(
            "SELECT status,phase,last_error FROM projects WHERE root=?", (str(evicted_root),),
        ).fetchone()
    assert tuple(state) == ("queued", "code_index", "code_index_evicted")

    with closing(prep._connect()) as con:
        project = con.execute("SELECT * FROM projects WHERE root=?", (str(evicted_root),)).fetchone()
    assert project is not None
    # The first budget forced eviction; restore capacity before the worker pass.
    index.max_index_bytes = 1024 * 1024
    step_finished = threading.Event()
    step_code_index = prep._step_code_index

    def step_from_worker(row):
        progressed = step_code_index(row)
        step_finished.set()
        prep._stop.set()
        return progressed

    prep._step_code_index = step_from_worker
    monkeypatch.setattr("local_ai_hub.preprocess.set_current_thread_priority", lambda *_args: None)
    prep.enabled = True
    assert prep.ensure_running() is True
    try:
        assert step_finished.wait(timeout=3)
    finally:
        prep.close()
    assert prep._cpu_thread is not None and not prep._cpu_thread.is_alive()
    rebuilt = index.find_symbol(str(evicted_root), "old_symbol")
    assert rebuilt["success"] is True and rebuilt["returned_count"] == 1
    assert rebuilt["symbols"][0]["path"] == "module.py"

    prep.close()
    index.close()


def test_code_index_mcp_compaction_preserves_eviction_coverage():
    coverage = {
        "complete": False,
        "scope": "persisted_index",
        "reason": "lru_eviction",
        "reindex_queued": True,
    }
    raw = {
        "success": True,
        "root": "C:/repo",
        "query": "missing_symbol",
        "symbols": [],
        "coverage": coverage,
        "verbose_detail": "x" * 12000,
    }
    base = {
        **raw,
        "response_budget": {"requested_tokens": 512, "returned_tokens": 0},
    }

    result = _code_index_prefix_fitting(
        base, raw, [], 512, wire_budget=False,
        identity={"root": "C:/repo", "query": "missing_symbol"},
    )

    assert result is not None
    assert result["coverage"] == coverage
    assert "verbose_detail" not in result


def test_declaration_and_inspection_keep_partial_coverage(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    index = CodeIndex(
        {"server": {"state_dir": str(tmp_path / "state")}},
        RepositoryTools({}),
    )
    (root / "module.py").write_text("def visible_symbol(): return 1\n", encoding="utf-8")
    assert index.update_file(str(root), "module.py")["success"] is True
    index.set_evicted_root_request_callback(
        lambda _root: {"evicted": True, "queued": True}
    )

    declaration = index.find_declaration(str(root), "visible_symbol")
    inspected = index.inspect_symbol(str(root), "visible_symbol")
    missing = index.inspect_symbol(str(root), "evicted_symbol")

    assert declaration["success"] is True
    assert inspected["success"] is True
    assert missing["success"] is False
    for result in (declaration, inspected, missing):
        assert result["coverage"] == {
            "complete": False,
            "scope": "persisted_index",
            "reason": "lru_eviction",
            "reindex_queued": True,
        }
    index.close()


def test_persisted_symbol_and_graph_queries_report_evicted_coverage(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "module.py").write_text(
        "def target(): return 1\ndef caller(): return target()\n",
        encoding="utf-8",
    )
    index = CodeIndex(
        {"server": {"state_dir": str(tmp_path / "state")}},
        RepositoryTools({}),
    )
    assert index.update_files_batch(str(root), ["module.py"])["success"] is True
    index.set_evicted_root_request_callback(
        lambda _root: {"evicted": True, "queued": True}
    )

    results = [
        index.query(str(root), "target"),
        index.indexed_skeleton(str(root), "module.py"),
        index.find_implementations(str(root), "target"),
        index.find_referencing_symbols(str(root), "target"),
        index.get_symbols_overview(str(root), "module.py"),
        index.find_callers(str(root), "target"),
        index.find_callees(str(root), "caller"),
        index.find_dead_code(str(root)),
        index.python_module_import_graph(str(root)),
    ]

    assert all(result.get("coverage", {}).get("reason") == "lru_eviction" for result in results)
    assert all(result["coverage"]["reindex_queued"] is True for result in results)
    index.close()
