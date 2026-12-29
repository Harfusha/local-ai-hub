"""Do not use display-converted line coordinates for exact source edits."""
from __future__ import annotations

import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from local_ai_hub import deterministic_search


def test_batch_replace_uses_physical_git_hunks_without_textconv(tmp_path, monkeypatch):
    git_executable = shutil.which("git")
    if git_executable is None:
        pytest.skip("Git unavailable")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
    monkeypatch.setenv("GIT_OPTIONAL_LOCKS", "0")

    repo = tmp_path / "synthetic-repo"
    repo.mkdir()
    marker = tmp_path / "converter-marker.txt"
    converter = tmp_path / "converter.py"

    def git(*args):
        return subprocess.run(
            [git_executable, "-C", str(repo), *args], check=True, capture_output=True,
        ).stdout

    git("init", "-q")
    # Harmless, bounded display conversion: prepend one line and record each
    # invocation outside the repository. No actual user files are involved.
    converter.write_text(
        "from pathlib import Path\n"
        "import sys\n"
        "raw = Path(sys.argv[1]).read_bytes()\n"
        "assert len(raw) < 1024\n"
        f"with Path({str(marker)!r}).open('ab') as stream: stream.write(b'called\\n')\n"
        "sys.stdout.buffer.write(b'synthetic prefix\\n' + raw)\n",
        encoding="utf-8",
    )
    command = shlex.quote(Path(sys.executable).as_posix()) + " " + shlex.quote(converter.as_posix())
    git("config", "--local", "diff.fixture.textconv", command)
    (repo / ".gitattributes").write_bytes(b"sample.txt diff=fixture\nbinary.bin -diff\n")
    target = repo / "sample.txt"
    binary = repo / "binary.bin"
    target.write_bytes(b"clean\nold\nend\n")
    binary.write_bytes(b"clean\x00old\n")
    git("add", "--", ".gitattributes", "sample.txt", "binary.bin")
    git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "fixture")
    target.write_bytes(b"clean\nchanged\nend\n")
    binary.write_bytes(b"clean\x00changed\n")
    before = target.read_bytes()
    binary_before = binary.read_bytes()

    # Prove this configured driver really changes the hunk coordinate system.
    converted = git("diff", "--no-ext-diff", "--unified=0", "HEAD", "--", "sample.txt")
    marker_before = marker.read_bytes()
    assert marker_before == b"called\ncalled\n"
    physical = git("diff", "--no-ext-diff", "--no-textconv", "--unified=0", "HEAD", "--", "sample.txt")
    assert deterministic_search.parse_dirty_hunks(converted) == [(3, 3)]
    assert deterministic_search.parse_dirty_hunks(physical) == [(2, 2)]
    assert marker.read_bytes() == marker_before

    engine = SimpleNamespace(_root=lambda root: root)

    def dry(path, old, new, *, owner=None):
        return deterministic_search.DeterministicSearchMixin.batch_replace(
            engine, str(repo), [{"path": path, "old": old, "new": new}],
            dry_run=True, owned_paths=owner,
        )

    dirty = dry("sample.txt", "changed", "edited")
    assert dirty["success"] is False and dirty["status_code"] == 409
    assert dirty["error_code"] == "batch_replace_dirty_hunk_conflict" and dirty["applied"] is False
    clean = dry("sample.txt", "clean", "okay")
    assert clean["success"] is True and clean["dry_run"] is True and clean["applied"] is False
    owned = dry("sample.txt", "changed", "edited", owner=["sample.txt"])
    assert owned["success"] is True and owned["applied"] is False

    # The raw binary diff has no usable hunks; retain the existing full-file
    # protection rather than treating an empty parser result as clean.
    binary_diff = git("diff", "--no-ext-diff", "--no-textconv", "--unified=0", "HEAD", "--", "binary.bin")
    assert deterministic_search.parse_dirty_hunks(binary_diff) == [(1, 2**31 - 1)]
    unknown = dry("binary.bin", "changed", "edited")
    assert unknown["success"] is False and unknown["error_code"] == "batch_replace_dirty_hunk_conflict"

    assert marker.read_bytes() == marker_before  # actual edit preflight never invokes the converter
    assert target.read_bytes() == before and binary.read_bytes() == binary_before
