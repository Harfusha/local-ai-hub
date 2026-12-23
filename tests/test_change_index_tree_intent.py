import subprocess

from local_ai_hub.change_index_tree import index_has_intent_to_add, index_tree_oid
from local_ai_hub.split_changes import _git_snapshot_metadata


def test_intent_to_add_never_claims_an_exact_index_tree(tmp_path):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, stderr=subprocess.DEVNULL)

    git("init")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.invalid")
    (tmp_path / "base").write_text("base", encoding="utf-8")
    git("add", "base")
    git("commit", "-m", "base")
    (tmp_path / "empty").write_bytes(b"")
    git("add", "-N", "empty")
    intent_stage = git("ls-files", "--stage", "-z")
    assert index_has_intent_to_add(git)
    intent = _git_snapshot_metadata(git, tmp_path)
    assert intent["index_tree_oid"] == ""

    git("add", "empty")
    assert git("ls-files", "--stage", "-z") == intent_stage
    assert not index_has_intent_to_add(git)
    staged = _git_snapshot_metadata(git, tmp_path)
    actual = git("write-tree").decode().strip()
    assert staged["index_tree_oid"] == actual
    assert index_tree_oid(intent_stage, staged["head"]) == actual
    assert intent["index_digest"] != staged["index_digest"]
