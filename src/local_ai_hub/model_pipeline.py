"""Local, append-only training evidence shared by Hub model roles.

Capture authorization and source sanitization remain the responsibility of the
calling production path. This store preserves that provenance and never sends
examples outside the local state directory.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time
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
    "queued": frozenset({"running", "cancelled"}),
    "running": frozenset({"paused", "failed", "complete", "cancelled"}),
    "paused": frozenset({"running", "cancelled"}),
    "failed": frozenset({"queued", "cancelled"}),
    "complete": frozenset(),
    "cancelled": frozenset(),
}
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_RECORD_ID = re.compile(r"[0-9a-f]{32}\Z")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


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
        """Insert a raw example or merge a role onto an exact duplicate."""
        if capture_authorized is not True:
            raise PermissionError("explicit authorized local capture is required")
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
            row = db.execute("SELECT record_id, task_types, stage FROM examples WHERE exact_sha256=?", (digest,)).fetchone()
            if row:
                merged = sorted(set(json.loads(row["task_types"])) | set(tasks))
                db.execute("UPDATE examples SET task_types=?, updated_at=? WHERE record_id=?", (_json(merged), now, row["record_id"]))
                return {"record_id": row["record_id"], "duplicate": True, "stage": row["stage"]}
            record_id = digest[:32]
            db.execute("INSERT INTO examples VALUES (?, ?, ?, ?, ?, 'raw', ?, ?)",
                       (record_id, digest, group_id, _json(tasks), encoded, now, now))
            db.execute("INSERT INTO example_events(record_id, stage, event_json, created_at) VALUES (?, 'raw', ?, ?)",
                       (record_id, _json({"event": "captured", "schema_version": 1}), now))
            return {"record_id": record_id, "duplicate": False, "stage": "raw"}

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
            if stage == "approved" and any(not isinstance(event.get(key), str) or not event[key].strip()
                                            for key in ("reviewer", "reason", "label")):
                raise ValueError("approved transition needs human reviewer, reason, and label")
            db.execute("UPDATE examples SET stage=?, updated_at=? WHERE record_id=?", (stage, now, record_id))
            db.execute("INSERT INTO example_events(record_id, stage, event_json, created_at) VALUES (?, ?, ?, ?)",
                       (record_id, stage, _json(event), now))

    def summary(self) -> dict[str, Any]:
        """Return aggregate stage and role counts without exposing example content."""
        stages = {stage: 0 for stage in _STAGE_EDGES}
        task_counts: dict[str, int] = {}
        with self._connect() as db:
            for row in db.execute("SELECT stage, task_types FROM examples ORDER BY record_id"):
                stages[row["stage"]] += 1
                for task in json.loads(row["task_types"]):
                    task_counts[task] = task_counts.get(task, 0) + 1
        return {
            "example_count": sum(stages.values()),
            "by_stage": stages,
            "by_task_type": dict(sorted(task_counts.items())),
        }

    def get_record(self, record_id: str, *, retrieval_authorized: bool) -> dict[str, Any] | None:
        """Read one exact record and event history after caller authorization."""
        if retrieval_authorized is not True:
            raise PermissionError("explicit authorized local retrieval is required")
        if not isinstance(record_id, str) or _RECORD_ID.fullmatch(record_id) is None:
            raise ValueError("record_id must be an exact pipeline record identifier")
        with self._connect() as db:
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
                {"stage": item["stage"], **json.loads(item["event_json"]), "created_at": item["created_at"]}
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
            db.execute("DELETE FROM example_events WHERE record_id=?", (record_id,))
            db.execute("DELETE FROM examples WHERE record_id=?", (record_id,))
            return True

    def build_manifest(self, *, task_type: str, dev_fraction: float = 0.1,
                       test_fraction: float = 0.1) -> dict[str, Any]:
        if not isinstance(task_type, str) or not _ID.fullmatch(task_type):
            raise ValueError("task_type must be a valid task identifier")
        if any(not isinstance(value, (int, float)) or not 0 < value < 0.5
               for value in (dev_fraction, test_fraction)) or dev_fraction + test_fraction >= 0.5:
            raise ValueError("dev_fraction and test_fraction must be positive and sum below 0.5")
        with self._connect() as db:
            rows = db.execute("SELECT * FROM examples WHERE stage='approved' ORDER BY record_id").fetchall()
        selected = [row for row in rows if task_type in json.loads(row["task_types"])]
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
        independent_groups = sorted({find(group) for group in group_ids},
                                    key=lambda group: _sha256(group.encode("utf-8")))
        test_count = max(1, round(len(independent_groups) * test_fraction))
        dev_count = max(1, round(len(independent_groups) * dev_fraction))
        if test_count + dev_count >= len(independent_groups):
            raise ValueError("too few independent groups for non-empty train/dev/test")
        split_by_group = {group: "test" for group in independent_groups[:test_count]}
        split_by_group.update({group: "dev" for group in independent_groups[test_count:test_count + dev_count]})
        split_by_group.update({group: "train" for group in independent_groups[test_count + dev_count:]})
        examples = []
        with self._connect() as db:
            event_rows = db.execute("SELECT record_id, stage, event_json FROM example_events ORDER BY seq").fetchall()
        events_by_record: dict[str, list[dict[str, Any]]] = {}
        for item in event_rows:
            events_by_record.setdefault(item["record_id"], []).append({"stage": item["stage"], **json.loads(item["event_json"])})
        for row in selected:
            sample = json.loads(row["sample_json"])
            group = row["group_id"]
            split = split_by_group[find(group)]
            examples.append({"record_id": row["record_id"], "group_id": group, "split": split,
                             "task_types": json.loads(row["task_types"]), "sample": sample,
                             "events": events_by_record[row["record_id"]]})
        body = {"schema_version": 1, "task_type": task_type, "examples": examples}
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

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        if row is None:
            return None
        return {"job_id": row["job_id"], "recipe": json.loads(row["recipe"]),
                "manifest_sha256": row["manifest_sha256"], "state": row["state"],
                "revision": row["revision"], "checkpoint": json.loads(row["checkpoint_json"])}
