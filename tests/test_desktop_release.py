from __future__ import annotations

import hashlib
import json
import plistlib
import zipfile

import pytest

from tools.verify_desktop_release import _verify_mac_app, _verify_windows_attestation


def test_windows_attestation_must_bind_to_the_signed_binary():
    binary = b"signed executable"
    receipt = {"format": 1, "status": "Valid", "signer": "CN=Local AI Hub",
               "thumbprint": "a" * 40, "sha256": hashlib.sha256(binary).hexdigest()}

    _verify_windows_attestation(receipt, binary)
    with pytest.raises(ValueError, match="not bound"):
        _verify_windows_attestation({**receipt, "sha256": "0" * 64}, binary)


def test_macos_app_receipt_and_binary_must_match_portable_archive(tmp_path):
    binary = b"signed executable"
    path = tmp_path / "desktop.app.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Local AI Hub.app/Contents/MacOS/local-ai-hub-desktop", binary)
        archive.writestr("Local AI Hub.app/Contents/Info.plist", plistlib.dumps({
            "CFBundleIdentifier": "com.harfusha.local-ai-hub",
            "CFBundleExecutable": "local-ai-hub-desktop",
            "CFBundleShortVersionString": "8.2.1",
        }))
        archive.writestr("Local AI Hub.app/Contents/_CodeSignature/CodeResources", b"signature metadata")
        archive.writestr("notarization-receipt.json", json.dumps({
            "format": 1, "status": "Accepted", "submission_id": "submission-id",
            "submitted_zip_sha256": "a" * 64, "binary_sha256": hashlib.sha256(binary).hexdigest(),
            "team_id": "TEAM123456",
        }))

    _verify_mac_app(path, version="8.2.1", binary=binary)
    with pytest.raises(ValueError, match="differs"):
        _verify_mac_app(path, version="8.2.1", binary=b"different")
