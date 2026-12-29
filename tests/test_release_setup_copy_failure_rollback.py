import hashlib
import json

import pytest

from tools import verify_windows_setup_release as setup


@pytest.fixture
def release_dirs(tmp_path):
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

    (destination / "keep.txt").write_bytes(b"preexisting")
    return source, destination


def assert_clean_retry(source, destination):
    assert {p.name: p.read_bytes() for p in destination.iterdir()} == {"keep.txt": b"preexisting"}
    setup.copy_setup_release(source, destination, "revision-a")
    for asset in setup.verify_setup_release(destination, "revision-a"):
        assert asset.read_bytes() == (source / asset.name).read_bytes()
    assert (destination / "keep.txt").read_bytes() == b"preexisting"


@pytest.mark.parametrize("failure_on_call", [1, 2, 3])
def test_setup_copy_removes_partial_output_when_copy_raises(release_dirs, monkeypatch, failure_on_call):
    source, destination = release_dirs
    copy_calls = 0

    def fail_after_partial_write(copy_source, target):
        nonlocal copy_calls
        copy_calls += 1
        if copy_calls < failure_on_call:
            target.write(copy_source.read())
            return
        target.write(b"partial setup")
        raise OSError("simulated copy failure")

    with monkeypatch.context() as patch:
        patch.setattr(setup.shutil, "copyfileobj", fail_after_partial_write)
        with pytest.raises(OSError, match="simulated copy failure"):
            setup.copy_setup_release(source, destination, "revision-a")

    assert copy_calls == failure_on_call
    assert_clean_retry(source, destination)


def test_setup_copy_removes_only_created_assets_after_receipt_mismatch(release_dirs, monkeypatch):
    source, destination = release_dirs

    def copy_with_receipt_mismatch(copy_source, target):
        content = copy_source.read()
        if str(target.name).endswith("windows-setup-acceptance.json"):
            content += b" "
        target.write(content)

    with monkeypatch.context() as patch:
        patch.setattr(setup.shutil, "copyfileobj", copy_with_receipt_mismatch)
        with pytest.raises(ValueError, match="Signed Windows setup does not match"):
            setup.copy_setup_release(source, destination, "revision-a")

    assert_clean_retry(source, destination)


def test_setup_rollback_reports_locked_file_and_continues(release_dirs, monkeypatch):
    source, destination = release_dirs
    locked = destination / "windows-setup-signing.json"
    unlink = setup.Path.unlink

    def deny_locked(path, *args, **kwargs):
        if path == locked:
            raise PermissionError("fixture locked")
        return unlink(path, *args, **kwargs)

    def fail_last(copy_source, target):
        target.write(copy_source.read())
        if str(target.name).endswith("windows-setup-acceptance.json"):
            raise OSError("copy failed")

    with monkeypatch.context() as patch:
        patch.setattr(setup.Path, "unlink", deny_locked)
        patch.setattr(setup.shutil, "copyfileobj", fail_last)
        with pytest.raises(OSError, match="copy failed") as caught:
            setup.copy_setup_release(source, destination, "revision-a")
    assert any(str(locked) in note and "fixture locked" in note for note in caught.value.__notes__)
    assert locked.read_bytes() == (source / locked.name).read_bytes()
    with pytest.raises(ValueError, match="already contains"):
        setup.copy_setup_release(source, destination, "revision-a")
    locked.unlink()
    assert_clean_retry(source, destination)
