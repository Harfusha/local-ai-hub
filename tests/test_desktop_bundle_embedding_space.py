from __future__ import annotations

import hashlib
import io
import json
import zipfile
from contextlib import closing
from pathlib import Path

from local_ai_hub import app as app_module
from local_ai_hub.app import LocalAIApp
from local_ai_hub.rag_constants import RAG_CHUNKER_VERSION


def _app(config_dir: Path) -> LocalAIApp:
    config_dir.mkdir(parents=True, exist_ok=True)
    from tools.state_migrations import run_state_migrations

    state_dir = config_dir / "state"
    run_state_migrations(state_dir)
    config_path = config_dir / "config.toml"
    config_path.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nstate_dir = "{state_dir.as_posix()}"\n'
        "[preprocessing]\nenabled = false\nreject_temp_projects = false\n",
        encoding="utf-8",
    )
    return LocalAIApp(str(config_path))


def _embedded_bundle(
    tmp_path: Path, *, chunker_version: str = RAG_CHUNKER_VERSION,
) -> tuple[bytes, Path, str]:
    source_root = tmp_path / "source-project"
    source_root.mkdir()
    (source_root / "manual.md").write_text("portable manual text\n", encoding="utf-8")
    source_app = _app(tmp_path / "source-app")
    try:
        root = str(source_root.resolve())
        workspace = source_app.rag.workspace_id(root)
        identity = "a" * 64
        content = "Title: Manual\nContent:\nportable manual text"
        with closing(source_app.rag._connect()) as con:
            con.execute(
                "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id,chunk_count) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (workspace, "manual.md", 1, 20, hashlib.sha256(content.encode()).hexdigest(),
                 "manual-source-hash", "und", None, 1),
            )
            con.execute(
                "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
                "VALUES(?,?,?,?,?,?,?)",
                (workspace, "manual.md", 0, hashlib.sha256(content.encode()).hexdigest(), content,
                 "[0.25,0.75]", identity),
            )
            source_app.rag._store_workspace_embedding_space(con, workspace, identity)
            con.execute(
                "INSERT INTO rag_meta(key,value) VALUES(?,?)",
                (source_app.rag._workspace_chunker_version_key(workspace), chunker_version),
            )
            con.commit()
        return source_app.export_bundle(root), source_root, identity
    finally:
        source_app.close()


def _rewrite_tables(bundle: bytes, update) -> bytes:
    with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
        payload = json.loads(archive.read("bundle.json"))
    update(payload["tables"])
    canonical = app_module.json_dumps(
        payload["tables"], ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    payload["tables_sha256"] = hashlib.sha256(canonical).hexdigest()
    raw_json = app_module.json_dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    result = io.BytesIO()
    with zipfile.ZipFile(result, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("bundle.json", raw_json)
    return result.getvalue()


def test_desktop_bundle_restore_rebinds_embedding_space_for_incremental_indexing(tmp_path: Path) -> None:
    bundle, _source_root, identity = _embedded_bundle(tmp_path)
    target_root = tmp_path / "restored-project"
    target_root.mkdir()
    (target_root / "manual.md").write_text("portable manual text\n", encoding="utf-8")
    app = _app(tmp_path / "target-app")
    try:
        result = app.import_bundle(bundle, str(target_root))
        assert result["success"] is True

        workspace = app.rag.workspace_id(str(target_root.resolve()))
        with closing(app.rag._connect()) as con:
            assert app.rag._stored_workspace_embedding_space(con, workspace) == identity
            assert app.rag._workspace_has_vectors_in_space(con, workspace, identity)
            assert app.rag._stored_workspace_chunker_version(con, workspace) == RAG_CHUNKER_VERSION
            assert app.rag._workspace_chunker_index_is_current(con, workspace)

        incremental = app.rag.index_paths_step(str(target_root), workspace=workspace, paths=[])
        assert incremental["success"] is True
        assert incremental.get("error_code") != "embedding_space_rebuild_required"
    finally:
        app.close()


def test_desktop_bundle_restore_preserves_stale_chunker_version(tmp_path: Path) -> None:
    stale_version = "python-ast-contiguous-gaps-v2"
    bundle, _source_root, _identity = _embedded_bundle(tmp_path, chunker_version=stale_version)
    target_root = tmp_path / "restored-project"
    target_root.mkdir()
    (target_root / "manual.md").write_text("portable manual text\n", encoding="utf-8")
    app = _app(tmp_path / "target-app")
    try:
        result = app.import_bundle(bundle, str(target_root))
        assert result["success"] is True

        workspace = app.rag.workspace_id(str(target_root.resolve()))
        with closing(app.rag._connect()) as con:
            assert app.rag._stored_workspace_chunker_version(con, workspace) == stale_version
            assert not app.rag._workspace_chunker_index_is_current(con, workspace)
    finally:
        app.close()


def test_desktop_bundle_restore_without_chunker_metadata_requires_reindex(tmp_path: Path) -> None:
    bundle, _source_root, _identity = _embedded_bundle(tmp_path)

    def remove_workspace_metadata(tables: dict) -> None:
        tables.pop("rag_workspace_metadata", None)

    bundle_without_metadata = _rewrite_tables(bundle, remove_workspace_metadata)
    target_root = tmp_path / "restored-project"
    target_root.mkdir()
    (target_root / "manual.md").write_text("portable manual text\n", encoding="utf-8")
    app = _app(tmp_path / "target-app")
    try:
        result = app.import_bundle(bundle_without_metadata, str(target_root))
        assert result["success"] is True

        workspace = app.rag.workspace_id(str(target_root.resolve()))
        with closing(app.rag._connect()) as con:
            assert app.rag._stored_workspace_chunker_version(con, workspace) is None
            assert not app.rag._workspace_chunker_index_is_current(con, workspace)
    finally:
        app.close()


def test_desktop_bundle_rejects_mixed_embedding_spaces_before_import_mutates(tmp_path: Path) -> None:
    bundle, _source_root, _identity = _embedded_bundle(tmp_path)

    def add_mixed_chunk(tables: dict) -> None:
        tables["rag_files"][0]["chunk_count"] = 2
        mixed = dict(tables["rag_chunks"][0])
        mixed["chunk_no"] = 1
        mixed["embedding_space"] = "b" * 64
        tables["rag_chunks"].append(mixed)

    invalid_bundle = _rewrite_tables(bundle, add_mixed_chunk)
    target_root = tmp_path / "restored-project"
    target_root.mkdir()
    app = _app(tmp_path / "target-app")
    try:
        result = app.import_bundle(invalid_bundle, str(target_root))
        assert result["success"] is False
        assert result["error"] == "mixed RAG embedding spaces; bundle import refused"
        workspace = app.rag.workspace_id(str(target_root.resolve()))
        with closing(app.rag._connect()) as con:
            assert con.execute("SELECT 1 FROM chunks WHERE workspace=? LIMIT 1", (workspace,)).fetchone() is None
            assert app.rag._stored_workspace_embedding_space(con, workspace) is None
    finally:
        app.close()
