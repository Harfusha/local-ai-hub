import os
from pathlib import Path

import pytest

from tools import verify_desktop_release as release


@pytest.fixture
def release_dirs(tmp_path):
    tmp_path = tmp_path.resolve()
    source, destination = tmp_path / "source", tmp_path / "dist"
    source.mkdir()
    destination.mkdir()
    (destination / "keep").write_bytes(b"existing")
    return source, destination


def _stage_assets(_source, staging, _version, _revision):
    (staging / "a.zip").write_bytes(b"first")
    (staging / "b.zip").write_bytes(b"second")


def test_desktop_stage_validation_failure_preserves_destination(release_dirs, monkeypatch):
    source, destination = release_dirs

    def fail(source, staging, version, revision):
        _stage_assets(source, staging, version, revision)
        raise ValueError("late validation failure")

    monkeypatch.setattr(release, "_stage_into", fail)
    with pytest.raises(ValueError, match="late validation"):
        release.stage(source, destination, "1.2.3", "revision")
    assert {p.name: p.read_bytes() for p in destination.iterdir()} == {"keep": b"existing"}


def test_desktop_stage_collision_preserves_all_existing_files(release_dirs, monkeypatch):
    source, destination = release_dirs
    (destination / "b.zip").write_bytes(b"user file")
    monkeypatch.setattr(release, "_stage_into", _stage_assets)
    with pytest.raises(ValueError, match="already contains"):
        release.stage(source, destination, "1.2.3", "revision")
    assert {p.name: p.read_bytes() for p in destination.iterdir()} == {
        "keep": b"existing", "b.zip": b"user file",
    }


@pytest.mark.parametrize("replace_published", [False, True])
def test_desktop_stage_publish_failure_cleans_only_own_files(release_dirs, monkeypatch, replace_published):
    source, destination = release_dirs
    monkeypatch.setattr(release, "_stage_into", _stage_assets)
    link = os.link

    def fail_second(staged, target):
        if target.name == "b.zip":
            if replace_published:
                first = destination / "a.zip"
                first.unlink()
                first.write_bytes(b"concurrent replacement")
            raise OSError("publish failed")
        link(staged, target)

    monkeypatch.setattr(release.os, "link", fail_second)
    with pytest.raises(OSError, match="publish failed"):
        release.stage(source, destination, "1.2.3", "revision")
    expected = {"keep": b"existing"}
    if replace_published:
        expected["a.zip"] = b"concurrent replacement"
    assert {p.name: p.read_bytes() for p in destination.iterdir()} == expected


def test_desktop_stage_publishes_complete_assets(release_dirs, monkeypatch):
    source, destination = release_dirs
    monkeypatch.setattr(release, "_stage_into", _stage_assets)
    release.stage(source, destination, "1.2.3", "revision")
    assert {p.name: p.read_bytes() for p in destination.iterdir()} == {
        "keep": b"existing", "a.zip": b"first", "b.zip": b"second",
    }
