from __future__ import annotations

from types import SimpleNamespace

from local_ai_hub import project_config


def test_git_common_dir_rejects_truncated_identity(monkeypatch, tmp_path):
    calls = []

    def truncated_git(argv, **kwargs):
        calls.append((list(argv), kwargs["max_output_bytes"]))
        return SimpleNamespace(
            returncode=0,
            stdout="C:/partial/.git",
            stderr="",
            stdout_truncated=True,
            stderr_truncated=False,
        )

    monkeypatch.setattr(project_config, "run_hidden", truncated_git)

    assert project_config._git_common_dir(tmp_path) is None
    assert calls == [(["git", "rev-parse", "--git-common-dir"], 8_000)]


def test_primary_worktree_discovery_rejects_partial_list(monkeypatch, tmp_path):
    root = tmp_path / "linked"
    root.mkdir()
    common = tmp_path / "custom-git-dir"
    common.mkdir()
    (root / ".git").write_text(f"gitdir: {tmp_path / 'worktrees' / 'linked'}\n", encoding="utf-8")
    fake_primary = tmp_path / "primary"
    fake_primary.mkdir()
    calls = []

    def truncated_git(argv, **kwargs):
        calls.append((list(argv), kwargs["max_output_bytes"]))
        return SimpleNamespace(
            returncode=0,
            stdout=f"worktree {fake_primary}\nHEAD {'a' * 40}\nbranch refs/heads/main\n",
            stderr="",
            stdout_truncated=True,
            stderr_truncated=False,
        )

    monkeypatch.setattr(project_config, "run_hidden", truncated_git)

    assert project_config._git_primary_worktree_root(root, common) is None
    assert calls == [(["git", "worktree", "list", "--porcelain"], 1_000_000)]
