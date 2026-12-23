from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import repo_tools_search_backend
from local_ai_hub.repo_tools import RepositoryTools


def test_git_snapshot_output_cap_rejects_partial_stdout(tmp_path: Path, monkeypatch):
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(
            returncode=0,
            stdout=b"partial inventory",
            stderr=b"",
            stdout_truncated=True,
        )

    monkeypatch.setattr(repo_tools_search_backend, "run_hidden", run)
    tools = RepositoryTools({"rag": {"extensions": [".py"]}})

    with pytest.raises(ValueError, match="bounded capture"):
        tools._git_snapshot_run(tmp_path, "status", "--porcelain=v2", "-z")

    assert calls[0][1]["max_output_bytes"] == 64_000_000
    assert calls[0][1]["capture_output"] is True


def test_git_snapshot_output_cap_preserves_complete_metadata(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(
        repo_tools_search_backend,
        "run_hidden",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0,
            stdout=b"complete metadata\n",
            stderr=b"",
            stdout_truncated=False,
        ),
    )
    tools = RepositoryTools({"rag": {"extensions": [".py"]}})

    assert tools._git_snapshot_run(tmp_path, "rev-parse", "HEAD") == b"complete metadata\n"


def test_truncated_git_inventory_enters_degraded_snapshot_path(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(
        repo_tools_search_backend,
        "run_hidden",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0,
            stdout=b"partial inventory",
            stderr=b"",
            stdout_truncated=True,
        ),
    )
    tools = RepositoryTools({"rag": {"extensions": [".py"]}})

    snapshot = tools.git_snapshot(str(tmp_path))

    assert snapshot.degraded is True
    assert snapshot.error == "bounded git snapshot failed"
