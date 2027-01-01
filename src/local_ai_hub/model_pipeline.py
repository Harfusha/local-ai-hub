"""Local, append-only training evidence shared by Hub model roles.

Capture authorization and source sanitization remain the responsibility of the
calling production path. This store preserves that provenance and never sends
examples outside the local state directory.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time
import unicodedata
from contextlib import contextmanager
from typing import Any, Mapping


_STAGE_EDGES = {
    "raw": frozenset({"normalized", "rejected"}),
    "normalized": frozenset({"candidate", "rejected"}),
    "candidate": frozenset({"approved", "rejected"}),
    "approved": frozenset(),
    "rejected": frozenset(),
}
_JOB_STATES = frozenset({"queued", "running", "paused", "failed", "complete", "cancelled"})
_JOB_STATE_EDGES = {
    "queued": frozenset({"running", "paused", "cancelled"}),
    "running": frozenset({"paused", "failed", "complete", "cancelled"}),
    "paused": frozenset({"queued", "running", "failed", "cancelled"}),
    "failed": frozenset({"queued", "cancelled"}),
    "complete": frozenset(),
    "cancelled": frozenset(),
}
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_RECORD_ID = re.compile(r"[0-9a-f]{32}\Z")
_NEAR_DUPLICATE_JACCARD = 0.80
_MAX_SPLIT_SHINGLES = 1_000_000
_MAX_DUPLICATE_COMPARISONS = 250_000
_NEAR_TEXT_FIELDS = frozenset({"request", "query", "prompt", "source", "text", "candidate_texts"})
_TEACHER_TASKS = frozenset({"decision", "embedding", "preprocessing"})


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _near_duplicate_text(value: Any, field: str = "") -> str:
    parts: list[str] = []

    def visit(item: Any, key: str) -> None:
        if isinstance(item, Mapping):
            for child_key in sorted(item):
                if isinstance(child_key, str):
                    visit(item[child_key], child_key.casefold())
        elif isinstance(item, list):
            for child in item:
                visit(child, key)
        elif isinstance(item, str) and key in _NEAR_TEXT_FIELDS and len(item) >= 32:
            normalized = " ".join(unicodedata.normalize("NFKC", item).split())
            if key != "source":
                normalized = normalized.casefold()
            if normalized:
                parts.append(f"{key}:{normalized}")

    visit(value, field.casefold())
    return "\n".join(parts)


def _char_shingles(text: str) -> set[str]:
    if len(text) > _MAX_SPLIT_SHINGLES + 3:
        raise ValueError("split duplicate scan exceeds bounded shingle limit")
    return {text[index:index + 4] for index in range(max(0, len(text) - 3))}


def _embedding_split_components(inputs: Any) -> list[str]:
    """Normalize each retrieval query/document for cross-split leakage checks."""
    if not isinstance(inputs, Mapping):
        raise ValueError("embedding example needs query and candidate texts")
    query, texts = inputs.get("query"), inputs.get("candidate_texts")
    if (not isinstance(query, str) or not query.strip() or not isinstance(texts, list)
            or not 2 <= len(texts) <= 16
            or any(not isinstance(text, str) or not text.strip() for text in texts)):
        raise ValueError("embedding example needs query and candidate texts")
    components = [query, *texts]
    if any(len(text) > _MAX_SPLIT_SHINGLES + 3 for text in components):
        raise ValueError("split duplicate scan exceeds bounded shingle limit")
    return [" ".join(unicodedata.normalize("NFKC", text).split()).casefold() for text in components]


class ModelPipelineStore:
    """SQLite event store for shared role examples and resumable job receipts."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.is_symlink() or (hasattr(self.path, "is_junction") and self.path.is_junction()):
            raise ValueError("pipeline database cannot be a symlink or junction")
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS examples (
                    record_id TEXT PRIMARY KEY,
                    exact_sha256 TEXT NOT NULL UNIQUE,
                    group_id TEXT NOT NULL,
                    task_types TEXT NOT NULL,
                    sample_json TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS example_events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    record_id TEXT NOT NULL REFERENCES examples(record_id),
                    stage TEXT NOT NULL,
                    event_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    recipe TEXT NOT NULL,
                    manifest_sha256 TEXT NOT NULL,
                    state TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    checkpoint_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS job_events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL REFERENCES jobs(job_id),
                    revision INTEGER NOT NULL,
                    event_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS teacher_queue (
                    queue_id TEXT PRIMARY KEY,
                    record_id TEXT NOT NULL REFERENCES examples(record_id),
                    task TEXT NOT NULL,
                    status TEXT NOT NULL,
                    attempts INTEGER NOT NULL,
                    revision INTEGER NOT NULL,
                    worker_id TEXT,
                    lease_expires REAL,
                    proposal_json TEXT,
                    errors_json TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    UNIQUE(record_id, task)
                );
                CREATE TABLE IF NOT EXISTS teacher_queue_events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    queue_id TEXT NOT NULL REFERENCES teacher_queue(queue_id),
                    revision INTEGER NOT NULL,
                    event_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
            """)
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA foreign_keys=ON")

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level="IMMEDIATE")
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _validate_example(sample: Mapping[str, Any]) -> tuple[str, str, list[str]]:
        required = ("input", "contract_version", "provenance", "group_id")
        if any(key not in sample for key in required):
            raise ValueError("example needs input, contract_version, provenance, and group_id")
        provenance = sample["provenance"]
        if not isinstance(provenance, Mapping) or not provenance:
            raise ValueError("example provenance must be a non-empty object")
        if not isinstance(sample["contract_version"], str) or not sample["contract_version"].strip():
            raise ValueError("contract_version must be non-empty")
        group_id = sample["group_id"]
        if not isinstance(group_id, str) or not group_id.strip():
            raise ValueError("group_id must be non-empty")
        tasks = sample.get("task_types")
        if isinstance(tasks, str):
            tasks = [tasks]
        if not isinstance(tasks, list) or not tasks or any(not isinstance(t, str) or not _ID.fullmatch(t) for t in tasks):
            raise ValueError("task_types must contain valid task identifiers")
        if len(set(tasks)) != len(tasks):
            raise ValueError("task_types must be unique")
        return _json(sample["input"]), group_id, sorted(tasks)

    def record(self, sample: Mapping[str, Any], *, capture_authorized: bool) -> dict[str, Any]:
        """Merge identical captures; retain changed outcomes as unreviewed variants."""
        if capture_authorized is not True:
            raise PermissionError("explicit authorized local capture is required")
        from .training_capture import capture_payload_is_safe

        if not capture_payload_is_safe(sample):
            raise ValueError("training capture payload fails local safety checks")
        _, group_id, tasks = self._validate_example(sample)
        encoded = _json(dict(sample))
        identity = {
            "input": sample["input"],
            "allowed_options": sample.get("allowed_options"),
            "contract_version": sample["contract_version"],
            "group_id": group_id,
            "provenance": sample["provenance"],
        }
        digest = _sha256(_json(identity).encode("utf-8"))
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            observation = {key: value for key, value in sample.items() if key != "task_types"}
            base_digest = digest
            lookup = "SELECT record_id, task_types, stage, sample_json FROM examples WHERE exact_sha256=?"
            row = db.execute(lookup, (digest,)).fetchone()
            variant_of = None
            if row:
                previous = json.loads(row["sample_json"])
                previous = {key: value for key, value in previous.items() if key != "task_types"}
                if _json(previous) != _json(observation):
                    # The same input can produce a different result or correction.
                    # Never inherit the original record's approval for that outcome.
                    variant_of = row["record_id"]
                    digest = _sha256(_json({"capture_identity": base_digest,
                                            "observation": observation}).encode("utf-8"))
                    row = db.execute(lookup, (digest,)).fetchone()
                    if row:
                        previous = json.loads(row["sample_json"])
                        previous = {key: value for key, value in previous.items() if key != "task_types"}
                        if _json(previous) != _json(observation):
                            raise ValueError("capture observation identity collision")
            if row:
                old_tasks = set(json.loads(row["task_types"]))
                merged = sorted(old_tasks | set(tasks))
                if set(merged) != old_tasks:
                    db.execute("UPDATE examples SET task_types=?, updated_at=? WHERE record_id=?",
                               (_json(merged), now, row["record_id"]))
                return {"record_id": row["record_id"], "duplicate": True, "stage": row["stage"],
                        **({"variant_of": variant_of} if variant_of else {})}
            record_id = digest[:32]
            db.execute("INSERT INTO examples VALUES (?, ?, ?, ?, ?, 'raw', ?, ?)",
                       (record_id, digest, group_id, _json(tasks), encoded, now, now))
            event = {"event": "captured", "schema_version": 1}
            if variant_of:
                event["variant_of"] = variant_of
            db.execute("INSERT INTO example_events(record_id, stage, event_json, created_at) VALUES (?, 'raw', ?, ?)",
                       (record_id, _json(event), now))
            return {"record_id": record_id, "duplicate": False, "stage": "raw",
                    **({"variant_of": variant_of} if variant_of else {})}

    def record_feedback(self, record_id: str, task: str, correction: Mapping[str, Any], *,
                        reviewer: str, reason: str, capture_authorized: bool) -> dict[str, Any]:
        """Capture a local correction for review without changing the original approval."""
        if capture_authorized is not True:
            raise PermissionError("explicit authorized local feedback is required")
        if task not in _TEACHER_TASKS:
            raise ValueError("unsupported feedback task")
        if (not isinstance(correction, Mapping) or not correction
                or not isinstance(reviewer, str) or not reviewer.strip() or len(reviewer) > 160
                or not isinstance(reason, str) or not reason.strip() or len(reason) > 2000):
            raise ValueError("feedback needs a correction, reviewer and reason")
        record = self.get_record(record_id, retrieval_authorized=True)
        if record is None:
            raise KeyError(record_id)
        if task not in record["task_types"]:
            raise ValueError("feedback task does not belong to the captured record")
        sample = dict(record["sample"])
        # Reject unusable task inputs before creating a feedback variant.
        from .training_teacher_worker import TeacherQueueWorker
        TeacherQueueWorker._captured_input(task, sample)
        sample["task_types"] = [task]
        sample["feedback"] = {
            "source_record_id": record_id, "task": task, "reviewer": reviewer.strip(),
            "reason": reason.strip(), "correction": dict(correction),
        }
        from .training_capture import capture_payload_is_safe

        if not capture_payload_is_safe(sample):
            raise ValueError("feedback fails local capture safety checks")
        return self.record(sample, capture_authorized=True)

    def transition(self, record_id: str, stage: str, details: Mapping[str, Any] | None = None) -> None:
        if stage not in _STAGE_EDGES:
            raise ValueError("unsupported dataset stage")
        event = dict(details or {})
        if stage in {"candidate", "rejected"} and not event:
            raise ValueError(f"{stage} transition needs evidence details")
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT stage FROM examples WHERE record_id=?", (record_id,)).fetchone()
            if row is None:
                raise KeyError(record_id)
            if stage not in _STAGE_EDGES[row["stage"]]:
                raise ValueError(f"invalid stage transition: {row['stage']} -> {stage}")
            if stage == "approved":
                teacher_verified = any(
                    json.loads(item["event_json"]).get("teacher_verified") is True
                    for item in db.execute(
                        "SELECT event_json FROM example_events WHERE record_id=?", (record_id,)
                    ).fetchall()
                )
                if teacher_verified:
                    raise ValueError("teacher-derived approval requires bound human adjudication")
                if any(not isinstance(event.get(key), str) or not event[key].strip()
                       for key in ("reviewer", "reason", "label")):
                    raise ValueError("approved transition needs human reviewer, reason, and label")
            db.execute("UPDATE examples SET stage=?, updated_at=? WHERE record_id=?", (stage, now, record_id))
            db.execute("INSERT INTO example_events(record_id, stage, event_json, created_at) VALUES (?, ?, ?, ?)",
                       (record_id, stage, _json(event), now))

    def summary(self) -> dict[str, Any]:
        """Return aggregate stage and role counts without exposing example content."""
        stages = {stage: 0 for stage in _STAGE_EDGES}
        task_counts: dict[str, int] = {}
        teacher_statuses = {status: 0 for status in ("queued", "running", "paused", "verified", "abstained", "cancelled")}
        training_job_statuses = {status: 0 for status in sorted(_JOB_STATES)}
        with self._connect() as db:
            for row in db.execute("SELECT stage, task_types FROM examples ORDER BY record_id"):
                stages[row["stage"]] += 1
                for task in json.loads(row["task_types"]):
                    task_counts[task] = task_counts.get(task, 0) + 1
            for row in db.execute("SELECT status, COUNT(*) AS count FROM teacher_queue GROUP BY status"):
                if row["status"] in teacher_statuses:
                    teacher_statuses[row["status"]] = row["count"]
            for row in db.execute("SELECT state, COUNT(*) AS count FROM jobs GROUP BY state"):
                if row["state"] in training_job_statuses:
                    training_job_statuses[row["state"]] = row["count"]
        return {
            "example_count": sum(stages.values()),
            "by_stage": stages,
            "by_task_type": dict(sorted(task_counts.items())),
            "teacher_queue_count": sum(teacher_statuses.values()),
            "teacher_queue_by_status": teacher_statuses,
            "training_job_count": sum(training_job_statuses.values()),
            "training_jobs_by_status": training_job_statuses,
        }

    def get_record(self, record_id: str, *, retrieval_authorized: bool) -> dict[str, Any] | None:
        """Read one exact record and event history after caller authorization."""
        if retrieval_authorized is not True:
            raise PermissionError("explicit authorized local retrieval is required")
        if not isinstance(record_id, str) or _RECORD_ID.fullmatch(record_id) is None:
            raise ValueError("record_id must be an exact pipeline record identifier")
        with self._connect() as db:
            db.execute("BEGIN")
            row = db.execute("SELECT * FROM examples WHERE record_id=?", (record_id,)).fetchone()
            if row is None:
                return None
            events = db.execute(
                "SELECT stage, event_json, created_at FROM example_events WHERE record_id=? ORDER BY seq",
                (record_id,),
            ).fetchall()
        return {
            "record_id": row["record_id"],
            "exact_sha256": row["exact_sha256"],
            "group_id": row["group_id"],
            "task_types": json.loads(row["task_types"]),
            "sample": json.loads(row["sample_json"]),
            "stage": row["stage"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "events": [
                {**json.loads(item["event_json"]), "stage": item["stage"], "created_at": item["created_at"]}
                for item in events
            ],
        }

    def list_records(self, *, retrieval_authorized: bool, stage: str | None = None,
                     task_type: str | None = None, limit: int = 100,
                     offset: int = 0) -> list[dict[str, Any]]:
        """List review metadata only; callers fetch one exact sample separately."""
        if retrieval_authorized is not True:
            raise PermissionError("explicit authorized local retrieval is required")
        if stage is not None and stage not in _STAGE_EDGES:
            raise ValueError("unsupported dataset stage")
        if task_type is not None and (not isinstance(task_type, str) or not _ID.fullmatch(task_type)):
            raise ValueError("task_type must be a valid task identifier")
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("limit must be an integer from 1 through 500")
        if type(offset) is not int or not 0 <= offset <= 1_000_000:
            raise ValueError("offset must be an integer from 0 through 1000000")
        clauses: list[str] = []
        parameters: list[Any] = []
        if stage is not None:
            clauses.append("stage=?")
            parameters.append(stage)
        if task_type is not None:
            clauses.append("EXISTS (SELECT 1 FROM json_each(examples.task_types) WHERE value=?)")
            parameters.append(task_type)
        query = "SELECT record_id, group_id, task_types, stage, created_at, updated_at FROM examples"
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY created_at, record_id LIMIT ? OFFSET ?"
        parameters.extend((limit, offset))
        with self._connect() as db:
            rows = db.execute(query, parameters).fetchall()
        result = []
        for row in rows:
            task_types = json.loads(row["task_types"])
            result.append({
                "record_id": row["record_id"],
                "group_id": row["group_id"],
                "task_types": task_types,
                "stage": row["stage"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            })
        return result

    def delete_record(self, record_id: str, *, deletion_authorized: bool) -> bool:
        """Delete one exact sample and all linked events after caller authorization."""
        if deletion_authorized is not True:
            raise PermissionError("explicit authorized local deletion is required")
        if not isinstance(record_id, str) or _RECORD_ID.fullmatch(record_id) is None:
            raise ValueError("record_id must be an exact pipeline record identifier")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            found = db.execute("SELECT 1 FROM examples WHERE record_id=?", (record_id,)).fetchone()
            if found is None:
                return False
            now = time.time()
            active = db.execute(
                "SELECT 1 FROM teacher_queue WHERE record_id=? AND status='running' AND lease_expires>? LIMIT 1",
                (record_id, now),
            ).fetchone()
            if active is None and db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='teacher_reviews'"
            ).fetchone():
                active = db.execute(
                    "SELECT 1 FROM teacher_reviews r JOIN teacher_queue q ON q.queue_id=r.queue_id "
                    "WHERE q.record_id=? AND r.status='running' AND r.lease_expires>? LIMIT 1",
                    (record_id, now),
                ).fetchone()
            if active is not None:
                raise ValueError("running teacher jobs must stop before record deletion")
            db.execute("DELETE FROM teacher_queue_events WHERE queue_id IN (SELECT queue_id FROM teacher_queue WHERE record_id=?)",
                       (record_id,))
            db.execute("DELETE FROM teacher_queue WHERE record_id=?", (record_id,))
            db.execute("DELETE FROM example_events WHERE record_id=?", (record_id,))
            db.execute("DELETE FROM examples WHERE record_id=?", (record_id,))
            return True

    @contextmanager
    def _hold_managed_dataset_directory(
        self, expected_identity: tuple[int, int] | None = None,
    ):
        """Pin the managed directory identity and prevent parent replacement during reset."""
        directory = self.path.parent / "datasets"
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            class ByHandleFileInformation(ctypes.Structure):
                _fields_ = [
                    ("attributes", wintypes.DWORD),
                    ("creation_time", wintypes.FILETIME),
                    ("last_access_time", wintypes.FILETIME),
                    ("last_write_time", wintypes.FILETIME),
                    ("volume_serial", wintypes.DWORD),
                    ("size_high", wintypes.DWORD),
                    ("size_low", wintypes.DWORD),
                    ("link_count", wintypes.DWORD),
                    ("file_index_high", wintypes.DWORD),
                    ("file_index_low", wintypes.DWORD),
                ]

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateFileW.argtypes = [
                wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
            ]
            kernel32.CreateFileW.restype = wintypes.HANDLE
            kernel32.GetFileInformationByHandle.argtypes = [
                wintypes.HANDLE, ctypes.POINTER(ByHandleFileInformation),
            ]
            kernel32.GetFileInformationByHandle.restype = wintypes.BOOL
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            kernel32.CloseHandle.restype = wintypes.BOOL
            handle = kernel32.CreateFileW(
                str(directory), 0x0080, 0x00000001 | 0x00000002, None, 3,
                0x02000000 | 0x00200000, None,
            )
            handle_value = handle if isinstance(handle, int) else handle.value
            if handle_value == ctypes.c_void_p(-1).value:
                error = ctypes.get_last_error()
                if error in (2, 3):
                    yield None, None
                    return
                raise OSError(error, "cannot pin managed dataset directory")
            try:
                info = ByHandleFileInformation()
                if not kernel32.GetFileInformationByHandle(handle, ctypes.byref(info)):
                    raise OSError(ctypes.get_last_error(), "cannot identify managed dataset directory")
                attributes = int(info.attributes)
                if attributes & 0x00000400:
                    raise ValueError("managed dataset directory cannot be a symlink or junction")
                if not attributes & 0x00000010:
                    raise ValueError("managed dataset path must be a directory")
                file_index = (int(info.file_index_high) << 32) | int(info.file_index_low)
                identity = (int(info.volume_serial), file_index)
                if expected_identity is not None and identity != expected_identity:
                    raise ValueError("managed dataset directory changed during reset")
                # No FILE_SHARE_DELETE: this handle prevents replacing or renaming
                # the checked directory until all child deletions finish.
                yield identity, handle
            finally:
                kernel32.CloseHandle(handle)
            return

        if not hasattr(os, "O_DIRECTORY") or not hasattr(os, "O_NOFOLLOW"):
            raise RuntimeError("cannot safely pin managed dataset directory on this platform")
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        if hasattr(os, "O_CLOEXEC"):
            flags |= os.O_CLOEXEC
        try:
            descriptor = os.open(directory, flags)
        except FileNotFoundError:
            yield None, None
            return
        try:
            info = os.fstat(descriptor)
            if (info.st_mode & 0o170000) != 0o040000:
                raise ValueError("managed dataset path must be a directory")
            identity = (int(info.st_dev), int(info.st_ino))
            if expected_identity is not None and identity != expected_identity:
                raise ValueError("managed dataset directory changed during reset")
            yield identity, descriptor
        finally:
            os.close(descriptor)

    def _managed_dataset_exports(self) -> tuple[tuple[int, int] | None, list[dict[str, Any]]]:
        """List default pipeline manifests under a pinned directory identity."""
        directory = self.path.parent / "datasets"
        result: list[dict[str, Any]] = []
        pattern = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}-[0-9a-f]{64}\.json\Z")
        with self._hold_managed_dataset_directory() as (identity, handle):
            if identity is None:
                return None, result
            if os.name == "nt":
                names = [path.name for path in directory.iterdir()]
            else:
                names = [entry.name for entry in os.scandir(handle)]
            for name in sorted(names):
                if not pattern.fullmatch(name):
                    continue
                path = directory / name
                is_junction = getattr(path, "is_junction", None)
                if path.is_symlink() or (callable(is_junction) and is_junction()):
                    raise ValueError("managed dataset export cannot be a symlink or junction")
                if not path.is_file():
                    raise ValueError("managed dataset export must be a regular file")
                digest = hashlib.sha256()
                size = 0
                with path.open("rb") as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        size += len(chunk)
                        digest.update(chunk)
                result.append({"name": name, "size_bytes": size, "sha256": digest.hexdigest()})
        return identity, result

    def _capture_reset_snapshot(self, db: sqlite3.Connection) -> dict[str, Any]:
        """Fingerprint all example, teacher, and managed dataset rows without exposing payloads."""
        tables = (
            ("examples", "SELECT record_id,exact_sha256,group_id,task_types,sample_json,stage,created_at,updated_at "
             "FROM examples ORDER BY record_id"),
            ("example_events", "SELECT seq,record_id,stage,event_json,created_at "
             "FROM example_events ORDER BY seq"),
            ("teacher_queue", "SELECT queue_id,record_id,task,status,attempts,revision,worker_id,lease_expires,"
             "proposal_json,errors_json,created_at,updated_at FROM teacher_queue ORDER BY queue_id"),
            ("teacher_queue_events", "SELECT seq,queue_id,revision,event_json,created_at "
             "FROM teacher_queue_events ORDER BY seq"),
            ("jobs", "SELECT job_id,revision,recipe,manifest_sha256,state,checkpoint_json,updated_at "
             "FROM jobs ORDER BY job_id"),
        )
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='teacher_reviews'").fetchone():
            tables += (("teacher_reviews", "SELECT queue_id,reviewer_model,reviewer_revision,primary_sha256,"
                        "status,revision,lease_expires,secondary_json,receipt_json FROM teacher_reviews "
                        "ORDER BY queue_id,reviewer_model,reviewer_revision,primary_sha256"),)
        digest = hashlib.sha256()
        digest.update(str(self.path.resolve()).encode("utf-8") + b"\0")
        counts: dict[str, int] = {}
        now = time.time()
        active_teacher_jobs = 0
        open_training_jobs = 0
        for table, query in tables:
            digest.update(table.encode("ascii") + b"\0")
            count = 0
            for row in db.execute(query):
                values = list(row)
                if table in {"teacher_queue", "teacher_reviews"} and row["status"] == "running":
                    expiry = row["lease_expires"]
                    if isinstance(expiry, (int, float)) and expiry > now:
                        active_teacher_jobs += 1
                if table == "jobs" and row["state"] in {"queued", "running", "paused"}:
                    open_training_jobs += 1
                encoded = _json(values).encode("utf-8")
                digest.update(len(encoded).to_bytes(8, "big"))
                digest.update(encoded)
                count += 1
            counts[table] = count
        dataset_directory_identity, dataset_files = self._managed_dataset_exports()
        digest.update(b"managed_dataset_exports\0")
        encoded_identity = _json(dataset_directory_identity).encode("utf-8")
        digest.update(len(encoded_identity).to_bytes(8, "big"))
        digest.update(encoded_identity)
        for item in dataset_files:
            encoded = _json(item).encode("utf-8")
            digest.update(len(encoded).to_bytes(8, "big"))
            digest.update(encoded)
        return {
            "scope": "examples_teacher_queue_and_managed_datasets",
            "counts": counts,
            "dataset_files": dataset_files,
            "active_teacher_jobs": active_teacher_jobs,
            "open_training_jobs": open_training_jobs,
            "plan_fingerprint": digest.hexdigest(),
            "_dataset_directory_identity": dataset_directory_identity,
        }

    def capture_reset_plan(self) -> dict[str, Any]:
        """Preview exact shared capture rows eligible for an explicitly confirmed reset."""
        with self._connect() as db:
            db.execute("BEGIN")
            plan = self._capture_reset_snapshot(db)
            return {key: value for key, value in plan.items() if not key.startswith("_")}

    def reset_captured_data(self, expected_fingerprint: str, *, deletion_authorized: bool) -> dict[str, Any]:
        """Atomically clear examples and teacher rows bound to the reviewed preview."""
        if deletion_authorized is not True:
            raise PermissionError("explicit authorized local deletion is required")
        if (not isinstance(expected_fingerprint, str) or len(expected_fingerprint) != 64
                or any(char not in "0123456789abcdef" for char in expected_fingerprint)):
            raise ValueError("reset confirmation must be an exact plan fingerprint")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            plan = self._capture_reset_snapshot(db)
            if plan["active_teacher_jobs"]:
                raise ValueError("running teacher jobs must stop before capture reset")
            if plan["open_training_jobs"]:
                raise ValueError("queued, running, or paused training jobs must stop before capture reset")
            if plan["plan_fingerprint"] != expected_fingerprint:
                raise ValueError("capture reset plan changed; preview again")
            dataset_files = plan["dataset_files"]
            directory_identity = plan["_dataset_directory_identity"]
            removed_exports = 0
            if dataset_files:
                with self._hold_managed_dataset_directory(directory_identity) as (current_identity, handle):
                    if current_identity != directory_identity or handle is None:
                        raise ValueError("managed dataset directory changed during reset")
                    for item in dataset_files:
                        path = self.path.parent / "datasets" / item["name"]
                        is_junction = getattr(path, "is_junction", None)
                        if path.is_symlink() or (callable(is_junction) and is_junction()):
                            raise ValueError("managed dataset export changed during reset")
                        digest = hashlib.sha256()
                        size = 0
                        with path.open("rb") as stream:
                            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                                size += len(chunk)
                                digest.update(chunk)
                        if size != item["size_bytes"] or digest.hexdigest() != item["sha256"]:
                            raise ValueError("managed dataset export changed during reset")
                    for item in dataset_files:
                        try:
                            if os.name == "nt":
                                (self.path.parent / "datasets" / item["name"]).unlink()
                            else:
                                os.unlink(item["name"], dir_fd=handle)
                            removed_exports += 1
                        except OSError as exc:
                            raise RuntimeError(
                                f"capture reset removed {removed_exports} of {len(dataset_files)} managed exports; "
                                "capture rows remain for a fresh preview"
                            ) from exc
            deleted = {}
            tables = ("teacher_queue_events", "teacher_queue", "example_events", "examples")
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='teacher_reviews'").fetchone():
                tables = ("teacher_reviews", *tables)
            for table in tables:
                deleted[table] = db.execute(f"DELETE FROM {table}").rowcount
        return {
            "scope": "examples_teacher_queue_and_managed_datasets",
            "deleted": deleted,
            "managed_dataset_exports_deleted": removed_exports,
            "custom_exports_out_of_scope": True,
            "plan_fingerprint": expected_fingerprint,
        }

    def build_manifest(self, *, task_type: str, dev_fraction: float = 0.1,
                       test_fraction: float = 0.1, split_policy: str = "hash") -> dict[str, Any]:
        if split_policy not in ("hash", "capture_time_v1", "forward_available_v1"):
            raise ValueError("unsupported split policy")
        if not isinstance(task_type, str) or not _ID.fullmatch(task_type):
            raise ValueError("task_type must be a valid task identifier")
        if any(not isinstance(value, (int, float)) or not 0 < value < 0.5
               for value in (dev_fraction, test_fraction)) or dev_fraction + test_fraction >= 0.5:
            raise ValueError("dev_fraction and test_fraction must be positive and sum below 0.5")
        with self._connect() as db:
            # SELECT alone does not start a SQLite transaction. Pin the rows and
            # their evidence to one snapshot while concurrent writers continue.
            db.execute("BEGIN")
            rows = db.execute("SELECT * FROM examples WHERE stage='approved' ORDER BY record_id").fetchall()
            selected = [row for row in rows if task_type in json.loads(row["task_types"])]
            selected_ids = {row["record_id"] for row in selected}
            events_by_record: dict[str, list[dict[str, Any]]] = {}
            for item in db.execute(
                "SELECT e.record_id, e.stage, e.event_json, e.created_at FROM example_events e "
                "JOIN examples x ON x.record_id=e.record_id WHERE x.stage='approved' ORDER BY e.seq"
            ):
                if item["record_id"] in selected_ids:
                    events_by_record.setdefault(item["record_id"], []).append({
                        **json.loads(item["event_json"]),
                        "stage": item["stage"], "created_at": item["created_at"],
                    })
        if not selected:
            raise ValueError("no approved examples for task_type")
        group_ids = sorted({row["group_id"] for row in selected},
                           key=lambda group: _sha256(group.encode("utf-8")))
        if len(group_ids) < 3:
            raise ValueError("at least three independent groups are required for train/dev/test")
        parent = {group: group for group in group_ids}

        def find(group: str) -> str:
            while parent[group] != group:
                parent[group] = parent[parent[group]]
                group = parent[group]
            return group

        content_groups: dict[str, str] = {}
        preprocessing_source_groups: dict[str, str] = {}
        for row in selected:
            sample = json.loads(row["sample_json"])
            content_key = _sha256(_json({
                "task_type": task_type,
                "input": sample.get("input"),
                "allowed_options": sample.get("allowed_options"),
                "contract_version": sample.get("contract_version"),
            }).encode("utf-8"))
            group = row["group_id"]
            previous = content_groups.setdefault(content_key, group)
            left, right = find(group), find(previous)
            if left != right:
                parent[max(left, right)] = min(left, right)
            if task_type == "preprocessing":
                # The export validator requires exact source isolation even
                # across distinct contract versions or contextual inputs.
                inputs = sample.get("input")
                source = inputs.get("source") if isinstance(inputs, Mapping) else None
                if isinstance(source, str) and source.strip():
                    source_key = _sha256(source.encode("utf-8"))
                    previous_source_group = preprocessing_source_groups.setdefault(source_key, group)
                    left, right = find(group), find(previous_source_group)
                    if left != right:
                        parent[max(left, right)] = min(left, right)
        shingle_buckets: dict[str, list[int]] = {}
        record_shingles: list[set[str]] = []
        record_groups: list[str] = []
        shingle_count = 0
        comparisons = 0
        component_groups: dict[str, str] = {}
        for row in selected:
            sample = json.loads(row["sample_json"])
            inputs = sample.get("input")
            if task_type == "embedding":
                from .embedding_capture import embedding_capture_input

                components = _embedding_split_components(embedding_capture_input(sample))
            else:
                components = [_near_duplicate_text(inputs)]
            group = row["group_id"]
            for component in components:
                if task_type == "embedding":
                    component_key = _sha256(component.encode("utf-8"))
                    previous_group = component_groups.get(component_key)
                    if previous_group is not None:
                        left, right = find(group), find(previous_group)
                        if left != right:
                            parent[max(left, right)] = min(left, right)
                        continue
                    component_groups[component_key] = group
                shingles = _char_shingles(component)
                shingle_count += len(shingles)
                if shingle_count > _MAX_SPLIT_SHINGLES:
                    raise ValueError("split duplicate scan exceeds bounded shingle limit")
                candidates: set[int] = set()
                for shingle in shingles:
                    candidates.update(shingle_buckets.get(shingle, ()))
                for previous_index in sorted(candidates):
                    previous_group = record_groups[previous_index]
                    if find(group) == find(previous_group):
                        continue
                    comparisons += 1
                    if comparisons > _MAX_DUPLICATE_COMPARISONS:
                        raise ValueError("split duplicate scan exceeds comparison limit; review examples before retry")
                    previous_shingles = record_shingles[previous_index]
                    union_size = len(shingles | previous_shingles)
                    similarity = len(shingles & previous_shingles) / union_size if union_size else 1.0
                    if similarity >= _NEAR_DUPLICATE_JACCARD:
                        left, right = find(group), find(previous_group)
                        if left != right:
                            parent[max(left, right)] = min(left, right)
                index = len(record_shingles)
                record_shingles.append(shingles)
                record_groups.append(group)
                for shingle in sorted(shingles):
                    shingle_buckets.setdefault(shingle, []).append(index)
        independent_groups = sorted({find(group) for group in group_ids},
                                    key=lambda group: _sha256(group.encode("utf-8")))
        if split_policy != "hash":
            # Use local ingestion time, not untrusted timestamps in sample payloads.
            intervals = {}
            for row in selected:
                stamp = row["created_at"]
                if type(stamp) not in (int, float) or not math.isfinite(stamp) or stamp <= 0:
                    raise ValueError("invalid capture timestamp")
                group = find(row["group_id"])
                low, high = intervals.get(group, (stamp, stamp))
                intervals[group] = (min(low, stamp), max(high, stamp))
            independent_groups.sort(key=lambda group: (intervals[group][1], group))
        test_count = max(1, round(len(independent_groups) * test_fraction))
        dev_count = max(1, round(len(independent_groups) * dev_fraction))
        if test_count + dev_count >= len(independent_groups):
            raise ValueError("too few independent groups for non-empty train/dev/test")
        if split_policy != "hash":
            train_end = len(independent_groups) - test_count - dev_count
            dev_end = len(independent_groups) - test_count
            for boundary in (train_end, dev_end):
                earlier = independent_groups[:boundary]
                later = independent_groups[boundary:]
                if max(intervals[g][1] for g in earlier) >= min(intervals[g][0] for g in later):
                    raise ValueError("capture-time split has overlapping group boundaries")
            split_by_group = {
                group: ("train" if index < train_end else "dev" if index < dev_end else "test")
                for index, group in enumerate(independent_groups)
            }
        else:
            split_by_group = {group: "test" for group in independent_groups[:test_count]}
            split_by_group.update({group: "dev" for group in independent_groups[test_count:test_count + dev_count]})
            split_by_group.update({group: "train" for group in independent_groups[test_count + dev_count:]})
        examples = []
        for row in selected:
            sample = json.loads(row["sample_json"])
            group = row["group_id"]
            split = split_by_group[find(group)]
            example = {"record_id": row["record_id"], "group_id": group, "split": split,
                       "task_types": json.loads(row["task_types"]), "sample": sample,
                       "events": events_by_record[row["record_id"]]}
            if split_policy != "hash":
                example["capture_time"] = row["created_at"]
            examples.append(example)
        body = {"schema_version": 1, "task_type": task_type, "examples": examples}
        if split_policy != "hash":
            body["split_policy"] = split_policy
        if split_policy == "forward_available_v1":
            from .pipeline_manifest_validation import validate_capture_time_split

            validate_capture_time_split(body)
        body["sha256"] = _sha256(_json(body).encode("utf-8"))
        return body

    @staticmethod
    def write_manifest(path: str | Path, manifest: Mapping[str, Any]) -> str:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() or target.is_symlink():
            raise FileExistsError(target)
        raw = (_json(dict(manifest)) + "\n").encode("utf-8")
        fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.link(temporary, target)
            os.unlink(temporary)
        except BaseException:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            raise
        return _sha256(raw)

    def save_job(self, job_id: str, recipe: Mapping[str, Any], manifest_sha256: str, state: str,
                 checkpoint: Mapping[str, Any] | None = None, *, expected_revision: int | None = None) -> int:
        if not isinstance(job_id, str) or not _ID.fullmatch(job_id):
            raise ValueError("job_id must be a valid identifier")
        if state not in _JOB_STATES or not re.fullmatch(r"[0-9a-f]{64}", manifest_sha256):
            raise ValueError("invalid job state or manifest sha256")
        if not isinstance(recipe, Mapping) or not recipe:
            raise ValueError("recipe must be a non-empty object")
        now, checkpoint_json, recipe_json = time.time(), _json(dict(checkpoint or {})), _json(dict(recipe))
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT revision, recipe, manifest_sha256, state FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            revision = current["revision"] if current else 0
            if current is None and state != "queued":
                raise ValueError("new job must start queued")
            if current is None and expected_revision not in (None, 0):
                raise ValueError("new job revision must be zero")
            if current is not None:
                if expected_revision is None:
                    raise ValueError("existing job update needs expected_revision")
                if json.loads(current["recipe"]) != dict(recipe) or current["manifest_sha256"] != manifest_sha256:
                    raise ValueError("job recipe and manifest are immutable; create a new job")
                if state not in _JOB_STATE_EDGES[current["state"]]:
                    raise ValueError(f"invalid job state transition: {current['state']} -> {state}")
            if expected_revision is not None and revision != expected_revision:
                raise ValueError("job revision changed; reload before resuming")
            revision += 1
            db.execute("INSERT INTO jobs VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(job_id) DO UPDATE SET recipe=excluded.recipe, manifest_sha256=excluded.manifest_sha256, state=excluded.state, revision=excluded.revision, checkpoint_json=excluded.checkpoint_json, updated_at=excluded.updated_at",
                       (job_id, recipe_json, manifest_sha256, state, revision, checkpoint_json, now))
            event = {"state": state, "recipe": dict(recipe), "manifest_sha256": manifest_sha256, "checkpoint": dict(checkpoint or {})}
            db.execute("INSERT INTO job_events(job_id, revision, event_json, created_at) VALUES (?, ?, ?, ?)", (job_id, revision, _json(event), now))
        return revision

    def list_training_jobs(self, *, limit: int = 25) -> list[dict[str, Any]]:
        """Return bounded operator metadata without recipes or checkpoints."""
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("limit must be an integer from 1 through 100")
        with self._connect() as db:
            rows = db.execute(
                "SELECT j.job_id, j.state, j.revision, e.event_json FROM jobs j "
                "LEFT JOIN job_events e ON e.job_id=j.job_id AND e.revision=j.revision "
                "ORDER BY j.updated_at DESC, j.job_id LIMIT ?",
                (limit,),
            ).fetchall()
        result = []
        for row in rows:
            event = json.loads(row["event_json"]) if row["event_json"] else {}
            request = event.get("control_request") if isinstance(event, dict) else None
            result.append({"job_id": row["job_id"], "state": row["state"], "revision": row["revision"],
                           "control_request": request if request in ("pause", "cancel") else None})
        return result

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            latest = db.execute(
                "SELECT event_json FROM job_events WHERE job_id=? ORDER BY revision DESC LIMIT 1",
                (job_id,),
            ).fetchone()
        if row is None:
            return None
        event = json.loads(latest["event_json"]) if latest is not None else {}
        return {"job_id": row["job_id"], "recipe": json.loads(row["recipe"]),
                "manifest_sha256": row["manifest_sha256"], "state": row["state"],
                "revision": row["revision"], "checkpoint": json.loads(row["checkpoint_json"]),
                "control_request": event.get("control_request"),
                "checkpoint_acknowledged": event.get("checkpoint_acknowledged") is True}

    def checkpoint_job(self, job_id: str, checkpoint: Mapping[str, Any], *, expected_revision: int) -> dict[str, Any]:
        """Durably record a cooperative checkpoint while keeping the worker state truthful."""
        if not isinstance(job_id, str) or not _ID.fullmatch(job_id):
            raise ValueError("job_id must be a valid identifier")
        if type(expected_revision) is not int or expected_revision < 1:
            raise ValueError("expected_revision must be a positive integer")
        if not isinstance(checkpoint, Mapping):
            raise ValueError("training checkpoint must be an object")
        checkpoint_json = _json(dict(checkpoint))
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None:
                raise KeyError(job_id)
            if row["revision"] != expected_revision:
                raise ValueError("job revision changed; reload before checkpointing")
            if row["state"] != "running":
                raise ValueError("checkpoint requires a running job")
            event_row = db.execute(
                "SELECT event_json FROM job_events WHERE job_id=? ORDER BY revision DESC LIMIT 1",
                (job_id,),
            ).fetchone()
            latest = json.loads(event_row["event_json"]) if event_row else {}
            request = latest.get("control_request") or "pause"
            revision = expected_revision + 1
            db.execute("UPDATE jobs SET checkpoint_json=?, revision=?, updated_at=? WHERE job_id=? AND revision=?",
                       (checkpoint_json, revision, now, job_id, expected_revision))
            db.execute(
                "INSERT INTO job_events(job_id, revision, event_json, created_at) VALUES (?, ?, ?, ?)",
                (job_id, revision, _json({"state": "running", "control_request": request,
                                          "checkpoint_acknowledged": True, "checkpoint": dict(checkpoint)}), now),
            )
        return {"job_id": job_id, "state": "running", "revision": revision,
                "checkpoint": dict(checkpoint), "control_request": request,
                "checkpoint_acknowledged": True}

    def request_job_control(self, job_id: str, operation: str, *, expected_revision: int) -> dict[str, Any]:
        """Persist a revision-fenced job control request without pretending to stop a worker."""
        if not isinstance(job_id, str) or not _ID.fullmatch(job_id):
            raise ValueError("job_id must be a valid identifier")
        if not isinstance(operation, str) or operation not in {"pause", "resume", "cancel"}:
            raise ValueError("unsupported training job control operation")
        if type(expected_revision) is not int or expected_revision < 1:
            raise ValueError("expected_revision must be a positive integer")
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if row is None:
                raise KeyError(job_id)
            if row["revision"] != expected_revision:
                raise ValueError("job revision changed; reload before control")
            event_row = db.execute(
                "SELECT event_json FROM job_events WHERE job_id=? ORDER BY revision DESC LIMIT 1",
                (job_id,),
            ).fetchone()
            latest_event = json.loads(event_row["event_json"]) if event_row else {}
            control_request = latest_event.get("control_request")
            state = row["state"]
            next_state = state
            next_request = None
            if operation == "pause":
                if state == "queued":
                    next_state = "paused"
                elif state == "running":
                    if control_request == "cancel":
                        raise ValueError("job cancellation is already requested")
                    next_request = "pause"
                else:
                    raise ValueError(f"job cannot pause from state {state}")
            elif operation == "resume":
                if state not in {"paused", "failed"}:
                    raise ValueError(f"job cannot resume from state {state}")
                next_state = "queued"
            elif state == "running":
                next_request = "cancel"
            elif state in {"queued", "paused", "failed"}:
                next_state = "cancelled"
            else:
                raise ValueError(f"job cannot cancel from state {state}")

            if next_state == state and next_request == control_request:
                return {"job_id": job_id, "state": state, "revision": expected_revision,
                        "control_request": control_request, "reused": True}
            revision = expected_revision + 1
            checkpoint = json.loads(row["checkpoint_json"])
            db.execute(
                "UPDATE jobs SET state=?, revision=?, updated_at=? WHERE job_id=? AND revision=?",
                (next_state, revision, now, job_id, expected_revision),
            )
            event = {"state": next_state, "control_request": next_request,
                     "checkpoint_acknowledged": state == "running"
                     and latest_event.get("checkpoint_acknowledged") is True,
                     "operation": operation, "checkpoint": checkpoint}
            db.execute(
                "INSERT INTO job_events(job_id, revision, event_json, created_at) VALUES (?, ?, ?, ?)",
                (job_id, revision, _json(event), now),
            )
        return {"job_id": job_id, "state": next_state, "revision": revision,
                "control_request": next_request, "reused": False}

    def enqueue_teacher(self, record_id: str, task: str, *, capture_authorized: bool,
                        expected_updated_at: float | None = None) -> dict[str, Any]:
        """Idempotently queue one teacher proposal for an already captured record."""
        if capture_authorized is not True:
            raise PermissionError("explicit authorized local capture is required")
        if task not in _TEACHER_TASKS:
            raise ValueError("unsupported teacher task")
        now = time.time()
        queue_id = _sha256(f"{record_id}\0{task}".encode("utf-8"))[:32]
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            record = db.execute("SELECT stage, sample_json, updated_at FROM examples WHERE record_id=?", (record_id,)).fetchone()
            if record is None:
                raise KeyError(record_id)
            if expected_updated_at is not None and record["updated_at"] != expected_updated_at:
                raise ValueError("teacher capture revision changed")
            if record["stage"] not in {"raw", "normalized"}:
                raise ValueError("teacher queue accepts only unreviewed examples")
            sample = json.loads(record["sample_json"])
            source_input = sample.get("input")
            if task == "decision" and (not isinstance(sample.get("allowed_options"), list)
                                        or not isinstance(sample.get("role"), str)):
                raise ValueError("decision teacher queue needs a typed role and allowed_options")
            if task == "embedding" and (not isinstance(source_input, Mapping)
                                        or not isinstance(source_input.get("query"), str)):
                raise ValueError("embedding teacher queue needs a recorded query")
            if task == "preprocessing" and (not isinstance(source_input, Mapping)
                                            or not isinstance(source_input.get("source"), str)):
                raise ValueError("preprocessing teacher queue needs a recorded source")
            existing = db.execute("SELECT queue_id, status, revision FROM teacher_queue WHERE queue_id=?",
                                  (queue_id,)).fetchone()
            if existing:
                return {"queue_id": existing["queue_id"], "status": existing["status"],
                        "revision": existing["revision"], "duplicate": True}
            db.execute("INSERT INTO teacher_queue VALUES (?, ?, ?, 'queued', 0, 1, NULL, NULL, NULL, '[]', ?, ?)",
                       (queue_id, record_id, task, now, now))
            db.execute("INSERT INTO teacher_queue_events(queue_id, revision, event_json, created_at) VALUES (?, 1, ?, ?)",
                       (queue_id, _json({"status": "queued", "event": "enqueued"}), now))
        return {"queue_id": queue_id, "status": "queued", "revision": 1, "duplicate": False}

    def list_teacher_queue(self, *, status: str | None = None, limit: int = 100,
                           offset: int = 0) -> list[dict[str, Any]]:
        if status is not None and status not in {"queued", "running", "paused", "verified", "abstained", "cancelled"}:
            raise ValueError("unsupported teacher queue status")
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("limit must be an integer from 1 through 500")
        if type(offset) is not int or not 0 <= offset <= 1_000_000:
            raise ValueError("offset must be an integer from 0 through 1000000")
        query = "SELECT queue_id, record_id, task, status, attempts, revision, lease_expires, created_at, updated_at FROM teacher_queue"
        parameters: list[Any] = []
        if status is not None:
            query += " WHERE status=?"
            parameters.append(status)
        query += " ORDER BY created_at, queue_id LIMIT ? OFFSET ?"
        parameters.extend((limit, offset))
        with self._connect() as db:
            rows = db.execute(query, parameters).fetchall()
        return [dict(row) for row in rows]

    def get_teacher_job(self, queue_id: str, *, retrieval_authorized: bool) -> dict[str, Any] | None:
        if retrieval_authorized is not True:
            raise PermissionError("explicit authorized local retrieval is required")
        with self._connect() as db:
            row = db.execute("SELECT * FROM teacher_queue WHERE queue_id=?", (queue_id,)).fetchone()
            if row is None:
                return None
            events = db.execute("SELECT revision, event_json, created_at FROM teacher_queue_events WHERE queue_id=? ORDER BY revision",
                                (queue_id,)).fetchall()
        return {
            "queue_id": row["queue_id"], "record_id": row["record_id"], "task": row["task"],
            "status": row["status"], "attempts": row["attempts"], "revision": row["revision"],
            "worker_id": row["worker_id"], "lease_expires": row["lease_expires"],
            "proposal": json.loads(row["proposal_json"]) if row["proposal_json"] else None,
            "errors": json.loads(row["errors_json"]),
            "events": [{"revision": event["revision"], **json.loads(event["event_json"]),
                        "created_at": event["created_at"]} for event in events],
        }

    def claim_teacher_job(self, queue_id: str, worker_id: str, *, lease_seconds: int = 300) -> dict[str, Any]:
        if not isinstance(worker_id, str) or not _ID.fullmatch(worker_id):
            raise ValueError("worker_id must be a valid identifier")
        if type(lease_seconds) is not int or not 10 <= lease_seconds <= 3600:
            raise ValueError("lease_seconds must be an integer from 10 through 3600")
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM teacher_queue WHERE queue_id=?", (queue_id,)).fetchone()
            if row is None:
                raise KeyError(queue_id)
            recoverable = row["status"] in {"queued", "paused"} or (
                row["status"] == "running" and isinstance(row["lease_expires"], (int, float))
                and row["lease_expires"] <= now
            )
            if not recoverable:
                raise ValueError("teacher job is not available for claim")
            revision, attempts, expiry = row["revision"] + 1, row["attempts"] + 1, now + lease_seconds
            db.execute("UPDATE teacher_queue SET status='running', attempts=?, revision=?, worker_id=?, lease_expires=?, updated_at=? WHERE queue_id=?",
                       (attempts, revision, worker_id, expiry, now, queue_id))
            db.execute("INSERT INTO teacher_queue_events(queue_id, revision, event_json, created_at) VALUES (?, ?, ?, ?)",
                       (queue_id, revision, _json({"status": "running", "worker_id": worker_id,
                                                  "attempt": attempts, "lease_expires": expiry}), now))
        return {"queue_id": queue_id, "record_id": row["record_id"], "task": row["task"],
                "status": "running", "attempts": attempts, "revision": revision,
                "lease_expires": expiry}

    def renew_teacher_claim(self, queue_id: str, worker_id: str, expected_revision: int,
                            *, lease_seconds: int) -> float:
        """Extend only a live claim with the same revision fence."""
        if type(lease_seconds) is not int or not 10 <= lease_seconds <= 3600:
            raise ValueError("lease_seconds must be an integer from 10 through 3600")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            now = time.time()
            row = db.execute("SELECT * FROM teacher_queue WHERE queue_id=?", (queue_id,)).fetchone()
            if (row is None or row["status"] != "running" or row["worker_id"] != worker_id
                    or row["revision"] != expected_revision or row["lease_expires"] is None
                    or row["lease_expires"] <= now):
                raise ValueError("teacher queue claim expired or changed before renewal")
            expiry = max(row["lease_expires"], now + lease_seconds)
            db.execute("UPDATE teacher_queue SET lease_expires=?, updated_at=? WHERE queue_id=?",
                       (expiry, now, queue_id))
            db.execute("INSERT INTO teacher_queue_events(queue_id, revision, event_json, created_at) VALUES (?, ?, ?, ?)",
                       (queue_id, expected_revision, _json({"status": "running", "event": "lease_renewed",
                                                         "lease_expires": expiry}), now))
        return expiry

    def submit_teacher_response(self, queue_id: str, worker_id: str, expected_revision: int,
                                proposal: Mapping[str, Any], *,
                                repair: Any = None, max_repairs: int = 2) -> dict[str, Any]:
        """Validate and persist teacher output under the active queue lease."""
        from .training_teacher import (
            TEACHER_VALIDATOR_VERSION,
            TeacherRepairResult,
            TeacherValidation,
            validate_with_repair,
        )

        queued = self.get_teacher_job(queue_id, retrieval_authorized=True)
        if queued is None:
            raise KeyError(queue_id)
        if queued["status"] != "running" or queued["worker_id"] != worker_id or queued["revision"] != expected_revision:
            raise ValueError("teacher queue claim changed; reload before submitting")
        record = self.get_record(queued["record_id"], retrieval_authorized=True)
        if record is None:
            raise KeyError(queued["record_id"])
        input_value = record["sample"].get("input")
        source_text = input_value.get("source") if isinstance(input_value, Mapping) else None
        if repair is None:
            repair = lambda _proposal, _errors, _attempt: None
            max_repairs = 0
        result = validate_with_repair(proposal, repair=repair, source_text=source_text,
                                      max_repairs=max_repairs)
        validation = result.validation
        mismatches: list[str] = []
        candidate = validation.proposal
        if candidate.get("example_id") != queued["record_id"]:
            mismatches.append("proposal example_id does not match queued record")
        if candidate.get("task") != queued["task"]:
            mismatches.append("proposal task does not match queued task")
        from .training_teacher_worker import TeacherQueueWorker

        # Use the same canonical input as the worker, including typed-only
        # Decision requests and the contract version for every task.
        try:
            expected_input = TeacherQueueWorker._captured_input(queued["task"], record["sample"])
        except ValueError:
            mismatches.append("captured teacher input is invalid")
        else:
            if candidate.get("input") != expected_input:
                mismatches.append("proposal input does not match captured input")
        if candidate.get("raw_output") != TeacherQueueWorker._raw_output(record["sample"]):
            mismatches.append("proposal raw_output does not match captured output")
        if mismatches:
            validation = TeacherValidation("abstained", candidate, (*validation.errors, *mismatches))
            result = TeacherRepairResult(validation, result.attempts)
        proposal_json = _json(dict(validation.proposal)) if validation.proposal else None
        errors_json = _json(list(validation.errors))
        status = "verified" if validation.verified else "abstained"
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            now = time.time()
            row = db.execute("SELECT * FROM teacher_queue WHERE queue_id=?", (queue_id,)).fetchone()
            if (row is None or row["status"] != "running" or row["worker_id"] != worker_id
                    or row["revision"] != expected_revision or row["lease_expires"] is None
                    or row["lease_expires"] <= now):
                raise ValueError("teacher queue claim expired or changed before submission")
            revision = row["revision"] + 1
            if validation.verified:
                example = db.execute("SELECT stage FROM examples WHERE record_id=?", (row["record_id"],)).fetchone()
                if example is None or example["stage"] not in {"raw", "normalized"}:
                    raise ValueError("queued example changed before teacher result submission")
                if example["stage"] == "raw":
                    db.execute("UPDATE examples SET stage='normalized', updated_at=? WHERE record_id=?",
                               (now, row["record_id"]))
                    db.execute("INSERT INTO example_events(record_id, stage, event_json, created_at) VALUES (?, 'normalized', ?, ?)",
                               (row["record_id"], _json({"normalizer": "teacher-response-validation-v1"}), now))
                event = {
                    "teacher_proposal_id": queue_id,
                    "validator_version": TEACHER_VALIDATOR_VERSION,
                    "proposal_schema_version": validation.proposal.get("schema_version"),
                    "task": validation.proposal.get("task"),
                    "input": validation.proposal.get("input"),
                    "raw_output": validation.proposal.get("raw_output"),
                    "ideal_output": validation.proposal.get("ideal_output"),
                    "teacher": validation.proposal.get("teacher"),
                    "label": validation.proposal.get("label"),
                    "reason": validation.proposal.get("reason"),
                    "confidence": validation.proposal.get("confidence"),
                    "evidence": validation.proposal.get("evidence"),
                    "teacher_verified": True,
                    "human_approved": False,
                }
                db.execute("UPDATE examples SET stage='candidate', updated_at=? WHERE record_id=?",
                           (now, row["record_id"]))
                db.execute("INSERT INTO example_events(record_id, stage, event_json, created_at) VALUES (?, 'candidate', ?, ?)",
                           (row["record_id"], _json(event), now))
            event = {"status": status, "errors": list(validation.errors),
                     "repair_attempts": len(result.attempts) - 1,
                     "validation_history": [{"status": attempt.status,
                                             "errors": list(attempt.errors)}
                                            for attempt in result.attempts],
                     "proposal_sha256": _sha256(proposal_json.encode("utf-8")) if proposal_json else None}
            db.execute("UPDATE teacher_queue SET status=?, revision=?, worker_id=NULL, lease_expires=NULL, proposal_json=?, errors_json=?, updated_at=? WHERE queue_id=?",
                       (status, revision, proposal_json, errors_json, now, queue_id))
            db.execute("INSERT INTO teacher_queue_events(queue_id, revision, event_json, created_at) VALUES (?, ?, ?, ?)",
                       (queue_id, revision, _json(event), now))
        return self.get_teacher_job(queue_id, retrieval_authorized=True) or {}

    def requeue_teacher_job(self, queue_id: str, *, expected_revision: int) -> int:
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status, revision FROM teacher_queue WHERE queue_id=?", (queue_id,)).fetchone()
            if row is None:
                raise KeyError(queue_id)
            if row["revision"] != expected_revision:
                raise ValueError("teacher queue revision changed; reload before retrying")
            if row["status"] != "abstained":
                raise ValueError("only an abstained teacher job can be requeued")
            revision = expected_revision + 1
            db.execute("UPDATE teacher_queue SET status='queued', revision=?, worker_id=NULL, lease_expires=NULL, updated_at=? WHERE queue_id=?",
                       (revision, now, queue_id))
            db.execute("INSERT INTO teacher_queue_events(queue_id, revision, event_json, created_at) VALUES (?, ?, ?, ?)",
                       (queue_id, revision, _json({"status": "queued", "event": "requeued"}), now))
        return revision

    def pause_teacher_job(self, queue_id: str, worker_id: str, *, expected_revision: int) -> int:
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status, revision, worker_id, lease_expires FROM teacher_queue WHERE queue_id=?",
                             (queue_id,)).fetchone()
            if row is None:
                raise KeyError(queue_id)
            if (row["status"] != "running" or row["worker_id"] != worker_id
                    or row["revision"] != expected_revision or row["lease_expires"] is None
                    or row["lease_expires"] <= now):
                raise ValueError("teacher queue claim expired or changed before pause")
            revision = expected_revision + 1
            db.execute("UPDATE teacher_queue SET status='paused', revision=?, worker_id=NULL, lease_expires=NULL, updated_at=? WHERE queue_id=?",
                       (revision, now, queue_id))
            db.execute("INSERT INTO teacher_queue_events(queue_id, revision, event_json, created_at) VALUES (?, ?, ?, ?)",
                       (queue_id, revision, _json({"status": "paused", "worker_id": worker_id}), now))
        return revision

    def cancel_teacher_job(self, queue_id: str, *, expected_revision: int,
                           worker_id: str | None = None) -> int:
        now = time.time()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status, revision, worker_id, lease_expires FROM teacher_queue WHERE queue_id=?",
                             (queue_id,)).fetchone()
            if row is None:
                raise KeyError(queue_id)
            if row["revision"] != expected_revision:
                raise ValueError("teacher queue revision changed; reload before cancelling")
            if row["status"] not in {"queued", "paused", "running", "abstained"}:
                raise ValueError("teacher job cannot be cancelled from its current state")
            if row["status"] == "running" and (worker_id != row["worker_id"]
                    or row["lease_expires"] is None or row["lease_expires"] <= now):
                raise ValueError("active teacher lease is required to cancel a running job")
            revision = expected_revision + 1
            db.execute("UPDATE teacher_queue SET status='cancelled', revision=?, worker_id=NULL, lease_expires=NULL, updated_at=? WHERE queue_id=?",
                       (revision, now, queue_id))
            db.execute("INSERT INTO teacher_queue_events(queue_id, revision, event_json, created_at) VALUES (?, ?, ?, ?)",
                       (queue_id, revision, _json({"status": "cancelled"}), now))
        return revision
