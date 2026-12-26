from __future__ import annotations

import hashlib
import json
import zipfile
from types import SimpleNamespace

import pytest

from local_ai_hub import http_server
from tools.desktop import HubControl, transfer
from tools import desktop as desktop_module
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


def _lexical_results(app, root, query):
    result = app.rag.search(
        query,
        workspace=app.rag.workspace_id(str(root.resolve())),
        top_k=8,
        use_reranker=False,
        lexical_only=True,
    )
    assert result.get("success") is True, result
    return result["results"]


def test_desktop_project_archive_roundtrip_uses_isolated_hub_and_preserves_rows(tmp_path, monkeypatch):
    source = tmp_path / "synthetic-project"
    source.mkdir()
    payloads = {
        "alpha.py": (
            "def alpha():\n"
            "    \"\"\"Return the synthetic archive search beacon amber.\"\"\"\n"
            "    return 'synthetic alpha record'\n"
        ),
        "beta.py": (
            "def beta():\n"
            "    \"\"\"Return the synthetic archive search marker violet.\"\"\"\n"
            "    return 'synthetic beta record'\n"
        ),
    }
    for name, content in payloads.items():
        (source / name).write_bytes(content.encode("utf-8"))
    expected_hashes = {
        name: hashlib.sha256(content.encode("utf-8")).hexdigest()
        for name, content in payloads.items()
    }
    target = tmp_path / "Obnovený projekt 03"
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
        # Isolated fixture registers these temp roots; all indexing/search below
        # is lexical-only so no model or external inference service is used.
        monkeypatch.setattr(app.preprocessor, "enabled", True)
        registration = app.preprocessor.register(str(source), source="desktop")
        assert registration.get("success") is True
        for name in payloads:
            indexed = app.preprocessor.fast_update_file(str(source), name)
            assert indexed.get("success") is True
        assert _file_refs(app, source) == expected_hashes
        monkeypatch.setattr(app.rag.legacy_store, "_embedding_document_route", lambda language: (language, None))
        rag_index = app.rag.index(str(source))
        assert rag_index.get("success") is True, rag_index
        source_results = _lexical_results(app, source, "archive search beacon amber")
        assert any(row.get("path") == "alpha.py" and "beacon amber" in row.get("text", "")
                   for row in source_results)
        standalone_content = "FORESTBUNDLE572 isolated reference to forest_growth and river_flow."
        with monkeypatch.context() as no_embeddings:
            no_embeddings.setattr(
                app.rag.legacy_store, "_embedding_retrieval_route", lambda *args, **kwargs: None,
            )
            ingested_document = app.rag.ingest_document(
                root=str(source),
                workspace=app.rag.workspace_id(str(source.resolve())),
                content=standalone_content,
                title="Archive inspection",
            )
        assert ingested_document.get("success") is True, ingested_document
        source_document_results = _lexical_results(app, source, "FORESTBUNDLE572")
        assert any("FORESTBUNDLE572" in row.get("text", "") for row in source_document_results)
        assert _file_refs(app, target) == {}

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
            raw_manifest = bundle.read("bundle.json")
            manifest = json.loads(raw_manifest)
        assert manifest["format"] == "local-ai-hub-project-bundle"
        canonical_tables = json.dumps(
            manifest["tables"], ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        ).encode("utf-8")
        assert hashlib.sha256(canonical_tables).hexdigest() == manifest["tables_sha256"]
        exported_refs = {
            row["path"]: row["content_hash"]
            for row in manifest["tables"]["file_refs"]
        }
        assert exported_refs == expected_hashes
        rag_files = manifest["tables"]["rag_files"]
        rag_chunks = manifest["tables"]["rag_chunks"]
        expected_rag_paths = set(payloads) | {"doc:Archive inspection"}
        assert {row["path"] for row in rag_files} == expected_rag_paths
        assert {row["path"] for row in rag_chunks} == expected_rag_paths
        assert any("beacon amber" in row["text"] for row in rag_chunks)
        assert any("FORESTBUNDLE572" in row["text"] for row in rag_chunks)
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
        assert restored.get("reindex_required") is True
        assert restored.get("indexing_status") == "queued"
        assert restored["desktop_transfer"]["root"] == str(target.resolve())
        assert restored["desktop_transfer"]["bytes"] == archive_path.stat().st_size
        assert _file_refs(app, target) == expected_hashes
        assert {name: (target / name).read_bytes() for name in payloads} == target_before_import

        def assert_target_searchable():
            target_results = _lexical_results(app, target, "archive search beacon amber")
            assert any(row.get("path") == "alpha.py" and "beacon amber" in row.get("text", "")
                       for row in target_results)
            document_results = _lexical_results(app, target, "FORESTBUNDLE572")
            assert any("FORESTBUNDLE572" in row.get("text", "") for row in document_results)

        assert_target_searchable()
        target_reindex = app.rag.index(str(target))
        assert target_reindex.get("success") is True, target_reindex
        assert_target_searchable()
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

        class InterruptedResponse:
            status = 200

            def __init__(self):
                self.partial = b"PK interrupted archive bytes"
                self.chunks = iter((self.partial, b""))

            @staticmethod
            def getheader(name, default=None):
                return {"Content-Type": "application/zip", "Content-Length": "128"}.get(name, default)

            def read(self, _size):
                return next(self.chunks)

        class InterruptedConnection:
            def __init__(self, *_args, **_kwargs):
                self.response = InterruptedResponse()
                self.closed = False

            def request(self, *_args, **_kwargs):
                return None

            def getresponse(self):
                return self.response

            def close(self):
                self.closed = True

        monkeypatch.setattr(
            desktop_module,
            "http",
            SimpleNamespace(client=SimpleNamespace(HTTPConnection=InterruptedConnection)),
        )
        interrupted = tmp_path / "interrupted-export.zip"
        interrupted_parent_before = {path.name for path in tmp_path.iterdir()}
        interrupted_progress = []
        with pytest.raises(RuntimeError, match="Incomplete archive"):
            transfer(
                control,
                "bundle_export",
                {"file": str(interrupted), "root": str(source), "confirmed": True},
                progress=lambda *event: interrupted_progress.append(event),
            )
        assert not interrupted.exists()
        assert {path.name for path in tmp_path.iterdir()} == interrupted_parent_before
        assert interrupted_progress[0] == ("download", 0, 128)
        assert interrupted_progress[-1] == ("download", len(b"PK interrupted archive bytes"), 128)
