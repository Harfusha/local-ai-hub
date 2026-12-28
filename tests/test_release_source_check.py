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


def test_snapshot_copies_recent_docs_first_without_relaxing_digest(tmp_path, monkeypatch):
    root, destination = tmp_path / "source", tmp_path / "snapshot"
    (root / "docs").mkdir(parents=True)
    destination.mkdir()
    contents = {"a.py": b"a", "docs/old.md": b"old", "docs/new.md": b"new"}
    for name, content in contents.items():
        (root / name).write_bytes(content)
    import os
    os.utime(root / "docs/old.md", ns=(1_000_000_000, 1_000_000_000))
    os.utime(root / "docs/new.md", ns=(2_000_000_000, 2_000_000_000))
    captured = {"file_fingerprints": dict.fromkeys(contents, "captured"),
                "file_content_sha256": {name: hashlib.sha256(data).hexdigest()
                                        for name, data in contents.items()}}
    copied = []
    original = release_source_check.shutil.copyfile

    def record(source, target):
        copied.append(source.relative_to(root).as_posix())
        return original(source, target)

    monkeypatch.setattr(release_source_check.shutil, "copyfile", record)
    assert copy_snapshot(root, destination, captured) == 3
    assert copied == ["docs/new.md", "docs/old.md", "a.py"]
    (root / "docs/new.md").write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed while copying: docs/new.md"):
        copy_snapshot(root, destination, captured)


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
        returncode=release_exit, stdout=json.dumps({
            "success": release_exit == 0,
            "checks": [{"name": "fixture", "ok": release_exit == 0}],
            "errors": [] if release_exit == 0 else ["fixture failure"],
        }),
    ))
    assert release_source_check.main(["--root", str(tmp_path)]) == expected
    report = json.loads(capsys.readouterr().out)
    assert report["success"] is (expected == 0)
    assert report["unchanged"] is not changed
