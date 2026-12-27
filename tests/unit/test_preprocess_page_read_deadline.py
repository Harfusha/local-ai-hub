import sqlite3
from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_project_page import preprocessing_projects_page
from local_ai_hub.repo_tools import RepositoryTools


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
        status, page = preprocessing_projects_page(pre, config=config, offset=0, limit=1, revision=None)
        assert status == 200 and page["projects"][0]["root"] == str(root)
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
