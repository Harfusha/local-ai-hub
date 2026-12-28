"""Policy changes during a watcher batch must defer to a full inventory."""

from contextlib import closing
from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def test_policy_drift_during_incremental_hash_does_not_publish(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    source = root / "private.py"
    source.write_text("value = 1\n", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "require_project_markers": False,
                                "reject_temp_projects": False, "fs_watcher_enabled": False}}
    tools = RepositoryTools(config)
    pre = ProjectPreprocessor(config, SimpleNamespace(), SimpleNamespace(workspace_id=str),
                              SimpleNamespace(background_allowed=lambda: False), SimpleNamespace(), tools)
    pre.enabled = True
    monkeypatch.setattr(pre, "_yield", lambda: False)
    try:
        assert pre.register(str(root))["success"]
        assert pre._step_inventory(dict(pre._project_row(str(root))))
        with closing(pre._connect()) as con:
            original = tuple(con.execute("SELECT content_hash,needs_hash FROM file_refs WHERE root=? AND path=?",
                                         (str(root), "private.py")).fetchone())
        source.write_text("value = 2\n", encoding="utf-8")
        hash_file = tools._hash_file_only

        def change_policy(path):
            result = hash_file(path)
            (root / ".local-ai.toml").write_text('exclude_paths = ["private.py"]\n', encoding="utf-8")
            return result

        monkeypatch.setattr(tools, "_hash_file_only", change_policy)
        assert pre._step_incremental_inventory(dict(pre._project_row(str(root))), {"private.py"}) is False
        with closing(pre._connect()) as con:
            assert tuple(con.execute("SELECT content_hash,needs_hash FROM file_refs WHERE root=? AND path=?",
                                     (str(root), "private.py")).fetchone()) == original
        monkeypatch.setattr(tools, "_hash_file_only", hash_file)
        assert pre._step_inventory(dict(pre._project_row(str(root))))
        with closing(pre._connect()) as con:
            assert con.execute("SELECT 1 FROM file_refs WHERE root=? AND path=?",
                               (str(root), "private.py")).fetchone() is None
    finally:
        pre.close()
