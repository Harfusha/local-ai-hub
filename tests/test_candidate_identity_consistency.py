import subprocess

import pytest

from tools.release_check import candidate_identity
from tools.candidate_snapshot_check import capture_snapshot
from tools import candidate_snapshot_check


def test_candidate_identity_rejects_index_change_during_capture(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    run = subprocess.run

    def git(*args):
        return run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", *args],
                   cwd=root, check=True, capture_output=True)

    git("init", "--quiet", "-b", "master")
    (root / "tracked.txt").write_text("baseline", encoding="utf-8")
    git("add", "tracked.txt")
    git("commit", "--quiet", "-m", "baseline")
    (root / "new.txt").write_text("new", encoding="utf-8")
    assert candidate_identity(root)["sha256"]
    changed = False

    def racing_run(args, **kwargs):
        nonlocal changed
        if "--others" in args and not changed:
            changed = True
            git("add", "new.txt")
        return run(args, **kwargs)

    monkeypatch.setattr("tools.release_check.subprocess.run", racing_run)
    with pytest.raises(ValueError, match="Git state changed"):
        candidate_identity(root)


def test_snapshot_copies_only_bound_git_visible_content(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    def git(*args):
        subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", *args],
                       cwd=root, check=True, capture_output=True)

    git("init", "--quiet", "-b", "master")
    (root / "tracked.txt").write_text("baseline", encoding="utf-8")
    (root / "deleted.txt").write_text("old", encoding="utf-8")
    git("add", ".")
    git("commit", "--quiet", "-m", "baseline")
    (root / "deleted.txt").unlink()
    (root / "tracked.txt").write_text("dirty", encoding="utf-8")
    (root / "untracked.txt").write_text("new", encoding="utf-8")
    (root / ".git/info/exclude").write_text("ignored.txt\n", encoding="utf-8")
    (root / "ignored.txt").write_text("private", encoding="utf-8")
    destination = tmp_path / "snapshot"
    destination.mkdir()
    identity = capture_snapshot(root, destination)
    assert identity == candidate_identity(root, include_file_fingerprints=True)
    assert (destination / "tracked.txt").read_text(encoding="utf-8") == "dirty"
    assert (destination / "untracked.txt").read_text(encoding="utf-8") == "new"
    assert not (destination / "deleted.txt").exists()
    assert not (destination / "ignored.txt").exists()
    assert not (destination / ".git").exists()


@pytest.mark.parametrize("release_pass,mutate", [(False, False), (True, True), (True, False)])
def test_snapshot_distinguishes_source_release_and_mutation(monkeypatch, release_pass, mutate):
    identity = {"head": "fixture-head", "sha256": "fixture-sha"}

    def capture(root, destination, **kwargs):
        (destination / "source.txt").write_text("original", encoding="utf-8")
        return identity

    def checks(root, *, strict_tree=False):
        if strict_tree and mutate:
            (root / "source.txt").write_text("changed", encoding="utf-8")
        return {"success": release_pass if strict_tree else True}

    monkeypatch.setattr(candidate_snapshot_check, "capture_snapshot", capture)
    monkeypatch.setattr(candidate_snapshot_check, "candidate_identity", lambda *a, **k: identity)
    monkeypatch.setattr(candidate_snapshot_check, "run_checks", checks)
    result = candidate_snapshot_check.check_snapshot(None)
    assert result["source_checks"]["success"]
    assert result["release_checks"]["success"] is release_pass
    assert result["snapshot"]["unchanged"] is not mutate
    assert result["success"] is (release_pass and not mutate)
