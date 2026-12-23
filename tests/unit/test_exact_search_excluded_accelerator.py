import io
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import repo_tools
from local_ai_hub import repo_tools_search_backend
from local_ai_hub import project_config
from local_ai_hub.project_config import ProjectSettings
from local_ai_hub.repo_tools import RepositoryTools


def test_ripgrep_skips_literal_excluded_tree_without_losing_results(tmp_path, monkeypatch):
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "locked.py").write_text("needle\n", encoding="utf-8")
    (tmp_path / "ok.py").write_text("needle\n", encoding="utf-8")
    settings = ProjectSettings(exclude_paths=("state/**",))
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=0, stdout=b"ok.py\0", stderr=b"")

    monkeypatch.setattr(repo_tools, "run_hidden", run)
    tools = RepositoryTools({"rag": {"extensions": [".py"]}})
    tools._rg = "rg"

    result = tools.search(str(tmp_path), "needle", exact_count=True, project_settings=settings)

    assert ("!state/**" in calls[0]) is (os.name == "nt")
    assert result["success"] is True
    assert result["total_matches"] == 1
    assert [hit["path"] for hit in result["results"]] == ["ok.py"]


def test_ripgrep_skips_simple_excluded_config_files(tmp_path, monkeypatch):
    (tmp_path / "config.toml").write_text("needle secret\n", encoding="utf-8")
    (tmp_path / "ok.py").write_text("needle\n", encoding="utf-8")
    settings = ProjectSettings(exclude_paths=("config.toml", "config.toml.bak*"))
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=0, stdout=b"config.toml\0ok.py\0", stderr=b"")

    monkeypatch.setattr(repo_tools, "run_hidden", run)
    tools = RepositoryTools({"rag": {"extensions": [".py", ".toml"]}})
    tools._rg = "rg"

    result = tools.search(str(tmp_path), "needle", exact_count=True, project_settings=settings)

    assert ("!config.toml" in calls[0]) is (os.name == "nt")
    assert ("!config.toml.bak*" in calls[0]) is (os.name == "nt")
    assert result["success"] is True
    assert result["total_matches"] == 1
    assert [hit["path"] for hit in result["results"]] == ["ok.py"]


def test_exact_search_reuses_project_path_policy_for_one_request(tmp_path, monkeypatch):
    (tmp_path / "first.py").write_text("needle\n", encoding="utf-8")
    (tmp_path / "second.py").write_text("needle\n", encoding="utf-8")
    settings = ProjectSettings()
    instances = []
    base_policy = project_config.ProjectPathPolicy

    class CountingProjectPathPolicy(base_policy):
        def __init__(self, root, project_settings):
            instances.append(root)
            super().__init__(root, project_settings)

    monkeypatch.setattr(project_config, "ProjectPathPolicy", CountingProjectPathPolicy)
    monkeypatch.setattr(repo_tools.subprocess, "run", lambda *_a, **_k: SimpleNamespace(
        returncode=0, stdout="first.py\nsecond.py\n", stderr=""))
    tools = RepositoryTools({"rag": {"extensions": [".py"]}})
    tools._rg = "rg"

    result = tools.search(str(tmp_path), "needle", exact_count=True, project_settings=settings)

    assert result["success"] is True
    assert result["total_matches"] == 2
    assert len(instances) == 1


def test_exact_search_does_not_repeat_symlink_checks_after_path_policy_preflight(tmp_path, monkeypatch):
    (tmp_path / "source.py").write_text("needle\n", encoding="utf-8")
    monkeypatch.setattr(repo_tools.subprocess, "run", lambda *_a, **_k: SimpleNamespace(
        returncode=0, stdout="source.py\n", stderr=""))
    tools = RepositoryTools({"rag": {"extensions": [".py"]}})
    tools._rg = "rg"
    original_is_symlink = Path.is_symlink
    checked = []

    def track_symlink_checks(path):
        checked.append(path)
        return original_is_symlink(path)

    monkeypatch.setattr(Path, "is_symlink", track_symlink_checks)
    result = tools.search(
        str(tmp_path), "needle", exact_count=True, project_settings=ProjectSettings(),
    )

    assert result["success"] is True
    assert result["total_matches"] == 1
    assert checked == []


def test_exact_search_path_policy_preflight_still_rejects_symlink(tmp_path, monkeypatch):
    outside = tmp_path.parent / "outside-search-target.py"
    outside.write_text("needle\n", encoding="utf-8")
    link = tmp_path / "linked.py"
    try:
        link.symlink_to(outside)
    except OSError as exc:
        pytest.skip(f"symlink creation unavailable: {exc}")
    monkeypatch.setattr(repo_tools.subprocess, "run", lambda *_a, **_k: SimpleNamespace(
        returncode=0, stdout="linked.py\n", stderr=""))
    tools = RepositoryTools({"rag": {"extensions": [".py"]}})
    tools._rg = "rg"

    result = tools.search(
        str(tmp_path), "needle", exact_count=True, project_settings=ProjectSettings(),
    )

    assert result["success"] is True
    assert result["total_matches"] == 0
    assert result["results"] == []


def test_excluded_tree_acceleration_matches_complete_fallback(tmp_path, monkeypatch):
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "ignored.py").write_text("needle\n", encoding="utf-8")
    (tmp_path / "first.py").write_text("needle\n", encoding="utf-8")
    (tmp_path / "second.py").write_text("needle needle\n", encoding="utf-8")
    settings = ProjectSettings(exclude_paths=("state/**",))
    tools = RepositoryTools({"rag": {"extensions": [".py"]}})
    tools._rg = "rg"
    monkeypatch.setattr(repo_tools.subprocess, "run", lambda *_a, **_k: SimpleNamespace(
        returncode=0, stdout="first.py\nsecond.py\n", stderr=""))
    accelerated = tools.search(str(tmp_path), "needle", limit=10, exact_count=True, project_settings=settings)
    monkeypatch.setattr(repo_tools.subprocess, "run", lambda *_a, **_k: SimpleNamespace(
        returncode=2, stdout="", stderr=""))
    fallback = tools.search(str(tmp_path), "needle", limit=10, exact_count=True, project_settings=settings)

    assert accelerated["success"] is fallback["success"] is True
    assert accelerated["total_matches"] == fallback["total_matches"]
    assert accelerated["results"] == fallback["results"]


@pytest.mark.skipif(os.name == "nt", reason="distinct case paths require a case-sensitive filesystem")
def test_posix_project_excludes_do_not_hide_other_case(tmp_path):
    (tmp_path / "state").mkdir()
    (tmp_path / "STATE").mkdir()
    (tmp_path / "state" / "ignored.py").write_text("needle\n", encoding="utf-8")
    (tmp_path / "STATE" / "included.py").write_text("needle\n", encoding="utf-8")
    tools = RepositoryTools({"rag": {"extensions": [".py"]}})
    if not tools._rg:
        pytest.skip("ripgrep unavailable")

    result = tools.search(str(tmp_path), "needle", exact_count=True,
                          project_settings=ProjectSettings(exclude_paths=("state/**",)))

    assert result["success"] is True
    assert [hit["path"] for hit in result["results"]] == ["STATE/included.py"]


def test_ripgrep_output_truncation_marks_accelerator_incomplete(tmp_path, monkeypatch):
    tools = RepositoryTools({"rag": {"extensions": [".py"]}})
    tools._rg = "rg"
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0, stdout='{"type":"match"}\n', stderr="", stdout_truncated=True)

    monkeypatch.setattr(repo_tools_search_backend, "run_hidden", run)
    candidates, failed = tools._ripgrep_candidates(tmp_path, ["needle"], 10)

    assert candidates is None
    assert failed is False
    assert calls[0][1]["max_output_bytes"] == 1_000_000


def test_ripgrep_output_truncation_uses_bounded_source_fallback(tmp_path, monkeypatch):
    (tmp_path / "needle.py").write_text("needle in source\n", encoding="utf-8")
    tools = RepositoryTools({"rag": {"extensions": [".py"]}})
    tools._rg = "rg"
    monkeypatch.setattr(
        repo_tools_search_backend,
        "run_hidden",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0, stdout='{"type":"match"}\n', stderr="", stdout_truncated=True,
        ),
    )

    result = tools.search(str(tmp_path), "needle", exact_count=True)

    assert result["success"] is True
    assert result["engine"] == "python_exact"
    assert [hit["path"] for hit in result["results"]] == ["needle.py"]
    assert result.get("retryable") is not True


def test_ripgrep_empty_result_is_complete_when_output_is_not_truncated(tmp_path, monkeypatch):
    tools = RepositoryTools({"rag": {"extensions": [".py"]}})
    tools._rg = "rg"
    monkeypatch.setattr(
        repo_tools_search_backend,
        "run_hidden",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=1, stdout="", stderr="", stdout_truncated=False,
        ),
    )

    candidates, failed = tools._ripgrep_candidates(tmp_path, ["needle"], 10)

    assert candidates == []
    assert failed is False


def test_git_grep_reads_long_lines_in_bounded_chunks(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()

    class TrackingStream:
        def __init__(self):
            self.stream = io.StringIO(
                "src/long.py:1:needle" + ("x" * 100_000) + "\n"
                "src/next.py:2:needle\n"
                + "".join(f"src/extra_{index}.py:{index + 3}:needle\n" for index in range(500))
            )
            self.read_sizes = []

        def readline(self, size=-1):
            self.read_sizes.append(size)
            return self.stream.readline(size)

        def close(self):
            self.stream.close()

    stdout = TrackingStream()

    class Process:
        pid = 123
        returncode = 0

        def __init__(self):
            self.stdout = stdout

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

    tools = RepositoryTools({"rag": {"extensions": [".py"]}})
    tools.use_git_grep = True
    monkeypatch.setattr(repo_tools_search_backend, "popen_managed", lambda *_args, **_kwargs: Process())
    monkeypatch.setattr(repo_tools_search_backend, "terminate_tree", lambda *_args, **_kwargs: None)

    candidates, failed = tools._git_grep_candidates(tmp_path, ["needle"], 10)

    assert candidates is not None
    assert candidates[:2] == [("src/long.py", 1), ("src/next.py", 2)]
    assert len(candidates) == 10
    assert failed is False
    assert stdout.read_sizes and max(stdout.read_sizes) == 8192
