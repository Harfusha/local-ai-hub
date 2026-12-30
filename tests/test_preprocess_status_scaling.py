from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_status import format_global_diagnostic
from local_ai_hub.rag import RAGStore


@pytest.mark.parametrize(("executing", "expected"), [
    (None, "worker activity is unconfirmed"),
    (0, "no worker execution was observed"),
    (1, "actively running"),
])
def test_global_diagnostic_distinguishes_project_state_from_worker_activity(executing, expected) -> None:
    result = format_global_diagnostic(
        enabled=True, is_paused=False, projects=[{"status": "running"}],
        bg_allowed=True, executing_projects=executing,
    )
    assert expected in result


@pytest.mark.parametrize(("state", "expected"), [
    ("idle", "no worker execution was observed"),
    ("executing", "actively running"),
    (None, "worker activity is unconfirmed"),
])
def test_status_projects_observed_worker_activity(tmp_path, monkeypatch, state, expected) -> None:
    pre, roots, _ = _status_preprocessor(tmp_path, project_count=2)
    activity = None if state is None else {
        "sampled_at": time.time(),
        "projects": {root: {"state": state} for root in roots},
    }
    monkeypatch.setattr(pre, "project_step_activity", lambda roots: activity)
    result = pre.status()
    assert expected in result["global_diagnostic"]
    assert result["activity_snapshot"]["executing_projects"] == (
        None if state is None else len(roots) if state == "executing" else 0
    )


def test_global_diagnostic_reports_queued_work_as_queued() -> None:
    result = format_global_diagnostic(
        enabled=True,
        is_paused=False,
        projects=[{"status": "queued", "waiting": True}],
        bg_allowed=True,
    )

    assert result == "Background preprocessing is queued for worker execution."


def test_preprocessing_route_status_only_exposes_known_reason(tmp_path: Path) -> None:
    from types import SimpleNamespace

    pre, _, _ = _status_preprocessor(tmp_path, project_count=1)
    pre.background_gpu = SimpleNamespace(preprocessing_route_error=lambda: "private backend detail")
    assert pre.status()["preprocessing_route_error"] is None
    pre._status_cache.clear()
    pre.background_gpu.preprocessing_route_error = lambda: {"private": "untyped backend detail"}
    assert pre.status()["preprocessing_route_error"] is None
    pre._status_cache.clear()
    pre.background_gpu.preprocessing_route_error = lambda: "registered_preprocessing_cpu_route_unavailable"
    assert pre.status()["preprocessing_route_error"] == "registered_preprocessing_cpu_route_unavailable"
    pre._status_cache.clear()
    pre.background_gpu.preprocessing_route_error = lambda: "basalt_mini_request_unsupported"
    status = pre.status()
    assert status["preprocessing_route_error"] == "basalt_mini_request_unsupported"
    assert "structured preprocessing synthesis is disabled" in status["global_diagnostic"]


def test_waiting_model_route_reports_recovery_guidance(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace
    from local_ai_hub import preprocess_status

    pre, roots, _ = _status_preprocessor(tmp_path, project_count=2)
    with closing(pre._connect()) as con:
        con.execute("UPDATE projects SET status='running', phase='files' WHERE root=?", (roots[1],))
        con.commit()
    original = preprocess_status.fetch_file_and_external_counts

    def counts(**kwargs):
        result = list(original(**kwargs))
        result[2] = {roots[1]: 1}
        return tuple(result)

    monkeypatch.setattr(preprocess_status, "fetch_file_and_external_counts", counts)
    pre.background_gpu = SimpleNamespace(enabled=False, cpu_fallback_enabled=True, ready=lambda: False,
        preprocessing_route_error=lambda: "registered_preprocessing_cpu_route_unavailable")
    status = pre.status(root=roots[1])
    assert status["preprocessing_route_error"] == "registered_preprocessing_cpu_route_unavailable"
    assert status["projects"][0]["preprocessing_route_error"] == status["preprocessing_route_error"]
    assert "Check configured model files and isolated port" in status["global_diagnostic"]


class _CountingIndex:
    def __init__(self, path: Path, roots: list[str]) -> None:
        self.path = path
        self.connect_calls = 0
        self.queries: list[str] = []
        with closing(sqlite3.connect(path)) as con:
            con.execute("CREATE TABLE files(root TEXT NOT NULL, path TEXT NOT NULL)")
            con.executemany(
                "INSERT INTO files(root, path) VALUES(?, ?)",
                [(root, "one.py") for root in roots[1:]],
            )
            con.commit()

    def _connect(self) -> sqlite3.Connection:
        self.connect_calls += 1
        con = sqlite3.connect(self.path)
        con.set_trace_callback(self.queries.append)
        return con


class _MissingFilesIndex:
    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(":memory:")


class _RagWorkspaceIndex:
    def __init__(self) -> None:
        self.stats_calls = 0

    def workspace_stats(self, workspaces: list[str], *, include_vector_coverage: bool = True) -> dict[str, dict[str, object]]:
        self.stats_calls += 1
        counts = {
            "workspace-000": {"chunks": 2, "files": 2, "chunked_files": 1},
            "workspace-001": {"chunks": 5, "files": 4, "chunked_files": 3},
        }
        return {workspace: counts[workspace] for workspace in workspaces if workspace in counts}


def _status_preprocessor(tmp_path: Path, project_count: int = 70) -> tuple[ProjectPreprocessor, list[str], list[str]]:
    roots = [str((tmp_path / f"project-{index:03}").resolve()) for index in range(project_count)]
    for root in roots:
        Path(root).mkdir()

    main_db = tmp_path / "preprocess.sqlite3"
    with closing(sqlite3.connect(main_db)) as con:
        con.executescript(
            """
            CREATE TABLE projects (
                root TEXT PRIMARY KEY, workspace TEXT, status TEXT, phase TEXT,
                registered_at REAL, updated_at REAL, last_complete_at REAL,
                retry_after REAL, paused INTEGER, last_error TEXT, stats_json TEXT,
                next_check_at REAL NOT NULL DEFAULT 0
            );
            CREATE TABLE file_refs (
                root TEXT, path TEXT, card_key TEXT, needs_hash INTEGER,
                content_hash TEXT, rag_hash TEXT
            );
            CREATE TABLE source_index(root TEXT, path TEXT);
            CREATE TABLE module_cards(root TEXT, module TEXT);
            CREATE TABLE project_cards(
                root TEXT PRIMARY KEY, revision_hash TEXT NOT NULL,
                card_json TEXT NOT NULL, updated_at REAL NOT NULL
            );
            CREATE TABLE external_index_state(
                root TEXT, backend TEXT, status TEXT, error TEXT, updated_at REAL
            );
            """
        )
        now = time.time()
        con.executemany(
            "INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at,"
            "last_complete_at,retry_after,paused,last_error,stats_json) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    root,
                    f"workspace-{index:03}",
                    "complete" if index == 0 else "running",
                    "complete" if index == 0 else "code_index",
                    now,
                    now,
                    now if index == 0 else None,
                    0,
                    0,
                    None,
                    "{}",
                )
                for index, root in enumerate(roots)
            ],
        )
        for index, root in enumerate(roots):
            con.executemany(
                "INSERT INTO file_refs VALUES(?, ?, ?, ?, ?, ?)",
                [
                    (root, "one.py", "card-1" if index == 0 else None, 0, "hash-1", "hash-1" if index == 0 else ""),
                    (root, "two.py", "card-2" if index == 0 else None,
                     0 if index == 0 else 1, "hash-2" if index == 0 else "", "hash-2" if index == 0 else ""),
                ],
            )
            if index:
                con.execute("INSERT INTO source_index VALUES(?, ?)", (root, "one.py"))
                con.execute("INSERT INTO module_cards VALUES(?, ?)", (root, "module"))
                con.execute("INSERT INTO project_cards(root,revision_hash,card_json,updated_at) VALUES(?,?,?,?)",
                            (root, "fixture-revision", "{}", now))
            con.execute(
                "INSERT INTO external_index_state VALUES(?, ?, ?, ?, ?)",
                (root, "serena", "unavailable" if index == 0 else "ready", "", now),
            )
        con.commit()

    pre = object.__new__(ProjectPreprocessor)
    pre.db_path = main_db
    pre.cfg = {"exclusive": {"enrich_stub_cards": False}}
    pre.config = {"preprocessing": pre.cfg}

    def connect_main() -> sqlite3.Connection:
        con = sqlite3.connect(main_db)
        con.row_factory = sqlite3.Row
        return con

    pre._connect = connect_main
    pre._stats_lock = threading.Lock()
    pre._speed_tracker = {}
    pre._paused = threading.Event()
    pre.enabled = True
    pre.scheduler = type("Scheduler", (), {"background_allowed": lambda _self: True})()
    pre.max_preprocessing_projects = 3
    pre.code_index = _CountingIndex(tmp_path / "code-index.sqlite3", roots)
    pre.deterministic = _CountingIndex(tmp_path / "deterministic.sqlite3", roots)
    pre.rag = _RagWorkspaceIndex()
    pre._status_cache = {}
    pre._background_work_allowed = lambda: True
    pre.ingestion_reuse_rate = lambda: 0.0

    return pre, roots, roots[1:]


def test_queued_project_reports_waiting_when_scheduler_denies_background(tmp_path: Path) -> None:
    pre, roots, _ = _status_preprocessor(tmp_path, project_count=2)
    with closing(pre._connect()) as con:
        con.execute("UPDATE projects SET status='queued',phase='rag' WHERE root=?", (roots[1],))
        con.commit()
    pre.scheduler.background_allowed = lambda: False

    result = pre.status(root=roots[1])

    project = result["projects"][0]
    assert project["waiting"] is True
    assert project["waiting_reason"] == "Waiting for scheduler background capacity"


def test_cpu_preprocessing_queue_is_available_when_gpu_scheduler_denies_background(tmp_path: Path) -> None:
    pre, roots, _ = _status_preprocessor(tmp_path, project_count=2)
    with closing(pre._connect()) as con:
        con.execute("UPDATE projects SET status='queued',phase='rag' WHERE root=?", (roots[1],))
        con.commit()
    pre.scheduler.background_allowed = lambda: False
    pre.cpu_runs_during_foreground = True

    result = pre.status(root=roots[1])
    assert result["projects"][0]["waiting_reason"] == "Queued for worker execution"
    assert result["global_diagnostic"] == "Background preprocessing is queued for worker execution."
    assert result["scheduler_background_allowed"] is False
    assert result["cpu_background_allowed"] is True

    pre._background_work_allowed = lambda: False
    paused = pre.status(root=roots[1])
    assert paused["paused"] is True
    assert paused["cpu_background_allowed"] is False


def test_running_rag_project_reports_scheduler_wait(tmp_path: Path) -> None:
    pre, roots, _ = _status_preprocessor(tmp_path, project_count=2)
    with closing(pre._connect()) as con:
        con.execute("UPDATE projects SET status='running',phase='rag' WHERE root=?", (roots[1],))
        con.commit()
    pre.scheduler.background_allowed = lambda: False

    result = pre.status(root=roots[1])

    project = result["projects"][0]
    assert project["waiting"] is True
    assert project["waiting_reason"] == "Waiting for scheduler background capacity"
    assert project["active_detail"].startswith("Waiting for scheduler background capacity:")


def test_status_batches_registered_project_counts_and_reuses_index_connections(tmp_path: Path) -> None:
    pre, roots, incomplete_roots = _status_preprocessor(tmp_path)
    sql_trace: list[str] = []
    original_connect = pre._connect

    def traced_connect() -> sqlite3.Connection:
        con = original_connect()
        con.set_trace_callback(sql_trace.append)
        return con

    pre._connect = traced_connect

    result = pre.status()

    projects = {project["root"]: project for project in result["projects"]}
    assert len(projects) == 70
    assert projects[roots[0]]["status"] == "complete"
    assert projects[roots[0]]["phase_progress_pct"] == 100.0
    assert projects[roots[0]]["file_cards"] == 2
    assert projects[roots[0]]["hashed_files"] == 2
    assert projects[roots[0]]["rag_files"] == 2
    assert result["rag_coverage_deferred"] is True
    assert projects[roots[0]]["rag_indexed_files"] is None
    assert projects[roots[1]]["rag_coverage_state"] == "unknown"
    assert projects[roots[0]]["external_indexes"]["serena"]["status"] == "unavailable"
    assert projects[roots[1]]["status"] == "running"
    assert projects[roots[1]]["files"] == 2
    assert projects[roots[1]]["hashed_files"] == 1
    assert projects[roots[1]]["rag_files"] == 0
    assert projects[roots[1]]["phase_progress_pct"] == 50.0
    assert projects[roots[1]]["phase_progress_measured"] is True
    assert projects[roots[1]]["lexical_files"] == 1
    assert projects[roots[1]]["active_detail"] == "AST symbol extraction: 1/2 files (50.0%)"
    assert projects[roots[1]]["git_common_dir"] == roots[1]
    assert projects[roots[1]]["is_worktree"] is False

    for table in ("file_refs", "external_index_state", "source_index", "module_cards", "project_cards"):
        reads = [statement for statement in sql_trace if f"from {table}" in statement.lower()]
        assert len(reads) == 1, f"expected one grouped {table} read, got {len(reads)}"
        if table != "external_index_state":
            assert "group by root" in reads[0].lower()
    assert pre.code_index.connect_calls == 1
    assert pre.deterministic.connect_calls == 1
    assert pre.rag.stats_calls == 0
    for index in (pre.code_index, pre.deterministic):
        file_queries = [statement for statement in index.queries if "from files" in statement.lower()]
        assert len(file_queries) == 1
        assert "group by root" in file_queries[0].lower()
    first = pre.status(root=roots[0])["projects"][0]
    second = pre.status(root=roots[1])["projects"][0]
    assert (first["rag_indexed_files"], first["rag_chunked_files"], first["rag_chunks"]) == (2, 1, 2)
    assert (second["rag_indexed_files"], second["rag_chunked_files"], second["rag_chunks"]) == (4, 3, 5)


def test_status_redacts_nested_external_index_error_from_detail_and_payload(tmp_path: Path) -> None:
    pre, roots, _ = _status_preprocessor(tmp_path, project_count=2)
    secret = "synthetic-token C:\\private\\project\\secret.txt"
    with closing(pre._connect()) as con:
        con.execute("UPDATE projects SET status='running', phase='serena' WHERE root=?", (roots[1],))
        con.execute(
            "UPDATE external_index_state SET status='degraded', error=?, updated_at=? WHERE root=? AND backend='serena'",
            (secret, time.time() - 12, roots[1]),
        )
        con.commit()

    project = pre.status(root=roots[1])["projects"][0]
    external = project["external_indexes"]["serena"]
    encoded = json.dumps(project)

    assert project["active_detail"] == "Serena LSP project indexing (degraded)"
    assert external["error_class"] is None
    assert 11.0 <= external["error_age_seconds"] <= 13.0
    assert "error" not in external
    assert secret not in encoded


def test_status_keeps_missing_folders_registered(tmp_path: Path) -> None:
    pre, roots, _ = _status_preprocessor(tmp_path)
    with closing(pre._connect()) as con:
        con.execute("UPDATE projects SET status='error', paused=1 WHERE root=?", (roots[1],))
        con.commit()
    Path(roots[1]).rmdir()

    result = pre.status()
    by_root = {row["root"]: row for row in result["projects"]}

    assert len(by_root) == len(roots)
    assert by_root[roots[0]]["root_available"] is True
    assert by_root[roots[1]]["root_available"] is False
    assert by_root[roots[1]]["status"] == "missing"
    assert by_root[roots[1]]["paused"] is True
    assert by_root[roots[1]]["recovery_action"] == "restore_project_access"
    assert by_root[roots[1]]["active_detail"] == "Project folder is unavailable"
    assert "Errors detected" not in result["global_diagnostic"]
    with closing(pre._connect()) as con:
        assert con.execute("SELECT status FROM projects WHERE root=?", (roots[1],)).fetchone()[0] == "error"


def test_paused_rag_error_explains_why_preprocessing_stopped(tmp_path: Path) -> None:
    pre, roots, _ = _status_preprocessor(tmp_path, project_count=2)
    reason = "semantic embedding evidence is unavailable; existing vector index was preserved"
    error_at = time.time() - 30
    with closing(pre._connect()) as con:
        con.execute(
            "UPDATE projects SET status='error', phase='rag', paused=1, last_error=?, stats_json=? WHERE root=?",
            (reason, json.dumps({"last_error_class": "OSError", "last_error_at": error_at}), roots[1]),
        )
        con.commit()

    project = pre.status(root=roots[1])["projects"][0]

    assert project["paused"] is True
    assert project["status"] == "error"
    assert project["waiting_reason"] == "Project encountered an error"
    assert project["active_detail"] == "Project encountered an error"
    assert project["error_class"] == "OSError"
    assert project["recovery_action"] == "inspect_unknown_outcome"
    assert 29.0 <= project["error_age_seconds"] <= 31.0
    assert "last_error" not in project and "last_error_short" not in project
    assert reason not in json.dumps(project)


def test_cleanup_pending_status_does_not_recommend_resume(tmp_path: Path) -> None:
    pre, roots, _ = _status_preprocessor(tmp_path, project_count=2)
    pre._db_lock = threading.RLock()
    pre._mark_project_cleanup_pending(roots[1])
    project = pre.status(root=roots[1])["projects"][0]
    assert project["error_code"] == "project_cleanup_pending"
    assert project["recovery_action"] == "inspect_cleanup_pending"


@pytest.mark.parametrize(("status", "paused", "code", "unknown", "terminal", "expected"), [
    ("error", False, None, 0, 0, "wait_for_retry"),
    ("error", True, "rag_outcome_unknown", 0, 0, "inspect_unknown_outcome"),
    ("error", True, "project_cleanup_pending", 0, 0, "inspect_cleanup_pending"),
    ("complete", False, None, 1, 0, "inspect_unknown_outcome"),
    ("complete", False, None, 0, 1, "preprocess_resume"),
    ("missing", False, None, 0, 0, "restore_project_access"),
    ("complete", False, None, 0, 0, None),
])
def test_project_recovery_actions_preserve_unknown_outcomes(status, paused, code, unknown, terminal, expected):
    from local_ai_hub.preprocess_status import _project_recovery_action

    assert _project_recovery_action(status, paused, code, unknown, terminal) == expected


@pytest.mark.parametrize("status,paused", [("paused", 1), ("error", 1), ("queued", 0), ("running", 0)])
def test_complete_phase_does_not_override_uncommitted_status(tmp_path, status, paused):
    pre, roots, _ = _status_preprocessor(tmp_path, project_count=2)
    with closing(pre._connect()) as con:
        con.execute("UPDATE projects SET status=?,phase='complete',paused=? WHERE root=?", (status, paused, roots[1]))
        con.commit()
    project = pre.status(root=roots[1])["projects"][0]
    assert project["status"] == status
    assert project["paused"] is bool(paused)
    assert project["overall_progress_pct"] < 100
    assert "100% ready" not in project["active_detail"]


def test_waiting_rag_project_reports_retry_reason(tmp_path: Path) -> None:
    pre, roots, _ = _status_preprocessor(tmp_path, project_count=2)
    reason = "semantic embedding evidence is unavailable; existing vector index was preserved"
    with closing(pre._connect()) as con:
        con.execute("UPDATE projects SET status='waiting', phase='rag', paused=0")
        con.execute(
            "UPDATE projects SET last_error=?, retry_after=? WHERE root=?",
            (reason, time.time() + 60, roots[1]),
        )
        con.commit()

    status = pre.status()
    by_root = {row["root"]: row for row in status["projects"]}
    blocked = by_root[roots[1]]
    assert blocked["waiting"] is True
    assert blocked["waiting_reason"] == "Waiting for preprocessing retry"
    assert blocked["active_detail"] == "Waiting for preprocessing retry"
    assert blocked["error_class"] is None
    assert blocked["error_age_seconds"] is None
    assert "last_error" not in blocked and "last_error_short" not in blocked
    assert reason not in json.dumps(blocked)
    assert by_root[roots[0]]["waiting_reason"].startswith("Waiting for preprocessing slot")
    assert status["global_diagnostic"] == "Background preprocessing is waiting for worker or model resources."
    assert pre.status(root=roots[1])["global_diagnostic"] == "Waiting for preprocessing retry"


@pytest.mark.parametrize("deferred", [False, True])
def test_preprocess_failure_persists_safe_error_class_and_timestamp(deferred: bool) -> None:
    worker = ProjectPreprocessor.__new__(ProjectPreprocessor)
    worker.cfg = {"max_error_backoff_seconds": 20}
    worker._stats_lock = threading.Lock()
    worker._stats = {"errors": 0, "yields": 0}
    worker._project_row = lambda _root: {"stats_json": json.dumps({"existing_counter": 3})}
    worker._record_failure_telemetry = lambda *_args: None
    written = {}
    worker._set_project = lambda _root, **kwargs: written.update(kwargs)

    error = RuntimeError("synthetic path C:\\private\\project must not reach status")
    if deferred:
        error.retry_after_seconds = 2
        worker._defer_project_step("fixture", error, 0.1)
    else:
        worker._record_project_step_failure("fixture", error, 0.1)

    stats = json.loads(written["stats_json"])
    assert stats["existing_counter"] == 3
    assert stats["last_error_class"] == "RuntimeError"
    assert time.time() - stats["last_error_at"] < 1.0
    assert "C:\\private\\project" not in written["stats_json"]


def test_deferred_failure_still_records_retry_when_diagnostic_stats_cannot_be_read() -> None:
    worker = ProjectPreprocessor.__new__(ProjectPreprocessor)
    worker.cfg = {"max_error_backoff_seconds": 20}
    worker._stats_lock = threading.Lock()
    worker._stats = {"errors": 0, "yields": 0}
    worker._project_row = lambda _root: (_ for _ in ()).throw(OSError("synthetic DB read failure"))
    written = {}
    worker._set_project = lambda _root, **kwargs: written.update(kwargs)
    error = RuntimeError("synthetic provider failure")
    error.retry_after_seconds = 2

    worker._defer_project_step("fixture", error, 0.1)

    assert written["status"] == "waiting"
    assert "synthetic provider failure" in written["last_error"]
    assert "stats_json" not in written


def test_status_snapshot_cache_avoids_reopening_large_indexes_for_three_seconds(tmp_path: Path) -> None:
    pre, _, _ = _status_preprocessor(tmp_path, project_count=2)
    original_connect = pre._connect
    connect_calls = 0

    def counted_connect() -> sqlite3.Connection:
        nonlocal connect_calls
        connect_calls += 1
        return original_connect()

    pre._connect = counted_connect
    pre.status()
    assert connect_calls == 1

    pre._status_cache["__all__"]["time"] -= 2.0
    pre.status()
    assert connect_calls == 1

    pre._status_cache["__all__"]["time"] -= 1.1
    pre.status()
    assert connect_calls == 2


def test_status_keeps_sqlite_index_error_fallback(tmp_path: Path) -> None:
    pre, roots, _ = _status_preprocessor(tmp_path)
    pre.code_index = _MissingFilesIndex()

    result = pre.status(root=roots[1])

    assert result["success"] is True
    assert len(result["projects"]) == 1
    assert result["projects"][0]["root"] == roots[1]
    assert result["projects"][0]["phase_progress_pct"] is None
    assert result["projects"][0]["active_detail"] == "AST symbol extraction · progress unavailable"


def test_inventory_does_not_report_previous_generation_as_current_progress(tmp_path: Path) -> None:
    pre, roots, _ = _status_preprocessor(tmp_path, project_count=2)
    with closing(pre._connect()) as con:
        con.execute("UPDATE projects SET status='running',phase='inventory' WHERE root=?", (roots[1],))
        con.commit()
    project = pre.status(root=roots[1])["projects"][0]
    assert project["files"] > 0  # Previous inventory remains available.
    assert project["phase_progress_measured"] is False
    assert project["phase_progress_pct"] is None
    assert project["phase_progress_counts"] is None
    assert project["active_detail"] == "Discovering file inventory · total unknown"


@pytest.mark.parametrize("broken", ["{private broken checkpoint", "[]", "null"])
def test_unreadable_project_checkpoint_does_not_break_other_status_pages(tmp_path: Path, broken: str) -> None:
    from types import SimpleNamespace
    from local_ai_hub.repo_tools import RepositoryTools

    roots = [tmp_path / name for name in ("one", "two")]
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "fs_watcher_enabled": False,
                                 "require_project_markers": False, "reject_temp_projects": False}}
    pre = ProjectPreprocessor(config, None, SimpleNamespace(workspace_id=str),
                              SimpleNamespace(background_allowed=lambda: False), None, RepositoryTools(config))
    pre.enabled = True
    try:
        for root in roots:
            root.mkdir()
            assert pre.register(str(root))["success"]
        with closing(pre._connect()) as con:
            con.execute("UPDATE projects SET stats_json=?,status='queued',phase='inventory',paused=0 WHERE root=?", (broken, str(roots[0])))
            con.commit()
        projects = {p["root"]: p for p in pre.status()["projects"]}
        failed = projects[str(roots[0])]
        assert failed["status"] == "error" and failed["paused"] is False
        assert failed["error_code"] == "project_stats_unreadable"
        assert failed["recovery_action"] == "inspect_unknown_outcome"
        assert failed["phase_progress_pct"] is None and failed["phase_progress_counts"] is None
        assert projects[str(roots[1])]["status"] != "error"
        assert broken not in str(failed)
        assert pre._claim_project_step(str(roots[0]), "inventory") is False
        assert pre.resume(str(roots[0]))["error_code"] == "project_stats_unreadable"
        with closing(pre._connect()) as con:
            before = tuple(con.execute("SELECT stats_json,status,paused,phase,inventory_request_generation FROM projects WHERE root=?", (str(roots[0]),)).fetchone())
            assert before[:3] == (broken, "error", 1)
        pre.resume()
        with closing(pre._connect()) as con:
            after = tuple(con.execute("SELECT stats_json,status,paused,phase,inventory_request_generation FROM projects WHERE root=?", (str(roots[0]),)).fetchone())
            assert after == before
    finally:
        pre.close()


def test_rag_workspace_stats_limits_counts_to_requested_workspaces(tmp_path: Path) -> None:
    db_path = tmp_path / "rag.sqlite3"
    with closing(sqlite3.connect(db_path)) as con:
        con.execute("CREATE TABLE files(workspace TEXT, path TEXT)")
        con.execute("CREATE TABLE chunks(workspace TEXT, path TEXT, embedding TEXT)")
        con.execute("CREATE TABLE rag_meta(key TEXT PRIMARY KEY, value TEXT)")
        con.executemany(
            "INSERT INTO files(workspace, path) VALUES(?, ?)",
            [("wanted", "a.py"), ("wanted", "b.py"), ("wanted", "empty.py"), ("unrelated", "other.py")],
        )
        con.executemany(
            "INSERT INTO chunks(workspace, path, embedding) VALUES(?, ?, ?)",
            [
                ("wanted", "a.py", "[0.1,0.2]"),
                ("wanted", "a.py", "[]"),
                ("wanted", "b.py", "[0.3,0.4]"),
                ("unrelated", "other.py", "[0.5,0.6]"),
            ],
        )
        con.executemany(
            "INSERT INTO rag_meta(key, value) VALUES(?, ?)",
            [
                (RAGStore._workspace_index_generation_key("wanted"), "7"),
                (RAGStore._workspace_read_uncertainty_key("wanted"), '["a.py","b.py","a.py"]'),
                (RAGStore._workspace_index_generation_key("known-empty"), "0"),
                (RAGStore._workspace_index_generation_key("corrupt-generation"), "unknown"),
            ],
        )
        con.commit()

    queries: list[str] = []
    rag = object.__new__(RAGStore)

    def connect() -> sqlite3.Connection:
        con = sqlite3.connect(db_path)
        con.set_trace_callback(queries.append)
        return con

    rag._connect = connect

    assert rag.workspace_stats(["wanted", "missing", "known-empty", "corrupt-generation"]) == {
        "wanted": {
            "chunks": 3,
            "files": 3,
            "chunked_files": 2,
            "vector_chunks": 2,
            "empty_chunks": 1,
            "fully_indexed": False,
            "index_generation": 7,
            "read_uncertain_files": 2,
            "coverage_observed": True,
        },
        "missing": {"coverage_observed": False, "index_generation": 0},
        "known-empty": {"coverage_observed": True, "vector_chunks": 0, "empty_chunks": 0, "index_generation": 0},
        "corrupt-generation": {
            "coverage_observed": True, "vector_chunks": 0, "empty_chunks": 0,
            "index_generation": None,
        },
    }
    metadata_selects = [
        sql for sql in queries
        if sql.lower().startswith("select key, value from rag_meta where key in (")
    ]
    assert len(metadata_selects) == 1


    queries.clear()
    observed = rag.workspace_stats(["wanted"], include_vector_coverage=False)
    assert observed == {"wanted": {
        "chunks": 3, "files": 3, "chunked_files": 2,
        "index_generation": 7, "read_uncertain_files": 2, "coverage_observed": True,
    }}
    assert all("embedding" not in sql.lower() for sql in queries)


def test_file_card_generation_respects_configured_batch_limit():
    class _ObservedBatch(Exception):
        pass

    preprocessor = ProjectPreprocessor.__new__(ProjectPreprocessor)
    preprocessor.config = {"background_gpu": {"file_batch_size": 8}}
    preprocessor.cfg = {"exclusive": {"enrich_stub_cards": False}}
    preprocessor._db_lock = threading.RLock()
    def connect():
        con = sqlite3.connect(":memory:")
        con.execute("CREATE TABLE file_refs(root TEXT, needs_hash INTEGER)")
        return con
    preprocessor._connect = connect
    observed: list[int] = []

    def observe(_root: str, batch_size: int, **_kwargs):
        observed.append(batch_size)
        raise _ObservedBatch

    preprocessor._find_next_files = observe
    try:
        preprocessor._step_file_card({"root": "C:/repo"})
    except _ObservedBatch:
        pass

    assert observed == [8]


def test_metadata_only_worktree_alias_is_not_content_ready(tmp_path: Path) -> None:
    worktrees = tmp_path / ".codex" / "worktrees"
    worktrees.mkdir(parents=True)
    pre, roots, _ = _status_preprocessor(worktrees, project_count=2)
    (Path(roots[0]) / ".serena").mkdir()
    with closing(pre._connect()) as con:
        con.execute("UPDATE projects SET paused=1 WHERE root=?", (roots[0],))
        con.execute("UPDATE projects SET status='complete',phase='complete' WHERE root=?", (roots[1],))
        con.execute("DELETE FROM file_refs WHERE root=?", (roots[1],))
        con.commit()

    snapshot = pre.status()
    projects = {item["root"]: item for item in snapshot["projects"]}
    alias, empty = projects[roots[0]], projects[roots[1]]
    assert alias["status"] == "stale"
    assert alias["paused"] is True
    assert alias["recovery_action"] == "restore_project_access"
    assert alias["overall_progress_pct"] == 0.0
    assert alias["phase_progress_measured"] is False
    assert alias["is_worktree"] is False
    assert alias["content_state"] == "metadata_only_alias"
    assert alias["content_ready"] is False
    assert empty["status"] == "complete"
    assert empty["overall_progress_pct"] == 100.0
    assert empty["content_state"] == "empty"
    assert empty["content_ready"] is False
    assert snapshot["content_ready_projects"] == 0
    assert snapshot["empty_projects"] == 1
    assert snapshot["metadata_only_aliases"] == 1
    assert snapshot["queue_summary"]["paused_projects"] == 1
    assert snapshot["status_counts"] == {"stale": 1, "complete": 1}
    assert "metadata" in snapshot["global_diagnostic"]


def test_serena_metadata_outside_worktrees_does_not_invalidate_project(tmp_path: Path) -> None:
    pre, roots, _ = _status_preprocessor(tmp_path, project_count=1)
    (Path(roots[0]) / ".serena").mkdir()
    assert pre.status()["projects"][0]["status"] == "complete"


def test_content_ready_requires_completed_hashed_inventory(tmp_path: Path) -> None:
    pre, roots, _ = _status_preprocessor(tmp_path, project_count=2)
    with closing(pre._connect()) as con:
        con.execute("UPDATE file_refs SET needs_hash=0,content_hash='hash-2',card_key='card-2' WHERE root=? AND path='two.py'", (roots[0],))
        con.commit()
    snapshot = pre.status()
    projects = {item["root"]: item for item in snapshot["projects"]}
    assert projects[roots[0]]["content_state"] == "indexed"
    assert projects[roots[0]]["content_ready"] is True
    assert projects[roots[1]]["content_state"] == "pending"
    assert snapshot["content_ready_projects"] == 1


def test_restored_complete_row_with_missing_inventory_is_not_ready(tmp_path: Path) -> None:
    pre, roots, _ = _status_preprocessor(tmp_path, project_count=1)
    with closing(pre._connect()) as con:
        con.execute("UPDATE file_refs SET needs_hash=1,content_hash='',card_key=NULL WHERE path='two.py'")
        con.commit()
    project = pre.status(root=roots[0])["projects"][0]
    assert project["status"] == "stale"
    assert project["phase"] == "inventory"
    assert project["content_ready"] is False
    assert project["overall_progress_pct"] < 100
    assert project["recovery_action"] == "preprocess_refresh"
    assert project["error_code"] == "inventory_incomplete"


def test_uninspectable_worktree_does_not_report_ready(tmp_path: Path, monkeypatch) -> None:
    worktrees = tmp_path / ".codex" / "worktrees"
    worktrees.mkdir(parents=True)
    pre, roots, _ = _status_preprocessor(worktrees, project_count=1)
    original_iterdir = Path.iterdir

    def inspect(path):
        if str(path) == roots[0]:
            raise PermissionError("inspection denied")
        return original_iterdir(path)

    monkeypatch.setattr(Path, "iterdir", inspect)
    project = pre.status()["projects"][0]
    assert project["status"] == "unavailable"
    assert project["overall_progress_pct"] == 0.0
    assert "could not be inspected" in project["active_detail"]
