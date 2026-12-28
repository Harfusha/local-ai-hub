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
    copy = setup.shutil.copy2

    def corrupt_copy(source_path, target_path):
        result = copy(source_path, target_path)
        if source_path.name == binary.name:
            target_path.write_bytes(b"corrupted during copy")
        return result

    monkeypatch.setattr(setup.shutil, "copy2", corrupt_copy)
    with pytest.raises(ValueError, match="checksum"):
        setup.copy_setup_release(source, destination, "revision-a")
