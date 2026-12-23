import subprocess
from pathlib import Path

import pytest

from tools import setup


@pytest.mark.parametrize("success", [False, True])
def test_vulkan_setting_is_published_only_after_windows_accepts(monkeypatch, success):
    monkeypatch.delenv("OLLAMA_VULKAN", raising=False)

    def run(_command, **kwargs):
        assert kwargs["check"] is True
        if not success:
            raise subprocess.CalledProcessError(1, "powershell")

    monkeypatch.setattr(setup.subprocess, "run", run)
    monkeypatch.setattr(setup, "log", lambda _message: None)
    assert setup.configure_windows_ollama_vulkan() is success
    assert setup.os.environ.get("OLLAMA_VULKAN") == ("1" if success else None)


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
