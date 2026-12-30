from contextlib import closing
from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def test_failed_deterministic_batch_can_resume_after_cooldown(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "file.py").write_text("value = 1\n", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "reject_temp_projects": False}}
    rag = SimpleNamespace(workspace_id=lambda root: "workspace")
    scheduler = SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False)
    prep = ProjectPreprocessor(config, None, rag, scheduler, None, RepositoryTools(config))
    prep.enabled = True
    key = str(root.resolve())

    def fail_batch(*args):
        raise RuntimeError("temporary failure")

    try:
        prep.register(key)
        prep._step_inventory(dict(prep._project_row(key)))
        prep._step_hash(dict(prep._project_row(key)))
        prep._set_project(key, phase="deterministic", status="queued", retry_after=0)
        prep.deterministic = SimpleNamespace(prune=lambda *args: None, update_files_batch=fail_batch)
        monkeypatch.setattr(prep, "_prune_missing_file_refs", lambda *args: None)
        assert prep._step_deterministic(dict(prep._project_row(key)))
        row = prep._project_row(key)
        assert row["status"] == "queued" and row["retry_after"] > 0
        assert prep._next_cpu_project(rebalance=False) is None
        with closing(prep._connect()) as con:
            con.execute("UPDATE projects SET retry_after=0,next_check_at=0 WHERE root=?", (key,))
            con.commit()
        assert prep._next_cpu_project(rebalance=False)["phase"] == "deterministic"
    finally:
        prep.close()
