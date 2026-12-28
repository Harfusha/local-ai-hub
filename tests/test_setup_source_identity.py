import subprocess
from pathlib import Path

import pytest

from tools import setup


def git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True,
                          text=True).stdout.strip()


@pytest.fixture
def source(tmp_path):
    git(tmp_path, "init")
    git(tmp_path, "config", "user.name", "Test")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    (tmp_path / "source.txt").write_text("original", encoding="utf-8")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "initial")
    return tmp_path, git(tmp_path, "rev-parse", "HEAD")


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_source_verification_rejects_hidden_changes(source, flag):
    root, revision = source
    git(root, "update-index", flag, "source.txt")
    assert setup.verify_source_revision(revision, source_root=root) == revision
    (root / "source.txt").write_text("hidden change", encoding="utf-8")
    assert not git(root, "status", "--porcelain")
    with pytest.raises(RuntimeError, match="hidden changes"):
        setup.verify_source_revision(revision, source_root=root)
    assert not git(root, "status", "--porcelain")


def test_source_verification_accepts_clean_and_rejects_untracked(source):
    root, revision = source
    assert setup.verify_source_revision(revision, source_root=root) == revision
    (root / "extra.txt").write_text("extra", encoding="utf-8")
    with pytest.raises(RuntimeError, match="dirty"):
        setup.verify_source_revision(revision, source_root=root)


def test_ignored_payload_is_allowed_only_for_same_install_root(source):
    root, revision = source
    (root / ".gitignore").write_text("plugins/\n", encoding="utf-8")
    git(root, "add", ".gitignore")
    git(root, "commit", "-m", "ignore local provider files")
    revision = git(root, "rev-parse", "HEAD")
    (root / "plugins").mkdir()
    (root / "plugins" / "local.toml").write_text("local = true", encoding="utf-8")
    with pytest.raises(RuntimeError, match="ignored files"):
        setup.verify_source_revision(revision, source_root=root, install_root=root / "other")
    assert setup.verify_source_revision(revision, source_root=root, install_root=root) == revision


def test_service_failure_report_distinguishes_committed_core(tmp_path, monkeypatch):
    reports = []
    monkeypatch.setattr(setup, "write_setup_report", lambda _root, report: reports.append(report) or tmp_path)
    setup.write_setup_failure_report(tmp_path, tmp_path / "state", stage="hub_restart", error="timeout",
                                     core_committed=True)
    assert reports[0]["recovery"] == {
        "core_transaction": "committed", "service_readiness": "unconfirmed",
        "automatic_rollback": "not_attempted",
    }
    assert reports[0]["failure"]["stage"] == "hub_restart"
def test_portable_source_recheck_preserves_explicit_development_mode(monkeypatch, tmp_path):
    from tools import setup

    calls = []
    monkeypatch.setattr(setup, "VERIFIED_SOURCE_REVISION", "a" * 40)
    monkeypatch.setattr(setup, "UPDATE_SOURCE_ROOT", tmp_path)
    monkeypatch.setattr(setup, "VERIFIED_ALLOW_DIRTY_SOURCE", True)
    monkeypatch.setattr(setup, "verify_source_revision", lambda revision, **kwargs: calls.append(kwargs))
    assert setup._verified_portable_source_root() == tmp_path
    assert calls[0]["allow_dirty_source"] is True
