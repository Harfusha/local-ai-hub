import subprocess
from types import SimpleNamespace

from local_ai_hub import knowledge_history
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


def test_history_rejects_truncated_git_output(tmp_path, monkeypatch):
    calls = []

    def run_hidden(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(stdout=b"partial", stdout_truncated=True)

    monkeypatch.setattr(knowledge_history, "run_hidden", run_hidden)
    result = record_history(tmp_path, "record.json")
    assert result == {"status": "unavailable", "commits": []}
    assert calls[0][1]["max_output_bytes"] == knowledge_history._GIT_HISTORY_OUTPUT_BYTES


def test_history_change_rejects_truncated_git_object_output(tmp_path, monkeypatch):
    monkeypatch.setattr(knowledge_history, "_followed_paths", lambda *args: {})
    calls = []

    def run_hidden(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(stdout=b"partial", stdout_truncated=True)

    monkeypatch.setattr(knowledge_history, "run_hidden", run_hidden)
    commit = "a" * 40
    result = knowledge_history.record_history_changes(
        tmp_path, ".local-ai-hub/knowledge/rules/rule.json",
        {"status": "available", "head": commit, "commits": [{"commit": commit}]},
        "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb",
    )
    assert result == {"status": "unavailable", "changes": []}
    assert calls[0][1]["max_output_bytes"] == 64 * 1024
