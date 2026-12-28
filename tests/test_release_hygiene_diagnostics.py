import shutil
import subprocess

import pytest

from tools.release_check import _bounded_cli_result, _hygiene_git_visibility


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


def test_cli_bounds_hygiene_without_hiding_other_failures():
    violations = [f"runtime/build payload: artifact-{n}.bin" for n in range(250)]
    result = {
        "success": False,
        "checks": [{"name": "workspace-hygiene", "ok": False, "violations": violations}],
        "errors": ["release metadata failed", *violations, "candidate changed"],
    }
    report = _bounded_cli_result(result)
    assert report["success"] is False
    assert report["checks"][0]["violation_count"] == 250
    assert report["checks"][0]["violations_truncated"] is True
    assert len(report["checks"][0]["violations"]) == 100
    assert report["error_count"] == 252
    assert report["omitted_error_count"] == 150
    assert report["errors"][0] == "release metadata failed"
    assert report["errors"][-1] == "candidate changed"
    assert len(result["checks"][0]["violations"]) == 250
    assert len(result["errors"]) == 252


def test_hygiene_visibility_unavailable_outside_git(tmp_path):
    assert _hygiene_git_visibility(tmp_path, ["runtime/build payload: file.bin"]) == {
        "status": "unavailable", "ignored_count": None, "other_count": None,
    }
