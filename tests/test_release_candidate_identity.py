from pathlib import Path
import subprocess

import pytest

from tools import release_check


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


@pytest.fixture
def checkout(tmp_path):
    git(tmp_path, "init")
    git(tmp_path, "config", "user.name", "Test")
    git(tmp_path, "config", "user.email", "test@example.invalid")
    (tmp_path / "source.txt").write_text("original", encoding="utf-8")
    (tmp_path / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-m", "initial")
    return tmp_path


def test_candidate_binds_index_only_changes_without_worktree_or_head_changes(checkout):
    source = checkout / "source.txt"
    original_bytes = source.read_bytes()
    before = release_check.candidate_identity(checkout, include_file_fingerprints=True)
    assert release_check.candidate_identity(checkout)["sha256"] == before["sha256"]

    oid = subprocess.run(
        ["git", "hash-object", "-w", "--stdin"], cwd=checkout,
        input=b"alternate staged content", check=True, capture_output=True,
    ).stdout.decode("ascii").strip()
    git(checkout, "update-index", "--cacheinfo", f"100644,{oid},source.txt")

    after = release_check.candidate_identity(checkout, include_file_fingerprints=True)
    assert release_check.candidate_identity(checkout)["sha256"] == after["sha256"]
    assert source.read_bytes() == original_bytes
    assert after["head"] == before["head"]
    assert after["file_fingerprints"] == before["file_fingerprints"]
    assert after["index_entries"] != before["index_entries"]
    assert after["sha256"] != before["sha256"]


def test_candidate_identity_ignores_ambient_git_index_file(checkout, tmp_path, monkeypatch):
    import shutil

    alternate_index = tmp_path / "alternate.index"
    shutil.copyfile(checkout / ".git" / "index", alternate_index)
    before = release_check.candidate_identity(checkout)
    monkeypatch.setenv("GIT_INDEX_FILE", str(alternate_index))
    assert release_check.candidate_identity(checkout) == before

    oid = subprocess.run(
        ["git", "hash-object", "-w", "--stdin"], cwd=checkout,
        input=b"alternate staged content", check=True, capture_output=True,
    ).stdout.decode("ascii").strip()
    with monkeypatch.context() as patch:
        patch.delenv("GIT_INDEX_FILE", raising=False)
        git(checkout, "update-index", "--cacheinfo", f"100644,{oid},source.txt")

    assert release_check.candidate_identity(checkout)["sha256"] != before["sha256"]


def test_candidate_binds_staged_unstaged_and_untracked_content(checkout):
    original = release_check.candidate_identity(checkout)
    (checkout / "ignored.txt").write_text("local", encoding="utf-8")
    assert release_check.candidate_identity(checkout) == original
    (checkout / "source.txt").write_text("staged", encoding="utf-8")
    git(checkout, "add", "source.txt")
    staged = release_check.candidate_identity(checkout)
    assert staged != original
    (checkout / "source.txt").write_text("unstaged", encoding="utf-8")
    unstaged = release_check.candidate_identity(checkout)
    assert unstaged != staged
    (checkout / "new.txt").write_text("new", encoding="utf-8")
    untracked = release_check.candidate_identity(checkout)
    assert untracked != unstaged
    (checkout / "new.txt").write_text("changed", encoding="utf-8")
    assert release_check.candidate_identity(checkout) != untracked


def test_candidate_file_fingerprints_explain_changed_git_visible_paths(checkout):
    original = release_check.candidate_identity(checkout, include_file_fingerprints=True)
    assert set(original["file_fingerprints"]) == {".gitignore", "source.txt"}
    assert set(original["index_entries"]) == {".gitignore", "source.txt"}

    (checkout / "source.txt").write_text("changed", encoding="utf-8")
    changed = release_check.candidate_identity(checkout, include_file_fingerprints=True)

    assert original["file_fingerprints"]["source.txt"] != changed["file_fingerprints"]["source.txt"]
    assert original["file_fingerprints"][".gitignore"] == changed["file_fingerprints"][".gitignore"]


def test_candidate_rejects_nested_root(checkout):
    nested = checkout / "nested"
    nested.mkdir()
    with pytest.raises(ValueError, match="checkout root"):
        release_check.candidate_identity(nested)


def test_candidate_rejects_file_links_to_unbound_content(checkout, tmp_path_factory):
    outside = tmp_path_factory.mktemp("unbound") / "source.py"
    outside.write_text("original", encoding="utf-8")
    link = checkout / "linked.py"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("file symlink creation requires platform permission")
    with pytest.raises(ValueError, match="candidate file link"):
        release_check.candidate_identity(checkout)
    outside.write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="candidate file link"):
        release_check.candidate_identity(checkout)


def test_candidate_rejects_link_metadata_without_following_target(checkout, monkeypatch):
    import stat
    from types import SimpleNamespace

    link = checkout / "linked.py"
    link.write_text("placeholder", encoding="utf-8")
    original_lstat = Path.lstat

    def lstat(path, *args, **kwargs):
        if path == link:
            return SimpleNamespace(st_mode=stat.S_IFLNK | 0o777)
        return original_lstat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "lstat", lstat)
    with pytest.raises(ValueError, match="candidate file link"):
        release_check.candidate_identity(checkout)


def test_candidate_binding_failure_is_machine_readable(checkout, capsys):
    import json
    nested = checkout / "nested"
    nested.mkdir()
    assert release_check.main(["--root", str(nested), "--bind-candidate", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["errors"] == ["candidate binding failed: ValueError"]


def test_candidate_rejects_external_directory_link_as_json(checkout, tmp_path_factory, capsys):
    outside = tmp_path_factory.mktemp("outside")
    (outside / "data.txt").write_text("external", encoding="utf-8")
    try:
        (checkout / "linked").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("directory symlink creation requires platform permission")
    # Track a regular directory entry before replacing its parent with the link.
    (checkout / "linked").unlink()
    (checkout / "linked").mkdir()
    (checkout / "linked" / "data.txt").write_text("local", encoding="utf-8")
    git(checkout, "add", "linked/data.txt")
    (checkout / "linked" / "data.txt").unlink()
    (checkout / "linked").rmdir()
    (checkout / "linked").symlink_to(outside, target_is_directory=True)
    assert release_check.main(["--root", str(checkout), "--bind-candidate", "--json"]) == 1
    import json
    assert json.loads(capsys.readouterr().out)["errors"] == ["candidate binding failed: ValueError"]


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_candidate_binds_physical_bytes_hidden_from_git_diff(checkout, flag):
    git(checkout, "update-index", flag, "source.txt")
    before = release_check.candidate_identity(checkout)
    (checkout / "source.txt").write_text("hidden change", encoding="utf-8")
    assert subprocess.run(["git", "diff", "--quiet"], cwd=checkout).returncode == 0
    changed = release_check.candidate_identity(checkout)
    assert changed != before
    (checkout / "source.txt").unlink()
    assert release_check.candidate_identity(checkout) != changed


def test_release_check_fails_if_candidate_changes(checkout, monkeypatch, capsys):
    def checks(root, **kwargs):
        (root / "source.txt").write_text("changed during checks", encoding="utf-8")
        return {"success": True, "checks": [], "errors": []}

    monkeypatch.setattr(release_check, "run_checks", checks)
    assert release_check.main(["--root", str(checkout), "--bind-candidate", "--json"]) == 1
    import json
    result = json.loads(capsys.readouterr().out)
    assert result["candidate"]["unchanged"] is False
    assert result["errors"]
