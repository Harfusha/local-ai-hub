from contextlib import closing
from unittest.mock import MagicMock

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def test_full_inventory_request_supersedes_dirty_path_batch(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "example.py").write_text("value = 1\n", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "reject_temp_projects": False, "fs_watcher_enabled": False}}
    repo = RepositoryTools(config)
    rag = MagicMock()
    rag.workspace_id.return_value = "workspace"
    prep = ProjectPreprocessor(config, services=MagicMock(), rag=rag, scheduler=MagicMock(), runtime=MagicMock(), repo_tools=repo)
    try:
        prep.enabled = True
        assert prep.register(str(root))["success"]
        assert prep.request_project_inventory(str(root))
        prep._yield = lambda: False
        prep._consume_dirty_paths = lambda _root: {"example.py"}
        prep._pending_stub_cards = lambda _root: False

        def unexpected_incremental(*args):
            raise AssertionError("full inventory must supersede incremental events")

        prep._step_incremental_inventory = unexpected_incremental
        with closing(prep._connect()) as con:
            row = dict(con.execute("SELECT * FROM projects WHERE root=?", (str(root.resolve()),)).fetchone())
        row["last_complete_at"] = 1
        row["force_refresh"] = 0  # Simulate the scheduler's older row.
        assert prep._step_inventory(row)
        with closing(prep._connect()) as con:
            request, completed = con.execute(
                "SELECT inventory_request_generation,inventory_completed_generation FROM projects WHERE root=?",
                (str(root.resolve()),),
            ).fetchone()
        assert request > 0 and completed == request
    finally:
        prep.close()
