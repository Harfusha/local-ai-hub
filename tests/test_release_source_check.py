import hashlib
import json
from types import SimpleNamespace

import pytest

from tools import release_source_check
from tools.release_source_check import copy_snapshot


def identity(name, content):
    return {"file_fingerprints": {name: "captured"},
            "file_content_sha256": {name: hashlib.sha256(content).hexdigest()}}


def test_snapshot_copies_only_verified_source(tmp_path):
    root, destination = tmp_path / "source", tmp_path / "snapshot"
    root.mkdir()
    destination.mkdir()
    (root / "nested").mkdir()
    (root / "nested" / "file.py").write_bytes(b"source")
    (root / "ignored.sqlite3").write_bytes(b"runtime")
    assert copy_snapshot(root, destination, identity("nested/file.py", b"source")) == 1
    assert (destination / "nested" / "file.py").read_bytes() == b"source"
    assert not (destination / "ignored.sqlite3").exists()


def test_snapshot_rejects_changed_or_outside_source(tmp_path):
    root, destination = tmp_path / "source", tmp_path / "snapshot"
    root.mkdir()
    destination.mkdir()
    (root / "file.py").write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed while copying"):
        copy_snapshot(root, destination, identity("file.py", b"original"))
    with pytest.raises(ValueError, match="Invalid source path"):
        copy_snapshot(root, destination, identity("../outside", b"original"))


@pytest.mark.parametrize(("release_exit", "changed", "expected"), [
    (0, False, 0), (1, False, 1), (0, True, 1),
])
def test_snapshot_acceptance_requires_passing_unchanged_candidate(
    tmp_path, monkeypatch, capsys, release_exit, changed, expected,
):
    (tmp_path / "file.py").write_bytes(b"source")
    before = {**identity("file.py", b"source"), "sha256": "before"}
    after = {**before, "sha256": "after",
             "file_fingerprints": {"file.py": "changed"}} if changed else before
    captures = iter((before, after))
    monkeypatch.setattr(release_source_check, "candidate_identity", lambda *a, **k: next(captures))
    monkeypatch.setattr(release_source_check.subprocess, "run", lambda *a, **k: SimpleNamespace(
        returncode=release_exit, stdout=json.dumps({"checks": [], "errors": []}),
    ))
    assert release_source_check.main(["--root", str(tmp_path)]) == expected
    report = json.loads(capsys.readouterr().out)
    assert report["success"] is (expected == 0)
    assert report["unchanged"] is not changed
