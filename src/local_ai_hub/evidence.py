from __future__ import annotations

from collections.abc import Mapping
from contextlib import closing
import hashlib
import io
import logging
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import threading
import time
from typing import Any

from .process_utils import clean_git_env, hidden_run_kwargs
from .source_slice import MAX_SOURCE_BYTES
from .sqlite_support import connect_sqlite, initialize_wal, is_busy_error, sqlite_batches, write_transaction

logger = logging.getLogger(__name__)


def _clean_text(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return ""
    raw = str(value).replace("\x00", "")
    return raw.encode("utf-8", errors="replace").decode("utf-8", errors="replace")


def _safe_positive_int(value: Any, default: int, *, minimum: int = 1) -> int:
    if value is None or isinstance(value, bool):
        return max(minimum, default)
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return max(minimum, default)
    return max(minimum, parsed)


def _evidence_path_under_root(root: str, relative_path: str, *, strict: bool) -> Path | None:
    """Resolve a repository-relative evidence path without crossing links or roots."""
    if not root or root != root.strip() or not relative_path:
        return None
    try:
        root_path = Path(root).resolve(strict=True)
        relative = Path(relative_path)
        if relative.is_absolute() or any(part == ".." for part in relative.parts):
            return None
        candidate = root_path
        for part in relative.parts:
            candidate = candidate / part
            if candidate.is_symlink() or getattr(candidate, "is_junction", lambda: False)():
                return None
        resolved = candidate.resolve(strict=strict)
        resolved.relative_to(root_path)
        return resolved
    except (OSError, RuntimeError, ValueError):
        return None


def _valid_portable_locator(value: Any) -> bool:
    if not isinstance(value, Mapping) or set(value) != {
        "schema_version", "path", "content_digest", "start_line", "end_line"
    }:
        return False
    version = value["schema_version"]
    path = value["path"]
    digest = value["content_digest"]
    start, end = value["start_line"], value["end_line"]
    return (
        type(version) is int and version == 1
        and isinstance(path, str) and 0 < len(path) <= 1024
        and not any(char in path for char in ("\\", ":"))
        and not any(ord(char) < 32 or ord(char) == 127 for char in path)
        and all(part not in {"", ".", ".."} and part.casefold() != ".git" for part in path.split("/"))
        and isinstance(digest, str) and len(digest) == 64
        and all(char in "0123456789abcdef" for char in digest)
        and type(start) is int and type(end) is int
        and 1 <= start <= end <= MAX_SOURCE_BYTES + 1
    )


def is_evidence_id(value: Any) -> bool:
    """Check the syntactic shape of a content-addressed evidence reference."""
    if isinstance(value, bool) or value is None:
        return False
    text = str(value)
    return len(text) == 21 and text.startswith("E") and all(
        char in "0123456789abcdefABCDEF" for char in text[1:]
    )


def is_current_evidence_id(value: Any, evidence_store: Any) -> bool:
    """Accept an evidence reference only when its store proves current provenance."""
    if not is_evidence_id(value) or evidence_store is None:
        return False
    validator = getattr(evidence_store, "validate_current", None)
    if not callable(validator):
        return False
    try:
        return validator(str(value)) is True
    except Exception:
        return False


class _BoundedSourceHashReader(io.RawIOBase):
    """Stream one bounded descriptor through the existing universal-newline decoder."""

    def __init__(self, source: Any) -> None:
        super().__init__()
        self.source = source
        self.digest = hashlib.sha256()
        self.size = 0

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        if not len(buffer):
            return 0
        view = memoryview(buffer)
        remaining = MAX_SOURCE_BYTES + 1 - self.size
        if remaining <= 0:
            raise ValueError("source file exceeds the 4 MiB read bound")
        count = self.source.readinto(view[:remaining])
        if type(count) is not int or count < 0 or count > min(len(view), remaining):
            raise OSError("source read unavailable")
        self.size += count
        if self.size > MAX_SOURCE_BYTES:
            raise ValueError("source file exceeds the 4 MiB read bound")
        if count:
            self.digest.update(view[:count])
        return count


_RETENTION_SLACK = 32


class EvidenceStore:
    """Content-addressed exact evidence slices shared by every local/cloud agent.

    Evidence is immutable: an id is derived from root/path/file hash/line range/text.
    Consumers can pass ids between stages without duplicating source text. A later fetch
    optionally verifies the current file hash so stale evidence is explicit.
    """

    def __init__(self, state_dir: Path, max_entries: int = 100_000):
        self.db_path = state_dir / "evidence.sqlite3"
        self.max_entries = _safe_positive_int(max_entries, 100_000, minimum=1000)
        self._lock = threading.RLock()
        self._touched_ids: set[str] = set()
        # Observe the existing DB on the first write, not construction/read.
        # Advance only from committed INSERT OR IGNORE row counts.
        self._retained_entries: int | None = None
        self._retention_insertions = 0
        state_dir.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        return connect_sqlite(self.db_path, timeout_seconds=5.0, row_factory=sqlite3.Row)

    @staticmethod
    def _hash_source_file(path: Path) -> str:
        digest = hashlib.sha256()
        path_before = path.stat()
        flags = (
            os.O_RDONLY
            | getattr(os, "O_BINARY", 0)
            | getattr(os, "O_NONBLOCK", 0)
            | getattr(os, "O_NOFOLLOW", 0)
        )
        descriptor = os.open(path, flags)
        try:
            with os.fdopen(descriptor, "rb", closefd=False) as source:
                before = os.fstat(source.fileno())
                if not stat.S_ISREG(before.st_mode):
                    raise ValueError("source path must name a regular file")
                if before.st_size > MAX_SOURCE_BYTES:
                    raise ValueError("source file exceeds the 4 MiB read bound")
                size = 0
                while chunk := source.read(
                    min(1024 * 1024, MAX_SOURCE_BYTES + 1 - size)
                ):
                    size += len(chunk)
                    if size > MAX_SOURCE_BYTES:
                        raise ValueError("source file exceeds the 4 MiB read bound")
                    digest.update(chunk)
                after = os.fstat(source.fileno())
        finally:
            os.close(descriptor)
        current = path.stat()

        def identity(info: os.stat_result) -> tuple[int, int, int, int, int]:
            values = (
                info.st_dev,
                info.st_ino,
                info.st_size,
                info.st_mtime_ns,
            )
            # Windows reports creation time for path.stat() but a different
            # ctime value for fstat() on copied files. Compare stable file
            # identity and content metadata there; POSIX keeps ctime as an
            # additional mutation check.
            return (*values, info.st_ctime_ns if os.name != "nt" else 0)

        if identity(path_before) != identity(current) or identity(before) != identity(after):
            raise ValueError("source file changed during hashing")
        if size != before.st_size:
            raise ValueError("source file changed during hashing")
        return digest.hexdigest()

    def _verify_source_rows(
        self, root: str, relative_path: str, rows: list[sqlite3.Row]
    ) -> dict[str, bool]:
        """Verify hashes and snippets through one stable, root-confined file handle."""
        result = {str(row["id"]): False for row in rows}
        path = _evidence_path_under_root(root, relative_path, strict=True)
        if path is None:
            return result

        def opened_identity(info: os.stat_result) -> tuple[int, int, int, int]:
            return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns

        try:
            path_before = path.stat()
            flags = (
                os.O_RDONLY
                | getattr(os, "O_BINARY", 0)
                | getattr(os, "O_NONBLOCK", 0)
                | getattr(os, "O_NOFOLLOW", 0)
            )
            descriptor = os.open(path, flags)
            try:
                with os.fdopen(descriptor, "rb", buffering=0, closefd=False) as source:
                    before = os.fstat(source.fileno())
                    if (
                        not stat.S_ISREG(before.st_mode)
                        or before.st_size > MAX_SOURCE_BYTES
                        or opened_identity(path_before) != opened_identity(before)
                    ):
                        return result

                    starts: dict[int, list[sqlite3.Row]] = {}
                    ends: dict[int, list[sqlite3.Row]] = {}
                    selected: dict[str, list[str]] = {}
                    active: dict[str, sqlite3.Row] = {}
                    for row in rows:
                        start_line = int(row["start_line"])
                        end_line = int(row["end_line"])
                        if start_line < 1 or end_line < start_line:
                            continue
                        row_id = str(row["id"])
                        starts.setdefault(start_line, []).append(row)
                        ends.setdefault(end_line, []).append(row)
                        selected[row_id] = []

                    line_count = 0
                    hashed = _BoundedSourceHashReader(source)
                    with io.BufferedReader(hashed, buffer_size=64 * 1024) as byte_source:
                        if ends:
                            last_line = max(ends)
                            text_source = io.TextIOWrapper(
                                byte_source, encoding="utf-8", errors="replace"
                            )
                            try:
                                for line_count, line in enumerate(text_source, start=1):
                                    for row in starts.get(line_count, ()):
                                        active[str(row["id"])] = row
                                    for row_id in active:
                                        selected[row_id].append(line)
                                    for row in ends.get(line_count, ()):
                                        active.pop(str(row["id"]), None)
                                    if line_count >= last_line:
                                        break
                            finally:
                                text_source.detach()
                        # Read-ahead bytes already entered the digest. Drain the
                        # remaining descriptor without seeking or hashing twice.
                        drain = bytearray(256 * 1024)
                        while byte_source.readinto(drain):
                            pass
                    size = hashed.size
                    digest = hashed.digest
                    after = os.fstat(source.fileno())
            finally:
                os.close(descriptor)

            current_path = _evidence_path_under_root(root, relative_path, strict=True)
            if current_path is None or current_path != path:
                return result
            current = current_path.stat()

            def identity(info: os.stat_result) -> tuple[int, int, int, int, int]:
                return (
                    info.st_dev,
                    info.st_ino,
                    info.st_size,
                    info.st_mtime_ns,
                    info.st_ctime_ns,
                )

            if (
                identity(path_before) != identity(current)
                or identity(before) != identity(after)
                or size != before.st_size
            ):
                return result

            actual_hash = digest.hexdigest()
            for row in rows:
                row_id = str(row["id"])
                if actual_hash != str(row["file_hash"]):
                    continue
                start_line = int(row["start_line"])
                end_line = int(row["end_line"])
                actual_lines = selected.get(row_id, [])
                if (
                    start_line < 1
                    or end_line < start_line
                    or line_count < end_line
                    or len(actual_lines) != end_line - start_line + 1
                ):
                    continue
                actual_text = "".join(actual_lines).rstrip("\r\n")
                recorded_text = str(row["text"]).rstrip("\r\n")
                result[row_id] = actual_text == recorded_text
        except (OSError, RuntimeError, ValueError, UnicodeError):
            return result
        return result

    def _init_db(self) -> None:
        try:
            with self._lock, closing(self._connect()) as con:
                initialize_wal(con)
                con.executescript("""
                CREATE TABLE IF NOT EXISTS evidence(
                    id TEXT PRIMARY KEY, root TEXT NOT NULL, path TEXT NOT NULL,
                    file_hash TEXT NOT NULL, start_line INTEGER NOT NULL, end_line INTEGER NOT NULL,
                    text TEXT NOT NULL, created_at REAL NOT NULL, accessed_at REAL NOT NULL, hits INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_evidence_root_path ON evidence(root,path);
                CREATE INDEX IF NOT EXISTS idx_evidence_hits ON evidence(hits);
                CREATE TABLE IF NOT EXISTS evidence_source_provenance(
                    evidence_id TEXT NOT NULL,
                    root TEXT NOT NULL,
                    source_code TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    PRIMARY KEY(evidence_id, root, source_code)
                );
                CREATE INDEX IF NOT EXISTS idx_evidence_source_provenance_root
                    ON evidence_source_provenance(root, evidence_id);
                """)
                con.commit()
        except sqlite3.DatabaseError as exc:
            if is_busy_error(exc):
                return
            # Derived data is rebuildable. Preserve the broken file for diagnostics.
            broken = self.db_path.with_suffix(f".corrupt-{int(time.time())}.sqlite3")
            try:
                self.db_path.replace(broken)
            except OSError:
                pass
            with self._lock, closing(self._connect()) as con:
                initialize_wal(con)
                con.executescript("""
                CREATE TABLE IF NOT EXISTS evidence(id TEXT PRIMARY KEY,root TEXT NOT NULL,path TEXT NOT NULL,file_hash TEXT NOT NULL,start_line INTEGER NOT NULL,end_line INTEGER NOT NULL,text TEXT NOT NULL,created_at REAL NOT NULL,accessed_at REAL NOT NULL,hits INTEGER NOT NULL DEFAULT 0);
                CREATE INDEX IF NOT EXISTS idx_evidence_root_path ON evidence(root,path);
                CREATE INDEX IF NOT EXISTS idx_evidence_hits ON evidence(hits);
                CREATE TABLE IF NOT EXISTS evidence_source_provenance(evidence_id TEXT NOT NULL,root TEXT NOT NULL,source_code TEXT NOT NULL,created_at REAL NOT NULL,PRIMARY KEY(evidence_id,root,source_code));
                CREATE INDEX IF NOT EXISTS idx_evidence_source_provenance_root ON evidence_source_provenance(root,evidence_id);
                """)

    @staticmethod
    def _id(root: str, path: str, file_hash: str, start: int, end: int, text: str) -> str:
        raw = f"{root}\0{path}\0{file_hash}\0{start}\0{end}\0{text}".encode("utf-8", errors="replace")
        return "E" + hashlib.sha256(raw).hexdigest()[:20]

    _SOURCE_CODES = frozenset({"indexed", "artifact", "rag"})

    @staticmethod
    def _prune_orphaned_source_provenance(con: sqlite3.Connection) -> None:
        con.execute(
            "DELETE FROM evidence_source_provenance WHERE NOT EXISTS ("
            "SELECT 1 FROM evidence WHERE evidence.id=evidence_source_provenance.evidence_id "
            "AND evidence.root=evidence_source_provenance.root)"
        )

    def _retention_checkpoint(self, con: sqlite3.Connection, inserted: int) -> tuple[int, int]:
        """Reconcile a bounded insert cadence without counting on duplicate writes.

        The estimate is exact for a sole writer. Each store reconciles on its
        first write and at most one stride of new inserts. Concurrent writers
        can temporarily add rows outside this local estimate.
        Return the observation for adoption only after the writer commits.
        """
        estimate = None if self._retained_entries is None else self._retained_entries + inserted
        pending = self._retention_insertions + inserted
        if estimate is not None and pending < _RETENTION_SLACK and estimate <= self.max_entries:
            return estimate, pending
        count = int(con.execute("SELECT COUNT(*) FROM evidence").fetchone()[0])
        if count > self.max_entries:
            removed = con.execute(
                "DELETE FROM evidence WHERE id IN (SELECT id FROM evidence ORDER BY accessed_at ASC LIMIT ?)",
                (count - self.max_entries + _RETENTION_SLACK,),
            ).rowcount
            self._prune_orphaned_source_provenance(con)
            count -= removed
        return count, 0

    def record_source_provenance(
        self, evidence_id: str, *, root: str, source_code: str
    ) -> bool:
        """Record a trusted retrieval route for an existing root-scoped evidence ID."""
        if (
            not is_evidence_id(evidence_id)
            or type(root) is not str
            or not root
            or root != root.strip()
            or type(source_code) is not str
            or source_code not in self._SOURCE_CODES
        ):
            return False
        try:
            with self._lock, closing(self._connect()) as con, write_transaction(
                con, max_duration_seconds=5.0, rollback_label="evidence provenance"
            ):
                exists = con.execute(
                    "SELECT 1 FROM evidence WHERE id=? AND root=?",
                    (evidence_id, root),
                ).fetchone()
                if exists is None:
                    return False
                con.execute(
                    "INSERT OR IGNORE INTO evidence_source_provenance"
                    "(evidence_id,root,source_code,created_at) VALUES(?,?,?,?)",
                    (evidence_id, root, source_code, time.time()),
                )
            return True
        except sqlite3.DatabaseError:
            return False

    def validate_source_provenance(
        self, evidence_ids: Any, source_codes: Any, *, root: str
    ) -> bool:
        """Require every source code to match stored provenance for its evidence ID."""
        if (
            type(evidence_ids) is not list
            or type(source_codes) is not list
            or not evidence_ids
            or len(evidence_ids) != len(source_codes)
            or len(evidence_ids) > 64
            or type(root) is not str
            or not root
            or root != root.strip()
            or any(type(value) is not str or not is_evidence_id(value) for value in evidence_ids)
            or len(set(evidence_ids)) != len(evidence_ids)
            or any(type(code) is not str or code not in self._SOURCE_CODES for code in source_codes)
        ):
            return False
        placeholders = ",".join("?" for _ in evidence_ids)
        try:
            with self._lock, closing(self._connect()) as con:
                rows = con.execute(
                    "SELECT provenance.evidence_id,provenance.source_code FROM evidence_source_provenance provenance "
                    "JOIN evidence item ON item.id=provenance.evidence_id AND item.root=provenance.root "
                    f"WHERE provenance.root=? AND provenance.evidence_id IN ({placeholders})",
                    [root, *evidence_ids],
                ).fetchall()
            recorded = {(str(row["evidence_id"]), str(row["source_code"])) for row in rows}
            return all((evidence_id, source_code) in recorded for evidence_id, source_code in zip(evidence_ids, source_codes, strict=True))
        except sqlite3.DatabaseError:
            return False

    def put(self, root: str, item: dict[str, Any]) -> str | None:
        if not isinstance(item, Mapping):
            return None
        clean_root = _clean_text(root)
        path = _clean_text(item.get("path", ""))
        text = _clean_text(item.get("text") or item.get("raw") or item.get("content") or "")
        file_hash = _clean_text(item.get("file_sha256") or item.get("content_hash") or "")
        if not path or not text or not file_hash:
            return None
        if _evidence_path_under_root(clean_root, path, strict=True) is None:
            return None
        start = _safe_positive_int(item.get("start_line", 1), 1, minimum=1)
        end = _safe_positive_int(item.get("end_line", start), start, minimum=start)
        text = self._strip_display_line_numbers(text, start, end)
        eid = self._id(clean_root, path, file_hash, start, end, text)
        now = time.time()
        try:
            with self._lock, closing(self._connect()) as con:
                inserted = con.execute("INSERT OR IGNORE INTO evidence(id,root,path,file_hash,start_line,end_line,text,created_at,accessed_at,hits) VALUES(?,?,?,?,?,?,?,?,?,0)", (eid, clean_root, path, file_hash, start, end, text, now, now)).rowcount
                if inserted:
                    # A deterministic ID newly inserted after an older clear
                    # must not inherit the deleted row's trusted retrieval route.
                    con.execute("DELETE FROM evidence_source_provenance WHERE root=? AND evidence_id=?",
                                (clean_root, eid))
                con.execute("UPDATE evidence SET accessed_at=?,hits=hits+1 WHERE id=?", (now, eid))
                retained, pending = self._retention_checkpoint(con, inserted)
                con.commit()
                self._retained_entries, self._retention_insertions = retained, pending
        except sqlite3.DatabaseError:
            return None
        return eid

    def recent_paths(self, root: str, *, limit: int = 128) -> list[dict[str, Any]]:
        """Return bounded, root-scoped usage metadata without source text."""
        if not isinstance(root, str) or not root or root != root.strip():
            raise ValueError("root must be a non-empty canonical string")
        if type(limit) is not int or not 1 <= limit <= 256:
            raise ValueError("limit must be an integer between 1 and 256")
        with self._lock, closing(self._connect()) as con:
            rows = con.execute(
                "SELECT path, SUM(hits) AS uses, MAX(accessed_at) AS last_used "
                "FROM evidence WHERE root=? GROUP BY path "
                "ORDER BY last_used DESC, uses DESC, path ASC LIMIT ?",
                (root, limit),
            ).fetchall()
        return [{"path": str(row["path"]), "uses": int(row["uses"]),
                 "last_used": float(row["last_used"])} for row in rows]

    def put_many(
        self,
        root: str,
        items: list[dict[str, Any]],
        *,
        source_code: str | None = None,
    ) -> list[dict[str, Any]]:
        if source_code is not None and (
            type(source_code) is not str or source_code not in self._SOURCE_CODES
        ):
            raise ValueError("source_code must be a supported provenance code")
        if not items or not isinstance(items, (list, tuple)):
            return []
        clean_root = _clean_text(root)
        now = time.time()
        inserts = []
        updates = []
        out: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, Mapping):
                continue
            clone = dict(item)
            path = _clean_text(item.get("path", ""))
            text = _clean_text(item.get("text") or item.get("raw") or item.get("content") or "")
            file_hash = _clean_text(item.get("file_sha256") or item.get("content_hash") or "")
            if not path or not text or not file_hash:
                out.append(clone)
                continue
            if _evidence_path_under_root(clean_root, path, strict=True) is None:
                out.append(clone)
                continue
            start = _safe_positive_int(item.get("start_line", 1), 1, minimum=1)
            end = _safe_positive_int(item.get("end_line", start), start, minimum=start)
            text = self._strip_display_line_numbers(text, start, end)
            eid = self._id(clean_root, path, file_hash, start, end, text)
            clone["evidence_id"] = eid
            clone["source_verified"] = False
            inserts.append((eid, clean_root, path, file_hash, start, end, text, now, now))
            updates.append((now, eid))
            out.append(clone)

        if inserts:
            try:
                with self._lock, closing(self._connect()) as con:
                    # Scrub only requested IDs that have no current evidence row,
                    # before reinsertion in the same writer transaction. The exact
                    # root/ID index keeps this bounded and preserves live routes.
                    for batch in sqlite_batches(list(dict.fromkeys(row[0] for row in inserts))):
                        placeholders = ",".join("?" for _ in batch)
                        con.execute(
                            "DELETE FROM evidence_source_provenance WHERE root=? "
                            f"AND evidence_id IN ({placeholders}) AND NOT EXISTS ("
                            "SELECT 1 FROM evidence WHERE evidence.id=evidence_source_provenance.evidence_id "
                            "AND evidence.root=evidence_source_provenance.root)",
                            [clean_root, *batch],
                        )
                    inserted = con.executemany("INSERT OR IGNORE INTO evidence(id,root,path,file_hash,start_line,end_line,text,created_at,accessed_at,hits) VALUES(?,?,?,?,?,?,?,?,?,0)", inserts).rowcount
                    if source_code is not None:
                        con.executemany(
                            "INSERT OR IGNORE INTO evidence_source_provenance"
                            "(evidence_id,root,source_code,created_at) VALUES(?,?,?,?)",
                            [(row[0], clean_root, source_code, now) for row in inserts],
                        )
                    con.executemany("UPDATE evidence SET accessed_at=?,hits=hits+1 WHERE id=?", updates)
                    retained, pending = self._retention_checkpoint(con, inserted)
                    con.commit()
                    self._retained_entries, self._retention_insertions = retained, pending
            except sqlite3.DatabaseError as store_exc:
                logger.debug(
                    "Evidence batch persistence skipped (%s)",
                    type(store_exc).__name__,
                )
                unpersisted_ids = {str(row[0]) for row in inserts}
                for item in out:
                    if str(item.get("evidence_id") or "") in unpersisted_ids:
                        item.pop("evidence_id", None)
        return out

    @staticmethod
    def _strip_display_line_numbers(text: str, start: int, end: int) -> str:
        lines = text.splitlines()
        if len(lines) != end - start + 1:
            return text
        source_lines: list[str] = []
        for line_number, line in enumerate(lines, start=start):
            prefix = f"{line_number}: "
            if not line.startswith(prefix):
                return text
            source_lines.append(line[len(prefix):])
        return "\n".join(source_lines)

    def get(self, evidence_id: str, *, verify: bool = True, root: str | None = None,
            authorization_config: Mapping[str, Any] | None = None) -> dict[str, Any]:
        eid = _clean_text(evidence_id).strip()
        if not eid:
            return {"success": False, "error": "evidence not found"}
        try:
            with self._lock, closing(self._connect()) as con:
                if root is not None:
                    if not isinstance(root, str) or not root:
                        return {"success": False, "error": "evidence not found"}
                    row = con.execute("SELECT * FROM evidence WHERE id=? AND root=?", (eid, root)).fetchone()
                else:
                    row = con.execute("SELECT * FROM evidence WHERE id=?", (eid,)).fetchone()
                if not row:
                    return {"success": False, "error": "evidence not found"}
                if authorization_config is not None:
                    from .repository_scope import RepositoryScopeError, authorized_repository_root
                    try:
                        authorized_repository_root(authorization_config, row["root"])
                    except RepositoryScopeError:
                        return {"success": False, "error": "evidence not found"}
                # A fetched evidence item is normally reused repeatedly within one
                # agent turn. Persist recency only once per process/id to avoid a WAL
                # write for every verification fetch.
                if eid not in self._touched_ids:
                    con.execute("UPDATE evidence SET accessed_at=?,hits=hits+1 WHERE id=?", (time.time(), eid))
                    con.commit()
                    self._touched_ids.add(eid)
                    if len(self._touched_ids) > 8192:
                        self._touched_ids.clear(); self._touched_ids.add(eid)
        except sqlite3.DatabaseError:
            return {"success": False, "error": "evidence store unavailable"}
        source_verified = False
        if verify:
            try:
                expected_id = self._id(
                    str(row["root"]),
                    str(row["path"]),
                    str(row["file_hash"]),
                    int(row["start_line"]),
                    int(row["end_line"]),
                    str(row["text"]),
                )
                if expected_id == eid:
                    source_verified = self._verify_source_rows(
                        str(row["root"]), str(row["path"]), [row]
                    ).get(eid, False)
            except Exception:
                source_verified = False
        stale = bool(verify and not source_verified)
        return {"success": True, "evidence_id": eid, "root": row["root"], "path": row["path"], "file_sha256": row["file_hash"], "start_line": row["start_line"], "end_line": row["end_line"], "text": row["text"], "stale": stale, "source_verified": source_verified}

    def get_many(self, evidence_ids: list[str], *, verify: bool = True, root: str | None = None) -> list[dict[str, Any]]:
        """Fetch bounded evidence batches, sharing database and source verification work."""
        if not isinstance(evidence_ids, (list, tuple)) or not evidence_ids:
            return []
        if root is not None and (not isinstance(root, str) or not root):
            return [{"success": False, "error": "evidence not found"} for _ in evidence_ids]
        ids = [_clean_text(value).strip() for value in evidence_ids]
        unique_ids = list(dict.fromkeys(value for value in ids if value))
        rows_by_id: dict[str, sqlite3.Row] = {}
        try:
            with self._lock, closing(self._connect()) as con:
                for offset in range(0, len(unique_ids), 400):
                    batch = unique_ids[offset:offset + 400]
                    placeholders = ",".join("?" for _ in batch)
                    sql = f"SELECT * FROM evidence WHERE id IN ({placeholders})"
                    params: tuple[Any, ...] = tuple(batch)
                    if root is not None:
                        sql = f"SELECT * FROM evidence WHERE root=? AND id IN ({placeholders})"
                        params = (root, *batch)
                    rows_by_id.update({str(row["id"]): row for row in con.execute(sql, params).fetchall()})
                now = time.time()
                untouched = [eid for eid in unique_ids if eid in rows_by_id and eid not in self._touched_ids]
                if untouched:
                    con.executemany("UPDATE evidence SET accessed_at=?,hits=hits+1 WHERE id=?", [(now, eid) for eid in untouched])
                    con.commit()
                    for eid in untouched:
                        self._touched_ids.add(eid)
                        if len(self._touched_ids) > 8192:
                            self._touched_ids.clear()
                            self._touched_ids.add(eid)
        except sqlite3.DatabaseError:
            return [{"success": False, "error": "evidence store unavailable"} for _ in ids]

        stale_by_id: dict[str, bool] = {}
        if verify:
            rows_by_path: dict[tuple[str, str], list[sqlite3.Row]] = {}
            invalid_paths: set[tuple[str, str]] = set()
            for row in rows_by_id.values():
                row_id = str(row["id"])
                try:
                    expected_id = self._id(
                        str(row["root"]),
                        str(row["path"]),
                        str(row["file_hash"]),
                        int(row["start_line"]),
                        int(row["end_line"]),
                        str(row["text"]),
                    )
                except Exception:
                    stale_by_id[row_id] = True
                    continue
                if expected_id != row_id:
                    stale_by_id[row_id] = True
                    continue
                row_root = str(row["root"])
                row_path = str(row["path"])
                path_key = (row_root, row_path)
                if path_key in invalid_paths or (
                    path_key not in rows_by_path
                    and _evidence_path_under_root(row_root, row_path, strict=True) is None
                ):
                    invalid_paths.add(path_key)
                    stale_by_id[row_id] = True
                    continue
                rows_by_path.setdefault(path_key, []).append(row)
            for (row_root, row_path), rows in rows_by_path.items():
                verified = self._verify_source_rows(row_root, row_path, rows)
                for row in rows:
                    row_id = str(row["id"])
                    stale_by_id[row_id] = not verified.get(row_id, False)

        results: list[dict[str, Any]] = []
        for eid in ids:
            selected_row = rows_by_id.get(eid)
            if not eid or selected_row is None:
                results.append({"success": False, "error": "evidence not found"})
                continue
            results.append({"success": True, "evidence_id": eid, "root": selected_row["root"], "path": selected_row["path"],
                            "file_sha256": selected_row["file_hash"], "start_line": selected_row["start_line"],
                            "end_line": selected_row["end_line"], "text": selected_row["text"],
                            "stale": stale_by_id.get(eid, False),
                            "source_verified": bool(verify and not stale_by_id.get(eid, False))})
        return results

    def export_portable_locator(self, evidence_id: str, *, root: str) -> dict[str, Any] | None:
        """Export only a current, root-scoped source locator, never a live receipt.

        The caller must authorize the repository root. A portable locator is
        evidence metadata, not an authorization credential or an Agent OS receipt.
        """
        if not is_evidence_id(evidence_id) or not isinstance(root, str) or not Path(root).is_absolute():
            return None
        item = self.get(evidence_id, verify=True, root=root)
        if (
            item.get("success") is not True
            or item.get("source_verified") is not True
            or item.get("stale") is not False
        ):
            return None
        relative = Path(str(item["path"])).as_posix()
        locator = {
            "schema_version": 1,
            "path": relative,
            "content_digest": str(item["file_sha256"]),
            "start_line": int(item["start_line"]),
            "end_line": int(item["end_line"]),
        }
        return locator if _valid_portable_locator(locator) else None

    @classmethod
    def portable_source_status(cls, locator: Mapping[str, Any], *, root: str) -> str:
        """Compare a locator to source bytes in an authorized checkout.

        A matching file does not authenticate its author, prove the locator's
        semantic claims, or create a current execution verification receipt.
        No SQLite row, original absolute path or previous evidence ID is needed.
        """
        if (
            not _valid_portable_locator(locator)
            or not isinstance(root, str)
            or not Path(root).is_absolute()
        ):
            return "invalid"
        relative = str(locator["path"])
        source = _evidence_path_under_root(root, relative, strict=True)
        if source is None:
            return "unavailable"
        try:
            actual = cls._hash_source_file(source)
            if _evidence_path_under_root(root, relative, strict=True) != source:
                return "unavailable"
        except (OSError, RuntimeError, ValueError):
            return "unavailable"
        if actual == locator["content_digest"]:
            return "matching_file"
        if cls._git_line_ending_checkout_match(
            root, relative, locator["content_digest"], actual,
        ):
            try:
                return "matching_file" if cls._hash_source_file(source) == actual else "unavailable"
            except (OSError, RuntimeError, ValueError):
                return "unavailable"
        return "stale"

    @staticmethod
    def _git_line_ending_checkout_match(
        root: str, relative_path: str, expected_digest: str, actual_digest: str,
    ) -> bool:
        """Accept only byte-exact LF/CRLF checkout variants of the staged blob.

        Git may convert line endings between the index blob and a checkout. This
        fallback avoids false stale declarations without running clean/smudge
        filters or treating other working-tree edits as matching.
        """
        try:
            git_timeout = 2.0
            common = {
                "capture_output": True,
                "env": clean_git_env(),
                **hidden_run_kwargs(),
            }
            index = subprocess.run(
                ["git", "-C", root, "ls-files", "--stage", "-z", "--", ":(literal)" + relative_path],
                timeout=git_timeout,
                **common,
            )
            if index.returncode != 0:
                return False
            meta, separator, name = index.stdout.partition(b"\t")
            if (
                not separator or name != relative_path.encode("utf-8") + b"\0"
                or not re.fullmatch(rb"(?:100644|100755) ([0-9a-f]{40}|[0-9a-f]{64}) 0", meta)
            ):
                return False
            object_id = meta.split(b" ", 2)[1].decode("ascii")
            size_result = subprocess.run(
                ["git", "-C", root, "cat-file", "-s", object_id], timeout=git_timeout, **common,
            )
            if size_result.returncode != 0:
                return False
            size = int(size_result.stdout.strip())
            if not 0 <= size <= MAX_SOURCE_BYTES:
                return False
            blob_result = subprocess.run(
                ["git", "-C", root, "cat-file", "blob", object_id], timeout=git_timeout, **common,
            )
            if blob_result.returncode != 0 or len(blob_result.stdout) != size:
                return False
            normalized = blob_result.stdout.replace(b"\r\n", b"\n")
            windows_checkout = normalized.replace(b"\n", b"\r\n")
            candidates = {
                hashlib.sha256(value).hexdigest()
                for value in (blob_result.stdout, normalized, windows_checkout)
            }
            return expected_digest in candidates and actual_digest in candidates
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
            return False

    def validate_current(self, evidence_id: str) -> bool:
        """Prove an evidence ID still matches its stored row and current source."""
        if not is_evidence_id(evidence_id):
            return False
        try:
            item = self.get(evidence_id, verify=True)
            if (
                not item.get("success")
                or item.get("stale") is not False
                or item.get("source_verified") is not True
                or item.get("evidence_id") != evidence_id
            ):
                return False
            expected = self._id(
                str(item["root"]),
                str(item["path"]),
                str(item["file_sha256"]),
                int(item["start_line"]),
                int(item["end_line"]),
                str(item["text"]),
            )
        except Exception:
            return False
        return expected == evidence_id

    def validate_current_many(self, evidence_ids: Any) -> bool:
        """Prove a bounded evidence batch is current, hashing each source once."""
        if type(evidence_ids) not in (list, tuple) or not evidence_ids or len(evidence_ids) > 64:
            return False
        if any(not isinstance(value, str) or not is_evidence_id(value) for value in evidence_ids):
            return False
        ids = list(dict.fromkeys(evidence_ids))
        placeholders = ",".join("?" for _ in ids)
        try:
            with self._lock, closing(self._connect()) as con:
                rows = con.execute(
                    "SELECT id,root,path,file_hash,start_line,end_line,text FROM evidence "
                    f"WHERE id IN ({placeholders})",
                    tuple(ids),
                ).fetchall()
            by_id = {str(row["id"]): row for row in rows}
            if len(by_id) != len(ids):
                return False

            rows_by_path: dict[tuple[str, str], list[sqlite3.Row]] = {}
            for evidence_id in ids:
                row = by_id[evidence_id]
                expected = self._id(
                    str(row["root"]),
                    str(row["path"]),
                    str(row["file_hash"]),
                    int(row["start_line"]),
                    int(row["end_line"]),
                    str(row["text"]),
                )
                if expected != evidence_id:
                    return False

                row_root = str(row["root"])
                row_path = str(row["path"])
                path_key = (row_root, row_path)
                if path_key not in rows_by_path and _evidence_path_under_root(row_root, row_path, strict=True) is None:
                    return False
                rows_by_path.setdefault(path_key, []).append(row)
            for (row_root, row_path), grouped_rows in rows_by_path.items():
                verified = self._verify_source_rows(row_root, row_path, grouped_rows)
                if any(not verified.get(str(row["id"]), False) for row in grouped_rows):
                    return False
        except Exception:
            return False
        return True

    def count(self) -> int:
        return int(self.stats().get("entries", 0))

    def has(self, evidence_id: str) -> bool:
        eid = _clean_text(evidence_id).strip()
        if not is_evidence_id(eid):
            return False
        try:
            with self._lock, closing(self._connect()) as con:
                row = con.execute("SELECT 1 FROM evidence WHERE id=? LIMIT 1", (eid,)).fetchone()
                return row is not None
        except sqlite3.DatabaseError:
            return False

    def clear(self) -> None:
        try:
            with self._lock, closing(self._connect()) as con:
                con.execute("DELETE FROM evidence")
                con.execute("DELETE FROM evidence_source_provenance")
                con.commit()
                self._retained_entries, self._retention_insertions = None, 0
                self._touched_ids.clear()
        except sqlite3.DatabaseError:
            pass

    def stats(self) -> dict[str, Any]:
        try:
            with closing(self._connect()) as con:
                row = con.execute("SELECT COUNT(*),COALESCE(SUM(hits),0) FROM evidence").fetchone()
            return {"entries": int(row[0]), "hits": int(row[1]), "healthy": True}
        except sqlite3.DatabaseError:
            return {"entries": 0, "hits": 0, "healthy": False}
