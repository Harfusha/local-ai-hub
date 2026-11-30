"""Release checks must reject broken tool configuration and failed Git inspection."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from datetime import date

import pytest

from tools.release_check import run_checks
from tools.prepare_release import prepare_release


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def release_tree(tmp_path):
    paths = (
        "pyproject.toml", "src/local_ai_hub/__init__.py", "RELEASE.json",
        "defaults.toml", "src/local_ai_hub/defaults.toml", "MANIFEST.in",
        "tools/release-runtime-constraints.txt", "tools/ci-constraints-py3.13.txt",
        "tools/ci-constraints-py3.11.txt", "README.md", "CHANGELOG.md", "LICENSE",
        "SECURITY.md", "CONTRIBUTING.md", "docs/INSTALLATION.md", "docs/CONFIGURATION.md",
        "docs/MCP_AND_AGENTS.md", "docs/OPERATIONS.md",
    )
    for relative in paths:
        destination = tmp_path / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, destination)
    return tmp_path


def test_valid_python_targets_pass_release_checks(release_tree):
    result = run_checks(release_tree)
    assert result["success"] is True, result["errors"]


@pytest.mark.parametrize("setting", ["python_version", "target-version"])
def test_application_version_cannot_replace_python_targets(release_tree, setting):
    import tomllib

    path = release_tree / "pyproject.toml"
    text = path.read_text(encoding="utf-8")
    config = tomllib.loads(text)
    tool = "mypy" if setting == "python_version" else "ruff"
    current = config["tool"][tool][setting]
    text = text.replace(f'{setting} = "{current}"', f'{setting} = "{config["project"]["version"]}"')
    path.write_text(text, encoding="utf-8")

    result = run_checks(release_tree)

    assert result["success"] is False
    assert any(f"tool.{tool}.{setting}" in error for error in result["errors"])


@pytest.mark.parametrize("failure", ["exit", "missing", "timeout"])
def test_failed_git_inspection_cannot_pass_release_checks(release_tree, monkeypatch, failure):
    (release_tree / ".git").mkdir()

    def failed_run(command, **kwargs):
        assert command == ["git", "ls-files", "-z"]
        assert kwargs["timeout"] == 30
        if failure == "missing":
            raise FileNotFoundError("git missing")
        if failure == "timeout":
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        return SimpleNamespace(returncode=128, stdout="", stderr="not a git repository")

    monkeypatch.setattr(subprocess, "run", failed_run)
    result = run_checks(release_tree)

    assert result["success"] is False
    assert any("tracked-file hygiene could not be verified" in error for error in result["errors"])


def test_major_release_updates_supported_series_and_only_hub_placeholder(release_tree):
    report = release_tree / ".github/ISSUE_TEMPLATE/bug_report.yml"
    report.parent.mkdir(parents=True)
    report.write_text(
        'name: Bug report\nbody:\n'
        '  - type: input\n    id: version\n    attributes:\n      placeholder: "0.0.0"\n'
        '  - type: input\n    id: python\n    attributes:\n      placeholder: "3.13"\n',
        encoding="utf-8",
    )
    tool_config = (release_tree / "pyproject.toml").read_text(encoding="utf-8").split("[tool.mypy]", 1)[1]

    tag = prepare_release(release_tree, "major", [], date(2026, 12, 1))

    version = tag[1:]
    assert f'placeholder: "{version}"' in report.read_text(encoding="utf-8")
    assert 'placeholder: "3.13"' in report.read_text(encoding="utf-8")
    assert f"current {version.split('.')[0]}.x release." in (release_tree / "SECURITY.md").read_text(encoding="utf-8")
    assert (release_tree / "pyproject.toml").read_text(encoding="utf-8").split("[tool.mypy]", 1)[1] == tool_config
    result = run_checks(release_tree)
    assert result["success"] is True, result["errors"]
