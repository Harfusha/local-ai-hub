import shutil
import subprocess

import pytest

from tools.release_check import _hygiene_git_visibility


def test_hygiene_distinguishes_ignored_from_tracked_without_waiving_gate(tmp_path):
    if not shutil.which("git"):
        pytest.skip("Git unavailable")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "tracked.bin").write_bytes(b"fixture")
    subprocess.run(["git", "add", "tracked.bin"], cwd=tmp_path, check=True)
    (tmp_path / ".gitignore").write_text("*.bin\n", encoding="utf-8")
    violations = ["runtime/build payload: ignored.bin", "runtime/build payload: tracked.bin",
                  "runtime/build payload: ../outside.bin", "unclassified"]
    result = _hygiene_git_visibility(tmp_path, violations)
    assert result == {"status": "complete", "ignored_count": 1, "other_count": 3}
    assert violations  # Classification never removes release violations.


def test_hygiene_visibility_unavailable_outside_git(tmp_path):
    assert _hygiene_git_visibility(tmp_path, ["runtime/build payload: file.bin"]) == {
        "status": "unavailable", "ignored_count": None, "other_count": None,
    }
