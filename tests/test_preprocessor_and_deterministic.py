from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest

from local_ai_hub.code_index import CodeIndex
from local_ai_hub.config import load_config
from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def _cfg(tmp_path: Path):
    p = tmp_path / "config.toml"
    p.write_text(
        f'''[local_ai_hub]\nconfig_schema_version=1\n\n[server]\nstate_dir="{(tmp_path / "state").as_posix()}"\n[hardware]\nprofile="cpu"\n[preprocessing]\nenabled=false\nfs_watcher_enabled=false\n''',
        encoding="utf-8",
    )
    return load_config(str(p))


def test_deterministic_batch_replaces_legacy_fts_rows_through_path_index(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    root = tmp_path / "repo"
    root.mkdir()
    target = root / "target.py"
    target.write_text("def current_symbol():\n    return 'fresh'\n", encoding="utf-8")

    seed = DeterministicEngine(cfg, RepositoryTools(cfg))
    database = seed.db_path
    seed.close()
    with closing(sqlite3.connect(database)) as con, con:
        con.execute("DROP TABLE IF EXISTS fact_fts_path_rows")
        con.execute("DROP TABLE IF EXISTS fact_fts_path_rows_state")
        con.execute(
            "INSERT INTO files(root,path,content_hash,language,is_test,updated_at) VALUES(?,?,?,?,?,?)",
            (str(root), "target.py", "old-hash", "python", 0, time.time()),
        )
        con.execute(
            "INSERT INTO fact_fts(root,path,kind,name,value) VALUES(?,?,?,?,?)",
            (str(root), "target.py", "function", "old_symbol", "legacy-token"),
        )

    engine = DeterministicEngine(cfg, RepositoryTools(cfg))
    statements = []
    connect = engine._connect

    def traced_connect(*args, **kwargs):
        con = connect(*args, **kwargs)
        con.set_trace_callback(statements.append)
        return con

    monkeypatch.setattr(engine, "_connect", traced_connect)
    try:
        result = engine.update_files_batch(str(root), [("target.py", hashlib.sha256(target.read_bytes()).hexdigest())])
        assert result["updated"] == 1
        assert any("FACT_FTS_PATH_ROWS" in sql.upper() for sql in statements)
        assert not any(
            "DELETE FROM FACT_FTS WHERE ROOT" in sql.upper()
            for sql in statements
        )
        with closing(connect()) as con:
            lookup_plan = con.execute(
                "EXPLAIN QUERY PLAN SELECT fts_rowid FROM fact_fts_path_rows WHERE root=? AND path=?",
                (str(root), "target.py"),
            ).fetchall()
            assert con.execute(
                "SELECT COUNT(*) FROM fact_fts WHERE root=? AND path=? AND value='legacy-token'",
                (str(root), "target.py"),
            ).fetchone()[0] == 0
            indexed = con.execute(
                "SELECT fts_rowid FROM fact_fts_path_rows WHERE root=? AND path=?",
                (str(root), "target.py"),
            ).fetchall()
            actual = con.execute(
                "SELECT rowid FROM fact_fts WHERE root=? AND path=?",
                (str(root), "target.py"),
            ).fetchall()
        assert {int(row[0]) for row in indexed} == {int(row[0]) for row in actual}
        assert any("idx_fact_fts_path_rows_root_path" in str(row[-1]) for row in lookup_plan)
    finally:
        engine.close()


class _Rag:
    index_reset = False

    @staticmethod
    def workspace_id(root):
        return "workspace"


class _EmptyIndexRag:
    index_reset = False

    def index_paths_step(self, *args, **kwargs):
        return {"success": True, "processed_paths": []}

    def remove_paths(self, *args, **kwargs):
        return 0

    def prune_missing(self, *args, **kwargs):
        return 0


class _Noop:
    def __getattr__(self, name):
        return lambda *a, **k: None


class _RecordingCodeIndex:
    def __init__(self):
        self.pending = []

    def prune(self, root, paths):
        return {"success": True}

    def _connect(self):
        return sqlite3.connect(":memory:")

    def files_needing_reindex(self, root, refs):
        indexed = {path for path, _digest in self.pending}
        return [(path, digest) for path, digest in refs if path not in indexed]

    def update_files_batch(self, root, pending):
        self.pending.extend(pending)
        return {"files_processed": len(pending), "cached": 0}


class _IdleScheduler:
    def background_allowed(self):
        return True

    def foreground_busy(self):
        return False


def test_status_aggregate_uses_covering_index_with_exact_counts(tmp_path):
    cfg = _cfg(tmp_path)
    pre = ProjectPreprocessor(cfg, _Noop(), _Rag(), _IdleScheduler(), _Noop(), RepositoryTools(cfg))
    try:
        with closing(pre._connect()) as con:
            con.executemany(
                "INSERT INTO file_refs(root,path,content_hash,size,needs_hash,rag_hash,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                [("repo", "a", "hash-a", 1, 0, "hash-a", 1, "card", 1),
                 ("repo", "b", "hash-b", 1, 1, None, 1, None, 1),
                 ("repo", "c", "", 1, 0, "", 1, "card", 1)],
            )
            con.commit()
            query = """SELECT root,COUNT(*),
                SUM(CASE WHEN card_key IS NOT NULL THEN 1 ELSE 0 END),
                SUM(CASE WHEN needs_hash=0 AND content_hash<>'' THEN 1 ELSE 0 END),
                SUM(CASE WHEN COALESCE(rag_hash,'')=content_hash AND content_hash<>'' THEN 1 ELSE 0 END)
                FROM file_refs WHERE root IN (?) GROUP BY root"""
            assert tuple(con.execute(query, ("repo",)).fetchone()) == ("repo", 3, 2, 1, 1)
            plan = con.execute("EXPLAIN QUERY PLAN " + query, ("repo",)).fetchall()
            assert any("COVERING INDEX idx_file_refs_status" in str(row[3]) for row in plan)
    finally:
        pre.close()


class _FailingExternalTools:
    def index(self, backend, root):
        raise RuntimeError(f"{backend} unavailable")


class _MalformedExternalTools:
    def index(self, backend, root):
        return None


class _StaleProjectExternalTools:
    def __init__(self):
        self.calls = 0

    def index(self, backend, root):
        self.calls += 1
        return {
            "success": False,
            "error": "Project configuration auto-generation failed: no associated project configuration",
        }


class _TimedOutExternalTools:
    def __init__(self):
        self.calls = 0

    def index(self, backend, root):
        self.calls += 1
        return {"success": False, "error": f"{backend} indexing exceeded 30s"}


class _AvailableTimedOutExternalTools(_TimedOutExternalTools):
    def backend_available(self, backend):
        return True


class _SuccessfulExternalTools:
    def __init__(self):
        self.calls = 0

    def index(self, backend, root):
        self.calls += 1
        return {"success": True}

    def backend_available(self, backend):
        return True


class _ObservingExternalTools(_SuccessfulExternalTools):
    def __init__(self):
        super().__init__()
        self.pre = None
        self.state_during_index = None

    def index(self, backend, root):
        self.calls += 1
        with closing(self.pre._connect()) as con:
            self.state_during_index = con.execute(
                "SELECT status,error FROM external_index_state WHERE root=? AND backend=?",
                (root, backend),
            ).fetchone()
        return {"success": True}


def test_cached_external_unavailability_is_retried_when_backend_is_available(tmp_path: Path):
    cfg = _cfg(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    tools = RepositoryTools(cfg)
    external = _SuccessfulExternalTools()
    pre = ProjectPreprocessor(
        cfg,
        _Noop(),
        _Rag(),
        _IdleScheduler(),
        _Noop(),
        tools,
        external_tools=external,
    )
    try:
        revision = pre._external_revision(str(repo))
        with closing(pre._connect()) as con:
            con.execute(
                "INSERT INTO external_index_state(root,backend,revision_hash,status,updated_at,error) VALUES(?,?,?,?,?,?)",
                (str(repo), "serena", revision, "unavailable", 0.0, "Serena indexing exceeded 120s"),
            )
            con.commit()
        row = {"root": str(repo), "workspace": "test", "generation": 0}

        assert pre._step_external_index(row, "serena", "lexical") is True
        assert pre._step_external_index(row, "serena", "lexical") is True
        assert external.calls == 1
        with closing(pre._connect()) as con:
            state = con.execute(
                "SELECT status FROM external_index_state WHERE root=? AND backend=?",
                (str(repo), "serena"),
            ).fetchone()
        assert state[0] == "ready"
    finally:
        pre.close()


def test_startup_requeues_complete_project_with_available_external_backend(tmp_path: Path):
    cfg = _cfg(tmp_path)
    cfg["preprocessing"]["reject_temp_projects"] = False
    repo = tmp_path / "repo"
    repo.mkdir()
    tools = RepositoryTools(cfg)
    external = _SuccessfulExternalTools()
    now = time.time()
    pre = ProjectPreprocessor(cfg, _Noop(), _Rag(), _IdleScheduler(), _Noop(), tools, external_tools=external)
    try:
        with closing(pre._connect()) as con:
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at,next_check_at,retry_after,paused,last_requested_at,registration_source) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (str(repo), "test", "complete", "complete", now, now, now + 1000, 0, 0, now, "test"),
            )
            con.execute(
                "INSERT INTO external_index_state(root,backend,revision_hash,status,updated_at,error) VALUES(?,?,?,?,?,?)",
                (str(repo), "serena", "same", "unavailable", now, "Serena indexing exceeded 120s"),
            )
            con.commit()
    finally:
        pre.close()

    reopened = ProjectPreprocessor(cfg, _Noop(), _Rag(), _IdleScheduler(), _Noop(), tools, external_tools=external)
    try:
        with closing(reopened._connect()) as con:
            state = con.execute(
                "SELECT status,phase,inventory_request_generation,inventory_completed_generation,force_refresh "
                "FROM projects WHERE root=?", (str(repo),),
            ).fetchone()
        # Startup must revalidate project policy before any optional backend.
        assert tuple(state) == ("queued", "inventory", 1, 0, 0)
        assert external.calls == 0
    finally:
        reopened.close()


def test_available_external_backend_queues_only_completed_projects_in_runnable_phase(tmp_path):
    cfg = _cfg(tmp_path)
    external = _SuccessfulExternalTools()
    prep = ProjectPreprocessor(cfg, _Noop(), _Rag(), _IdleScheduler(), _Noop(), RepositoryTools(cfg),
                               external_tools=external)
    try:
        cases = [
            ("ready", "complete", 0, "serena"),
            ("paused", "complete", 1, "serena"),
            ("missing", "waiting", 0, "serena"),
            ("unsupported", "complete", 0, "unknown"),
        ]
        with closing(prep._connect()) as con:
            for name, status, paused, backend in cases:
                con.execute(
                    "INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at,paused) "
                    "VALUES(?,?,?,'complete',1,1,?)", (name, name, status, paused),
                )
                con.execute(
                    "INSERT INTO external_index_state(root,backend,revision_hash,status,updated_at) "
                    "VALUES(?,?,'same','unavailable',1)", (name, backend),
                )
            con.commit()
        prep._requeue_available_external_indexes()
        with closing(prep._connect()) as con:
            rows = {r[0]: tuple(r[1:]) for r in con.execute("SELECT root,status,phase FROM projects")}
        assert rows["ready"] == ("waiting", "serena_optional")
        assert rows["ready"][1] in prep.PHASES
        for name, status, _, _ in cases[1:]:
            assert rows[name] == (status, "complete")
    finally:
        prep.close()


def test_worktree_discovery_does_not_recurse_from_linked_worktree(tmp_path: Path, monkeypatch):
    root = tmp_path / "worktree"
    root.mkdir()
    (root / ".git").write_text("gitdir: C:/repo/.git/worktrees/sample\n", encoding="utf-8")
    prep = ProjectPreprocessor(
        _cfg(tmp_path),
        services=_Noop(),
        rag=_Rag(),
        scheduler=_IdleScheduler(),
        runtime=_Noop(),
        repo_tools=RepositoryTools(_cfg(tmp_path)),
    )
    try:
        monkeypatch.setattr(prep, "_related_worktrees", lambda *_args: (_ for _ in ()).throw(AssertionError("recursive discovery")))
        prep._register_discovered_worktrees(str(root))
    finally:
        prep.close()


def test_cleanup_orphaned_index_roots_removes_derived_rows_only(tmp_path: Path):
    class _IndexDb:
        def __init__(self, path: Path):
            self._lock = threading.RLock()
            self.path = path
            with closing(sqlite3.connect(path)) as con:
                con.executescript("CREATE TABLE files(root TEXT, path TEXT); CREATE TABLE symbols(root TEXT, path TEXT);")
                con.executemany("INSERT INTO files VALUES(?,?)", [("active", "a.py"), ("orphan", "o.py")])
                con.executemany("INSERT INTO symbols VALUES(?,?)", [("active", "a.py"), ("orphan", "o.py")])
                con.commit()

        def _connect(self):
            return sqlite3.connect(self.path)

    prep = ProjectPreprocessor(
        _cfg(tmp_path),
        services=_Noop(),
        rag=_Rag(),
        scheduler=_IdleScheduler(),
        runtime=_Noop(),
        repo_tools=RepositoryTools(_cfg(tmp_path)),
        code_index=_IndexDb(tmp_path / "code.sqlite3"),
    )
    try:
        with prep._db_lock, closing(prep._connect()) as con:
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at,next_check_at) VALUES(?,?,?,?,?,?,?)",
                ("active", "ws", "complete", "complete", time.time(), time.time(), 0),
            )
            con.commit()

        result = prep.cleanup_orphaned_indexes(max_roots=4)

        assert result["success"] is True
        with closing(sqlite3.connect(tmp_path / "code.sqlite3")) as con:
            assert con.execute("SELECT count(*) FROM files WHERE root='active'").fetchone()[0] == 1
            assert con.execute("SELECT count(*) FROM files WHERE root='orphan'").fetchone()[0] == 0
    finally:
        prep.close()


def test_preprocessor_pause_resume_status_regressions(tmp_path: Path):
    cfg = _cfg(tmp_path)
    repo_tools = RepositoryTools(cfg)
    code_index = CodeIndex(cfg, repo_tools)
    pre = ProjectPreprocessor(cfg, _Noop(), _Rag(), _Noop(), _Noop(), repo_tools, code_index=code_index)
    try:
        assert pre.pause()["success"] is True
        assert pre.resume()["success"] is True
        status = pre.status()
        assert status["success"] is True
        assert isinstance(status["projects"], list)
    finally:
        pre.close()


def test_battery_preprocess_pause_resumes_only_when_battery_policy_owns_pause(tmp_path: Path):
    cfg = _cfg(tmp_path)
    repo_tools = RepositoryTools(cfg)
    pre = ProjectPreprocessor(cfg, _Noop(), _Rag(), _Noop(), _Noop(), repo_tools)
    try:
        pre.apply_battery_power_policy({"on_battery": True, "battery_percent": 79})
        assert pre.is_paused()
        assert pre.battery_pause_marker.exists()

        pre.apply_battery_power_policy({})
        assert pre.is_paused()

        pre.apply_battery_power_policy({"on_battery": False})
        assert not pre.is_paused()
        assert not pre.battery_pause_marker.exists()

        pre.pause(source="battery")
        pre.pause(source="manual")
        assert not pre.battery_pause_marker.exists()
        pre.apply_battery_power_policy({"on_battery": False})
        assert pre.is_paused()
        assert pre.pause_marker.exists()
    finally:
        pre.resume()
        pre.close()


@pytest.mark.parametrize("inaccessible_root", [False, True])
@pytest.mark.parametrize("paused_missing", [False, True])
def test_idle_maintenance_preserves_missing_roots_before_full_interval(
    tmp_path: Path, monkeypatch, inaccessible_root: bool, paused_missing: bool,
):
    cfg = _cfg(tmp_path)
    repo_tools = RepositoryTools(cfg)
    pre = ProjectPreprocessor(cfg, _Noop(), None, _IdleScheduler(), _Noop(), repo_tools)
    removed = tmp_path / "removed-project"
    removed.mkdir()
    removed.rmdir()
    retained = tmp_path / "a-retained-project"
    retained.mkdir()
    try:
        now = time.time()
        with pre._db_lock, closing(pre._connect()) as con:
            con.executemany(
                "INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at,paused) "
                "VALUES(?,?,?,?,?,?,?)",
                [
                    (str(retained), "retained-workspace", "complete", "complete", now, now, 1),
                    (str(removed), "removed-workspace", "error", "inventory", now, now, int(paused_missing)),
                ],
            )
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,generation,updated_at) "
                "VALUES(?,'kept.py','known-hash',1,1,?)", (str(removed), now),
            )
            con.commit()
        pre._last_db_maintenance = now
        if inaccessible_root:
            original_stat = Path.stat

            def stat(path, **kwargs):
                if path == retained:
                    raise PermissionError("project root temporarily inaccessible")
                return original_stat(path, **kwargs)

            monkeypatch.setattr(Path, "stat", stat)

        # A detached checkout is recoverable, not proof of deletion. An
        # operator-paused row must not be changed by background maintenance.
        assert pre._run_idle_database_maintenance() is (not paused_missing)
        with closing(pre._connect()) as con:
            missing = con.execute(
                "SELECT status,last_error,paused,next_check_at FROM projects WHERE root=?", (str(removed),),
            ).fetchone()
            assert missing["paused"] == int(paused_missing)
            if paused_missing:
                assert missing["status"] == "error" and missing["last_error"] is None
            else:
                assert missing["status"] == "waiting" and missing["last_error"] == "project_root_missing"
                assert missing["next_check_at"] > now
            assert con.execute("SELECT content_hash FROM file_refs WHERE root=? AND path='kept.py'", (str(removed),)).fetchone()[0] == "known-hash"
            assert con.execute("SELECT status,paused FROM projects WHERE root=?", (str(retained),)).fetchone()[:]==("complete",1)
    finally:
        pre.close()


@pytest.mark.parametrize(("worker_enabled", "cpu_fallback", "ready", "expected_waiting"), [
    (True, False, False, True), (False, False, False, False),
    (False, True, False, True), (False, True, True, False),
])
def test_preprocess_status_reports_resource_wait_for_pending_file_cards(
    tmp_path: Path, worker_enabled: bool, cpu_fallback: bool, ready: bool, expected_waiting: bool,
):
    cfg = _cfg(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    repo_tools = RepositoryTools(cfg)
    pre = ProjectPreprocessor(cfg, _Noop(), _Rag(), _Noop(), _Noop(), repo_tools)
    try:
        root = str(repo.resolve())
        pre._background_work_allowed = lambda: True
        pre._file_card_enrichment_enabled = lambda: True
        pre.background_gpu = SimpleNamespace(enabled=worker_enabled, cpu_fallback_enabled=cpu_fallback, ready=lambda: ready)
        now = time.time()
        with closing(pre._connect()) as con:
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at,next_check_at) VALUES(?,?,?,?,?,?,?)",
                (root, "workspace", "running", "files", now, now, now),
            )
            con.execute(
                "INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at) VALUES(?,?,?,?,?,?,?)",
                ("stub-key", "content-hash", "deterministic-stub", "v1", "{}", now, now),
            )
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,needs_hash,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                (root, "module.py", "content-hash", 10, 0, 1, "stub-key", now),
            )
            con.commit()

        project = pre.status(root)["projects"][0]

        assert project["status"] == "running"
        assert project["waiting"] is expected_waiting
        if expected_waiting:
            assert project["waiting_reason"] == "Waiting for preprocessing model or resources"
            assert project["active_detail"].startswith("Waiting for preprocessing model or resources")
    finally:
        pre.close()


def test_active_watcher_suppresses_periodic_full_inventory(tmp_path: Path):
    cfg = _cfg(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    repo_tools = RepositoryTools(cfg)
    pre = ProjectPreprocessor(cfg, _Noop(), _Rag(), _Noop(), _Noop(), repo_tools)
    try:
        # This test covers watcher-driven inventory scheduling. Keep the
        # independent completed-RAG reconciliation path out of the fixture.
        pre.rag = None
        root = str(repo.resolve())
        now = time.time()
        with closing(pre._connect()) as con:
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at,next_check_at) VALUES(?,?,?,?,?,?,?)",
                (root, "workspace", "complete", "complete", now, now, 0),
            )
            con.commit()

        pre._watcher_active = True
        pre._watched_roots = frozenset({root})
        assert pre._next_cpu_project() is None

        pre._watcher_active = False
        assert pre._next_cpu_project()["root"] == root
    finally:
        pre.close()


def test_dirty_path_batch_keeps_overflow_for_later(tmp_path: Path):
    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre._dirty_lock = threading.Lock()
    pre._dirty_paths = {"repo": {f"{index:04}.py" for index in range(1025)}}

    first = pre._consume_dirty_paths("repo")
    second = pre._consume_dirty_paths("repo")

    assert len(first) == 1024
    assert len(second) == 1
    assert first.isdisjoint(second)


def test_project_completion_requeues_pending_watcher_paths():
    class _Connection:
        sql = ""
        params = ()

        def execute(self, sql, params):
            self.sql = sql
            self.params = params
            return SimpleNamespace(rowcount=1)

    pre = ProjectPreprocessor.__new__(ProjectPreprocessor)
    pre._PROJECT_COLUMNS = {"status", "phase", "next_check_at", "updated_at"}
    pre._root = lambda root: root
    pre._dirty_lock = threading.Lock()
    pre._dirty_paths = {"repo": {"overflow.py"}}
    pre._project_row = lambda _root: None
    con = _Connection()
    pre._write_retry = lambda operation, **kwargs: operation(con)

    pre._set_project("repo", status="complete", phase="complete", next_check_at=time.time() + 1800)

    columns = [part.split("=")[0] for part in con.sql.split(" SET ", 1)[1].split(" WHERE ", 1)[0].split(",")]
    updates = dict(zip(columns, con.params))
    assert updates["status"] == "queued"
    assert updates["phase"] == "inventory"
    assert updates["next_check_at"] <= time.time()


def test_watcher_filters_ignored_directories_case_insensitively(tmp_path: Path):
    cfg = _cfg(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    ignored = repo / "Node_Modules"
    ignored.mkdir()
    (ignored / "generated.py").write_text("generated = True\n", encoding="utf-8")
    repo_tools = RepositoryTools(cfg)
    pre = ProjectPreprocessor(cfg, _Noop(), _Rag(), _Noop(), _Noop(), repo_tools)
    try:
        assert list(repo_tools.iter_files(str(repo))) == []
        assert pre._watch_relevant(repo, repo / "Node_Modules" / "generated.py") is None
        assert pre._watch_relevant(repo, repo / "src" / "module.PY") == "src/module.PY"
        assert pre._watch_relevant(repo, repo / "src" / "notes.tmp") is None
    finally:
        pre.close()


def test_incremental_inventory_hashes_only_dirty_paths(tmp_path: Path, monkeypatch):
    cfg = _cfg(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    path = repo / "module.py"
    path.write_text("value = 1\n", encoding="utf-8")
    repo_tools = RepositoryTools(cfg)
    pre = ProjectPreprocessor(cfg, _Noop(), _Rag(), _Noop(), _Noop(), repo_tools)
    try:
        root = str(repo.resolve())
        old_hash = "git:old"
        stat = path.stat()
        now = time.time()
        with closing(pre._connect()) as con:
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at,next_check_at) VALUES(?,?,?,?,?,?,?)",
                (root, "workspace", "complete", "complete", now, now, 0),
            )
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,rag_hash,generation,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (root, "module.py", old_hash, stat.st_size, stat.st_mtime_ns, 0, old_hash, 0, now),
            )
            con.commit()
        path.write_text("value = 2\n", encoding="utf-8")

        git_snapshot_calls: list[str] = []

        def record_git_snapshot(scan_root):
            git_snapshot_calls.append(scan_root)
            return {}

        monkeypatch.setattr(repo_tools, "git_blob_map", record_git_snapshot)
        assert pre._step_incremental_inventory(
            {"root": root, "generation": 0, "inventory_hash": "old", "structural_hash": "old"},
            {"module.py"},
        ) is True
        assert git_snapshot_calls == []

        with closing(pre._connect()) as con:
            row = con.execute(
                "SELECT content_hash,needs_hash FROM file_refs WHERE root=? AND path=?",
                (root, "module.py"),
            ).fetchone()
        assert row[0] != old_hash
        assert row[1] == 0
    finally:
        pre.close()


def test_successful_preprocess_step_clears_stale_error_state(tmp_path: Path):
    cfg = _cfg(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text("[project]\nname='fixture'\n", encoding="utf-8")
    repo_tools = RepositoryTools(cfg)
    pre = ProjectPreprocessor(cfg, _Noop(), _Rag(), _Noop(), _Noop(), repo_tools)
    try:
        root = str(repo.resolve())
        now = time.time()
        with closing(pre._connect()) as con:
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,generation,registered_at,updated_at,next_check_at,stats_json) VALUES(?,?,?,?,?,?,?,?,?)",
                (root, "workspace", "queued", "inventory", 0, now, now, now, "{}"),
            )
            con.commit()
        pre._set_project(
            root,
            status="error",
            last_error="stale embedding prewarm failure",
            retry_after=time.time() + 300,
            stats_json='{"consecutive_errors":7,"changed_files":2}',
        )

        pre._mark_step_recovered(root)

        with closing(pre._connect()) as con:
            row = con.execute(
                "SELECT status,last_error,retry_after,stats_json FROM projects WHERE root=?",
                (root,),
            ).fetchone()
        assert row[0] == "error"
        assert row[1] is None
        assert row[2] == 0
        assert json.loads(row[3]) == {"changed_files": 2}
    finally:
        pre.close()


def test_external_index_failure_degrades_and_advances_preprocessing(tmp_path: Path):
    cfg = _cfg(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    tools = RepositoryTools(cfg)
    pre = ProjectPreprocessor(
        cfg,
        _Noop(),
        _Rag(),
        _IdleScheduler(),
        _Noop(),
        tools,
        external_tools=_FailingExternalTools(),
    )
    try:
        row = {"root": str(repo), "workspace": "test", "generation": 0}
        assert pre._step_external_index(row, "serena", "lexical") is True
        with closing(pre._connect()) as con:
            state = con.execute(
                "SELECT status,error FROM external_index_state WHERE root=? AND backend=?",
                (str(repo), "serena"),
            ).fetchone()
        assert state[0] == "degraded"
        assert state[1] == "RuntimeError: serena unavailable"


    finally:
        pre.close()


def test_external_index_timeout_is_retryable_for_unchanged_revision():
    assert not ProjectPreprocessor._external_error_is_revision_scoped(
        "TimeoutError: serena indexing exceeded 30s"
    )
    assert not ProjectPreprocessor._external_error_is_revision_scoped(
        "RuntimeError: serena index exited 1: temporary resource pressure"
    )
    assert ProjectPreprocessor._external_error_is_revision_scoped(
        "no associated project configuration"
    )


def test_malformed_external_index_response_degrades_and_advances_preprocessing(tmp_path: Path):
    cfg = _cfg(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    tools = RepositoryTools(cfg)
    pre = ProjectPreprocessor(
        cfg,
        _Noop(),
        _Rag(),
        _IdleScheduler(),
        _Noop(),
        tools,
        external_tools=_MalformedExternalTools(),
    )
    try:
        row = {"root": str(repo), "workspace": "test", "generation": 0}
        assert pre._step_external_index(row, "serena", "lexical") is True
        with closing(pre._connect()) as con:
            state = con.execute(
                "SELECT status,error FROM external_index_state WHERE root=? AND backend=?",
                (str(repo), "serena"),
            ).fetchone()
        assert state[0] == "degraded"
        assert state[1] == "invalid serena index response"
    finally:
        pre.close()


def test_stale_external_project_configuration_is_skipped_once_per_revision(tmp_path: Path):
    cfg = _cfg(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    tools = RepositoryTools(cfg)
    external = _StaleProjectExternalTools()
    pre = ProjectPreprocessor(
        cfg,
        _Noop(),
        _Rag(),
        _IdleScheduler(),
        _Noop(),
        tools,
        external_tools=external,
    )
    try:
        row = {"root": str(repo), "workspace": "test", "generation": 0}
        assert pre._step_external_index(row, "serena", "lexical") is True
        assert pre._step_external_index(row, "serena", "lexical") is True
        with closing(pre._connect()) as con:
            state = con.execute(
                "SELECT status,error FROM external_index_state WHERE root=? AND backend=?",
                (str(repo), "serena"),
            ).fetchone()
        assert external.calls == 1
        assert state[0] == "unavailable"
        assert "Project configuration" in state[1]
    finally:
        pre.close()


def test_time_bounded_external_index_retries_after_backoff(tmp_path: Path):
    cfg = _cfg(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    tools = RepositoryTools(cfg)
    external = _TimedOutExternalTools()
    pre = ProjectPreprocessor(
        cfg,
        _Noop(),
        _Rag(),
        _IdleScheduler(),
        _Noop(),
        tools,
        external_tools=external,
    )
    try:
        row = {"root": str(repo), "workspace": "test", "generation": 0}
        assert pre._step_external_index(row, "serena", "lexical") is True
        assert pre._step_external_index(row, "serena", "lexical") is True
        assert external.calls == 1
        with closing(pre._connect()) as con:
            con.execute(
                "UPDATE external_index_state SET updated_at=? WHERE root=? AND backend=?",
                (time.time() - 3600, str(repo), "serena"),
            )
            con.commit()
        assert pre._step_external_index(row, "serena", "lexical") is True
        assert external.calls == 2
        with closing(pre._connect()) as con:
            state = con.execute(
                "SELECT status,error FROM external_index_state WHERE root=? AND backend=?",
                (str(repo), "serena"),
            ).fetchone()
        assert state[0] == "degraded"
        assert state[1] == "serena indexing exceeded 30s"
    finally:
        pre.close()


def test_available_backend_timeout_is_not_retried_forever(tmp_path: Path):
    cfg = _cfg(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    tools = RepositoryTools(cfg)
    external = _AvailableTimedOutExternalTools()
    pre = ProjectPreprocessor(
        cfg,
        _Noop(),
        _Rag(),
        _IdleScheduler(),
        _Noop(),
        tools,
        external_tools=external,
    )
    try:
        row = {"root": str(repo), "workspace": "test", "generation": 0}
        assert pre._step_external_index(row, "serena", "lexical") is True
        assert pre._step_external_index(row, "serena", "lexical") is True
        assert external.calls == 1
    finally:
        pre.close()


def test_external_index_publishes_running_state_before_invocation(tmp_path: Path):
    cfg = _cfg(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    tools = RepositoryTools(cfg)
    external = _ObservingExternalTools()
    pre = ProjectPreprocessor(
        cfg,
        _Noop(),
        _Rag(),
        _IdleScheduler(),
        _Noop(),
        tools,
        external_tools=external,
    )
    external.pre = pre
    try:
        row = {"root": str(repo), "workspace": "test", "generation": 0}
        assert pre._step_external_index(row, "serena", "lexical") is True
        assert tuple(external.state_during_index) == ("running", "")
    finally:
        pre.close()


def test_force_refresh_retries_cached_external_index(tmp_path: Path):
    cfg = _cfg(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    tools = RepositoryTools(cfg)
    external = _SuccessfulExternalTools()
    pre = ProjectPreprocessor(
        cfg,
        _Noop(),
        _Rag(),
        _IdleScheduler(),
        _Noop(),
        tools,
        external_tools=external,
    )
    try:
        revision = pre._external_revision(str(repo))
        with closing(pre._connect()) as con:
            con.execute(
                "INSERT INTO external_index_state(root,backend,revision_hash,status,updated_at,error) VALUES(?,?,?,?,?,?)",
                (str(repo), "serena", revision, "unavailable", 0.0, "serena indexing exceeded 30s"),
            )
            con.commit()
        row = {"root": str(repo), "workspace": "test", "generation": 0, "force_refresh": 1}
        assert pre._step_external_index(row, "serena", "lexical") is True
        with closing(pre._connect()) as con:
            state = con.execute(
                "SELECT status FROM external_index_state WHERE root=? AND backend=?",
                (str(repo), "serena"),
            ).fetchone()
        assert external.calls == 1
        assert state[0] == "ready"
    finally:
        pre.close()


def test_force_refresh_requeues_complete_project_from_inventory(tmp_path: Path):
    cfg = _cfg(tmp_path)
    cfg["preprocessing"]["enabled"] = True
    cfg["preprocessing"]["reject_temp_projects"] = False
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "pyproject.toml").write_text("[project]\nname='sample'\nversion='0.1.0'\n", encoding="utf-8")
    tools = RepositoryTools(cfg)
    pre = ProjectPreprocessor(cfg, _Noop(), _Rag(), _IdleScheduler(), _Noop(), tools)
    try:
        now = time.time()
        with closing(pre._connect()) as con:
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,registered_at,updated_at,next_check_at,paused,last_requested_at,registration_source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (str(repo), "test", "complete", "complete", 4, 0, now, now, now + 1800, 0, now, "test"),
            )
            con.execute(
                "INSERT INTO external_index_state(root,backend,revision_hash,status,updated_at,error) VALUES(?,?,?,?,?,?)",
                (str(repo), "serena", "old", "unavailable", now, "old timeout"),
            )
            con.commit()
        pre.refresh(str(repo))
        with closing(pre._connect()) as con:
            state = con.execute(
                "SELECT status,phase,force_refresh FROM projects WHERE root=?",
                (str(repo),),
            ).fetchone()
            external_state = con.execute(
                "SELECT 1 FROM external_index_state WHERE root=?",
                (str(repo),),
            ).fetchone()
        assert tuple(state) in (("queued", "inventory", 1), ("running", "hash", 1), ("running", "inventory", 1), ("running", "code_index", 1))
        assert external_state is None
    finally:
        pre.close()


def test_existing_timed_out_external_index_is_retried_after_restart(tmp_path: Path):
    cfg = _cfg(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    tools = RepositoryTools(cfg)
    external = _TimedOutExternalTools()
    pre = ProjectPreprocessor(
        cfg,
        _Noop(),
        _Rag(),
        _IdleScheduler(),
        _Noop(),
        tools,
        external_tools=external,
    )
    try:
        revision = pre._external_revision(str(repo))
        with closing(pre._connect()) as con:
            con.execute(
                "INSERT INTO external_index_state(root,backend,revision_hash,status,updated_at,error) VALUES(?,?,?,?,?,?)",
                (str(repo), "serena", revision, "degraded", 0.0, "serena indexing exceeded 30s"),
            )
            con.commit()
        row = {"root": str(repo), "workspace": "test", "generation": 0}
        assert pre._step_external_index(row, "serena", "lexical") is True
        with closing(pre._connect()) as con:
            state = con.execute(
                "SELECT status FROM external_index_state WHERE root=? AND backend=?",
                (str(repo), "serena"),
            ).fetchone()
        assert external.calls == 1
        assert state[0] == "degraded"
    finally:
        pre.close()


def test_external_state_is_preserved_across_restart(tmp_path: Path):
    cfg = _cfg(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    tools = RepositoryTools(cfg)
    pre = ProjectPreprocessor(cfg, _Noop(), _Rag(), _IdleScheduler(), _Noop(), tools)
    try:
        revision = pre._external_revision(str(repo))
        with closing(pre._connect()) as con:
            con.execute(
                "INSERT INTO external_index_state(root,backend,revision_hash,status,updated_at,error) VALUES(?,?,?,?,?,?)",
                (str(repo), "serena", revision, "degraded", 0.0, "serena indexing exceeded 30s"),
            )
            con.commit()
    finally:
        pre.close()

    reopened = ProjectPreprocessor(cfg, _Noop(), _Rag(), _IdleScheduler(), _Noop(), tools)
    try:
        with closing(reopened._connect()) as con:
            state = con.execute(
                "SELECT status FROM external_index_state WHERE root=? AND backend=?",
                (str(repo), "serena"),
            ).fetchone()
        assert state[0] == "degraded"
    finally:
        reopened.close()


@pytest.mark.parametrize("phase", ["inventory", "rag", "deterministic"])
def test_missing_project_root_waits_without_purging_from_any_preprocessing_phase(tmp_path: Path, monkeypatch, phase: str):
    cfg = _cfg(tmp_path)
    repo = tmp_path / "deleted-repo"
    tools = RepositoryTools(cfg)
    pre = ProjectPreprocessor(cfg, _Noop(), _Rag(), _Noop(), _Noop(), tools)
    try:
        purged = []
        pre.rag.remove_project = lambda *args, **kwargs: purged.append(args[0])
        monkeypatch.setattr(pre, "_background_work_allowed", lambda: True)
        now = time.time()
        with closing(pre._connect()) as con:
            con.execute("INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at) VALUES(?,?,?,?,?,?)",
                        (str(repo), "test", "queued", phase, now, now))
            con.execute("INSERT INTO file_refs(root,path,content_hash,size,generation,updated_at) VALUES(?,'kept.py','known-hash',1,1,?)",
                        (str(repo), now))
            con.commit()
        assert pre._step({"root": str(repo), "workspace": "test", "phase": phase}) is False
        row = pre._project_row(str(repo))
        assert row["status"] == "waiting" and row["last_error"] == "project_root_missing"
        assert row["phase"] == phase and row["next_check_at"] > now
        with closing(pre._connect()) as con:
            assert con.execute("SELECT content_hash FROM file_refs WHERE root=? AND path='kept.py'", (str(repo),)).fetchone()[0] == "known-hash"
        assert purged == []
    finally:
        pre.close()


def test_code_index_phase_removes_deleted_files_instead_of_spinning(tmp_path: Path):
    cfg = _cfg(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    deleted = repo / "deleted.py"
    deleted.write_text("value = 1\n", encoding="utf-8")
    tools = RepositoryTools(cfg)
    code_index = CodeIndex(cfg, tools)
    pre = ProjectPreprocessor(cfg, _Noop(), _Rag(), _Noop(), _Noop(), tools, code_index=code_index)
    try:
        now = time.time()
        with closing(pre._connect()) as con:
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,registered_at,updated_at,next_check_at,paused,last_requested_at,registration_source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (str(repo), "test", "running", "code_index", 0, 0, now, now, 0, 0, 0, "test"),
            )
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,rag_hash,generation,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (str(repo), "deleted.py", "hash", 10, 1, 0, None, 0, now),
            )
            con.commit()
        deleted.unlink()

        assert pre._step_code_index({"root": str(repo), "generation": 0}) is True
        with closing(pre._connect()) as con:
            assert con.execute(
                "SELECT 1 FROM file_refs WHERE root=? AND path=?",
                (str(repo), "deleted.py"),
            ).fetchone() is None
    finally:
        pre.close()


def test_incremental_inventory_invalidates_learned_priority_after_content_change(tmp_path: Path):
    from local_ai_hub.preprocess import _ensure_file_refs_revision_tracking

    cfg = _cfg(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    source = repo / "hot.py"
    source.write_text("rare_demand = 'old'\n", encoding="utf-8")
    tools = RepositoryTools(cfg)
    pre = ProjectPreprocessor(cfg, _Noop(), _Rag(), _IdleScheduler(), _Noop(), tools)

    class Learner:
        enabled = True

        def hot_queries(self, _root, _limit):
            return ["rare_demand"]

    pre.learner = Learner()
    root = str(repo.resolve())
    try:
        now = time.time()
        stat = source.stat()
        digest = tools._hash_file_only(source)
        with closing(pre._connect()) as con:
            _ensure_file_refs_revision_tracking(con, allow_create=True)
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,generation,registered_at,updated_at,next_check_at,last_complete_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (root, "workspace", "complete", "complete", 0, now, now, 0, now),
            )
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,rag_hash,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (root, "hot.py", digest, stat.st_size, stat.st_mtime_ns, 0, digest, 0, "old-card", now),
            )
            con.execute(
                "INSERT INTO source_index(root,path,content_hash,text,updated_at) VALUES(?,?,?,?,?)",
                (root, "hot.py", digest, source.read_text(encoding="utf-8"), now),
            )
            pre._insert_fts_rows(con, [(root, "hot.py", "hot.py\nrare_demand = 'old'")])
            con.commit()

        assert pre._learned_priority_paths(root) == ("hot.py",)
        row = dict(pre._project_row(root))
        source.write_text("ordinary = 'new content'\n", encoding="utf-8")
        assert pre._step_incremental_inventory(row, {"hot.py"}) is True
        assert pre._learned_priority_paths(root) == ()

        with closing(pre._connect()) as con:
            assert con.execute(
                "SELECT 1 FROM source_fts WHERE root=? AND path=?", (root, "hot.py")
            ).fetchone() is None
            refreshed = con.execute(
                "SELECT content_hash,card_key FROM file_refs WHERE root=? AND path=?", (root, "hot.py")
            ).fetchone()
        assert refreshed["content_hash"] == tools._hash_file_only(source)
        assert refreshed["card_key"] is None
    finally:
        pre.close()


def test_real_learned_query_recovers_after_incremental_reindex_and_card_generation(tmp_path: Path):
    from local_ai_hub.learning import UsageLearner
    from local_ai_hub.preprocess import _ensure_file_refs_revision_tracking

    cfg = _cfg(tmp_path)
    cfg["preprocessing"]["disable_llm_card_synthesis"] = True
    repo = tmp_path / "repo"
    repo.mkdir()
    source = repo / "hot.py"
    source.write_text("rare demand marker = 'old'\n", encoding="utf-8")
    tools = RepositoryTools(cfg)
    pre = ProjectPreprocessor(cfg, _Noop(), _Rag(), _IdleScheduler(), _Noop(), tools)
    root = str(repo.resolve())
    learner = UsageLearner(cfg)
    learner.record(root, "rare demand")
    assert learner.hot_queries(root, 4) == ["rare demand"]
    pre.learner = learner

    try:
        now = time.time()
        stat = source.stat()
        digest = tools._hash_file_only(source)
        with closing(pre._connect()) as con:
            _ensure_file_refs_revision_tracking(con, allow_create=True)
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,generation,registered_at,updated_at,next_check_at,last_complete_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (root, "workspace", "complete", "complete", 0, now, now, 0, now),
            )
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,rag_hash,generation,card_key,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (root, "hot.py", digest, stat.st_size, stat.st_mtime_ns, 0, digest, 0, "old-card", now),
            )
            con.execute(
                "INSERT INTO source_index(root,path,content_hash,text,updated_at) VALUES(?,?,?,?,?)",
                (root, "hot.py", digest, source.read_text(encoding="utf-8"), now),
            )
            pre._insert_fts_rows(con, [(root, "hot.py", "hot.py\nrare demand marker = 'old'")])
            con.commit()

        assert pre._learned_priority_paths(root) == ("hot.py",)
        row = dict(pre._project_row(root))
        source.write_text("ordinary replacement = 'new'\n", encoding="utf-8")
        assert pre._step_incremental_inventory(row, {"hot.py"}) is True
        assert pre._learned_priority_paths(root) == ()

        with closing(pre._connect()) as con:
            assert con.execute(
                "SELECT 1 FROM source_fts WHERE root=? AND path=?", (root, "hot.py")
            ).fetchone() is None
            refreshed = con.execute(
                "SELECT content_hash,card_key FROM file_refs WHERE root=? AND path=?", (root, "hot.py")
            ).fetchone()
        assert refreshed["content_hash"] == tools._hash_file_only(source)
        assert refreshed["card_key"] is None

        # Inventory reconciliation advances the guarded project snapshot.
        # Each later phase must use that current revision, as the scheduler does.
        row = dict(pre._project_row(root))
        assert pre._step_lexical(row) is True
        assert pre._learned_priority_paths(root) == ()
        with closing(pre._connect()) as con:
            indexed = con.execute(
                "SELECT content FROM source_fts WHERE root=? AND path=?", (root, "hot.py")
            ).fetchone()
        assert indexed is not None
        assert "ordinary" in indexed["content"]
        assert "rare" not in indexed["content"]

        assert pre._step_file_card(row) is True
        with closing(pre._connect()) as con:
            card = con.execute(
                "SELECT c.content_hash,c.model FROM file_refs f JOIN content_cards c ON c.card_key=f.card_key WHERE f.root=? AND f.path=?",
                (root, "hot.py"),
            ).fetchone()
        assert card is not None
        assert card["content_hash"] == tools._hash_file_only(source)
        assert card["model"] == "deterministic-stub"
    finally:
        pre.close()


def test_code_index_phase_skips_ignored_refs_left_by_previous_inventory(tmp_path: Path):
    cfg = _cfg(tmp_path)
    cfg["rag"]["ignore_dirs"] = ["Library"]
    repo = tmp_path / "repo"
    (repo / "Assets").mkdir(parents=True)
    (repo / "Library").mkdir()
    (repo / "Assets" / "main.cs").write_text("class Main {}\n", encoding="utf-8")
    (repo / "Library" / "generated.cs").write_text("class Generated {}\n", encoding="utf-8")
    tools = RepositoryTools(cfg)
    code_index = _RecordingCodeIndex()
    pre = ProjectPreprocessor(cfg, _Noop(), _Rag(), _Noop(), _Noop(), tools, code_index=code_index)
    pre.services = SimpleNamespace(evidence_store=SimpleNamespace(
        recent_paths=lambda _root, limit: [
            {"path": "Assets/main.cs"}, {"path": "Library/generated.cs"},
        ][:limit],
    ))
    try:
        now = time.time()
        with closing(pre._connect()) as con:
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,rag_hash,generation,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (str(repo), "Assets/main.cs", "main-hash", 10, 1, 0, None, 0, now),
            )
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,rag_hash,generation,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (str(repo), "Library/generated.cs", "generated-hash", 10, 1, 0, None, 0, now),
            )
            con.commit()

        assert pre._step_code_index({"root": str(repo), "generation": 0}) is True
        assert code_index.pending == [("Assets/main.cs", "main-hash")]
    finally:
        pre.close()


def test_rag_phase_removes_deleted_files_instead_of_spinning(tmp_path: Path):
    cfg = _cfg(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    deleted = repo / "deleted.py"
    deleted.write_text("value = 1\n", encoding="utf-8")
    tools = RepositoryTools(cfg)
    pre = ProjectPreprocessor(cfg, _Noop(), _EmptyIndexRag(), _IdleScheduler(), _Noop(), tools)
    try:
        now = time.time()
        with closing(pre._connect()) as con:
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,generation,force_refresh,registered_at,updated_at,next_check_at,paused,last_requested_at,registration_source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (str(repo), "test", "running", "rag", 0, 0, now, now, 0, 0, 0, "test"),
            )
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,mtime_ns,needs_hash,rag_hash,generation,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (str(repo), "deleted.py", "hash", 10, 1, 0, None, 0, now),
            )
            con.commit()
        deleted.unlink()

        row = {"root": str(repo), "workspace": "test", "phase": "rag", "generation": 0}
        assert pre._step_rag(row) is True
        with closing(pre._connect()) as con:
            assert con.execute(
                "SELECT 1 FROM file_refs WHERE root=? AND path=?",
                (str(repo), "deleted.py"),
            ).fetchone() is None

        assert pre._step_rag(row) is True
        assert pre._project_row(str(repo))["phase"] == "files"
    finally:
        pre.close()


def test_deterministic_prune_hides_stale_fts_rows(tmp_path: Path):
    cfg = _cfg(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    tools = RepositoryTools(cfg)
    engine = DeterministicEngine(cfg, tools, None)
    root = str(repo.resolve())
    with closing(engine._connect()) as con:
        con.execute(
            "INSERT INTO files(root,path,content_hash,language,is_test,updated_at) VALUES(?,?,?,?,?,?)",
            (root, "keep.py", "keep", "python", 0, time.time()),
        )
        con.execute(
            "INSERT INTO files(root,path,content_hash,language,is_test,updated_at) VALUES(?,?,?,?,?,?)",
            (root, "gone.py", "gone", "python", 0, time.time()),
        )
        con.execute(
            "INSERT INTO facts(root,path,kind,name,value,line,extra_json) VALUES(?,?,?,?,?,?,?)",
            (root, "gone.py", "symbol", "gone", "gone", 1, "{}"),
        )
        try:
            con.execute(
                "INSERT INTO fact_fts(root,path,kind,name,value) VALUES(?,?,?,?,?)",
                (root, "gone.py", "symbol", "gone", "gone"),
            )
        except sqlite3.OperationalError as exc:
            assert "no such table: fact_fts" in str(exc).lower()
        con.commit()

    assert engine.prune(root, ["keep.py"]) == 1

    with closing(engine._connect()) as con:
        assert con.execute(
            "SELECT 1 FROM files WHERE root=? AND path=?", (root, "gone.py")
        ).fetchone() is None
        assert con.execute(
            "SELECT 1 FROM facts WHERE root=? AND path=?", (root, "gone.py")
        ).fetchone() is None
        try:
            assert con.execute(
                "SELECT 1 FROM fact_fts WHERE root=? AND path=?", (root, "gone.py")
            ).fetchone() is not None
        except sqlite3.OperationalError as exc:
            assert "no such table: fact_fts" in str(exc).lower()
    assert engine._facts(root, terms=["gone"]) == []


def test_malformed_npm_metadata_is_skipped_with_safe_diagnostic(tmp_path: Path, caplog):
    cfg = _cfg(tmp_path)
    engine = DeterministicEngine(cfg, RepositoryTools(cfg), None)
    with caplog.at_level("DEBUG", logger="local_ai_hub.deterministic_index"):
        engine._extract_infra_facts("package.json", "{")

    messages = [record.getMessage() for record in caplog.records]
    assert any("Npm package metadata skipped (JSONDecodeError)" in message for message in messages)
    assert all(str(tmp_path) not in message for message in messages)


def test_security_audit_uses_repository_iterator(tmp_path: Path):
    cfg = _cfg(tmp_path)
    repo = tmp_path / "repo"
    repo.mkdir()
    assignment = "pass" + "word = '" + "not-a-real-" + "secret" + "'\n"
    (repo / "app.py").write_text(assignment, encoding="utf-8")
    tools = RepositoryTools(cfg)
    index = CodeIndex(cfg, tools)
    engine = DeterministicEngine(cfg, tools, index)
    result = engine.security_audit(str(repo), limit=10)
    assert result["success"] is True
    assert "findings" in result


def test_exact_evidence_propagates_unexpected_store_errors(tmp_path: Path):
    class SnapshotRepo:
        @staticmethod
        def _read_snapshot(path: Path):
            return "sha256", ["source line"]

    class BrokenEvidenceStore:
        @staticmethod
        def put(root: str, item: dict[str, object]):
            raise RuntimeError("unexpected evidence store failure")

    engine = DeterministicEngine({}, SnapshotRepo(), evidence=BrokenEvidenceStore())

    with pytest.raises(RuntimeError, match="unexpected evidence store failure"):
        engine._exact_evidence(str(tmp_path), [{"path": "source.py", "line": 1}])


def test_exact_evidence_skips_unreadable_source_with_safe_diagnostic(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
):
    class UnreadableRepo:
        @staticmethod
        def _read_snapshot(path: Path):
            raise PermissionError(f"private path: {path}")

    class UnusedEvidenceStore:
        @staticmethod
        def put(root: str, item: dict[str, object]):
            raise AssertionError("unreadable source must not be stored")

    engine = DeterministicEngine({}, UnreadableRepo(), evidence=UnusedEvidenceStore())

    with caplog.at_level("DEBUG", logger="local_ai_hub.deterministic"):
        result = engine._exact_evidence(str(tmp_path), [{"path": "private.py", "line": 1}])

    assert result == []
    messages = [record.getMessage() for record in caplog.records]
    assert any("Exact evidence source skipped (PermissionError)" in message for message in messages)
    assert all(str(tmp_path) not in message for message in messages)
