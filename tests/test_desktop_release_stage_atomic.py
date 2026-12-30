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


def test_stage_asset_read_rejects_oversize(tmp_path):
    asset = tmp_path / "asset"
    asset.write_bytes(b"1234")
    with pytest.raises(ValueError, match="oversized"):
        release._read_stage_archive(asset, 3)


def test_stage_asset_read_rejects_changed_metadata(tmp_path, monkeypatch):
    from types import SimpleNamespace

    asset = tmp_path / "asset"
    asset.write_bytes(b"1234")
    fstat = os.fstat
    calls = 0

    def changed_fstat(fd):
        nonlocal calls
        info = fstat(fd)
        calls += 1
        if calls == 1:
            return info
        fields = ("st_dev", "st_ino", "st_mode", "st_size", "st_mtime_ns", "st_ctime_ns")
        values = {name: getattr(info, name) for name in fields}
        values["st_size"] += 1
        return SimpleNamespace(**values)

    monkeypatch.setattr(release.os, "fstat", changed_fstat)
    with pytest.raises(ValueError, match="changed while reading"):
        release._read_stage_archive(asset, 8)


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


def test_desktop_stage_validates_copied_sbom(release_dirs, monkeypatch):
    source, destination = release_dirs
    stem = "local-ai-hub-desktop-Linux-X64"
    (source / (stem + ".zip")).write_bytes(b"archive")
    (source / (stem + ".sbom.cdx.json")).write_bytes(b"valid")
    monkeypatch.setattr(release, "TARGETS", (("Linux", "X64"),))
    monkeypatch.setattr(release, "verify_archive", lambda *a, **k: ({"format": 2}, b"binary"))
    read = release._read_stage_archive

    def corrupt_read(path, *args):
        raw, info = read(path, *args)
        return (b"corrupt" if path.name.endswith(".sbom.cdx.json") else raw), info

    def verify_sbom(path, **kwargs):
        if path.read_bytes() != b"valid":
            raise ValueError("invalid staged SBOM")

    monkeypatch.setattr(release, "_read_stage_archive", corrupt_read)
    monkeypatch.setattr(release, "verify_sbom", verify_sbom)
    with pytest.raises(ValueError, match="staged SBOM"):
        release.stage(source, destination, "1.2.3", "revision")
    assert {p.name: p.read_bytes() for p in destination.iterdir()} == {"keep": b"existing"}
