"""Check the managed runtime identity against an offline installed wheel."""

import subprocess
import sys
from pathlib import Path

import pytest

from local_ai_hub.runtime_source_identity import package_source_fingerprint
from tests.runtime_wheel_support import build_candidate_wheel


@pytest.mark.integration
@pytest.mark.slow
def test_installed_wheel_matches_candidate_source(tmp_path):
    root = Path(__file__).resolve().parents[1]
    wheel = build_candidate_wheel(root, root, tmp_path / "build")

    def pip(*args):
        result = subprocess.run(
            [sys.executable, "-I", "-m", "pip", "--disable-pip-version-check", *args],
            cwd=tmp_path, capture_output=True, text=True, timeout=120,
        )
        assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-3000:]

    installed = tmp_path / "installed"
    pip("install", "--no-index", "--no-deps", "--no-compile", "--target", str(installed), str(wheel))
    assert package_source_fingerprint(root / "src/local_ai_hub") == package_source_fingerprint(
        installed / "local_ai_hub"
    )
