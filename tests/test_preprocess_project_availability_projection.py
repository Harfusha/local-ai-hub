from contextlib import closing
from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_status import _metadata_only_worktree_alias


@pytest.mark.parametrize("with_metadata", [False, True])
def test_empty_project_is_not_a_metadata_only_alias(tmp_path, with_metadata):
    root = tmp_path / ".codex" / "worktrees" / "new" / "project"
    root.mkdir(parents=True)
    if with_metadata:
        (root / ".serena").mkdir()
        (root / "README.md").write_text("Project", encoding="utf-8")
    assert _metadata_only_worktree_alias(str(root)) is False


def test_project_projection_does_not_count_stale_or_missing_checkouts(tmp_path, monkeypatch):
    from local_ai_hub import preprocess_status

    alias = tmp_path / ".codex" / "worktrees" / "old" / "project"
    (alias / ".serena").mkdir(parents=True)
    missing = tmp_path / "missing"
    empty = tmp_path / "new"
    empty.mkdir()
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    inaccessible = tmp_path / "inaccessible"
    inaccessible.mkdir()
    available = preprocess_status.project_directory_available
    monkeypatch.setattr(
        preprocess_status, "project_directory_available",
        lambda root: None if root == str(inaccessible) else available(root),
    )
    preprocessor = ProjectPreprocessor(
        {"server": {"state_dir": str(tmp_path / "state")}, "preprocessing": {"enabled": False}},
        services=None, rag=None,
        scheduler=SimpleNamespace(background_allowed=lambda: True, foreground_busy=lambda: False),
        runtime=None, repo_tools=None,
    )
    try:
        with closing(preprocessor._connect()) as con:
            for root in (alias, missing, empty, inaccessible):
                con.execute(
                    "INSERT INTO projects(root, workspace, status, phase, stats_json, registered_at, updated_at) VALUES (?, ?, 'complete', 'complete', '{}', 0, 0)",
                    (str(root), str(root)),
                )
            con.execute(
                "INSERT INTO projects(root, workspace, status, phase, stats_json, registered_at, updated_at) VALUES (?, ?, 'queued', 'inventory', '{}', 0, 0)",
                (str(fresh), str(fresh)),
            )
            con.commit()
        projects = {p["root"]: p for p in preprocessor.status()["projects"]}
        assert projects[str(alias)]["status"] == "stale"
        assert projects[str(missing)]["status"] == "missing"
        assert projects[str(inaccessible)]["status"] == "unavailable"
        for root in (alias, missing, inaccessible):
            assert projects[str(root)]["phase"] == "inventory"
            assert projects[str(root)]["overall_progress_pct"] == 0
        assert projects[str(empty)]["status"] == "complete"
        assert projects[str(empty)]["overall_progress_pct"] == 100
        assert projects[str(fresh)]["status"] == "queued"
        assert projects[str(fresh)]["overall_progress_pct"] < 100
    finally:
        preprocessor._write_actor.stop()
        preprocessor._cpu_pool.shutdown()
        preprocessor._exclusive_cpu_pool.shutdown()
