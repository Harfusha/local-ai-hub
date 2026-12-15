from __future__ import annotations

import hashlib
import json
import zipfile

import pytest

from local_ai_hub import http_server
from tools.desktop import HubControl, transfer
from tools import desktop_smoke


def _file_refs(app, root):
    from contextlib import closing

    with closing(app.preprocessor._connect()) as connection:
        rows = connection.execute(
            "SELECT path, content_hash FROM file_refs WHERE root=? ORDER BY path",
            (str(root.resolve()),),
        ).fetchall()
    return {str(path): str(content_hash) for path, content_hash in rows}


def _assert_complete_progress(events, phase, total):
    matching = [(done, announced) for item_phase, done, announced in events if item_phase == phase]
    assert matching
    assert matching[0] == (0, total)
    assert matching[-1] == (total, total)
    assert all(announced == total and 0 <= done <= total for done, announced in matching)
    assert [done for done, _ in matching] == sorted(done for done, _ in matching)


def test_desktop_project_archive_roundtrip_uses_isolated_hub_and_preserves_rows(tmp_path, monkeypatch):
    source = tmp_path / "synthetic-project"
    source.mkdir()
    payloads = {
        "alpha.py": "def alpha():\n    return 'synthetic alpha record'\n",
        "beta.py": "def beta():\n    return 'synthetic beta record'\n",
    }
    for name, content in payloads.items():
        (source / name).write_bytes(content.encode("utf-8"))
    expected_hashes = {
        name: hashlib.sha256(content.encode("utf-8")).hexdigest()
        for name, content in payloads.items()
    }
    target = tmp_path / "restored-project"
    target.mkdir()
    for name, content in payloads.items():
        (target / name).write_bytes(content.encode("utf-8"))
    target_before_import = {
        name: (target / name).read_bytes() for name in payloads
    }

    archive_path = tmp_path / "project.bundle.zip"
    export_progress = []
    import_progress = []

    hub_temp = tmp_path / "hub"
    hub_temp.mkdir()
    with desktop_smoke.isolated_hub(hub_temp) as (config, _ready, _url, _observed):
        app = http_server.APP
        assert app is not None
        # Isolated fixture may register the synthetic root; preprocessing workers,
        # inference, model downloads, and external services remain disabled.
        monkeypatch.setattr(app.preprocessor, "enabled", True)
        registration = app.preprocessor.register(str(source), source="desktop")
        assert registration.get("success") is True
        for name in payloads:
            indexed = app.preprocessor.fast_update_file(str(source), name)
            assert indexed.get("success") is True
        assert _file_refs(app, source) == expected_hashes

        control = HubControl(str(config))
        exported = transfer(
            control,
            "bundle_export",
            {"file": str(archive_path), "root": str(source), "confirmed": True},
            progress=lambda *event: export_progress.append(event),
        )
        assert exported.get("success") is True
        assert exported["desktop_transfer"]["operation"] == "bundle_export"
        assert exported["desktop_transfer"]["root"] == str(source.resolve())
        assert archive_path.is_file() and archive_path.stat().st_size == exported["bytes"]
        assert zipfile.is_zipfile(archive_path)
        with zipfile.ZipFile(archive_path) as bundle:
            assert bundle.namelist() == ["bundle.json"]
            manifest = json.loads(bundle.read("bundle.json"))
        assert manifest["format"] == "local-ai-hub-project-bundle"
        exported_refs = {
            row["path"]: row["content_hash"]
            for row in manifest["tables"]["file_refs"]
        }
        assert exported_refs == expected_hashes
        _assert_complete_progress(export_progress, "download", exported["bytes"])

        restored = transfer(
            control,
            "bundle_import",
            {"file": str(archive_path), "root": str(target), "confirmed": True},
            progress=lambda *event: import_progress.append(event),
        )
        assert restored.get("success") is True
        assert restored.get("status") == "complete"
        assert restored.get("files_imported") == len(payloads)
        assert restored["desktop_transfer"]["root"] == str(target.resolve())
        assert _file_refs(app, target) == expected_hashes
        assert {name: (target / name).read_bytes() for name in payloads} == target_before_import
        _assert_complete_progress(import_progress, "upload", archive_path.stat().st_size)

        occupied = tmp_path / "already-exists.zip"
        sentinel = b"preserve existing destination"
        occupied.write_bytes(sentinel)
        with pytest.raises(ValueError, match="Destination exists"):
            transfer(
                control,
                "bundle_export",
                {"file": str(occupied), "root": str(source), "confirmed": True},
            )
        assert occupied.read_bytes() == sentinel
