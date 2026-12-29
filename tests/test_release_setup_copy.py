import hashlib
import json

import pytest

from tools import verify_windows_setup_release as setup


def test_setup_copy_rejects_corrupted_published_binary(tmp_path, monkeypatch):
    source, destination = tmp_path / "source", tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    binary = source / "LocalAIHub-Setup.exe"
    binary.write_bytes(b"verified setup")
    acceptance = json.dumps({
        "format": 1, "revision": "revision-a", "first_install": "passed",
        "repair": "passed", "agent_mcp": "passed",
    }).encode()
    (source / "windows-setup-acceptance.json").write_bytes(acceptance)
    (source / "windows-setup-signing.json").write_text(json.dumps({
        "format": 1, "revision": "revision-a", "status": "Valid", "signer": "fixture",
        "signed_render_smoke": "passed", "sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "acceptance_sha256": hashlib.sha256(acceptance).hexdigest(),
    }), encoding="utf-8")
    copy = setup.shutil.copyfileobj

    def corrupt_copy(source_stream, target_stream):
        copy(source_stream, target_stream)
        if source_stream.name == str(binary):
            target_stream.seek(0)
            target_stream.write(b"corrupted during copy")
            target_stream.truncate()

    monkeypatch.setattr(setup.shutil, "copyfileobj", corrupt_copy)
    with pytest.raises(ValueError, match="checksum"):
        setup.copy_setup_release(source, destination, "revision-a")
    assert list(destination.iterdir()) == []


def test_setup_copy_preserves_existing_destination(tmp_path, monkeypatch):
    source, destination = tmp_path / "source", tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    assets = tuple(source / name for name in ("setup.exe", "signing.json", "acceptance.json"))
    for asset in assets:
        asset.write_bytes(b"release")
    existing = destination / assets[1].name
    existing.write_bytes(b"operator data")
    monkeypatch.setattr(setup, "verify_setup_release", lambda *_: assets)
    with pytest.raises(ValueError, match="already contains"):
        setup.copy_setup_release(source, destination, "revision-a")
    assert existing.read_bytes() == b"operator data"
    assert not (destination / assets[0].name).exists()
