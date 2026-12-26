from local_ai_hub.preprocess_status import _metadata_only_worktree_alias


def test_generated_plan_lock_and_empty_screenshots_are_not_a_checkout(tmp_path):
    root = tmp_path / ".codex" / "worktrees" / "old" / "project"
    (root / ".serena").mkdir(parents=True)
    lock = root / ".local-ai-hub" / "local" / "repo-plan-storage.lock"
    lock.parent.mkdir(parents=True)
    lock.write_text("1", encoding="utf-8")
    (lock.parent / "intents").mkdir()
    screenshots = root / "screenshots"
    screenshots.mkdir()
    assert _metadata_only_worktree_alias(str(root)) is True
    (screenshots / "capture.png").write_bytes(b"image")
    assert _metadata_only_worktree_alias(str(root)) is False
    (screenshots / "capture.png").unlink()
    (lock.parent / "project-data.json").write_text("{}", encoding="utf-8")
    assert _metadata_only_worktree_alias(str(root)) is False


def test_git_marker_or_source_prevents_metadata_classification(tmp_path):
    root = tmp_path / ".codex" / "worktrees" / "real" / "project"
    (root / ".serena").mkdir(parents=True)
    (root / ".git").write_text("gitdir: example", encoding="utf-8")
    assert _metadata_only_worktree_alias(str(root)) is False
