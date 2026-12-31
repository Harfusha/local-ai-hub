"""Scoped, rollbackable removal of persisted embedding payloads for Hub 8.0."""

from __future__ import annotations

import json
import os
import re
import shutil
from contextlib import closing
from pathlib import Path
from pathlib import PurePosixPath
import sqlite3
import tempfile
import time
from typing import Any

RESET_VERSION = "8.0"
_DATABASES = (
    "rag.sqlite3", "cache.sqlite", "cache.sqlite3", "semantic-cache.sqlite3",
    "agent_state.sqlite", "agent_state.sqlite3", "preprocess.sqlite3",
)
_ARCHIVE_ROOT_NAMES = {"backups", "recovery"}
_ARCHIVE_PREFIXES = ("rag-", "state.embedding-reset-v8.0-")


def _is_link(path: Path) -> bool:
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


class EmbeddingResetMigrationError(RuntimeError):
    def __init__(self, backup_path: Path, cause: Exception) -> None:
        self.backup_path = backup_path
        super().__init__(f"embedding reset failed; scoped database backup retained at {backup_path}: {cause}")


def _connect(path: Path, *, read_only: bool = False) -> sqlite3.Connection:
    if read_only:
        uri = path.resolve().as_uri() + "?mode=ro"
        return sqlite3.connect(uri, uri=True, timeout=15.0)
    con = sqlite3.connect(path, timeout=15.0)
    con.execute("PRAGMA busy_timeout=15000")
    return con


def _tables(con: sqlite3.Connection) -> set[str]:
    return {str(row[0]) for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _embedding_databases(state: Path) -> tuple[Path, ...]:
    """Find active stores and known state snapshots without traversing model or project data."""
    candidates: set[Path] = set()
    archive_roots: list[Path] = []
    for name in _DATABASES:
        path = state / name
        if path.exists():
            if _is_link(path) or not path.is_file():
                raise RuntimeError(f"embedding reset refuses non-file database: {path}")
            candidates.add(path)
    for child in state.iterdir():
        if child.name.casefold() not in _ARCHIVE_ROOT_NAMES and not child.name.casefold().startswith(_ARCHIVE_PREFIXES):
            continue
        if _is_link(child) or not child.is_dir():
            raise RuntimeError(f"embedding reset refuses linked or invalid archive directory: {child}")
        archive_roots.append(child)
    state_identity = state.resolve()
    database_names = set(_DATABASES)
    for archive_root in archive_roots:
        for current, directories, files in os.walk(archive_root, followlinks=False):
            current_path = Path(current)
            for name in tuple(directories):
                child = current_path / name
                if _is_link(child):
                    raise RuntimeError(f"embedding reset refuses linked archive directory: {child}")
            for name in files:
                if name not in database_names:
                    continue
                path = current_path / name
                if _is_link(path) or not path.is_file():
                    raise RuntimeError(f"embedding reset refuses non-file archived database: {path}")
                if not path.resolve().is_relative_to(state_identity):
                    raise RuntimeError(f"embedding reset archive escaped state directory: {path}")
                candidates.add(path)
    return tuple(sorted(candidates))


def _columns(con: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in con.execute(f'PRAGMA table_info("{table}")')}


def _require(con: sqlite3.Connection, table: str, columns: set[str]) -> bool:
    if table not in _tables(con):
        return False
    missing = columns - _columns(con, table)
    if missing:
        raise RuntimeError(f"embedding reset found an incompatible {table} schema: missing {sorted(missing)}")
    return True


def _backup(state: Path, databases: tuple[Path, ...]) -> Path:
    backup = state.with_name(f"{state.name}.embedding-reset-v{RESET_VERSION}-{time.time_ns()}")
    backup.mkdir(parents=False, exist_ok=False)
    manifest: dict[str, Any] = {"format": 1, "migration": RESET_VERSION, "databases": []}
    try:
        for source in databases:
            relative = source.relative_to(state).as_posix()
            if source.is_symlink() or not source.is_file():
                raise RuntimeError(f"embedding reset refuses linked or missing database: {source}")
            target = backup.joinpath(*PurePosixPath(relative).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with closing(_connect(source, read_only=True)) as src, closing(sqlite3.connect(target)) as dst:
                src.backup(dst)
                if dst.execute("PRAGMA quick_check").fetchone() != ("ok",):
                    raise RuntimeError(f"embedding reset backup failed quick check: {relative}")
            manifest["databases"].append(relative)
        (backup / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        return backup
    except Exception:
        shutil.rmtree(backup)
        raise


def _restore_database(target: Path, source: Path) -> None:
    with closing(_connect(source, read_only=True)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
        if dst.execute("PRAGMA quick_check").fetchone() != ("ok",):
            raise RuntimeError(f"restored database failed quick check: {target.name}")


_SQLITE_SUFFIXES = ("", "-wal", "-shm", "-journal")


def _file_identity(path: Path) -> list[int] | None:
    if _is_link(path) or (path.exists() and not path.is_file()):
        raise RuntimeError(f"invalid restore target: {path}")
    if not path.exists():
        return None
    info = path.stat()
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]


def _recover_interrupted_restore(state: Path, backup: Path, paths: list[PurePosixPath]) -> None:
    # Only trust paths derived from the validated backup. A previous run may
    # have stopped during either promotion or rollback, including mid-sidecar.
    for recovery in state.parent.iterdir():
        if not recovery.name.startswith(f"{state.name}.restore-") or _is_link(recovery):
            continue
        marker = recovery / "pending.json"
        if not marker.is_file() or _is_link(marker):
            continue
        journal = json.loads(marker.read_text(encoding="utf-8"))
        if journal.get("backup") != backup.name or journal.get("paths") != [str(p) for p in paths]:
            raise RuntimeError(f"another restore needs recovery at {recovery}")
        moves = []
        staged_files = []
        for relative in paths:
            for folder in ("original", "staged"):
                if _path_has_link(recovery, PurePosixPath(folder) / relative):
                    raise RuntimeError(f"linked restore recovery path: {recovery}")
            staged = recovery / "staged" / relative
            expected = journal["staged"][str(relative)]
            staged_id = _file_identity(staged)
            if staged_id is not None:
                if staged_id != expected:
                    raise RuntimeError(f"staged database changed: {staged}")
                staged_files.append(staged)
            for suffix in _SQLITE_SUFFIXES:
                name = str(relative) + suffix
                live, saved = state / name, recovery / "original" / name
                original = journal["original"][name]
                current, previous = _file_identity(live), _file_identity(saved)
                if previous is None and current == original:
                    continue
                if previous != original or (current is not None and (suffix or current != expected)):
                    raise RuntimeError(f"restore recovery requires manual inspection: {live}, {recovery}")
                moves.append((saved if previous is not None else None, live))
        for saved, live in reversed(moves):
            if saved is None:
                live.unlink()
            else:
                os.replace(saved, live)
        marker.unlink()
        for staged in staged_files:
            staged.unlink()
        # Never recursively delete a directory discovered on disk.
        for folder in ("original", "staged"):
            for relative in paths:
                parent = (recovery / folder / relative).parent
                while parent != recovery:
                    try:
                        parent.rmdir()
                    except OSError:
                        break
                    parent = parent.parent
        try:
            recovery.rmdir()
        except OSError:
            pass


def restore_embedding_reset_backup(state_dir: Path | str, backup_dir: Path | str) -> None:
    """Restore only databases named by a verified migration backup manifest."""
    state, backup = Path(state_dir).absolute(), Path(backup_dir).absolute()
    if _is_link(state) or _is_link(backup) or backup.parent != state.parent:
        raise RuntimeError("embedding reset restore refuses linked paths")
    manifest = json.loads((backup / "manifest.json").read_text(encoding="utf-8"))
    names = manifest.get("databases") if manifest.get("format") == 1 else None
    if (manifest.get("migration") != RESET_VERSION or not backup.name.startswith(f"{state.name}.embedding-reset-v{RESET_VERSION}-")
            or not isinstance(names, list)):
        raise RuntimeError("embedding reset backup manifest is invalid")
    relative_paths = [_validated_database_relative_path(name) for name in names]
    if len({Path(*rel.parts) for rel in relative_paths}) != len(relative_paths):
        raise RuntimeError("embedding reset backup manifest contains duplicate databases")
    databases = []
    for name, relative in zip(names, relative_paths):
        source, target = backup.joinpath(*relative.parts), state.joinpath(*relative.parts)
        if _path_has_link(backup, relative) or not source.is_file():
            raise RuntimeError(f"embedding reset backup is incomplete: {name}")
        if _path_has_link(state, relative) or not target.parent.is_dir():
            raise RuntimeError(f"embedding reset restore target is invalid: {name}")
        # Validate every backup before changing any live database.
        with closing(_connect(source, read_only=True)) as con:
            if con.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise RuntimeError(f"embedding reset backup failed quick check: {name}")
        databases.append((target, source))
    _recover_interrupted_restore(state, backup, relative_paths)
    if not databases:
        return

    # Restore runs offline. Keep the original files (including WAL state) until
    # every staged SQLite copy is in place. A failed rollback needs those files.
    recovery = Path(tempfile.mkdtemp(prefix=f"{state.name}.restore-", dir=state.parent))
    marker = recovery / "pending.json"
    undo: list[tuple[Path | None, Path]] = []
    try:
        for target, source in databases:
            staged = recovery / "staged" / target.relative_to(state)
            staged.parent.mkdir(parents=True, exist_ok=True)
            _restore_database(staged, source)
        names = [str(p) for p in relative_paths]
        journal = {
            "backup": backup.name,
            "paths": names,
            "original": {name + s: _file_identity(state / (name + s))
                         for name in names for s in _SQLITE_SUFFIXES},
            "staged": {name: _file_identity(recovery / "staged" / name) for name in names},
        }
        draft = recovery / "writing.json"
        with draft.open("x", encoding="utf-8") as file:
            json.dump(journal, file)
            file.flush()
            os.fsync(file.fileno())
        os.replace(draft, marker)
        for target, _ in databases:
            relative = target.relative_to(state)
            original = recovery / "original" / relative
            original.parent.mkdir(parents=True, exist_ok=True)
            for suffix in _SQLITE_SUFFIXES:
                live = target.with_name(target.name + suffix)
                if _file_identity(live) is not None:
                    saved = original.with_name(original.name + suffix)
                    os.replace(live, saved)
                    undo.append((saved, live))
                elif not suffix:
                    undo.append((None, live))
            os.replace(recovery / "staged" / relative, target)
        marker.unlink()
    except BaseException as exc:
        failures = []
        for saved, live in reversed(undo):
            try:
                if saved is None:
                    live.unlink(missing_ok=True)
                else:
                    os.replace(saved, live)
            except OSError as error:
                failures.append(f"{live}: {error}")
        if failures:
            raise RuntimeError(
                f"restore failed ({exc}), rollback failed ({failures}), "
                f"recovery files retained at {recovery}, backup at {backup}"
            ) from exc
        marker.unlink(missing_ok=True)
        shutil.rmtree(recovery, ignore_errors=True)
        raise
    shutil.rmtree(recovery)


def discard_embedding_reset_backup(state_dir: Path | str, backup_dir: Path | str) -> None:
    """Remove only a complete, generated v8 reset backup after successful activation."""
    state, backup = Path(state_dir).absolute(), Path(backup_dir).absolute()
    if state.is_symlink() or _is_link(backup) or backup.parent != state.parent:
        raise RuntimeError("embedding reset cleanup refuses linked or out-of-scope paths")
    manifest_path = backup / "manifest.json"
    if _is_link(manifest_path) or not manifest_path.is_file():
        raise RuntimeError("embedding reset cleanup requires a regular migration manifest")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    names = manifest.get("databases") if manifest.get("format") == 1 else None
    if (manifest.get("migration") != RESET_VERSION
            or not backup.name.startswith(f"{state.name}.embedding-reset-v{RESET_VERSION}-")
            or not isinstance(names, list)):
        raise RuntimeError("embedding reset cleanup refused an invalid backup manifest")
    relative_paths = [_validated_database_relative_path(name) for name in names]
    if len(set(relative_paths)) != len(relative_paths):
        raise RuntimeError("embedding reset cleanup found duplicate databases")
    expected_files = set(relative_paths) | {PurePosixPath("manifest.json")}
    actual_files: set[PurePosixPath] = set()
    expected_directories = {parent for item in expected_files for parent in item.parents if str(parent) != "."}
    for current, directories, files in os.walk(backup, followlinks=False):
        current_path = Path(current)
        current_relative = PurePosixPath(current_path.relative_to(backup).as_posix())
        if str(current_relative) == ".":
            current_relative = PurePosixPath()
        for directory in directories:
            path = current_path / directory
            relative = current_relative / directory
            if _is_link(path) or relative not in expected_directories:
                raise RuntimeError(f"embedding reset cleanup found unexpected backup directory: {relative}")
        for filename in files:
            path = current_path / filename
            relative = current_relative / filename
            if _is_link(path) or relative not in expected_files:
                raise RuntimeError(f"embedding reset cleanup found unexpected backup content: {relative}")
            actual_files.add(relative)
    if actual_files != expected_files:
        raise RuntimeError("embedding reset cleanup found an incomplete backup")
    shutil.rmtree(backup)


def _validated_database_relative_path(value: Any) -> PurePosixPath:
    if not isinstance(value, str) or "\\" in value:
        raise RuntimeError("embedding reset backup manifest contains an invalid database path")
    relative = PurePosixPath(value)
    parts = relative.parts
    if (relative.is_absolute() or not parts or any(part in {"", ".", ".."} for part in parts)
            or parts[-1] not in _DATABASES):
        raise RuntimeError("embedding reset backup manifest contains an invalid database path")
    if len(parts) > 1 and (
        parts[0].casefold() not in _ARCHIVE_ROOT_NAMES
        and not parts[0].casefold().startswith(_ARCHIVE_PREFIXES)
    ):
        raise RuntimeError("embedding reset backup manifest contains an out-of-scope database path")
    return relative


def _path_has_link(root: Path, relative: PurePosixPath) -> bool:
    current = root
    for part in relative.parts:
        current /= part
        if _is_link(current):
            return True
    return False


def _clear_database(
    path: Path, *, is_rag: bool = False, is_preprocess: bool = False,
    index_fingerprint: str | None = None,
) -> None:
    with closing(_connect(path)) as con:
        con.execute("PRAGMA secure_delete=ON")
        tables = _tables(con)
        if is_rag:
            if _require(con, "chunks", {"embedding", "embedding_space"}):
                con.execute("UPDATE chunks SET embedding='[]', embedding_space='' WHERE embedding<>'[]' OR embedding_space<>''")
            if _require(con, "content_rag_chunks", {"embedding_blob", "embedding_space"}):
                con.execute("UPDATE content_rag_chunks SET embedding_blob=X'' WHERE length(embedding_blob)>0")
            if _require(con, "rag_meta", {"key", "value"}):
                con.execute("DELETE FROM rag_meta WHERE key LIKE 'workspace_embedding_space:%' OR key LIKE 'workspace_reindex_target:%'")
                if index_fingerprint is not None:
                    con.execute("INSERT INTO rag_meta(key,value) VALUES('index_fingerprint',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (index_fingerprint,))
                else:
                    con.execute("INSERT INTO rag_meta(key,value) VALUES('embedding_reset_version',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (RESET_VERSION,))
        elif path.name in {"cache.sqlite", "cache.sqlite3"} and "cache_entries" in tables:
            _require(con, "cache_entries", {"namespace"})
            con.execute("DELETE FROM cache_entries WHERE namespace='embeddings' OR namespace LIKE '%:embeddings'")
        elif path.name == "semantic-cache.sqlite3" and _require(con, "semantic_entries", {"vector_blob"}):
            con.execute("UPDATE semantic_entries SET vector_blob=X'' WHERE length(vector_blob)>0")
        elif path.name in {"agent_state.sqlite", "agent_state.sqlite3"} and _require(con, "agent_memory_embeddings", {"embedding"}):
            con.execute("DELETE FROM agent_memory_embeddings")
        elif is_preprocess:
            _require(con, "file_refs", {"rag_hash"})
            _require(con, "hot_query_state", {"root", "query", "revision_hash", "updated_at"})
            _require(con, "task_capsules", {"root", "query", "revision_hash", "capsule_json", "updated_at"})
            _require(con, "projects", {"root", "phase", "status", "paused", "retry_after", "next_check_at", "updated_at"})
            con.execute("UPDATE file_refs SET rag_hash=NULL")
            con.execute("DELETE FROM hot_query_state")
            con.execute("DELETE FROM task_capsules")
            con.execute(
                "UPDATE projects SET phase='rag',status=CASE WHEN paused=1 THEN 'paused' ELSE 'waiting' END,"
                "retry_after=0,next_check_at=0,updated_at=?",
                (time.time(),),
            )
        con.commit()
        checkpoint = con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        if checkpoint and int(checkpoint[0]) != 0:
            raise RuntimeError(f"embedding reset could not checkpoint {path.name}: {checkpoint}")


def verify_embedding_reset(state_dir: Path | str) -> bool:
    state = Path(state_dir)
    if state.is_symlink() or not state.is_dir():
        return False
    try:
        paths = _embedding_databases(state)
    except (OSError, RuntimeError, ValueError):
        return False
    for path in paths:
        with closing(_connect(path, read_only=True)) as con:
            tables = _tables(con)
            if path.name == "rag.sqlite3":
                if path == state / "rag.sqlite3":
                    marker = con.execute("SELECT value FROM rag_meta WHERE key='embedding_reset_version'").fetchone() if "rag_meta" in tables else None
                    if marker != (RESET_VERSION,):
                        return False
                if "chunks" in tables and con.execute("SELECT 1 FROM chunks WHERE embedding<>'[]' OR embedding_space<>'' LIMIT 1").fetchone():
                    return False
                if "content_rag_chunks" in tables and con.execute("SELECT 1 FROM content_rag_chunks WHERE length(embedding_blob)>0 LIMIT 1").fetchone():
                    return False
            elif path.name in {"cache.sqlite", "cache.sqlite3"}:
                if "cache_entries" in tables and con.execute(
                    "SELECT 1 FROM cache_entries WHERE namespace='embeddings' OR namespace LIKE '%:embeddings' LIMIT 1"
                ).fetchone():
                    return False
            elif path.name == "semantic-cache.sqlite3":
                if "semantic_entries" in tables and con.execute(
                    "SELECT 1 FROM semantic_entries WHERE length(vector_blob)>0 LIMIT 1"
                ).fetchone():
                    return False
            elif path.name in {"agent_state.sqlite", "agent_state.sqlite3"}:
                if "agent_memory_embeddings" in tables and con.execute(
                    "SELECT 1 FROM agent_memory_embeddings LIMIT 1"
                ).fetchone():
                    return False
            elif path == state / "preprocess.sqlite3":
                if not {"file_refs", "hot_query_state", "task_capsules"}.issubset(tables):
                    return False
                if con.execute("SELECT 1 FROM file_refs WHERE rag_hash IS NOT NULL LIMIT 1").fetchone():
                    return False
                if con.execute("SELECT 1 FROM hot_query_state LIMIT 1").fetchone():
                    return False
                if con.execute("SELECT 1 FROM task_capsules LIMIT 1").fetchone():
                    return False
    return True


def _reset_marker_present(state_dir: Path, index_fingerprint: str) -> bool:
    rag = state_dir / "rag.sqlite3"
    if not rag.exists():
        return False
    with closing(_connect(rag, read_only=True)) as con:
        marker = "rag_meta" in _tables(con) and con.execute(
            "SELECT 1 FROM rag_meta WHERE key='embedding_reset_version' AND value=?",
            (RESET_VERSION,),
        ).fetchone() is not None
        fingerprint = con.execute(
            "SELECT value FROM rag_meta WHERE key='index_fingerprint'"
        ).fetchone()
    return bool(marker and fingerprint == (index_fingerprint,))


def verify_nomic_preserved_indexes(state_dir: Path, index_fingerprint: str, *, device: str = "cuda:0") -> None:
    """Read only prior v8 and selected Nomic metadata; not retrieval readiness.

    The old index keeps its original fingerprint. A new Nomic fingerprint
    must never be written into the old BGE database just to pass setup.
    """
    from local_ai_hub.nomic_retrieval_config import nomic_cpu_index_filename, nomic_cuda_index_filename
    from local_ai_hub.rag_storage import _require_nomic_index_leaves_ordinary

    old = state_dir / "rag.sqlite3"
    if device not in ("cpu", "cuda:0"):
        raise ValueError("Unsupported Nomic index device")
    filename = nomic_cpu_index_filename if device == "cpu" else nomic_cuda_index_filename
    selected = state_dir / filename(index_fingerprint)
    for path in (old, selected):
        _require_nomic_index_leaves_ordinary(path)
        if not path.is_file():
            raise ValueError("preserving Nomic state requires both retained and selected indexes")

    def metadata(path: Path) -> dict[str, str]:
        with closing(_connect(path, read_only=True)) as con:
            rows = con.execute(
                "SELECT key,value FROM rag_meta WHERE key IN ('index_fingerprint','embedding_reset_version')"
            ).fetchall()
        if (len(rows) != len({row[0] for row in rows})
                or any(type(key) is not str or type(value) is not str for key, value in rows)):
            raise ValueError("preserving Nomic state requires unambiguous index metadata")
        return dict(rows)

    legacy = metadata(old)
    fingerprint = legacy.get("index_fingerprint", "")
    if (legacy.get("embedding_reset_version") != RESET_VERSION
            or re.fullmatch(r"[a-f0-9]{64}", fingerprint) is None
            or fingerprint == index_fingerprint):
        raise ValueError("preserving Nomic state requires the original completed legacy embedding reset marker")
    if metadata(selected).get("index_fingerprint") != index_fingerprint:
        raise ValueError("preserving Nomic state requires the exact selected index fingerprint")


def apply_embedding_reset(
    state_dir: Path | str, *, index_fingerprint: str, create_backup: bool = True,
) -> dict[str, Any]:
    """Clear stored vectors, optionally retaining a scoped rollback copy."""
    state = Path(state_dir).absolute()
    if not state.is_dir() or state.is_symlink():
        raise ValueError("embedding reset requires an existing, unlinked state directory")
    if type(index_fingerprint) is not str or len(index_fingerprint) != 64 or any(char not in "0123456789abcdef" for char in index_fingerprint):
        raise ValueError("embedding reset requires a canonical RAG index fingerprint")
    active_rag = state / "rag.sqlite3"
    if active_rag.exists():
        if _is_link(active_rag) or not active_rag.is_file():
            raise RuntimeError("embedding reset refuses a linked or non-file RAG database")
        with closing(_connect(active_rag, read_only=True)) as con:
            if "rag_meta" not in _tables(con) or con.execute(
                "SELECT value FROM rag_meta WHERE key='index_fingerprint'"
            ).fetchone() in (None, (None,), ("",)):
                raise RuntimeError("RAG database is missing its index fingerprint; updater left state unchanged")
    if _reset_marker_present(state, index_fingerprint):
        return {"status": "already_applied", "backup": None}
    if any(re.fullmatch(r"rag-nomic-q5-d256-(?:cpu-)?[a-f0-9]{64}\.sqlite3(?:-wal|-shm|-journal)?",
                        child.name.casefold()) for child in state.iterdir()):
        raise RuntimeError("legacy embedding reset refuses a retained Nomic index namespace; use preserve-current-state")
    databases = _embedding_databases(state)
    backup = _backup(state, databases) if create_backup else None
    try:
        if active_rag.exists():
            with closing(_connect(active_rag)) as con:
                con.execute("DELETE FROM rag_meta WHERE key='embedding_reset_version'")
                con.commit()
        for path in databases:
            _clear_database(
                path,
                is_rag=path == active_rag or path.name == "rag.sqlite3",
                is_preprocess=path == state / "preprocess.sqlite3",
                index_fingerprint=index_fingerprint if path == active_rag else None,
            )
        if active_rag.exists():
            with closing(_connect(active_rag)) as con:
                con.execute(
                    "INSERT INTO rag_meta(key,value) VALUES('embedding_reset_version',?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (RESET_VERSION,),
                )
                con.commit()
        if not verify_embedding_reset(state) or (active_rag.exists() and not _reset_marker_present(state, index_fingerprint)):
            raise RuntimeError("embedding reset postcondition failed")
    except Exception as exc:
        if backup is None:
            raise RuntimeError(f"embedding reset failed without a backup; state may be partially migrated: {exc}") from exc
        try:
            restore_embedding_reset_backup(state, backup)
        except Exception as restore_error:
            raise EmbeddingResetMigrationError(backup, RuntimeError(
                f"migration failed ({exc}); automatic rollback failed ({restore_error})"
            )) from exc
        raise EmbeddingResetMigrationError(backup, exc) from exc
    return {"status": "migrated", "backup": str(backup) if backup else None}
