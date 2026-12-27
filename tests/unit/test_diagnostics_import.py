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


def test_import_rejects_replaced_parent_after_open(tmp_path, monkeypatch):
    from pathlib import Path

    state = tmp_path / "state"
    state.mkdir()
    (state / "hub.log").write_text("synthetic event", encoding="utf-8")
    destination = tmp_path / "imported"
    original_open = Path.open
    replaced = False

    def replace_parent_then_open(path, mode="r", *args, **kwargs):
        nonlocal replaced
        if mode == "xb" and destination in path.parents and not replaced:
            replaced = True
            path.parent.rename(tmp_path / "original-parent")
            path.parent.mkdir(parents=True)
        return original_open(path, mode, *args, **kwargs)

    with create_diagnostics_archive(state, source_root=tmp_path / "missing") as export:
        monkeypatch.setattr(Path, "open", replace_parent_then_open)
        with pytest.raises(ValueError, match="Import directory changed"):
            inspect_archive(export.path, export.password, destination=destination)
    assert replaced
    assert all(path.stat().st_size == 0 for path in destination.rglob("*") if path.is_file())


def test_import_rejects_redirected_open_handle_before_writing(tmp_path, monkeypatch):
    import local_ai_hub.diagnostics_import as diagnostics_import

    state = tmp_path / "state"
    state.mkdir()
    (state / "hub.log").write_text("synthetic event", encoding="utf-8")
    destination = tmp_path / "imported"
    monkeypatch.setattr(diagnostics_import, "_opened_file_path", lambda _stream: tmp_path / "outside")
    with create_diagnostics_archive(state, source_root=tmp_path / "missing") as export:
        with pytest.raises(ValueError, match="Import file changed after opening"):
            inspect_archive(export.path, export.password, destination=destination)
    # An unconfirmed output is never written or claimed by cleanup.
    assert all(path.stat().st_size == 0 for path in destination.rglob("*") if path.is_file())


def test_import_does_not_claim_a_replaced_output_path(tmp_path, monkeypatch):
    import local_ai_hub.diagnostics_import as diagnostics_import

    state = tmp_path / "state"
    state.mkdir()
    (state / "hub.log").write_text("synthetic event", encoding="utf-8")
    destination = tmp_path / "imported"
    original_identity = diagnostics_import._identity

    def replaced_identity(path):
        identity = original_identity(path)
        return (identity[0], identity[1] + 1) if path.is_file() else identity

    with create_diagnostics_archive(state, source_root=tmp_path / "missing") as export:
        monkeypatch.setattr(diagnostics_import, "_identity", replaced_identity)
        with pytest.raises(ValueError, match="Import file changed after opening"):
            inspect_archive(export.path, export.password, destination=destination)
    # An unconfirmed pathname must never be removed by cleanup.
    assert any(path.is_file() for path in destination.rglob("*"))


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


def test_archive_limit_checks_opened_file_before_zip_parsing(tmp_path, monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace

    path = tmp_path / "oversized.zip"
    path.write_bytes(b"x" * 100)
    original_stat = Path.stat

    def stale_stat(self, *args, **kwargs):
        return SimpleNamespace(st_size=0) if self == path else original_stat(self, *args, **kwargs)

    def unexpected_zip(*args, **kwargs):
        pytest.fail("archive parsing must not start before the open-file size check")

    monkeypatch.setattr(Path, "stat", stale_stat)
    monkeypatch.setattr(pyzipper, "AESZipFile", unexpected_zip)
    with pytest.raises(ValueError, match="size limit"):
        inspect_archive(path, "test", max_archive_bytes=10)


def test_import_rejects_fifo_without_blocking(tmp_path):
    import os
    import subprocess
    import sys

    if not hasattr(os, "mkfifo") or not hasattr(os, "O_NONBLOCK"):
        pytest.skip("Nonblocking FIFOs unavailable")
    fifo = tmp_path / "archive.fifo"
    os.mkfifo(fifo)
    script = (
        "import sys\n"
        "from pathlib import Path\n"
        "from local_ai_hub.diagnostics_import import inspect_archive\n"
        "try: inspect_archive(Path(sys.argv[1]), 'test')\n"
        "except ValueError as exc:\n"
        "    assert 'regular file' in str(exc)\n"
        "else: raise AssertionError('FIFO accepted')\n"
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(sys.path)
    subprocess.run([sys.executable, "-B", "-c", script, str(fifo)], env=env, timeout=5, check=True)


def test_import_rejects_linked_destination_ancestor_before_creating_root(tmp_path, monkeypatch):
    import local_ai_hub.diagnostics_import as diagnostics_import

    parent = tmp_path / "parent"
    parent.mkdir()
    destination = parent / "nested" / "output"
    destination.parent.mkdir()
    original_identity = diagnostics_import._identity

    def identity(path):
        if path == parent:
            raise ValueError("Linked import paths are not permitted")
        return original_identity(path)

    state = tmp_path / "state"
    state.mkdir()
    (state / "hub.log").write_text("synthetic event", encoding="utf-8")
    with create_diagnostics_archive(state, source_root=tmp_path / "missing") as export:
        monkeypatch.setattr(diagnostics_import, "_identity", identity)
        with pytest.raises(ValueError, match="Linked import paths"):
            inspect_archive(export.path, export.password, destination=destination)
    assert not destination.exists()
