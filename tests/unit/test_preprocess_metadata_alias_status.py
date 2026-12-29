"""Regression tests for metadata-only registered worktree status."""

import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from local_ai_hub.preprocess_status import (
    _metadata_only_worktree_alias,
    derive_preprocess_status,
    format_global_diagnostic,
    project_directory_available,
)


def test_codex_metadata_only_folder_is_distinct_from_empty_project(tmp_path: Path) -> None:
    root = tmp_path / ".codex" / "worktrees" / "alias" / ".local-ai-hub"
    root.mkdir(parents=True)
    assert _metadata_only_worktree_alias(str(root)) is False
    (root / ".serena").mkdir()
    assert _metadata_only_worktree_alias(str(root)) is True
    (root / "README.md").write_text("project", encoding="utf-8")
    assert _metadata_only_worktree_alias(str(root)) is False


def test_real_project_and_serena_file_are_not_worktree_aliases(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    (root / ".serena").mkdir()
    assert _metadata_only_worktree_alias(str(root)) is False
    alias = tmp_path / ".codex" / "worktrees" / "alias"
    alias.mkdir(parents=True)
    (alias / ".serena").write_text("not a directory", encoding="utf-8")
    assert _metadata_only_worktree_alias(str(alias)) is False


def test_uninspectable_alias_is_unknown(tmp_path: Path) -> None:
    root = tmp_path / ".codex" / "worktrees" / "alias"
    with patch.object(Path, "iterdir", side_effect=PermissionError):
        assert _metadata_only_worktree_alias(str(root)) is None
    assert project_directory_available(str(root)) is False


def test_global_status_does_not_count_stale_alias_as_complete() -> None:
    projects = [{"status": "complete", "project": "real"}, {"status": "stale", "project": "alias"}]
    message = format_global_diagnostic(enabled=True, is_paused=False, projects=projects, bg_allowed=True)
    assert "metadata" in message
    assert "100%" not in message


def test_status_projection_marks_only_metadata_alias_stale(tmp_path: Path, monkeypatch) -> None:
    real = tmp_path / "checkout"
    empty = tmp_path / "new-project"
    alias = tmp_path / ".codex" / "worktrees" / "alias" / ".local-ai-hub"
    missing = tmp_path / "deleted-project"
    for root in (real, empty, alias):
        root.mkdir(parents=True)
    (alias / ".serena").mkdir()
    (real / "README.md").write_text("project", encoding="utf-8")

    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.execute("CREATE TABLE projects(root, status, phase, workspace, updated_at, stats_json, last_complete_at, last_error)")
    con.executemany("INSERT INTO projects VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [
        (str(real), "complete", "complete", "real", 0, "{}", 0, ""),
        (str(empty), "queued", "inventory", "new", 0, "{}", 0, ""),
        (str(alias), "complete", "complete", "alias", 0, "{}", 0, ""),
        (str(missing), "complete", "complete", "missing", 0, "{}", 0, ""),
    ])
    con.execute("ALTER TABLE projects ADD COLUMN retry_after REAL DEFAULT 0")
    con.execute("ALTER TABLE projects ADD COLUMN next_check_at REAL DEFAULT 0")
    con.execute("ALTER TABLE projects ADD COLUMN paused INTEGER DEFAULT 0")
    monkeypatch.setattr("local_ai_hub.preprocess_status.fetch_rag_workspace_stats", lambda *a: None)
    monkeypatch.setattr("local_ai_hub.preprocess_status.fetch_file_and_external_counts",
                        lambda **kw: ({str(alias): (55, 55, 55, 55)}, {}, {}, {}, {}, {}))
    monkeypatch.setattr("local_ai_hub.preprocess_status.fetch_derived_index_counts", lambda *a: ({}, {}, {}))
    monkeypatch.setattr("local_ai_hub.preprocess_status.fetch_index_file_counts", lambda *a: {})
    monkeypatch.setattr("local_ai_hub.preprocess_status.calculate_speed_and_eta", lambda **kw: ("idle", "—", 0))
    monkeypatch.setattr("local_ai_hub.preprocess_status.format_status_details", lambda **kw: (False, "", "", None, False))
    preprocessor = SimpleNamespace(_connect=lambda: con, PHASES=("inventory", "complete"), enabled=True)
    result = derive_preprocess_status(preprocessor)
    projects = {p["root"]: p for p in result["projects"]}
    assert projects[str(real)]["status"] == "complete"
    assert projects[str(empty)]["status"] == "queued"
    assert projects[str(alias)]["status"] == "stale"
    assert projects[str(missing)]["status"] == "missing"
    assert projects[str(alias)]["overall_progress_pct"] == 0
    assert projects[str(alias)]["phase"] == "inventory"
    assert projects[str(alias)]["is_worktree"] is False
    assert result["status_counts"] == {"complete": 1, "queued": 1, "stale": 1, "missing": 1}
    assert "metadata" in result["global_diagnostic"]


def test_status_projection_distinguishes_unavailable_route_from_measured_empty_and_known_workspace(tmp_path: Path, monkeypatch) -> None:
    roots = {name: tmp_path / name for name in ("selected", "empty", "unknown", "route-only", "legacy", "malformed")}
    for root in roots.values():
        root.mkdir()
        (root / "README.md").write_text("synthetic project", encoding="utf-8")
    database = tmp_path / "status.sqlite3"
    con = sqlite3.connect(database)
    con.row_factory = sqlite3.Row
    con.execute("CREATE TABLE projects(root, status, phase, workspace, updated_at, stats_json, last_complete_at, last_error)")
    con.executemany("INSERT INTO projects VALUES (?, 'complete', 'complete', ?, 0, '{}', 0, '')", [(str(root),name) for name,root in roots.items()])
    con.execute("ALTER TABLE projects ADD COLUMN retry_after REAL DEFAULT 0")
    con.execute("ALTER TABLE projects ADD COLUMN next_check_at REAL DEFAULT 0")
    con.execute("ALTER TABLE projects ADD COLUMN paused INTEGER DEFAULT 0")
    con.commit()
    con.close()

    def connect():
        connection = sqlite3.connect(database)
        connection.row_factory = sqlite3.Row
        return connection
    monkeypatch.setattr("local_ai_hub.preprocess_status.fetch_rag_workspace_stats", lambda *a, **kwargs: {
        "selected": {"active_profile":"structural_e5", "route_epoch":3, "route_status":"unavailable",
                     "coverage_unknown":True, "fully_indexed":False},
        "empty": {"coverage_observed": True},
        "unknown": {},
        "route-only": {"active_profile":"legacy", "route_epoch":4},
        "legacy": {"files":7, "chunked_files":6, "chunks":19, "read_uncertain_files":0,
                   "active_profile":"legacy", "route_epoch":2},
        "malformed": {"files":None,"chunked_files":5,"chunks":False},
    })
    monkeypatch.setattr("local_ai_hub.preprocess_status.fetch_file_and_external_counts",
                        lambda **kw: ({}, {}, {}, {}, {}, {}))
    monkeypatch.setattr("local_ai_hub.preprocess_status.fetch_derived_index_counts", lambda *a, **kwargs: ({}, {}, {}))
    monkeypatch.setattr("local_ai_hub.preprocess_status.fetch_index_file_counts", lambda *a: {})
    monkeypatch.setattr("local_ai_hub.preprocess_status.calculate_speed_and_eta", lambda **kw: ("idle", "-", 0))
    monkeypatch.setattr("local_ai_hub.preprocess_status.format_status_details", lambda **kw: (False, "", "", None, False))
    preprocessor = SimpleNamespace(_connect=connect, PHASES=("inventory","complete"), enabled=True)
    global_result = derive_preprocess_status(preprocessor)
    assert global_result["rag_coverage_deferred"]
    assert all(row["rag_coverage_state"] == "unknown" for row in global_result["projects"])
    by_workspace = {}
    for name, root in roots.items():
        result = derive_preprocess_status(preprocessor, str(root))
        assert not result["rag_coverage_deferred"]
        by_workspace[name] = result["projects"][0]
    selected=by_workspace["selected"]
    fields=("rag_indexed_files","rag_chunked_files","rag_chunks","rag_read_uncertain_files")
    assert [selected[field] for field in fields]==[None,None,None,None]
    assert selected["rag_coverage_state"]=="unavailable" and selected["rag_active_profile"]=="structural_e5" and selected["rag_route_epoch"]==3
    assert [by_workspace["empty"][field] for field in fields]==[0,0,0,0] and by_workspace["empty"]["rag_coverage_state"]=="available"
    assert [by_workspace["unknown"][field] for field in fields]==[None,None,None,None]
    assert by_workspace["unknown"]["rag_coverage_state"]=="unknown"
    assert [by_workspace["route-only"][field] for field in fields]==[None,None,None,None]
    assert by_workspace["route-only"]["rag_coverage_state"]=="unknown"
    assert [by_workspace["legacy"][field] for field in fields]==[7,6,19,0] and by_workspace["legacy"]["rag_active_profile"]=="legacy"
    assert [by_workspace["malformed"][field] for field in fields]==[None,5,None,None] and by_workspace["malformed"]["rag_coverage_state"]=="unknown"
