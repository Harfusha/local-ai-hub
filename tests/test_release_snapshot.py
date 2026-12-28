import hashlib
import shutil
import subprocess

import pytest

from tools import verify_release_snapshot as snapshot


def test_copied_snapshot_rejects_transient_content_and_inventory_changes(tmp_path):
    snapshot_dir = tmp_path / "snapshot"
    snapshot_dir.mkdir()
    target = snapshot_dir / "source.py"
    target.write_bytes(b"captured")
    hashes = {"source.py": hashlib.sha256(b"captured").hexdigest()}
    snapshot._verify_copied_snapshot(snapshot_dir, hashes)
    target.write_bytes(b"transient")
    with pytest.raises(ValueError, match="differs from captured candidate: source.py"):
        snapshot._verify_copied_snapshot(snapshot_dir, hashes)
    target.write_bytes(b"captured")
    (snapshot_dir / "extra.py").write_bytes(b"unexpected")
    with pytest.raises(ValueError, match="differs from captured candidate: extra.py"):
        snapshot._verify_copied_snapshot(snapshot_dir, hashes)
    with pytest.raises(ValueError, match="inventory differs"):
        snapshot._verify_copied_snapshot(snapshot_dir, {
            **hashes, "extra.py": hashlib.sha256(b"unexpected").hexdigest(), "missing.py": "a" * 64,
        })


def test_copy_git_visible_preserves_worktree_and_excludes_ignored(tmp_path):
    if not shutil.which("git"):
        pytest.skip("Git unavailable")
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    (root / "tracked.txt").write_text("index", encoding="utf-8")
    (root / "deleted.txt").write_text("old", encoding="utf-8")
    subprocess.run(["git", "add", "tracked.txt", "deleted.txt"], cwd=root, check=True)
    (root / "tracked.txt").write_text("working", encoding="utf-8")
    (root / "deleted.txt").unlink()
    (root / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
    (root / "ignored.txt").write_text("private", encoding="utf-8")
    (root / "ž space.txt").write_text("new", encoding="utf-8")
    destination = tmp_path / "snapshot"
    destination.mkdir()
    assert snapshot._copy_git_visible(root, destination) == 3
    assert (destination / "tracked.txt").read_text(encoding="utf-8") == "working"
    assert (destination / "ž space.txt").read_text(encoding="utf-8") == "new"
    assert not (destination / "ignored.txt").exists()
    assert not (destination / "deleted.txt").exists()
    with pytest.raises(ValueError, match="outside"):
        snapshot._copy_git_visible(root, root / "snapshot")


@pytest.mark.parametrize(
    ("source_other_ok", "other_count", "strict_ok", "changed", "expected"),
    [(True, 0, True, False, True), (False, 0, True, False, False),
     (True, 1, True, False, False), (True, 0, False, False, False),
     (True, 0, True, True, False)],
)
def test_snapshot_never_waives_other_failures(
    tmp_path, monkeypatch, source_other_ok, other_count, strict_ok, changed, expected,
):
    identities = iter([{"head": "head", "sha256": "before", "file_content_sha256": {}},
                       {"head": "head", "sha256": "after" if changed else "before", "file_content_sha256": {}}])
    monkeypatch.setattr(snapshot, "candidate_identity", lambda root, **kwargs: next(identities))
    monkeypatch.setattr(snapshot, "_copy_git_visible", lambda root, destination: 0)

    def checks(root, **kwargs):
        if kwargs.get("strict_tree"):
            return {"success": strict_ok, "errors": [] if strict_ok else ["strict failure"],
                    "checks": [{"name": "strict-check", "ok": strict_ok}]}
        return {"errors": ["hygiene"] + ([] if source_other_ok else ["version failure"]), "checks": [
            {"name": "workspace-hygiene", "ok": False,
             "violations": ["hygiene"],
             "git_visibility": {"status": "complete", "other_count": other_count}},
            {"name": "version-consistency", "ok": source_other_ok},
        ]}

    monkeypatch.setattr(snapshot, "run_checks", checks)
    result = snapshot.verify_snapshot(tmp_path / "repo", tmp_path)
    assert result["success"] is expected
    assert result["candidate"]["unchanged"] is not changed
    assert result["candidate_after"]["sha256"] == ("after" if changed else "before")
