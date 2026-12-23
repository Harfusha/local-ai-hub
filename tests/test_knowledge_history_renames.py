import subprocess

from local_ai_hub.knowledge_history import record_history


def test_history_follows_committed_rename_in_head_ancestry(tmp_path):
    def git(*args):
        return subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True,
                              text=True).stdout.strip()

    git("init")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.invalid")
    (tmp_path / "old.json").write_text('{"rule":"paid"}\n', encoding="utf-8")
    git("add", "old.json")
    git("commit", "-m", "original")
    original = git("rev-parse", "HEAD")
    git("mv", "old.json", "new.json")
    git("commit", "-m", "rename")
    result = record_history(tmp_path, "new.json")
    assert result["status"] == "available"
    assert result["rename_detection"] == "git_similarity_50_percent"
    assert [entry["commit"] for entry in result["commits"]][-1] == original
