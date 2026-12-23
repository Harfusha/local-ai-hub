"""Git path identity regressions; repository writes stay under tmp_path."""
import subprocess

from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.deterministic_security import _diff_destination
from local_ai_hub.process_utils import hidden_run_kwargs
from local_ai_hub.repo_tools import RepositoryTools


def _git(root, *args):
    return subprocess.run(
        ["git", "-C", str(root), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=5,
        **hidden_run_kwargs(),
    ).stdout.strip()


def test_quoted_git_paths_and_literal_destination_prefix():
    assert _diff_destination(r'diff --git "a/a \351\233\252" "b/a \351\233\252"') == "a 雪"
    assert _diff_destination("diff --git a/x b/y b/x b/y") == "x b/y"
    assert _diff_destination("diff --git a/old name b/new name") == "new name"


def test_git_diff_preserves_spaces_and_unicode_in_structured_path(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init")
    _git(root, "config", "user.email", "test@example.invalid")
    _git(root, "config", "user.name", "Path Identity Test")

    path = "src/café folder/name with spaces.txt"
    file_path = root / path
    file_path.parent.mkdir(parents=True)
    file_path.write_text("before\n", encoding="utf-8")
    _git(root, "add", "--", path)
    _git(root, "commit", "-m", "initial")

    file_path.write_text("after\n", encoding="utf-8")
    _git(root, "add", "--", path)
    config = {"server": {"state_dir": str(tmp_path / "state")}}
    engine = DeterministicEngine(config, RepositoryTools(config))
    try:
        result = engine.git_diff(str(root), path=path, staged=True)
        assert result["success"], result
        assert result["files"][0]["file"] == path
    finally:
        observer = getattr(engine, "_cache_observer", None)
        if observer is not None:
            observer.close()
