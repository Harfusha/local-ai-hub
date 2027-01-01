from __future__ import annotations

import re
import hashlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest


REPO_ROOT = Path(__file__).resolve().parents[1]
INSTALL_DEV = REPO_ROOT / "install-dev.ps1"


def _run(*args: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=cwd,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


@pytest.fixture
def candidate_repo(tmp_path: Path) -> tuple[Path, str]:
    if sys.platform != "win32":
        pytest.skip("install-dev.ps1 candidate behavior is Windows-specific")
    if not shutil.which("pwsh") or not shutil.which("git") or not shutil.which("python"):
        pytest.skip("PowerShell, Git, and Python 3.11+ are required")

    root = tmp_path / "source checkout"
    (root / "tools").mkdir(parents=True)
    shutil.copy2(INSTALL_DEV, root / "install-dev.ps1")
    (root / "tools" / "setup.py").write_text("raise SystemExit('setup must not run in dry run')\n", encoding="utf-8")
    (root / "modified.txt").write_text("base\n", encoding="utf-8")
    (root / "deleted.txt").write_text("base\n", encoding="utf-8")
    (root / "clean.txt").write_text("base\n", encoding="utf-8")
    (root / "unselected.txt").write_text("base\n", encoding="utf-8")

    initialized = _run("git", "init", "-q", cwd=root)
    assert initialized.returncode == 0, initialized.stderr
    _run("git", "config", "user.name", "Candidate Test", cwd=root)
    _run("git", "config", "user.email", "candidate-test@example.invalid", cwd=root)
    added = _run("git", "add", "--all", cwd=root)
    assert added.returncode == 0, added.stderr
    committed = _run("git", "commit", "-q", "-m", "candidate fixture", cwd=root)
    assert committed.returncode == 0, committed.stderr
    revision = _run("git", "rev-parse", "HEAD", cwd=root)
    assert revision.returncode == 0, revision.stderr

    (root / "modified.txt").write_text("changed\n", encoding="utf-8")
    (root / "unselected.txt").write_text("unselected dirty change\n", encoding="utf-8")
    (root / "deleted.txt").unlink()
    (root / "untracked.txt").write_text("new\n", encoding="utf-8")
    return root, revision.stdout.strip()


def _invoke(root: Path, *candidate_paths: str) -> subprocess.CompletedProcess[str]:
    script_path = str(root / "install-dev.ps1").replace("'", "''")
    command = f"& '{script_path}'"
    if candidate_paths:
        candidate_array = ",".join("'" + path.replace("'", "''") + "'" for path in candidate_paths)
        command += f" -CandidatePaths @({candidate_array})"
    command += " -DryRun"
    return _run("pwsh", "-NoLogo", "-NoProfile", "-Command", command, cwd=root)


def test_candidate_dry_run_contains_only_selected_mixed_dirty_paths(
    candidate_repo: tuple[Path, str],
) -> None:
    root, revision = candidate_repo
    result = _invoke(root, "modified.txt", "untracked.txt", "deleted.txt")

    assert result.returncode == 0, result.stdout + result.stderr
    assert f"Development install from HEAD {revision}" in result.stdout
    assert "Exact dirty-path candidate: 3 path(s)" in result.stdout
    for path in ("modified.txt", "untracked.txt", "deleted.txt"):
        assert f"  {path}" in result.stdout
    assert "unselected.txt" not in result.stdout
    expected_hash = hashlib.sha256((root / "modified.txt").read_bytes()).hexdigest()
    assert f"  modified.txt sha256={expected_hash}" in result.stdout
    assert "  deleted.txt deleted" in result.stdout
    assert "setup.py" in result.stdout
    assert "--candidate-runtime-overlay" in result.stdout

    candidate = re.search(r"(local-ai-hub-candidate-[a-f0-9]{32})", result.stdout)
    assert candidate is not None, result.stdout
    assert not (Path(tempfile.gettempdir()) / candidate.group(1)).exists()


def test_candidate_rejects_clean_and_outside_paths(candidate_repo: tuple[Path, str]) -> None:
    root, _ = candidate_repo

    clean = _invoke(root, "clean.txt")
    assert clean.returncode != 0
    assert "Candidate path is not dirty" in clean.stdout + clean.stderr

    outside = _invoke(root, "../outside.txt")
    assert outside.returncode != 0
    assert "normalized repository-relative path" in outside.stdout + outside.stderr

    duplicate = _invoke(root, "modified.txt", "modified.txt")
    assert duplicate.returncode != 0
    assert "Duplicate candidate path" in duplicate.stdout + duplicate.stderr


def test_skip_agent_config_is_forwarded_without_running_setup(candidate_repo: tuple[Path, str]) -> None:
    root, _ = candidate_repo
    result = _run("pwsh", "-NoLogo", "-NoProfile", "-File", str(root / "install-dev.ps1"),
                  "-SkipAgentConfig", "-DryRun", cwd=root)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "--skip-agent-config" in result.stdout


def test_default_dry_run_keeps_full_dirty_checkout_mode(candidate_repo: tuple[Path, str]) -> None:
    root, revision = candidate_repo
    result = _invoke(root)

    assert result.returncode == 0, result.stdout + result.stderr
    assert f"Development install from HEAD {revision}" in result.stdout
    assert "Dirty entries in source tree: 4" in result.stdout
    assert "Exact dirty-path candidate" not in result.stdout
    assert "--candidate-runtime-overlay" not in result.stdout
    assert f"{root / 'tools' / 'setup.py'}" in result.stdout


def test_invalid_config_is_rejected_before_candidate_creation(candidate_repo: tuple[Path, str]) -> None:
    root, _ = candidate_repo
    script = str(root / "install-dev.ps1").replace("'", "''")
    result = _run(
        "pwsh", "-NoLogo", "-NoProfile", "-Command",
        f"& '{script}' -CandidatePaths modified.txt -Config missing.toml -DryRun",
        cwd=root,
    )
    assert result.returncode != 0
    assert "-Config must name a readable file" in result.stdout + result.stderr
    assert "local-ai-hub-candidate-" not in result.stdout
