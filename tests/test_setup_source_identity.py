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


def test_candidate_runtime_overlay_rejects_subset_without_copying_old_bytes(tmp_path):
    import json
    import shutil

    source = tmp_path / "source"
    source.mkdir()
    package = source / "src" / "local_ai_hub"
    package.mkdir(parents=True)
    (package / "preprocess.py").write_text("class ProjectPreprocessor:\n    pass\n", encoding="utf-8")
    (package / "background_gpu.py").write_text("base = True\n", encoding="utf-8")
    (package / "old_helper.py").write_text("base = True\n", encoding="utf-8")
    git(source, "init")
    git(source, "config", "user.name", "Test")
    git(source, "config", "user.email", "test@example.invalid")
    git(source, "add", ".")
    git(source, "commit", "-m", "initial")
    revision = git(source, "rev-parse", "HEAD")

    install = tmp_path / "install"
    shutil.copytree(source / "src", install / "src")
    old = install / "src" / "local_ai_hub"
    overlay = "class ProjectPreprocessor:\n    def __init__(self, *, model_pipeline=None):\n        pass\n"
    (old / "preprocess.py").write_text(overlay, encoding="utf-8")
    (old / "background_gpu.py").write_text("old = True\n", encoding="utf-8")
    (old / "added.py").write_text("added = True\n", encoding="utf-8")
    (old / "old_helper.py").unlink()
    (install / "setup-report.json").write_text(json.dumps({"source_revision": revision}), encoding="utf-8")
    (package / "background_gpu.py").write_text("new = True\n", encoding="utf-8")

    before = git(source, "status", "--porcelain")
    with pytest.raises(RuntimeError, match="Candidate update would drop previous runtime overlay paths") as error:
        setup.verify_candidate_runtime_overlay(source, install, revision)
    for name in ("preprocess.py", "added.py", "old_helper.py"):
        assert f"src/local_ai_hub/{name}" in str(error.value)
    assert git(source, "status", "--porcelain") == before
    assert (old / "preprocess.py").read_text(encoding="utf-8") == overlay
    assert not (old / "old_helper.py").exists()

    # Supply the complete reviewed candidate; unrelated modified files outside
    # the runtime package need not be included by this particular guard.
    (package / "preprocess.py").write_text(overlay, encoding="utf-8")
    (package / "added.py").write_bytes((old / "added.py").read_bytes())
    (package / "old_helper.py").unlink()
    setup.verify_candidate_runtime_overlay(source, install, revision)

    # The same bytes incorporated into a newer committed base need not be
    # copied into the candidate again.
    git(source, "add", ".")
    git(source, "commit", "-m", "adopt previous overlay")
    current = git(source, "rev-parse", "HEAD")
    (package / "background_gpu.py").write_text("newer = True\n", encoding="utf-8")
    setup.verify_candidate_runtime_overlay(source, install, current)


def test_candidate_runtime_overlay_fresh_and_unknown_prior(tmp_path):
    source, install = tmp_path / "source", tmp_path / "install"
    setup.verify_candidate_runtime_overlay(source, install, "a" * 40)
    (install / "src" / "local_ai_hub").mkdir(parents=True)
    with pytest.raises(RuntimeError, match="Cannot verify the previous candidate runtime baseline"):
        setup.verify_candidate_runtime_overlay(source, install, "a" * 40)
