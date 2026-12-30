from contextlib import closing
from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def test_parent_grace_period_remains_schedulable(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "reject_temp_projects": False}}
    rag = SimpleNamespace(workspace_id=lambda root: "workspace")
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(config, None, rag, scheduler, None, RepositoryTools(config))
    prep.enabled = True
    key = str(root.resolve())
    monkeypatch.setattr(prep, "_linked_worktree_parent", lambda root: "parent")
    monkeypatch.setattr(prep, "_parent_snapshot_is_current", lambda root: False)
    try:
        prep.register(key)
        assert prep._wait_for_parent_preprocessing(key)
        row = prep._project_row(key)
        assert row["status"] == "queued" and row["retry_after"] > 0
        assert prep._next_cpu_project(rebalance=False) is None
        with closing(prep._connect()) as con:
            con.execute("UPDATE projects SET retry_after=0,next_check_at=0 WHERE root=?", (key,))
            con.commit()
        assert prep._next_cpu_project(rebalance=False)["root"] == key
    finally:
        prep.close()
