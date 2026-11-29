from __future__ import annotations

import hashlib
import json
import plistlib
import zipfile

import pytest

from tools.verify_desktop_release import _verify_mac_app, _verify_windows_attestation
from tools import verify_desktop_release
from tools.desktop_sbom import RUST_TARGETS, bind_sbom, verify_sbom


def test_desktop_sbom_targets_match_the_release_matrix():
    assert set(RUST_TARGETS) == set(verify_desktop_release.TARGETS)


def test_release_tag_version_accepts_stable_and_qa_semver():
    assert verify_desktop_release.release_version("v1.2.3") == "1.2.3"
    assert verify_desktop_release.release_version("v1.2.3-qa.4") == "1.2.3"
    assert verify_desktop_release.release_version("v01.2.3-qa.04") == "01.2.3"


@pytest.mark.parametrize("tag", [
    "1.2.3", "v1.2", "v1.2.3-rc.1", "v1.2.3+build.4",
    "v1.2.3;Delete :CFBundleIdentifier", "v1.2.3\nInjected",
])
def test_release_tag_version_rejects_nonstable_or_command_injection(tag):
    with pytest.raises(ValueError, match="stable or QA vMAJOR.MINOR.PATCH"):
        verify_desktop_release.release_version(tag)


def test_macos_signing_workflow_validates_tag_before_using_bundle_version():
    workflow = (verify_desktop_release.ROOT / ".github/workflows/desktop.yml").read_text(encoding="utf-8")
    assert "release_version(sys.argv[1])" in workflow
    assert 'Set :CFBundleShortVersionString $VERSION' in workflow
    assert 'Set :CFBundleVersion $VERSION' in workflow
    assert "${GITHUB_REF_NAME#v}" not in workflow


def test_desktop_ci_tracks_and_runs_desktop_bridge_contracts():
    workflow = (verify_desktop_release.ROOT / ".github/workflows/desktop.yml").read_text(encoding="utf-8")
    trigger_paths = workflow.split("  pull_request:\n", 1)[1].split("    strategy:", 1)[0]
    test_command = next(line for line in workflow.splitlines() if "python -m pytest tests/test_desktop_control.py" in line)
    for path in (
        "tools/auto_update.py", "tools/update_install.py", "tools/update_transaction.py", "tools/uninstall.py",
        "tools/desktop_dispatch*.py", "tests/test_desktop_cli_contract.py",
        "tests/test_desktop_operator_catalog.py", "tests/test_desktop_smoke.py",
        "tests/test_auto_update.py", "tests/test_update_install.py",
        "tests/acceptance/test_uninstall_ownership_roundtrip.py", "tests/unit/test_uninstall_safety.py",
        "tests/test_packaging_assets.py", "tests/test_endpoint_stats_integration.py",
        "src/local_ai_hub/runtime_assets.py", "src/local_ai_hub/endpoint_stats.py",
    ):
        assert path in trigger_paths
    for test_file in (
        "tests/test_desktop_cli_contract.py", "tests/test_desktop_operator_catalog.py", "tests/test_desktop_smoke.py",
        "tests/test_auto_update.py", "tests/test_update_install.py",
        "tests/acceptance/test_uninstall_ownership_roundtrip.py", "tests/unit/test_uninstall_safety.py",
        "tests/test_packaging_assets.py", "tests/test_endpoint_stats_integration.py",
    ):
        assert test_file in test_command


def test_desktop_sbom_rejects_duplicate_json_fields(tmp_path):
    from tools.desktop_sbom import _load

    path = tmp_path / "duplicate.sbom.cdx.json"
    path.write_text(
        '{"bomFormat":"Other","bomFormat":"CycloneDX","specVersion":"1.5",'
        '"metadata":{"component":{"name":"local-ai-hub-desktop"}},'
        '"components":[{"name":"egui","version":"0.37.0"}]}',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Invalid desktop SBOM JSON"):
        _load(path)


def test_desktop_sbom_binds_the_exact_release_inputs(tmp_path):
    binary = tmp_path / "local-ai-hub-desktop"
    binary.write_bytes(b"release binary")
    lock = tmp_path / "Cargo.lock"
    lock.write_text('version = 4\n', encoding="utf-8")
    path = tmp_path / "desktop.sbom.cdx.json"
    path.write_text(json.dumps({
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "metadata": {"component": {"type": "application", "name": "local-ai-hub-desktop", "version": "0.1.0"}},
        "components": [{"type": "library", "name": "egui", "version": "0.37.0", "purl": "pkg:cargo/egui@0.37.0"}],
        "dependencies": [{"ref": "pkg:cargo/egui@0.37.0", "dependsOn": []}],
    }), encoding="utf-8")

    bind_sbom(path, binary_path=binary, cargo_lock=lock, revision="a" * 40,
              target="x86_64-unknown-linux-gnu")
    document = json.loads(path.read_text(encoding="utf-8"))
    properties = {item["name"]: item["value"] for item in document["metadata"]["properties"]}
    assert properties["local-ai-hub:repository_revision"] == "a" * 40
    assert properties["local-ai-hub:target"] == "x86_64-unknown-linux-gnu"
    assert properties["local-ai-hub:cargo_lock_sha256"] == hashlib.sha256(lock.read_bytes()).hexdigest()
    assert properties["local-ai-hub:binary_sha256"] == hashlib.sha256(binary.read_bytes()).hexdigest()
    verify_sbom(path, binary=binary.read_bytes(), cargo_lock=lock, revision="a" * 40,
                target="x86_64-unknown-linux-gnu")

    with pytest.raises(ValueError, match="binary"):
        verify_sbom(path, binary=b"different binary", cargo_lock=lock,
                    revision="a" * 40, target="x86_64-unknown-linux-gnu")
    other_lock = tmp_path / "other-Cargo.lock"
    other_lock.write_text('version = 3\n', encoding="utf-8")
    with pytest.raises(ValueError, match="cargo_lock_sha256"):
        verify_sbom(path, binary=binary.read_bytes(), cargo_lock=other_lock,
                    revision="a" * 40, target="x86_64-unknown-linux-gnu")


def test_release_staging_requires_and_copies_the_bound_platform_sbom(tmp_path, monkeypatch):
    binary = b"CI-built desktop"
    revision = "b" * 40
    source = tmp_path / "artifacts"
    target = source / "desktop-Linux-X64" / "desktop"
    target.mkdir(parents=True)
    (target / "local-ai-hub-desktop-Linux-X64.zip").write_bytes(b"verified package bytes")
    binary_file = tmp_path / "desktop-binary"
    binary_file.write_bytes(binary)
    sbom = target / "local-ai-hub-desktop-Linux-X64.sbom.cdx.json"
    sbom.write_text(json.dumps({
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "metadata": {"component": {"type": "application", "name": "local-ai-hub-desktop", "version": "0.1.0"}},
        "components": [{"type": "library", "name": "egui", "version": "0.37.0", "purl": "pkg:cargo/egui@0.37.0"}],
        "dependencies": [{"ref": "pkg:cargo/egui@0.37.0", "dependsOn": []}],
    }), encoding="utf-8")
    bind_sbom(sbom, binary_path=binary_file,
              cargo_lock=verify_desktop_release.ROOT / "desktop" / "Cargo.lock",
              revision=revision, target="x86_64-unknown-linux-gnu")
    monkeypatch.setattr(verify_desktop_release, "TARGETS", (("Linux", "X64"),))
    monkeypatch.setattr(verify_desktop_release, "verify_archive", lambda *args, **kwargs: ({"format": 2}, binary))
    destination = tmp_path / "release"
    destination.mkdir()

    verify_desktop_release.stage(source, destination, "8.2.2", revision)

    staged = destination / sbom.name
    assert staged.read_bytes() == sbom.read_bytes()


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
