import shlex

import pytest

from local_ai_hub.command_git import classify_git_command


@pytest.mark.parametrize("command", [
    "git branch", "git branch -a", "git branch --list feature",
    "git tag --list v1", "git remote -v", "git remote get-url origin",
    "git reflog show", "git hash-object file", "git stash list", "git stash show",
    "git diff --stat", "git branch --contains HEAD", "git tag --merged HEAD",
    "git branch --points-at=HEAD",
])
def test_git_inspection(command):
    tokens = shlex.split(command)
    result = classify_git_command(tokens, [t.lower() for t in tokens[1:]], {"allow_mutating": False})
    assert result["class"] == "read"
    assert result["allowed"] is True


@pytest.mark.parametrize("command", [
    "git branch feature", "git branch -D feature", "git branch --list -d feature",
    "git tag v1", "git tag -d v1", "git remote add origin example",
    "git reflog expire --all", "git hash-object -w file", "git stash",
    "git stash -u", "git diff --output=patch.txt", "git stash show --output=patch.txt",
    "git worktree add other", "git config --show-origin user.name changed",
])
def test_git_mutations_do_not_use_read_permission_or_cache(command):
    tokens = shlex.split(command)
    result = classify_git_command(tokens, [t.lower() for t in tokens[1:]], {"allow_mutating": False})
    assert result["class"] == "mutating"
    assert result["allowed"] is False
    assert result["cacheable"] is False
