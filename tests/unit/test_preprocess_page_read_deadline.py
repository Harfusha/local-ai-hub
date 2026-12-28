import sqlite3
from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_project_page import preprocessing_projects_page
from local_ai_hub.repo_tools import RepositoryTools


def test_page_limit_bounds_status_work():
    from unittest.mock import patch
    from local_ai_hub.registered_project_snapshot import RegisteredProjectRow, RegisteredProjectSnapshot
    from local_ai_hub import preprocess_project_page as pages

    rows = tuple(RegisteredProjectRow(f"/project/{i}", 1.0) for i in range(20))
    snapshot = RegisteredProjectSnapshot(20, rows, True, "a" * 64)
    def status(_pre, *, selected_roots, **kwargs):
        assert len(selected_roots) <= pages.MAX_STATUS_PAGE_SIZE
        return {"success": True, "projects": [{"root": root} for root in selected_roots], "queue_summary": {}}
    with patch.object(pages, "_authorized_snapshot", return_value=snapshot), patch(
        "local_ai_hub.preprocess_status._derive_preprocess_status", side_effect=status
    ):
        code, first = pages.preprocessing_projects_page(None, config={}, offset=0, limit=100, revision=None)
        assert code == 200 and first["next_offset"] == pages.MAX_STATUS_PAGE_SIZE
        code, second = pages.preprocessing_projects_page(None, config={}, offset=first["next_offset"], limit=100, revision="a" * 64)
        assert code == 200 and second["projects"][0]["root"] == rows[pages.MAX_STATUS_PAGE_SIZE].root


def test_status_page_uses_readonly_snapshot_and_reports_interruption(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "fs_watcher_enabled": False,
                                "require_project_markers": False, "reject_temp_projects": False}}
    pre = ProjectPreprocessor(config, None, SimpleNamespace(workspace_id=str),
                              SimpleNamespace(background_allowed=lambda: False), None, RepositoryTools(config))
    pre.enabled = True
    try:
        assert pre.register(str(root))["success"]
        original = pre._read_connection
        reads = []

        def read(*, deadline):
            connection = original(deadline=deadline)
            reads.append((deadline, connection.execute("PRAGMA query_only").fetchone()[0]))
            return connection

        monkeypatch.setattr(pre, "_read_connection", read)
        global_reads = []
        monkeypatch.setattr(pre, "ingestion_reuse_rate", lambda: global_reads.append(True) or 0.0)
        status, page = preprocessing_projects_page(pre, config=config, offset=0, limit=1, revision=None)
        assert status == 200 and page["projects"][0]["root"] == str(root)
        assert not global_reads
        assert len(reads) == 3 and all(query_only == 1 for _, query_only in reads)
        assert len({deadline for deadline, _ in reads}) == 1

        def interrupted(*, deadline):
            if reads:
                reads.pop()
                if not reads:
                    raise sqlite3.OperationalError("interrupted")
            return original(deadline=deadline)

        reads[:] = [1, 2]
        monkeypatch.setattr(pre, "_read_connection", interrupted)
        status, page = preprocessing_projects_page(pre, config=config, offset=0, limit=1, revision=None)
        assert status == 503 and page["error_code"] == "inventory_unavailable"
        assert page["retryable"] is True and "projects" not in page
    finally:
        pre.close()
