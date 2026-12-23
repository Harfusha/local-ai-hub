import json

import pyzipper
import pytest

from local_ai_hub.diagnostics_export import create_diagnostics_archive
from local_ai_hub.diagnostics_import import inspect_archive


def test_import_cleanup_preserves_foreign_files_and_replacements(tmp_path):
    from local_ai_hub.diagnostics_import import _cleanup_owned, _identity

    root = tmp_path / "import"
    root.mkdir()
    owned_file = root / "owned"
    owned_file.write_text("ours", encoding="utf-8")
    owned = {root: _identity(root), owned_file: _identity(owned_file)}
    foreign = root / "foreign"
    foreign.write_text("keep", encoding="utf-8")
    _cleanup_owned(owned, root)
    assert not owned_file.exists()
    assert foreign.read_text(encoding="utf-8") == "keep"
    assert root.exists()


def test_import_rejects_duplicate_manifest_entries(tmp_path):
    path = tmp_path / "duplicate.zip"
    entry = {"name": "state/log", "bytes": 1, "status": "included"}
    with pyzipper.AESZipFile(path, "w") as archive:
        archive.setpassword(b"test")
        archive.setencryption(pyzipper.WZ_AES, nbits=256)
        archive.writestr("manifest.json", json.dumps({"format": "local-ai-hub-support", "version": 2,
                                                     "files": [entry, entry]}))
        archive.writestr("state/log", b"x")
    with pytest.raises(ValueError, match="Duplicate support manifest"):
        inspect_archive(path, "test", destination=tmp_path / "out")
    assert not (tmp_path / "out").exists()


def test_support_export_can_be_verified_and_imported(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    (state / "hub.log").write_text("synthetic event", encoding="utf-8")
    with create_diagnostics_archive(state, source_root=tmp_path / "missing") as export:
        report = inspect_archive(export.path, export.password, destination=tmp_path / "imported")
        assert report["scope"] == "installation_all_projects"
        assert (tmp_path / "imported" / "manifest.json").is_file()
        assert any(p.read_text(encoding="utf-8") == "synthetic event"
                   for p in (tmp_path / "imported").rglob("*.log"))
        with pytest.raises(Exception):
            inspect_archive(export.path, "wrong-password", destination=tmp_path / "wrong")
        assert not (tmp_path / "wrong").exists()
        with pytest.raises(FileExistsError):
            inspect_archive(export.path, export.password, destination=tmp_path / "imported")


def test_support_import_rejects_traversal_and_size_before_writing(tmp_path):
    archive_path = tmp_path / "bad.zip"
    with pyzipper.AESZipFile(archive_path, "w", compression=pyzipper.ZIP_BZIP2) as archive:
        archive.setpassword(b"test")
        archive.setencryption(pyzipper.WZ_AES, nbits=256)
        archive.writestr("manifest.json", json.dumps({"format": "local-ai-hub-support", "version": 2}))
        archive.writestr("../escape", b"bad")
    with pytest.raises(ValueError, match="Unsafe"):
        inspect_archive(archive_path, "test", destination=tmp_path / "output")
    assert not (tmp_path / "output").exists()
    with pytest.raises(ValueError, match="size limit"):
        inspect_archive(archive_path, "test", max_archive_bytes=1)


def test_support_import_rejects_manifest_mismatch_and_expansion_limit(tmp_path):
    archive_path = tmp_path / "bad.zip"
    with pyzipper.AESZipFile(archive_path, "w") as archive:
        archive.setpassword(b"test")
        archive.setencryption(pyzipper.WZ_AES, nbits=256)
        archive.writestr("manifest.json", json.dumps({
            "format": "local-ai-hub-support", "version": 2, "files": []}))
        archive.writestr("state/log", b"unexpected")
    with pytest.raises(ValueError, match="manifest does not match"):
        inspect_archive(archive_path, "test", destination=tmp_path / "output")
    with pytest.raises(ValueError, match="Expanded archive"):
        inspect_archive(archive_path, "test", max_source_bytes=1)
    assert not (tmp_path / "output").exists()
