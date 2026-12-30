from contextlib import closing
from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def test_unavailable_code_index_retry_remains_schedulable(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "reject_temp_projects": False}}
    rag = SimpleNamespace(workspace_id=lambda root: "workspace")
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(config, None, rag, scheduler, None, RepositoryTools(config))
    prep.enabled = True
    key = str(root.resolve())
    try:
        prep.register(key)
        prep._set_project(key, phase="code_index", status="queued", retry_after=0,
                          stats_json='{"code_index_retry":true}')
        assert prep._step_code_index(dict(prep._project_row(key)))
        row = prep._project_row(key)
        assert row["status"] == "queued" and row["retry_after"] > 0
        assert prep._next_cpu_project(rebalance=False) is None
        with closing(prep._connect()) as con:
            con.execute("UPDATE projects SET retry_after=0,next_check_at=0 WHERE root=?", (key,))
            con.commit()
        assert prep._next_cpu_project(rebalance=False)["phase"] == "code_index"
    finally:
        prep.close()
