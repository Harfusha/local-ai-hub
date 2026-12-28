"""Release checks must reject broken tool configuration and failed Git inspection."""

from __future__ import annotations

import shutil
import subprocess
import tomllib
from pathlib import Path
from types import SimpleNamespace
from datetime import date

import pytest

from tools.release_check import _constraint_pin_errors, run_checks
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


@pytest.mark.parametrize("contents", [
    "numpy>=2\n",
    "numpy==2.*\n",
    "numpy==2.invalid\n",
    "numpy==2.2.6\nNumPy==2.2.6\n",
    "# no pins\n",
    "numpy==2.2.6; python_version < '3.12'\n",
])
def test_constraints_reject_nonexact_or_duplicate_pins(tmp_path, contents):
    path = tmp_path / "constraints.txt"
    path.write_text(contents, encoding="utf-8")
    assert _constraint_pin_errors(path)


def test_constraints_accept_exact_pins(tmp_path):
    path = tmp_path / "constraints.txt"
    path.write_text("# pinned\nnumpy==2.2.6\ntypes-psutil==7.0.0.20251116\n", encoding="utf-8")
    assert _constraint_pin_errors(path) == []


def test_valid_python_targets_pass_release_checks(release_tree):
    result = run_checks(release_tree)
    assert result["success"] is True, result["errors"]


@pytest.mark.parametrize("setting", ["python_version", "target-version"])
def test_application_version_cannot_replace_python_targets(release_tree, setting):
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


def test_python_314_probe_is_nonblocking_and_separate_from_release():
    workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    probe = workflow.split("\n  python-314-compatibility:\n", 1)[1].split("\n  typing:\n", 1)[0]
    assert 'python-version: "3.14"' in probe
    assert "continue-on-error: true" in probe
    assert "python -m pyflakes src tools" in probe
    assert "python tools/release_check.py --allow-installed" in probe
    assert "python-314-compatibility" not in workflow.split("  release:\n", 1)[1]


def test_major_release_updates_supported_series_and_only_hub_placeholder(release_tree):
    report = release_tree / ".github/ISSUE_TEMPLATE/bug_report.yml"
    report.parent.mkdir(parents=True)
    report.write_text(
        'name: Bug report\nbody:\n'
        '  - type: input\n    id: version\n    attributes:\n      placeholder: "0.0.0"\n'
        '  - type: input\n    id: python\n    attributes:\n      placeholder: "3.13"\n',
        encoding="utf-8",
    )
    package = release_tree / "pyproject.toml"
    package_text = package.read_text(encoding="utf-8")
    previous_major = tomllib.loads(package_text)["project"]["version"].split(".")[0]
    tool_config = package_text.split("[tool.mypy]", 1)[1]
    security = release_tree / "SECURITY.md"
    security_text = security.read_text(encoding="utf-8")

    tag = prepare_release(release_tree, "major", [], date(2026, 12, 1))

    version = tag[1:]
    assert f'placeholder: "{version}"' in report.read_text(encoding="utf-8")
    assert 'placeholder: "3.13"' in report.read_text(encoding="utf-8")
    major = version.split(".")[0]
    assert security.read_text(encoding="utf-8") == security_text.replace(
        f"current {previous_major}.x release line", f"current {major}.x release line", 1,
    )
    assert package.read_text(encoding="utf-8").split("[tool.mypy]", 1)[1] == tool_config
    result = run_checks(release_tree)
    assert result["success"] is True, result["errors"]


@pytest.mark.parametrize("defect", ["wrong-manifest-link", "duplicate-series"])
def test_major_release_rejects_invalid_supported_series_before_writing(release_tree, defect):
    security = release_tree / "SECURITY.md"
    security_text = security.read_text(encoding="utf-8")
    if defect == "wrong-manifest-link":
        invalid_security = security_text.replace("(RELEASE.json)", "(README.md)", 1)
    else:
        invalid_security = security_text + "\n" + security_text
    security.write_text(invalid_security, encoding="utf-8")
    release_paths = [
        "pyproject.toml", "src/local_ai_hub/__init__.py", "RELEASE.json",
        "README.md", "CHANGELOG.md", "SECURITY.md",
    ]
    before = {path: (release_tree / path).read_bytes() for path in release_paths}

    with pytest.raises(ValueError, match=r"SECURITY\.md .* supported release series"):
        prepare_release(release_tree, "major", [], date(2026, 12, 1))

    assert {path: (release_tree / path).read_bytes() for path in release_paths} == before
