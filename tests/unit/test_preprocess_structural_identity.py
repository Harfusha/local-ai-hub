"""Incremental topology updates must agree with full inventory identity."""

from types import SimpleNamespace

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools


def test_incremental_topology_identity_matches_full_scan(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "first.py").write_text("value = 1\n", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "require_project_markers": False,
                                "reject_temp_projects": False, "fs_watcher_enabled": False}}
    pre = ProjectPreprocessor(config, SimpleNamespace(), SimpleNamespace(workspace_id=str),
                              SimpleNamespace(background_allowed=lambda: False), SimpleNamespace(),
                              RepositoryTools(config))
    pre.enabled = True
    monkeypatch.setattr(pre, "_yield", lambda: False)
    try:
        assert pre.register(str(root))["success"]
        assert pre._step_inventory(dict(pre._project_row(str(root))))
        (root / "second.py").write_text("value = 2\n", encoding="utf-8")
        assert pre._step_incremental_inventory(dict(pre._project_row(str(root))), {"second.py"})
        incremental = pre._project_row(str(root))["structural_hash"]
        assert pre._step_inventory(dict(pre._project_row(str(root))))
        assert pre._project_row(str(root))["structural_hash"] == incremental
    finally:
        pre.close()


def test_small_dirty_batch_uses_whole_project_for_major_ratio(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    for number in range(20):
        (root / f"file_{number}.py").write_text("value = 1\n", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")},
              "preprocessing": {"enabled": False, "require_project_markers": False,
                                "reject_temp_projects": False, "fs_watcher_enabled": False,
                                "major_change_ratio_min_files": 2, "major_change_ratio": 0.5}}
    pre = ProjectPreprocessor(config, SimpleNamespace(), SimpleNamespace(workspace_id=str),
                              SimpleNamespace(background_allowed=lambda: False), SimpleNamespace(),
                              RepositoryTools(config))
    pre.enabled = True
    monkeypatch.setattr(pre, "_yield", lambda: False)
    try:
        assert pre.register(str(root))["success"]
        assert pre._step_inventory(dict(pre._project_row(str(root))))
        generation = pre._project_row(str(root))["generation"]
        for number in (0, 1):
            (root / f"file_{number}.py").write_text("value = 2\n", encoding="utf-8")
        assert pre._step_incremental_inventory(dict(pre._project_row(str(root))), {"file_0.py", "file_1.py"})
        assert pre._project_row(str(root))["generation"] == generation
    finally:
        pre.close()
