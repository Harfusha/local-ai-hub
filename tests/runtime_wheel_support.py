"""Offline wheel fixtures built entirely outside the checkout."""

import shutil
import subprocess
import sys
from pathlib import Path


def build_candidate_wheel(source: Path, assets: Path, workspace: Path) -> Path:
    project = workspace / "project"
    project.mkdir(parents=True)
    for name in ("pyproject.toml", "README.md", "LICENSE"):
        candidate = source / name if (source / name).is_file() else assets / name
        if candidate.is_file():
            shutil.copy2(candidate, project / name)
    shutil.copytree(source / "src/local_ai_hub", project / "src/local_ai_hub",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copytree(assets / "browser_bridge", project / "browser_bridge")
    wheels = workspace / "wheels"
    result = subprocess.run(
        [sys.executable, "-I", "-m", "pip", "--disable-pip-version-check", "wheel",
         "--no-index", "--no-deps", "--no-build-isolation", "--wheel-dir", str(wheels), "."],
        cwd=project, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-3000:]
    wheel, = wheels.glob("*.whl")
    return wheel
