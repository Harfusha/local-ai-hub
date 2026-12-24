from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import tempfile
import time
import zipfile
from contextlib import closing
from pathlib import Path

import pytest

from local_ai_hub import app as app_module
from local_ai_hub.agent_memory import MemoryRecord
from local_ai_hub.app import LocalAIApp
from local_ai_hub.preprocess import PREPROCESS_ANALYZER_VERSION
from local_ai_hub.preprocess_card_store import path_file_card_key


class SimulatedProcessCrash(BaseException):
    pass


class _CrashBeforeTransaction:
    def __init__(self, connection, error_type=SimulatedProcessCrash):
        self.connection = connection
        self.error_type = error_type

    def execute(self, sql, *args):
        if sql.strip().upper() == "BEGIN IMMEDIATE":
            raise self.error_type()
        return self.connection.execute(sql, *args)

    def close(self):
        self.connection.close()


def _app(config_dir: Path) -> tuple[LocalAIApp, Path]:
    config_dir.mkdir(parents=True, exist_ok=True)
    from tools.state_migrations import run_state_migrations

    state_dir = config_dir / "state"
    run_state_migrations(state_dir)
    config_path = config_dir / "config.toml"
    config_path.write_text(
        f'[local_ai_hub]\nconfig_schema_version = 1\n\n[server]\nstate_dir = "{(config_dir / "state").as_posix()}"\n'
        "[preprocessing]\nenabled = false\nreject_temp_projects = false\n"
        "[agent_state]\nenabled = true\n",
        encoding="utf-8",
    )
    return LocalAIApp(str(config_path)), config_path


def _source_bundle(tmp_path: Path, source_root: Path) -> bytes:
    source_app, _ = _app(tmp_path / "source-app")
    try:
        source_root_path = source_root.as_posix()
        source_workspace = source_app.rag.workspace_id(source_root_path)
        with closing(source_app.deterministic._connect()) as con:
            con.execute(
                "INSERT INTO files(root,path,content_hash,language,is_test,updated_at) VALUES(?,?,?,?,?,?)",
                (source_root_path, "new.py", "new-hash", "python", 0, time.time()),
            )
            con.commit()
        with closing(source_app.rag.legacy_store._connect()) as con:
            con.execute(
                "INSERT INTO files(workspace,path,mtime_ns,size,content_hash) VALUES(?,?,?,?,?)",
                (source_workspace, "new.py", 1, 8, "new-hash"),
            )
            con.execute(
                "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) VALUES(?,?,?,?,?,?,?)",
                (source_workspace, "new.py", 0, "new-hash", "new bundle text", "", ""),
            )
            con.commit()
        records = []
        for index in (1, 2):
            task_id = f"bundle-task-{index}"
            records.append(
                source_app.agent_memory.record(
                    MemoryRecord.create(
                        # Portable local task findings belong in the runtime
                        # bundle; durable facts are published through Git.
                        kind="finding",
                        scope="task",
                        scope_id=task_id,
                        key=f"bundle-memory-{index}",
                        value={"index": index},
                        provenance={"root": source_root_path, "task_id": task_id},
                    ),
                    actor="bundle_fixture",
                )
            )
        return source_app.export_bundle(
            source_root_path,
            agent_state_record_ids=[record.record_id for record in records],
            agent_state_contexts={
                record.record_id: {
                    "scope": record.scope,
                    "scope_id": record.scope_id,
                    "root": source_root_path,
                    "task_id": record.scope_id,
                }
                for record in records
            },
        )
    finally:
        source_app.close()


def _task_memory_context(record: MemoryRecord, root: str) -> dict[str, object]:
    return {
        "scope": record.scope,
        "scope_id": record.scope_id,
        "task_id": record.scope_id,
        "root": root,
    }


def test_project_bundle_roundtrip_preserves_native_root_indexes(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "source" / "shared"
    target = tmp_path / "target" / "shared"
    source.mkdir(parents=True)
    target.mkdir(parents=True)
    source_file = "portable_topic.py"
    portable_source = "def portable_topic():\n    return 'source project'\n"
    (source / source_file).write_text(portable_source, encoding="utf-8")
    (target / source_file).write_text(portable_source, encoding="utf-8")
    (target / "old_topic.py").write_text("def old_topic():\n    return 'target project'\n", encoding="utf-8")
    app, _ = _app(tmp_path / "bundle-app")
    try:
        # Exercise the registry without starting background preprocessing workers.
        monkeypatch.setattr(app.preprocessor, "enabled", True)
        # This scenario verifies that lexical bundle rows do not become
        # semantically eligible without an independently qualified route.
        monkeypatch.setattr(app.rag.legacy_store, "_embedding_retrieval_route", lambda *_args, **_kwargs: None)
        for root, relative in ((source, source_file), (target, "old_topic.py")):
            assert app.preprocessor.register(str(root), source="desktop")["success"] is True
            update = app.preprocessor.fast_update_file(str(root), relative)
            assert update["success"] and update["deterministic_updated"]
        source_ref_path = app.preprocessor._root(str(source))
        with closing(app.preprocessor._connect()) as con:
            source_digest = str(con.execute(
                "SELECT content_hash FROM file_refs WHERE root=? AND path=?", (source_ref_path, source_file),
            ).fetchone()[0])
        assert app.code_index.update_files_batch(str(source), [(source_file, source_digest)])[
            "success"
        ]
        assert app.code_index.find_symbol(str(source), "portable_topic")["returned_count"] == 1
        source_workspace = app.rag.workspace_id(str(source))
        target_workspace = app.rag.workspace_id(str(target))
        assert source_workspace != target_workspace
        indexed = app.rag.index_paths_step(str(source), workspace=source_workspace, paths=[source_file])
        assert indexed["success"] and indexed["processed_paths"] == [source_file]

        stored_root = app.preprocessor._root(str(source))
        with closing(app.preprocessor._connect()) as con:
            source_ref = con.execute(
                "SELECT content_hash FROM file_refs WHERE root=? AND path=?", (stored_root, source_file),
            ).fetchone()
            digest = str(source_ref[0])
            source_card_key = path_file_card_key(
                digest, "deterministic-stub", stored_root, source_file,
            )
            card_json = json.dumps({
                "purpose": "portable source file", "symbols": [], "dependencies": [],
                "side_effects": [], "risks": [], "tests": [], "keywords": [],
                "epistemic_class": "deterministic_fact",
            })
            con.execute(
                "INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) "
                "VALUES(?,?,?,?,?,0,0,0)",
                (source_card_key, digest, "deterministic-stub", PREPROCESS_ANALYZER_VERSION, card_json),
            )
            con.execute(
                "UPDATE file_refs SET card_key=? WHERE root=? AND path=?",
                (source_card_key, stored_root, source_file),
            )
            con.execute(
                "INSERT INTO module_cards(root,module,revision_hash,card_json,updated_at) VALUES(?,?,?,?,0)",
                (stored_root, "<root>", "valid-module-revision", '{"purpose":"valid module summary"}'),
            )
            con.execute(
                "INSERT INTO project_cards(root,revision_hash,card_json,updated_at) VALUES(?,?,?,0)",
                (stored_root, "valid-project-revision", '{"purpose":"valid project summary"}'),
            )
            con.commit()

        bundle = app.export_bundle(str(source))
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            payload = json.loads(archive.read("bundle.json"))
        portable_source = source.resolve().as_posix()
        assert payload["root"] == portable_source
        tables = payload["tables"]
        assert [row["root"] for row in tables["projects"]] == [portable_source]
        exported_refs = {row["path"]: row["card_key"] for row in tables["file_refs"]}
        assert exported_refs == {source_file: path_file_card_key(digest, "deterministic-stub", portable_source, source_file)}
        assert [row["card_key"] for row in tables["content_cards"]] == [exported_refs[source_file]]
        assert tables["module_cards"] == [{
            "root": portable_source, "module": "<root>", "revision_hash": "valid-module-revision",
            "card_json": '{"purpose":"valid module summary"}', "updated_at": 0.0,
        }]
        assert tables["project_cards"][0]["card_json"] == '{"purpose":"valid project summary"}'
        assert [row["path"] for row in tables["deterministic_files"]] == [source_file]
        assert any(row["name"] == "portable_topic" for row in tables["deterministic_facts"])
        assert tables["rag_project_file_owners"] == [
            {"workspace": source_workspace, "root": portable_source, "path": source_file}
        ]

        result = app.import_bundle(bundle, target.as_posix())
        assert result["success"] and result["status"] == "complete" and result["files_imported"] == 1
        assert result["reindex_required"] is True
        assert result["indexing_status"] == "queued"
        native_target = str(target.resolve())
        assert result["root"] == target.resolve().as_posix()
        registered = app.preprocessor.status()["projects"]
        assert {row["root"] for row in registered} == {str(source.resolve()), native_target}
        restored = next(row for row in registered if row["root"] == native_target)
        assert restored["status"] == "queued" and restored["phase"] == "code_index"
        assert restored["workspace"] == target_workspace
        assert app.code_index.find_symbol(native_target, "portable_topic")["returned_count"] == 0
        with closing(app.rag.legacy_store._connect()) as read:
            binding = read.execute(
                "SELECT value FROM rag_meta WHERE key=?",
                (app.rag.legacy_store._workspace_root_identity_key(target_workspace),),
            ).fetchone()
            assert binding is not None
            assert binding[0] == app.rag.legacy_store._project_root_identity(native_target)
        # A normal destination RAG worker can reprocess imported source rows
        # under the destination root without an ambiguous-workspace rejection.
        rag_reindex = app.rag.index_paths_step(
            native_target, workspace=target_workspace, paths=[source_file],
        )
        assert rag_reindex.get("success") is True, rag_reindex
        # The queued derived-index pass uses the imported file refs and actual
        # destination files; code symbols are never copied from the source root.
        with closing(app.preprocessor._connect()) as read:
            project_row = read.execute(
                "SELECT * FROM projects WHERE root=?", (native_target,),
            ).fetchone()
        assert project_row is not None
        assert app.preprocessor._step_code_index(dict(project_row)) is True
        assert app.code_index.find_symbol(native_target, "portable_topic")["returned_count"] == 1
        with closing(app.preprocessor._connect()) as read:
            refs = {
                row["path"]: row["card_key"] for row in read.execute(
                    "SELECT path,card_key FROM file_refs WHERE root=?", (native_target,),
                )
            }
            assert refs == {
                source_file: path_file_card_key(digest, "deterministic-stub", native_target, source_file),
            }
            imported = read.execute(
                "SELECT card_json FROM content_cards WHERE card_key=?", (refs[source_file],),
            ).fetchone()
            assert imported[0] == card_json
            module = read.execute(
                "SELECT card_json FROM module_cards WHERE root=? AND module='<root>'", (native_target,),
            ).fetchone()
            project = read.execute(
                "SELECT card_json FROM project_cards WHERE root=?", (native_target,),
            ).fetchone()
            assert module[0] == '{"purpose":"valid module summary"}'
            assert project[0] == '{"purpose":"valid project summary"}'
        with closing(app.deterministic._connect()) as read:
            saved = read.execute("SELECT path FROM files WHERE root=?", (native_target,)).fetchall()
            assert [row[0] for row in saved] == [source_file]
            facts = read.execute("SELECT name FROM facts WHERE root=?", (native_target,)).fetchall()
            assert "portable_topic" in {row[0] for row in facts}
        with closing(app.rag.legacy_store._connect()) as read:
            owners = read.execute(
                "SELECT root, path FROM project_file_owners WHERE workspace=?", (target_workspace,)
            ).fetchall()
            assert [tuple(row) for row in owners] == [(native_target, source_file)]
        # The fixture has no independent active embedding qualification, so
        # its lexical rows must not claim semantic index eligibility.
        assert app.rag.indexed_paths(workspace=source_workspace, paths=[source_file]) == set()

        stale_target = tmp_path / "stale-target"
        stale_target.mkdir()
        with closing(app.preprocessor._connect()) as con:
            con.execute(
                "INSERT INTO content_cards(card_key,content_hash,model,analyzer_version,card_json,created_at,accessed_at,hits) "
                "VALUES(?,?,?,?,?,0,0,0)",
                ("legacy-pathless", digest, "deterministic-stub", PREPROCESS_ANALYZER_VERSION,
                 '{"epistemic_class":"deterministic_fact","keywords":["wrong"]}'),
            )
            con.execute(
                "INSERT INTO file_refs(root,path,content_hash,size,needs_hash,generation,card_key,updated_at) "
                "VALUES(?,?,?,1,0,1,'legacy-pathless',0)",
                (stored_root, "bad/legacy.py", digest),
            )
            con.execute(
                "INSERT INTO module_cards(root,module,revision_hash,card_json,updated_at) VALUES(?,?,?,?,0)",
                (stored_root, "bad", "stale-module-revision", '{"purpose":"stale path claim"}'),
            )
            con.execute(
                "UPDATE project_cards SET card_json=? WHERE root=?",
                ('{"purpose":"stale aggregate claim"}', stored_root),
            )
            con.commit()
        stale_bundle = app.export_bundle(str(source))
        with zipfile.ZipFile(io.BytesIO(stale_bundle)) as archive:
            stale_tables = json.loads(archive.read("bundle.json"))["tables"]
        stale_refs = {row["path"]: row["card_key"] for row in stale_tables["file_refs"]}
        assert stale_refs == {
            source_file: path_file_card_key(digest, "deterministic-stub", portable_source, source_file),
            "bad/legacy.py": None,
        }
        assert [row["module"] for row in stale_tables["module_cards"]] == ["<root>"]
        assert stale_tables["project_cards"] == []
        assert (stale_tables["projects"][0]["status"], stale_tables["projects"][0]["phase"]) == ("queued", "files")

        stale_result = app.import_bundle(stale_bundle, str(stale_target))
        assert stale_result["success"] and stale_result["status"] == "complete"
        stale_root = str(stale_target.resolve())
        with closing(app.preprocessor._connect()) as read:
            stale_project = read.execute(
                "SELECT status,phase,last_complete_at FROM projects WHERE root=?", (stale_root,),
            ).fetchone()
            assert tuple(stale_project[:2]) == ("queued", "code_index")
            assert stale_project[2] == 0
            refs = {
                row["path"]: row["card_key"] for row in read.execute(
                    "SELECT path,card_key FROM file_refs WHERE root=?", (stale_root,),
                )
            }
            assert refs == {
                source_file: path_file_card_key(digest, "deterministic-stub", stale_root, source_file),
                "bad/legacy.py": None,
            }
            modules = read.execute(
                "SELECT module,card_json FROM module_cards WHERE root=?", (stale_root,),
            ).fetchall()
            assert [row["module"] for row in modules] == ["<root>"]
            assert modules[0]["card_json"] == '{"purpose":"valid module summary"}'
            assert read.execute(
                "SELECT COUNT(*) FROM project_cards WHERE root=?", (stale_root,),
            ).fetchone()[0] == 0
        assert "stale path claim" not in json.dumps(app.preprocessor.lookup(stale_root, ""))
        assert "stale aggregate claim" not in json.dumps(app.preprocessor.lookup(stale_root, ""))
    finally:
        app.close()


@pytest.mark.parametrize("foreign_binding", [False, True])
def test_bundle_import_refuses_ambiguous_or_foreign_rag_workspace_without_replacing_rows(
    tmp_path: Path, foreign_binding: bool,
) -> None:
    source_root = tmp_path / "source-repo"
    target_root = tmp_path / "target-repo"
    foreign_root = tmp_path / "foreign-repo"
    source_root.mkdir()
    target_root.mkdir()
    foreign_root.mkdir()
    bundle = _source_bundle(tmp_path, source_root)
    app, _ = _app(tmp_path / "target-app")
    try:
        workspace = app.rag.workspace_id(str(target_root.resolve()))
        path = "existing.py"
        with closing(app.rag.legacy_store._connect()) as con:
            if foreign_binding:
                con.execute(
                    "INSERT INTO rag_meta(key,value) VALUES(?,?)",
                    (app.rag.legacy_store._workspace_root_identity_key(workspace),
                     app.rag.legacy_store._project_root_identity(foreign_root)),
                )
            con.execute(
                "INSERT INTO files(workspace,path,mtime_ns,size,content_hash) VALUES(?,?,?,?,?)",
                (workspace, path, 1, 7, "existing-hash"),
            )
            con.execute(
                "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
                "VALUES(?,?,?,?,?,?,?)",
                (workspace, path, 0, "existing-hash", "preserve these rows", "", ""),
            )
            con.commit()

        result = app.import_bundle(bundle, str(target_root))

        assert result["success"] is False
        assert result["error_code"] == "rag_workspace_binding_conflict"
        with closing(app.rag.legacy_store._connect()) as read:
            assert read.execute(
                "SELECT content_hash FROM files WHERE workspace=? AND path=?", (workspace, path),
            ).fetchone()[0] == "existing-hash"
            assert read.execute(
                "SELECT text FROM chunks WHERE workspace=? AND path=?", (workspace, path),
            ).fetchone()[0] == "preserve these rows"
            binding = read.execute(
                "SELECT value FROM rag_meta WHERE key=?",
                (app.rag.legacy_store._workspace_root_identity_key(workspace),),
            ).fetchone()
            if foreign_binding:
                assert binding[0] == app.rag.legacy_store._project_root_identity(foreign_root)
            else:
                assert binding is None
        with closing(app.preprocessor._connect()) as read:
            assert read.execute(
                "SELECT COUNT(*) FROM projects WHERE root=?", (str(target_root.resolve()),),
            ).fetchone()[0] == 0
    finally:
        app.close()


def test_bundle_import_rejects_malformed_rag_embedding_before_staging(tmp_path: Path) -> None:
    source_root = tmp_path / "source-repo"
    target_root = tmp_path / "target-repo"
    source_root.mkdir()
    target_root.mkdir()
    source_bundle = _source_bundle(tmp_path, source_root)
    with zipfile.ZipFile(io.BytesIO(source_bundle)) as source_archive:
        bundle_data = json.loads(source_archive.read("bundle.json"))

    bundle_data["tables"]["rag_chunks"][0]["embedding"] = {"malformed": True}
    table_json = app_module.json_dumps(
        bundle_data["tables"], ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    bundle_data["tables_sha256"] = hashlib.sha256(table_json).hexdigest()
    raw_json = app_module.json_dumps(
        bundle_data, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    rewritten_bundle = io.BytesIO()
    with zipfile.ZipFile(rewritten_bundle, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("bundle.json", raw_json)

    target_app, _config_path = _app(tmp_path / "target-app")
    root_path = target_root.as_posix()
    try:
        result = target_app.import_bundle(rewritten_bundle.getvalue(), root_path)

        assert result["success"] is False
        assert result.get("recovery_pending") is not True
        journal_dir = Path(target_app.config["server"]["state_dir"]) / "bundle-imports"
        assert not journal_dir.exists() or not list(journal_dir.glob("*.json"))
        with closing(target_app.deterministic._connect()) as con:
            assert con.execute("SELECT COUNT(*) FROM files WHERE root=?", (root_path,)).fetchone()[0] == 0
        workspace = target_app.rag.workspace_id(root_path)
        with closing(target_app.rag.legacy_store._connect()) as con:
            assert con.execute(
                "SELECT COUNT(*) FROM chunks WHERE workspace=?", (workspace,)
            ).fetchone()[0] == 0
        with closing(sqlite3.connect(target_app.agent_state.db_path)) as con:
            imported_memory = con.execute(
                "SELECT key FROM agent_memory_records WHERE key IN (?, ?) ORDER BY key",
                ("bundle-memory-1", "bundle-memory-2"),
            ).fetchall()
            imported_events = con.execute(
                "SELECT COUNT(*) FROM agent_events WHERE idempotency_key LIKE 'bundle-import:%'"
            ).fetchone()[0]
        assert imported_memory == []
        assert imported_events == 0
    finally:
        target_app.close()


def test_bundle_roundtrip_preserves_rag_language_provenance_without_qualifying_stale_route(tmp_path: Path):
    source_root = tmp_path / "source-provenance"
    target_root = tmp_path / "target-provenance"
    source_root.mkdir()
    target_root.mkdir()
    source_app, _ = _app(tmp_path / "source-provenance-app")
    try:
        root = source_root.as_posix()
        workspace = source_app.rag.workspace_id(root)
        with closing(source_app.rag.legacy_store._connect()) as con:
            con.execute(
                "INSERT INTO files(workspace,path,mtime_ns,size,content_hash,source_hash,language,route_id,chunk_count) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (workspace, "doc:guide", 1, 5, "indexed-hash", "document-hash", "en", "a" * 64, 1),
            )
            con.execute(
                "INSERT INTO chunks(workspace,path,chunk_no,content_hash,text,embedding,embedding_space) "
                "VALUES(?,?,?,?,?,?,?)",
                (workspace, "doc:guide", 0, "chunk-hash", "indexed text", "[1,0]", "b" * 64),
            )
            con.execute(
                "INSERT INTO rag_documents(workspace,path,language,route_id,content_hash) VALUES(?,?,?,?,?)",
                (workspace, "doc:guide", "en", "a" * 64, "document-hash"),
            )
            con.commit()
        bundle = source_app.export_bundle(root)
    finally:
        source_app.close()

    target_app, _ = _app(tmp_path / "target-provenance-app")
    try:
        result = target_app.import_bundle(bundle, target_root.as_posix())
        assert result["success"] is True
        workspace = target_app.rag.workspace_id(target_root.as_posix())
        with closing(target_app.rag.legacy_store._connect()) as con:
            assert tuple(con.execute(
                "SELECT source_hash,language,route_id,chunk_count FROM files WHERE workspace=? AND path='doc:guide'",
                (workspace,),
            ).fetchone()) == ("document-hash", "en", "a" * 64, 1)
            assert tuple(con.execute(
                "SELECT language,route_id,content_hash FROM rag_documents WHERE workspace=? AND path='doc:guide'",
                (workspace,),
            ).fetchone()) == ("en", "a" * 64, "document-hash")
        # Imported route IDs are data, not current runtime qualification.
        assert target_app.rag.indexed_paths(workspace=workspace, paths=["doc:guide"]) == set()
    finally:
        target_app.close()


def test_bundle_import_rejects_unqualified_rag_language_before_mutation(tmp_path: Path):
    source_root = tmp_path / "source-invalid-language"
    target_root = tmp_path / "target-invalid-language"
    source_root.mkdir()
    target_root.mkdir()
    bundle = _source_bundle(tmp_path, source_root)
    with zipfile.ZipFile(io.BytesIO(bundle)) as source_archive:
        bundle_data = json.loads(source_archive.read("bundle.json"))
    bundle_data["tables"]["rag_files"][0]["language"] = "*"
    bundle_data["tables"]["rag_files"][0]["route_id"] = "a" * 64
    tables_json = app_module.json_dumps(
        bundle_data["tables"], ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    bundle_data["tables_sha256"] = hashlib.sha256(tables_json).hexdigest()
    rewritten = io.BytesIO()
    with zipfile.ZipFile(rewritten, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "bundle.json",
            app_module.json_dumps(bundle_data, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
        )

    target_app, _ = _app(tmp_path / "target-invalid-language-app")
    try:
        result = target_app.import_bundle(rewritten.getvalue(), target_root.as_posix())
        assert result["success"] is False
        assert "language provenance" in result["error"]
        workspace = target_app.rag.workspace_id(target_root.as_posix())
        with closing(target_app.rag.legacy_store._connect()) as con:
            assert con.execute("SELECT COUNT(*) FROM files WHERE workspace=?", (workspace,)).fetchone()[0] == 0
            assert con.execute("SELECT COUNT(*) FROM chunks WHERE workspace=?", (workspace,)).fetchone()[0] == 0
    finally:
        target_app.close()


def test_bundle_import_rejects_retired_tenant_fields_before_staging(tmp_path: Path) -> None:
    source_root = tmp_path / "source-repo"
    target_root = tmp_path / "target-repo"
    source_root.mkdir()
    target_root.mkdir()
    source_bundle = _source_bundle(tmp_path, source_root)
    with zipfile.ZipFile(io.BytesIO(source_bundle)) as source_archive:
        bundle_data = json.loads(source_archive.read("bundle.json"))

    bundle_data["tenant"] = None
    raw_json = app_module.json_dumps(
        bundle_data, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    legacy_bundle = io.BytesIO()
    with zipfile.ZipFile(legacy_bundle, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("bundle.json", raw_json)

    target_app, _config_path = _app(tmp_path / "target-app")
    try:
        result = target_app.import_bundle(legacy_bundle.getvalue(), target_root.as_posix())

        assert result["success"] is False
        assert "retired tenant fields" in result["error"]
        journal_dir = Path(target_app.config["server"]["state_dir"]) / "bundle-imports"
        assert not journal_dir.exists()
    finally:
        target_app.close()


@pytest.mark.parametrize(
    "crash_point",
    ["after_preprocessor", "after_deterministic", "after_rag", "after_first_memory_record"],
)
def test_bundle_import_recovers_after_store_commit_crash(tmp_path: Path, monkeypatch, crash_point: str):
    source_root = tmp_path / "source-repo"
    target_root = tmp_path / "target-repo"
    source_root.mkdir()
    target_root.mkdir()
    bundle = _source_bundle(tmp_path, source_root)

    target_app, config_path = _app(tmp_path / "target-app")
    target_root_path = target_root.as_posix()
    target_storage_root = str(target_root.resolve())
    target_workspace = target_app.rag.workspace_id(target_root_path)
    try:
        with closing(target_app.preprocessor._connect()) as con:
            con.execute(
                "INSERT INTO projects(root,workspace,status,phase,registered_at,updated_at,next_check_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (target_root_path, target_workspace, "failed", "failed", time.time(), time.time(), 0),
            )
            con.commit()
        with closing(target_app.deterministic._connect()) as con:
            con.execute(
                "INSERT INTO files(root,path,content_hash,language,is_test,updated_at) VALUES(?,?,?,?,?,?)",
                (target_root_path, "old.py", "old-hash", "python", 0, time.time()),
            )
            con.commit()
        with closing(target_app.rag.legacy_store._connect()) as con:
            con.execute(
                "INSERT INTO rag_meta(key,value) VALUES(?,?)",
                (target_app.rag.legacy_store._workspace_root_identity_key(target_workspace),
                 target_app.rag.legacy_store._project_root_identity(target_storage_root)),
            )
            con.execute(
                "INSERT INTO files(workspace,path,mtime_ns,size,content_hash) VALUES(?,?,?,?,?)",
                (target_workspace, "old.py", 1, 8, "old-hash"),
            )
            con.commit()

        if crash_point == "after_preprocessor":
            original_connect = target_app.deterministic._connect
            monkeypatch.setattr(
                target_app.deterministic,
                "_connect",
                lambda: _CrashBeforeTransaction(original_connect()),
            )
        elif crash_point == "after_deterministic":
            original_connect = target_app.rag.legacy_store._connect
            monkeypatch.setattr(
                target_app.rag.legacy_store,
                "_connect",
                lambda: _CrashBeforeTransaction(original_connect()),
            )
        else:
            original_record = target_app.agent_memory.record
            calls = 0

            def crash_during_memory_records(*args, **kwargs):
                nonlocal calls
                calls += 1
                if crash_point == "after_rag" and calls == 1:
                    raise SimulatedProcessCrash()
                result = original_record(*args, **kwargs)
                if crash_point == "after_first_memory_record" and calls == 2:
                    raise SimulatedProcessCrash()
                return result

            monkeypatch.setattr(target_app.agent_memory, "record", crash_during_memory_records)
        with pytest.raises(SimulatedProcessCrash):
            target_app.import_bundle(bundle, target_root_path)
        with closing(target_app.preprocessor._connect()) as con:
            interrupted_project = con.execute(
                "SELECT status,phase FROM projects WHERE root=?", (target_storage_root,)
            ).fetchone()
            all_project_roots = [row[0] for row in con.execute("SELECT root FROM projects")]
        assert interrupted_project is not None and tuple(interrupted_project) == ("queued", "code_index")
        assert all_project_roots == [target_storage_root]
        journal_files = list((Path(target_app.config["server"]["state_dir"]) / "bundle-imports").glob("*.json"))
        assert len(journal_files) == 1
        manifest = json.loads(journal_files[0].read_text(encoding="utf-8"))
        assert manifest["status"] == "incomplete"
        expected_phases = {
            "after_preprocessor": ["preprocessor"],
            "after_deterministic": ["preprocessor", "deterministic"],
            "after_rag": ["preprocessor", "deterministic", "rag"],
            "after_first_memory_record": ["preprocessor", "deterministic", "rag"],
        }
        assert manifest["completed_phases"] == expected_phases[crash_point]
    finally:
        target_app.close()

    recovered_app = LocalAIApp(str(config_path))
    try:
        with closing(recovered_app.preprocessor._connect()) as con:
            project = con.execute(
                "SELECT status,phase FROM projects WHERE root=?", (target_storage_root,)
            ).fetchone()
        with closing(recovered_app.deterministic._connect()) as con:
            files = con.execute(
                "SELECT path,content_hash FROM files WHERE root=?", (target_storage_root,)
            ).fetchall()
        with closing(recovered_app.rag.legacy_store._connect()) as con:
            assert recovered_app.rag.legacy_store._workspace_index_generation(con, target_workspace) > 0
            chunks = con.execute(
                "SELECT path,text FROM chunks WHERE workspace=?",
                (target_workspace,),
            ).fetchall()
        with closing(sqlite3.connect(recovered_app.agent_state.db_path)) as con:
            memory_keys = con.execute(
                "SELECT key FROM agent_memory_records WHERE key IN (?, ?) ORDER BY key",
                ("bundle-memory-1", "bundle-memory-2"),
            ).fetchall()
            imported_events = con.execute(
                "SELECT COUNT(*) FROM agent_events WHERE idempotency_key LIKE 'bundle-import:%'"
            ).fetchone()[0]

        assert project is not None and tuple(project) == ("queued", "code_index")
        assert [(row[0], row[1]) for row in files] == [("new.py", "new-hash")]
        assert [(row[0], row[1]) for row in chunks] == [("new.py", "new bundle text")]
        assert [row[0] for row in memory_keys] == ["bundle-memory-1", "bundle-memory-2"]
        assert imported_events == 2
        assert recovered_app._bundle_import_recovery == {"status": "complete", "recovered": 1}
        assert not list((Path(recovered_app.config["server"]["state_dir"]) / "bundle-imports").glob("*.json"))
    finally:
        recovered_app.close()


def test_bundle_import_reports_incomplete_and_keeps_recovery_intent(tmp_path: Path, monkeypatch):
    source_root = tmp_path / "source-repo"
    target_root = tmp_path / "target-repo"
    source_root.mkdir()
    target_root.mkdir()
    bundle = _source_bundle(tmp_path, source_root)

    target_app, config_path = _app(tmp_path / "target-app")
    target_root_path = target_root.as_posix()
    original_connect = target_app.deterministic._connect
    monkeypatch.setattr(
        target_app.deterministic,
        "_connect",
        lambda: _CrashBeforeTransaction(original_connect(), RuntimeError),
    )
    try:
        result = target_app.import_bundle(bundle, target_root_path)
        assert result["success"] is False
        assert result["status"] == "incomplete"
        assert result["degraded"] is True
        assert result["recovery_pending"] is True
        journal_dir = Path(target_app.config["server"]["state_dir"]) / "bundle-imports"
        assert len(list(journal_dir.glob("*.json"))) == 1
    finally:
        target_app.close()

    recovered_app = LocalAIApp(str(config_path))
    try:
        assert recovered_app._bundle_import_recovery == {"status": "complete", "recovered": 1}
        with closing(recovered_app.deterministic._connect()) as con:
            files = con.execute(
                "SELECT path,content_hash FROM files WHERE root=?", (str(target_root.resolve()),)
            ).fetchall()
        assert [(row[0], row[1]) for row in files] == [("new.py", "new-hash")]
    finally:
        recovered_app.close()


def test_agent_state_bundle_recovers_after_partial_memory_commit(tmp_path: Path, monkeypatch):
    source_app, _ = _app(tmp_path / "source-app")
    source_root = tmp_path / "source-repo"
    source_root.mkdir()
    source_root_path = source_root.as_posix()
    try:
        records = []
        for index in (1, 2):
            task_id = f"standalone-task-{index}"
            records.append(
                source_app.agent_memory.record(
                    MemoryRecord.create(
                        kind="finding", scope="task", scope_id=task_id,
                        key=f"standalone-memory-{index}", value=index,
                        provenance={"root": source_root_path, "task_id": task_id},
                    ),
                    actor="bundle_fixture",
                )
            )
        bundle = source_app.export_bundle(
            source_root_path,
            agent_state_record_ids=[record.record_id for record in records],
            agent_state_contexts={record.record_id: _task_memory_context(record, source_root_path) for record in records},
        )
    finally:
        source_app.close()

    target_app, config_path = _app(tmp_path / "target-app")
    original_record = target_app.agent_memory.record
    calls = 0

    def crash_after_first_record(*args, **kwargs):
        nonlocal calls
        calls += 1
        result = original_record(*args, **kwargs)
        if calls == 1:
            raise SimulatedProcessCrash()
        return result

    monkeypatch.setattr(target_app.agent_memory, "record", crash_after_first_record)
    try:
        with pytest.raises(SimulatedProcessCrash):
            target_app.import_bundle(bundle)
    finally:
        target_app.close()

    recovered_app = LocalAIApp(str(config_path))
    try:
        with closing(sqlite3.connect(recovered_app.agent_state.db_path)) as con:
            keys = con.execute(
                "SELECT key FROM agent_memory_records WHERE key LIKE 'standalone-memory-%' ORDER BY key"
            ).fetchall()
            imported_events = con.execute(
                "SELECT COUNT(*) FROM agent_events WHERE idempotency_key LIKE 'bundle-import:%'"
            ).fetchone()[0]
        assert [row[0] for row in keys] == ["standalone-memory-1", "standalone-memory-2"]
        assert imported_events == 2
        assert recovered_app._bundle_import_recovery == {"status": "complete", "recovered": 1}
    finally:
        recovered_app.close()


def test_invalid_pending_journal_fails_app_startup_closed(tmp_path: Path):
    config_dir = tmp_path / "target-app"
    app, config_path = _app(config_dir)
    app.close()
    journal_dir = config_dir / "state" / "bundle-imports"
    journal_dir.mkdir(parents=True)
    (journal_dir / "invalid.json").write_text('{"schema_version":1,"import_id":"bad"}', encoding="utf-8")

    with pytest.raises(RuntimeError, match="bundle import recovery incomplete"):
        LocalAIApp(str(config_path))


def test_startup_replays_bundle_imports_before_async_jobs(tmp_path: Path, monkeypatch):
    startup_order: list[str] = []
    original_recovery = LocalAIApp._recover_pending_bundle_imports

    def recover_bundles(app: LocalAIApp) -> None:
        startup_order.append("bundles")
        original_recovery(app)

    monkeypatch.setattr(LocalAIApp, "_recover_pending_bundle_imports", recover_bundles)
    monkeypatch.setattr(app_module.AsyncJobManager, "recover", lambda _jobs: startup_order.append("jobs"))

    app, _ = _app(tmp_path / "target-app")
    try:
        assert startup_order.index("bundles") < startup_order.index("jobs")
    finally:
        app.close()


def test_bundle_restore_uses_bounded_write_transactions(tmp_path: Path, monkeypatch) -> None:
    from local_ai_hub.sqlite_support import write_transaction

    source_root = tmp_path / "source-project"
    source_root.mkdir()
    bundle = _source_bundle(tmp_path, source_root)
    target_root = tmp_path / "target-project"
    target_root.mkdir()
    app, _ = _app(tmp_path / "target-app")
    observed: list[dict[str, object]] = []

    def record_transaction(connection, **kwargs):
        observed.append(kwargs)
        return write_transaction(connection, **kwargs)

    monkeypatch.setattr(app_module, "write_transaction", record_transaction, raising=False)
    try:
        result = app.import_bundle(bundle, target_root.as_posix())

        assert result["success"] is True
        assert len(observed) == 3
        assert all(item["max_duration_seconds"] == 5.0 for item in observed)
        assert all(item["rollback_label"] == "bundle import" for item in observed)
    finally:
        app.close()


def test_staging_journal_replays_and_orphan_payload_fails_closed(tmp_path: Path, monkeypatch):
    source_root = tmp_path / "source-repo"
    source_root.mkdir()
    bundle = _source_bundle(tmp_path, source_root)
    target_dir = tmp_path / "target-app"
    target_app, config_path = _app(target_dir)
    target_app.close()

    bundle_hash = hashlib.sha256(bundle).hexdigest()
    import_id = hashlib.sha256(f"{bundle_hash}\0".encode("utf-8")).hexdigest()
    journal_dir = target_dir / "state" / "bundle-imports"
    journal_dir.mkdir(parents=True)
    (journal_dir / f"{import_id}.bundle").write_bytes(bundle)
    (journal_dir / f"{import_id}.json").write_text(
        json.dumps({
            "schema_version": 1,
            "import_id": import_id,
            "bundle_sha256": bundle_hash,
            "target_root": None,
            "status": "staging",
            "completed_phases": [],
            "updated_at": time.time(),
        }),
        encoding="utf-8",
    )

    recovered_app = LocalAIApp(str(config_path))
    try:
        assert recovered_app._bundle_import_recovery == {"status": "complete", "recovered": 1}
    finally:
        recovered_app.close()

    (journal_dir / "orphan.bundle").write_bytes(b"untracked staged payload")
    closed = []
    close = LocalAIApp.close

    def close_failed_start(app, **kwargs):
        close(app, **kwargs)
        closed.append(app)

    monkeypatch.setattr(LocalAIApp, "close", close_failed_start)
    with pytest.raises(RuntimeError, match="untracked staged bundle payload"):
        LocalAIApp(str(config_path))
    assert len(closed) == 1
    assert not closed[0].scheduler._dispatcher.is_alive()


def test_staging_journal_without_payload_fails_startup_closed(tmp_path: Path):
    config_dir = tmp_path / "target-app"
    app, config_path = _app(config_dir)
    app.close()
    journal_dir = config_dir / "state" / "bundle-imports"
    journal_dir.mkdir(parents=True)
    import_id = "a" * 64
    (journal_dir / f"{import_id}.json").write_text(
        json.dumps({
            "schema_version": 1,
            "import_id": import_id,
            "bundle_sha256": "b" * 64,
            "target_root": None,
            "status": "staging",
            "completed_phases": [],
            "updated_at": time.time(),
        }),
        encoding="utf-8",
    )

    with pytest.raises(RuntimeError, match="staged payload is missing"):
        LocalAIApp(str(config_path))


def test_payload_staging_failure_reports_pending_recovery(tmp_path: Path, monkeypatch):
    source_root = tmp_path / "source-repo"
    target_root = tmp_path / "target-repo"
    source_root.mkdir()
    target_root.mkdir()
    bundle = _source_bundle(tmp_path, source_root)
    target_app, config_path = _app(tmp_path / "target-app")
    original_temporary_file = tempfile.NamedTemporaryFile

    def fail_payload_staging(*args, **kwargs):
        if str(kwargs.get("prefix", "")).endswith(".bundle."):
            raise OSError("simulated payload staging failure")
        return original_temporary_file(*args, **kwargs)

    monkeypatch.setattr(tempfile, "NamedTemporaryFile", fail_payload_staging)
    try:
        result = target_app.import_bundle(bundle, target_root.as_posix())
        assert result["success"] is False
        assert result["status"] == "incomplete"
        assert result["degraded"] is True
        assert result["recovery_pending"] is True
    finally:
        target_app.close()

    with pytest.raises(RuntimeError, match="staged payload is missing"):
        LocalAIApp(str(config_path))


def test_agent_state_initial_journal_failure_reports_no_pending_recovery(tmp_path: Path, monkeypatch):
    source_app, _ = _app(tmp_path / "source-app")
    source_root = tmp_path / "source-repo"
    source_root.mkdir()
    source_root_path = source_root.as_posix()
    try:
        task_id = "staging-failure-task"
        record = source_app.agent_memory.record(
            MemoryRecord.create(
                kind="finding", scope="task", scope_id=task_id, key="staging-failure", value=True,
                provenance={"root": source_root_path, "task_id": task_id},
            ),
            actor="bundle_fixture",
        )
        bundle = source_app.export_bundle(
            source_root_path,
            agent_state_record_ids=[record.record_id],
            agent_state_contexts={record.record_id: _task_memory_context(record, source_root_path)},
        )
    finally:
        source_app.close()

    target_app, _ = _app(tmp_path / "target-app")
    original_temporary_file = tempfile.NamedTemporaryFile

    def fail_journal_staging(*args, **kwargs):
        if str(kwargs.get("prefix", "")).endswith(".json."):
            raise OSError("simulated initial journal failure")
        return original_temporary_file(*args, **kwargs)

    monkeypatch.setattr(tempfile, "NamedTemporaryFile", fail_journal_staging)
    try:
        result = target_app.import_bundle(bundle)
        assert result["success"] is False
        assert result["status"] == "not_started"
        assert result["degraded"] is False
        assert result["recovery_pending"] is False
    finally:
        target_app.close()


def test_dangling_journal_directory_symlink_fails_closed(tmp_path: Path, monkeypatch):
    app, _ = _app(tmp_path / "target-app")
    app.close()
    journal_dir = Path(app.config["server"]["state_dir"]) / "bundle-imports"
    original_exists = Path.exists
    original_is_symlink = Path.is_symlink

    def exists(path: Path) -> bool:
        if path == journal_dir:
            return False
        return original_exists(path)

    def is_symlink(path: Path) -> bool:
        if path == journal_dir:
            return True
        return original_is_symlink(path)

    monkeypatch.setattr(Path, "exists", exists)
    monkeypatch.setattr(Path, "is_symlink", is_symlink)
    with pytest.raises(RuntimeError, match="journal path is not a regular directory"):
        app._recover_pending_bundle_imports()


def test_pending_bundle_recovery_rejects_target_root_identity_mismatch(
    tmp_path: Path, monkeypatch
):
    app, _ = _app(tmp_path / "target-app")
    payload = b"staged bundle payload"
    bundle_sha256 = hashlib.sha256(payload).hexdigest()
    recorded_root = str((tmp_path / "recorded-root").resolve(strict=False)).replace("\\", "/")
    forged_root = str((tmp_path / "forged-root").resolve(strict=False)).replace("\\", "/")
    import_id = hashlib.sha256(f"{bundle_sha256}\0{recorded_root}".encode("utf-8")).hexdigest()
    journal_dir = Path(app.config["server"]["state_dir"]) / "bundle-imports"
    journal_dir.mkdir(parents=True)
    (journal_dir / f"{import_id}.bundle").write_bytes(payload)
    (journal_dir / f"{import_id}.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "import_id": import_id,
                "bundle_sha256": bundle_sha256,
                "target_root": forged_root,
                "status": "incomplete",
                "completed_phases": [],
                "updated_at": time.time(),
            }
        ),
        encoding="utf-8",
    )
    replayed_roots: list[str | None] = []
    monkeypatch.setattr(
        app,
        "import_bundle",
        lambda _payload, root=None: replayed_roots.append(root) or {"success": True},
    )
    try:
        with pytest.raises(RuntimeError, match="target root does not match import identity"):
            app._recover_pending_bundle_imports()

        assert replayed_roots == []
    finally:
        app.close()
