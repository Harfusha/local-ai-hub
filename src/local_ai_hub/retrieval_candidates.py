"""Local pending retrieval examples; only human-judged current sources can export."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import math
import os
import tempfile
from pathlib import Path
import sqlite3
import stat
import time
import unicodedata
from typing import Any

from .rag_chunking import _read_bounded_file
from .rag_text import decode_rag_text
from .sqlite_support import connect_sqlite, write_transaction
from .training_document_identity import EXACT_CODE_MODE, exact_document_key
from .project_identity import project_scope_id, read_git_project_id


RETRIEVAL_GROUP_ID_SCHEME = "project-id-sha256-v1"
_RETRIEVAL_GROUP_DOMAIN = b"local-ai-hub:retrieval-project-group:v1\0"
_LOCAL_TRAIN_ONLY_DOMAIN = b"local-ai-hub:retrieval-checkout-train-only:v1\0"
_LOCAL_TRAIN_ONLY_SCHEME = "checkout-path-train-only-v1"


def _retrieval_training_group_identity(repo_root: str | Path) -> tuple[str, str]:
    """Keep non-Git examples train-only; only enrolled Git IDs define independent groups."""
    root = Path(repo_root).expanduser().resolve(strict=True)
    project_id = project_scope_id(root)
    git_marker = root / ".git"
    if not git_marker.exists() and not git_marker.is_symlink():
        checkout_key = os.path.normcase(os.path.realpath(root)).encode("utf-8")
        return hashlib.sha256(_LOCAL_TRAIN_ONLY_DOMAIN + checkout_key).hexdigest(), _LOCAL_TRAIN_ONLY_SCHEME
    enrolled_git_id = read_git_project_id(root)
    if enrolled_git_id is None or enrolled_git_id != project_id:
        raise ValueError("retrieval split requires an explicitly enrolled project identity")
    return hashlib.sha256(_RETRIEVAL_GROUP_DOMAIN + project_id.encode("ascii")).hexdigest(), RETRIEVAL_GROUP_ID_SCHEME


def retrieval_project_group_id(repo_root: str | Path) -> str:
    """Return opaque shared group ID only for an explicitly enrolled Git project."""
    group_id, scheme = _retrieval_training_group_identity(repo_root)
    if scheme != RETRIEVAL_GROUP_ID_SCHEME:
        raise ValueError("retrieval split requires an explicitly enrolled Git project")
    return group_id


# Shared exact schema with the Agent State startup preflight. Optional tables,
# created only for an explicitly authorized personal capture or review.
CANDIDATE_SCHEMA = {
    "retrieval_candidates": """CREATE TABLE retrieval_candidates (
        candidate_id TEXT PRIMARY KEY, repository_scope TEXT NOT NULL,
        observation_json TEXT NOT NULL, labels_json TEXT,
        status TEXT NOT NULL CHECK(status IN ('pending','reviewed','rejected')),
        created_at REAL NOT NULL, updated_at REAL NOT NULL
    )""",
    "retrieval_candidate_exports": """CREATE TABLE retrieval_candidate_exports (
        export_id TEXT PRIMARY KEY, repository_scope TEXT NOT NULL,
        candidate_ids_json TEXT NOT NULL, created_at REAL NOT NULL
    )""",
    "retrieval_pipeline_links": """CREATE TABLE retrieval_pipeline_links (
        candidate_id TEXT NOT NULL, record_id TEXT NOT NULL,
        PRIMARY KEY(candidate_id, record_id)
    )""",
}
MAX_SOURCE_BYTES = 8 * 1024 * 1024
MAX_PENDING_PER_ROOT = 10000
RUBRIC = "retrieval-source-relevance-v1"


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def observation_identity(root: str, query: str, documents: list[dict[str, Any]]) -> str:
    # Scores/model are separate observations, not the identity of reviewed text.
    return digest([root, query, [{key: value for key, value in doc.items() if key != "mtime_ns"}
                                 for doc in documents]])


def _collection_scope(observed: dict[str, Any]) -> dict[str, Any]:
    """Neutral sample coverage, never the teacher's scores or omitted identity."""
    documents = observed["documents"]
    scope = observed.get("collection_scope")
    if scope is None:
        # Legacy observations did not persist the original slate size.
        return {"kind": "unknown", "retained_documents": len(documents), "full_rank_verified": False}
    keys = ("teacher_documents", "source_verified_documents", "reviewable_documents", "retained_documents")
    if (not isinstance(scope, dict) or set(scope) != {"kind", "full_rank_verified", *keys}
            or scope.get("full_rank_verified") is not True
            or any(type(scope.get(key)) is not int for key in keys)):
        raise ValueError("invalid collection scope")
    total, verified, reviewable, retained = (scope[key] for key in keys)
    if (not 2 <= retained <= reviewable <= verified <= total <= 128 or retained != len(documents)
            or scope["kind"] != ("partial" if retained < total else "complete")):
        raise ValueError("inconsistent collection scope")
    hints = observed.get("teacher", {}).get("ranking")
    if (not isinstance(hints, dict) or set(hints) != {doc["document_id"] for doc in documents}
            or len(hints) != retained
            or any(not isinstance(hint, dict) or set(hint) != {"rank", "score"}
                   or type(hint["rank"]) is not int or not 0 <= hint["rank"] < total
                   or type(hint["score"]) not in (int, float) or not math.isfinite(hint["score"])
                   for hint in hints.values())):
        raise ValueError("invalid retained teacher ranking")
    ordered = sorted(hints.values(), key=lambda hint: hint["rank"])
    if (len({hint["rank"] for hint in ordered}) != retained
            or any(a["score"] < b["score"] for a, b in zip(ordered, ordered[1:]))):
        raise ValueError("inconsistent retained teacher ranks")
    return dict(scope)


class ReviewStaleError(ValueError):
    """The selected candidate was removed or changed since it was listed."""


class ReviewSourceChanged(ValueError):
    """The current source no longer permits reviewing the captured excerpt."""


class ReviewConflictError(ValueError):
    """Independent examples contain conflicting human relevance labels."""


class RetrievalCandidateStore:
    def __init__(self, state_store: Any, *, model_pipeline: Any = None,
                 capture_personal_roots: Any = ()):
        self.state_store = state_store
        self.path = Path(state_store.db_path).resolve()
        self.model_pipeline = model_pipeline
        from .laya_training_collector import _canonical_personal_root
        authorized_roots = set()
        for root in capture_personal_roots:
            if not isinstance(root, (str, Path)) or not str(root).strip():
                continue
            try:
                canonical = _canonical_personal_root(root)
            except (OSError, TypeError, ValueError):
                continue
            if canonical:
                authorized_roots.add(canonical)
        self.capture_personal_roots = frozenset(authorized_roots)
        self._schema_ready = False

    def _replace_pipeline_links(self, candidate_id: str, record_ids: list[str]) -> None:
        """Replace links after a successful idempotent shared-store capture."""
        with closing(self._connect()) as con, write_transaction(
                con, max_duration_seconds=5.0, rollback_label="retrieval pipeline links"):
            old_ids = {row["record_id"] for row in con.execute(
                "SELECT record_id FROM retrieval_pipeline_links WHERE candidate_id=?", (candidate_id,)
            )}
            new_ids = set(record_ids)
            for record_id in sorted(old_ids - new_ids):
                other = con.execute(
                    "SELECT 1 FROM retrieval_pipeline_links WHERE record_id=? AND candidate_id<>? LIMIT 1",
                    (record_id, candidate_id),
                ).fetchone()
                if other is None:
                    if self.model_pipeline is None:
                        raise RuntimeError("shared training store unavailable during retrieval unlink")
                    self.model_pipeline.delete_record(record_id, deletion_authorized=True)
            con.execute("DELETE FROM retrieval_pipeline_links WHERE candidate_id=?", (candidate_id,))
            con.executemany(
                "INSERT OR IGNORE INTO retrieval_pipeline_links(candidate_id,record_id) VALUES(?,?)",
                [(candidate_id, record_id) for record_id in sorted(new_ids)],
            )

    def _remove_pipeline_links(self, con: sqlite3.Connection, candidate_id: str) -> None:
        linked = [row["record_id"] for row in con.execute(
            "SELECT record_id FROM retrieval_pipeline_links WHERE candidate_id=?", (candidate_id,)
        )]
        for record_id in linked:
            other = con.execute(
                "SELECT 1 FROM retrieval_pipeline_links WHERE record_id=? AND candidate_id<>? LIMIT 1",
                (record_id, candidate_id),
            ).fetchone()
            if other is None:
                if self.model_pipeline is None:
                    raise RuntimeError("shared training store unavailable during retrieval deletion")
                self.model_pipeline.delete_record(record_id, deletion_authorized=True)
        con.execute("DELETE FROM retrieval_pipeline_links WHERE candidate_id=?", (candidate_id,))

    def _capture_reviewed(self, root: str, observed: dict[str, Any], receipt: dict[str, Any]) -> dict[str, Any]:
        if self.model_pipeline is None or root not in self.capture_personal_roots:
            return {"status": "disabled", "record_ids": []}
        documents = {item["document_id"]: item for item in observed["documents"]}
        created_ids: list[tuple[str, bool]] = []
        try:
            positive_ids = sorted(
                document_id for document_id, label in receipt["judgments"].items()
                if label == "relevant"
            )
            negative_ids = sorted(
                document_id for document_id, label in receipt["judgments"].items()
                if label == "nonrelevant"
            )
            candidate_ids = [item["document_id"] for item in observed["documents"]]
            source_hashes = receipt["source_sha256"]
            if (not positive_ids or not negative_ids):
                self._replace_pipeline_links(receipt["candidate_id"], [])
                return {"status": "insufficient_labels", "record_ids": []}
            if (len(candidate_ids) != len(set(candidate_ids))
                    or set(candidate_ids) != set(source_hashes)
                    or any(identity not in documents for identity in positive_ids + negative_ids)
                    or any(not isinstance(source_hashes.get(identity), str) for identity in candidate_ids)):
                raise ValueError("reviewed retrieval source identity is incomplete")
            group_id, group_id_scheme = _retrieval_training_group_identity(root)
            contract_version = "nomic-retrieval-observation-v1"
            label = {"positive_ids": positive_ids, "negative_ids": negative_ids}
            saved = self.model_pipeline.record({
                "input": {
                    "query": receipt["query"],
                    "candidate_ids": candidate_ids,
                    "candidate_texts": [documents[identity]["text"] for identity in candidate_ids],
                    "contract_version": contract_version,
                },
                "result": label,
                "task_types": ["embedding"],
                "contract_version": contract_version,
                "group_id": group_id,
                "provenance": {
                    "source": "authorized-local-rag",
                    "repository_sha256": group_id,
                    "group_id_scheme": group_id_scheme,
                    "candidate_order": "retrieval_observed_not_judged",
                    "candidate_id": receipt["candidate_id"],
                    "judgment_id": receipt["judgment_id"],
                    "source_sha256": source_hashes,
                },
                "quality": {"status": "human_reviewed", "label_source": "human_reviewed"},
            }, capture_authorized=True)
            record_id = saved["record_id"]
            created_ids.append((record_id, not saved["duplicate"]))
            stage = saved["stage"]
            if stage == "raw":
                self.model_pipeline.transition(record_id, "normalized", {
                    "normalizer": "human-reviewed-retrieval-v1",
                    "source_sha256": source_hashes,
                })
                stage = "normalized"
            if stage == "normalized":
                self.model_pipeline.transition(record_id, "candidate", {
                    "source": "human_reviewed_retrieval",
                    "label_source": "human_reviewed",
                    "judgment_id": receipt["judgment_id"],
                })
                stage = "candidate"
            if stage == "candidate":
                self.model_pipeline.transition(record_id, "approved", {
                    "reviewer": receipt["reviewer"],
                    "reason": "Human reviewed source-current retrieval relevance labels.",
                    "label": canonical_json(label),
                    "label_source": "human_reviewed",
                    "human_approved": True,
                    "decision": "human_approved",
                    "judgment_id": receipt["judgment_id"],
                })
                stage = "approved"
            if stage not in {"approved", "train", "verification"}:
                raise ValueError("retrieval example is not in an approvable shared-pipeline state")
            record_ids = [record_id]
            self._replace_pipeline_links(receipt["candidate_id"], record_ids)
            return {"status": "captured", "record_ids": record_ids}
        except Exception as exc:
            for record_id, newly_created in created_ids:
                if newly_created:
                    try:
                        self.model_pipeline.delete_record(record_id, deletion_authorized=True)
                    except Exception:
                        pass
            return {"status": "failed", "error": type(exc).__name__, "record_ids": []}

    def _connect(self) -> sqlite3.Connection:
        if not self.state_store.enabled:
            raise RuntimeError("Agent State is disabled")
        if not self._schema_ready:
            self.state_store._ensure_schema()
        con = connect_sqlite(self.path, isolation_level=None, row_factory=sqlite3.Row,
                             timeout_seconds=2.0, wal=True)
        try:
            con.execute("PRAGMA secure_delete=ON")
            if not self._schema_ready:
                with write_transaction(con, max_duration_seconds=5.0, rollback_label="retrieval schema"):
                    for statement in CANDIDATE_SCHEMA.values():
                        con.execute(statement.replace("CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", 1))
                self._schema_ready = True
            return con
        except Exception:
            con.close()
            raise

    def pending_scope_counts(self, policy: Any) -> dict[str, int] | None:
        """One read-only metadata snapshot for the authorized project selector.

        Missing retained data is genuinely empty; an unavailable database is
        not. Do not initialize the schema or select observations/labels here.
        """
        if not self.state_store.enabled:
            return None
        roots = tuple(sorted(policy.personal_roots))
        counts = dict.fromkeys(roots, 0)
        if not roots:
            return counts
        try:
            if not stat.S_ISREG(self.path.stat().st_mode):
                return None
        except FileNotFoundError:
            return counts
        except OSError:
            return None
        try:
            with closing(connect_sqlite(self.path, read_only=True, wal=False, timeout_seconds=2.0)) as con:
                con.execute("BEGIN")
                entry = con.execute("SELECT type FROM sqlite_master WHERE name='retrieval_candidates'").fetchone()
                if entry is None:
                    return counts
                if entry[0] != "table":
                    return None
                marks = ",".join("?" for _ in roots)
                for root, count in con.execute(
                    "SELECT repository_scope,COUNT(*) FROM retrieval_candidates WHERE status='pending' "
                    f"AND repository_scope IN ({marks}) GROUP BY repository_scope", roots,
                ):
                    if root not in counts:
                        return None
                    counts[root] = count
            return counts
        except (OSError, sqlite3.Error, ValueError):
            return None

    @staticmethod
    def _scope(policy: Any, root: str | Path) -> str:
        from .laya_training_collector import _canonical_personal_root
        canonical = _canonical_personal_root(root)
        if canonical not in policy.personal_roots:
            raise ValueError("repository is outside the authorized personal scope")
        return canonical

    def _row(self, con: sqlite3.Connection, root: str, candidate_id: str) -> sqlite3.Row:
        row = con.execute("SELECT * FROM retrieval_candidates WHERE repository_scope=? AND candidate_id=?",
                          (root, candidate_id)).fetchone()
        if row is None:
            raise ReviewStaleError("candidate not found in authorized scope")
        return row

    def insert(self, observation: dict[str, Any]) -> str:
        """Called exclusively by the approved RAG collector's asynchronous writer."""
        root, cid = observation["repository_scope"], observation["candidate_id"]
        if cid != observation_identity(root, observation["query"], observation["documents"]):
            raise ValueError("candidate identity changed")
        _collection_scope(observation)
        with closing(self._connect()) as con, write_transaction(con, max_duration_seconds=5.0, rollback_label="retrieval capture"):
            if con.execute("SELECT 1 FROM retrieval_candidates WHERE candidate_id=?", (cid,)).fetchone():
                return "duplicate"
            if con.execute("SELECT COUNT(*) FROM retrieval_candidates WHERE repository_scope=?", (root,)).fetchone()[0] >= MAX_PENDING_PER_ROOT:
                return "dropped"
            now = time.time()
            con.execute("INSERT INTO retrieval_candidates VALUES(?,?,?,NULL,'pending',?,?)",
                        (cid, root, canonical_json(observation), now, now))
        return "persisted"

    def list(self, policy: Any, root: str | Path, *, limit: int = 100) -> list[dict[str, Any]]:
        root = self._scope(policy, root)
        with closing(self._connect()) as con:
            return [dict(row) for row in con.execute(
                "SELECT candidate_id,status,created_at,updated_at FROM retrieval_candidates "
                "WHERE repository_scope=? ORDER BY created_at DESC LIMIT ?", (root, max(1, min(int(limit), 500))))]

    @staticmethod
    def _review_revision(row: sqlite3.Row) -> str:
        return digest([row["candidate_id"], row["status"], row["created_at"],
                       row["updated_at"], row["labels_json"]])

    @classmethod
    def _check_review_revision(cls, row: sqlite3.Row, expected: str | None) -> None:
        if expected is not None and cls._review_revision(row) != expected:
            raise ReviewStaleError("candidate changed since review was opened")

    def review_page(self, policy: Any, root: str | Path, *, status: str, limit: int,
                    cursor: tuple[float, str] | None = None) -> dict[str, Any]:
        root = self._scope(policy, root)
        counts = {"pending": 0, "reviewed": 0, "rejected": 0, "exports": 0}
        result = {"state": "ok", "root": root, "counts": counts, "items": [], "next_cursor": None}
        if not self.path.exists():
            return result
        with closing(self._connect()) as con:
            con.execute("BEGIN")  # The counts and page share one read snapshot.
            for row in con.execute("SELECT status, COUNT(*) AS count FROM retrieval_candidates "
                                   "WHERE repository_scope=? GROUP BY status", (root,)):
                counts[row["status"]] = row["count"]
            counts["exports"] = con.execute("SELECT COUNT(*) FROM retrieval_candidate_exports "
                                           "WHERE repository_scope=?", (root,)).fetchone()[0]
            sql = ("SELECT candidate_id,status,created_at,updated_at,labels_json FROM retrieval_candidates "
                   "WHERE repository_scope=? AND status=?")
            args = [root, status]
            if cursor is not None:
                sql += " AND (created_at,candidate_id) < (?,?)"
                args.extend(cursor)
            rows = con.execute(sql + " ORDER BY created_at DESC,candidate_id DESC LIMIT ?", (*args, limit + 1)).fetchall()
            result["items"] = [{**{key: row[key] for key in ("candidate_id", "status", "created_at", "updated_at")},
                                "revision": self._review_revision(row)} for row in rows[:limit]]
            if len(rows) > limit:
                row = rows[limit - 1]
                result["next_cursor"] = {"created_at": row["created_at"], "candidate_id": row["candidate_id"]}
        return result

    @staticmethod
    def _observation(row: sqlite3.Row) -> dict[str, Any]:
        observed = json.loads(row["observation_json"])
        if observed["candidate_id"] != observation_identity(row["repository_scope"], observed["query"], observed["documents"]):
            raise ValueError("candidate content identity changed")
        _collection_scope(observed)
        return observed

    def _verify_sources(self, policy: Any, root: str, observed: dict[str, Any],
                        cache: dict[tuple, tuple[str, str]] | None = None) -> dict[str, str]:
        cache = {} if cache is None else cache
        verified = {}
        for doc in observed["documents"]:
            if policy._verified_code_path(root, (doc["path"], doc["mtime_ns"], doc["size"]), check_metadata=False) is None:
                raise ReviewSourceChanged("candidate source is outside personal scope")
            path = Path(root) / doc["path"]
            try:
                info = path.stat()
            except OSError as exc:
                raise ReviewSourceChanged("candidate source is unavailable") from exc
            key = (doc["path"], doc["source_sha1"], info.st_mtime_ns, info.st_size)
            if policy._verified_code_path(root, (doc["path"], info.st_mtime_ns, info.st_size)) is None:
                raise ReviewSourceChanged("candidate source is outside personal scope")
            # A harmless timestamp change does not invalidate identical content.
            if key not in cache:
                raw = _read_bounded_file(path, MAX_SOURCE_BYTES, root=Path(root))
                if raw is None or hashlib.sha1(raw, usedforsecurity=False).hexdigest() != doc["source_sha1"]:
                    raise ReviewSourceChanged("candidate source no longer matches indexed identity")
                text = decode_rag_text(raw)
                if text is None:
                    raise ReviewSourceChanged("candidate source is not code text")
                if len(cache) >= 16:
                    cache.clear()
                cache[key] = (hashlib.sha256(raw).hexdigest(), text)
            sha256, source = cache[key]
            if doc["text"].strip() not in source:
                raise ReviewSourceChanged("candidate excerpt is not present in the verified source")
            verified[doc["document_id"]] = sha256
        return verified

    def get(self, policy: Any, root: str | Path, candidate_id: str, *,
            expected_revision: str | None = None, include_collection_scope: bool = False) -> dict[str, Any]:
        root = self._scope(policy, root)
        with closing(self._connect()) as con:
            row = self._row(con, root, candidate_id)
            self._check_review_revision(row, expected_revision)
            value = self._observation(row)
            self._verify_sources(policy, root, value)
            # Document ordering is independent of the teacher score. No model
            # ranking/guess in the human's first review payload.
            reviewed = json.loads(row["labels_json"]) if row["status"] == "reviewed" else None
            return {**({"revision": self._review_revision(row)} if expected_revision is not None else {}),
                    **({"collection_scope": _collection_scope(value)} if include_collection_scope else {}),
                    "candidate_id": candidate_id, "status": row["status"],
                    "query": value["query"], "documents": [
                    {k: doc[k] for k in ("document_id", "path", "text")} for doc in value["documents"]],
                    "review": ({"query": reviewed["query"], "judgments": reviewed["judgments"]} if reviewed else None)}

    def _export_paths(self, export_id: str) -> tuple[Path, Path]:
        if len(export_id) != 64 or set(export_id) - set("0123456789abcdef"):
            raise ValueError("invalid retrieval export ID")
        base = self.path.parent / "experiments" / "model-training" / "data"
        if base.resolve() != base.absolute():
            raise ValueError("training export path escapes local state")
        return base / f"retrieval-reviewed-{export_id}.jsonl", base / f"retrieval-reviewed-{export_id}.manifest.json"

    def _invalidate_exports(self, con: sqlite3.Connection, root: str, candidate_id: str) -> None:
        for row in con.execute("SELECT export_id,candidate_ids_json FROM retrieval_candidate_exports WHERE repository_scope=?", (root,)):
            if candidate_id in json.loads(row["candidate_ids_json"]):
                for path in self._export_paths(row["export_id"]):
                    path.unlink(missing_ok=True)
                con.execute("DELETE FROM retrieval_candidate_exports WHERE export_id=?", (row["export_id"],))

    def label(self, policy: Any, root: str | Path, candidate_id: str, judgments: dict[str, str], *,
              query_override: str | None = None, expected_revision: str | None = None) -> dict[str, Any]:
        from .laya_training_collector import _safe_capture_query
        root = self._scope(policy, root)
        with closing(self._connect()) as con, write_transaction(con, max_duration_seconds=5.0, rollback_label="retrieval review"):
            row = self._row(con, root, candidate_id)
            self._check_review_revision(row, expected_revision)
            observed = self._observation(row)
            source_hashes = self._verify_sources(policy, root, observed)
            if (not isinstance(judgments, dict) or set(judgments) != set(source_hashes)
                    or any(v not in ("relevant", "nonrelevant", "unknown") for v in judgments.values())):
                raise ValueError("each document needs an explicit relevant, nonrelevant or unknown judgment")
            query = observed["query"] if query_override is None else query_override
            if not _safe_capture_query(query):
                raise ValueError("unsafe or oversized reviewed query")
            receipt = {"rubric": RUBRIC, "candidate_id": candidate_id, "query": query,
                       "judgments": judgments, "source_sha256": source_hashes,
                       "label_source": "human_reviewed", "reviewer": "local_operator", "reviewed_at": time.time()}
            receipt["judgment_id"] = digest(receipt)
            self._invalidate_exports(con, root, candidate_id)
            con.execute("UPDATE retrieval_candidates SET status='reviewed',labels_json=?,updated_at=? WHERE candidate_id=?",
                        (canonical_json(receipt), time.time(), candidate_id))
        pipeline_capture = self._capture_reviewed(root, observed, receipt)
        return {"candidate_id": candidate_id, "status": "reviewed", "judgment_id": receipt["judgment_id"],
                "pipeline_capture": pipeline_capture}

    def reject(self, policy: Any, root: str | Path, candidate_id: str, *,
               expected_revision: str | None = None) -> None:
        root = self._scope(policy, root)
        with closing(self._connect()) as con, write_transaction(con, max_duration_seconds=5.0, rollback_label="retrieval reject"):
            self._check_review_revision(self._row(con, root, candidate_id), expected_revision)
            self._invalidate_exports(con, root, candidate_id)
            self._remove_pipeline_links(con, candidate_id)
            con.execute("UPDATE retrieval_candidates SET status='rejected',labels_json=NULL,updated_at=? WHERE candidate_id=?", (time.time(), candidate_id))

    def delete(self, policy: Any, root: str | Path, candidate_id: str, *,
               expected_revision: str | None = None) -> None:
        root = self._scope(policy, root)
        with closing(self._connect()) as con, write_transaction(con, max_duration_seconds=5.0, rollback_label="retrieval deletion"):
            self._check_review_revision(self._row(con, root, candidate_id), expected_revision)
            self._invalidate_exports(con, root, candidate_id)
            self._remove_pipeline_links(con, candidate_id)
            con.execute("DELETE FROM retrieval_candidates WHERE candidate_id=?", (candidate_id,))

    def export_train(self, policy: Any, root: str | Path) -> dict[str, Any]:
        """Stream a frozen train-only file; independent holdout still required."""
        from .agent_task_training import _write_atomic_text
        root = self._scope(policy, root)
        checked: dict[str, str] = {}
        included, stale_ids = [], []
        pair_judgments: dict[tuple[str, str], bool] = {}
        seen_triplets: set[tuple[str, str, str]] = set()
        project_id = digest(root)
        cache: dict[tuple, tuple[str, str]] = {}
        base = self._export_paths("0" * 64)[0].parent
        base.mkdir(parents=True, exist_ok=True)
        row_count = 0
        content_hash = hashlib.sha256()
        # Source verification and materialization can take time. Stream outside
        # the writer lock so normal capture is not starved by dataset review.
        descriptor, name = tempfile.mkstemp(prefix=".retrieval-review-", suffix=".tmp", dir=base)
        temporary = Path(name)
        created_paths: list[Path] = []
        try:
            with os.fdopen(descriptor, "wb") as writer, closing(self._connect()) as con:
                for row in con.execute("SELECT * FROM retrieval_candidates WHERE repository_scope=? AND status='reviewed' ORDER BY candidate_id", (root,)):
                    cid = row["candidate_id"]
                    checked[cid] = digest(row["labels_json"])
                    observed = self._observation(row)
                    receipt = json.loads(row["labels_json"])
                    identity = receipt.pop("judgment_id")
                    if identity != digest(receipt) or receipt["candidate_id"] != cid or receipt["rubric"] != RUBRIC or receipt["label_source"] != "human_reviewed":
                        raise ValueError("reviewed label identity changed")
                    try:
                        hashes = self._verify_sources(policy, root, observed, cache)
                    except ValueError:
                        stale_ids.append(cid)
                        continue
                    if hashes != receipt["source_sha256"]:
                        stale_ids.append(cid)
                        continue
                    labels = receipt["judgments"]
                    positive = [d for d in observed["documents"] if labels[d["document_id"]] == "relevant"]
                    negative = [d for d in observed["documents"] if labels[d["document_id"]] == "nonrelevant"]
                    if not positive or not negative:
                        continue
                    query = receipt["query"]
                    family = digest(" ".join(unicodedata.normalize("NFKC", query).casefold().split()))
                    def document_key(doc):
                        return exact_document_key(doc["text"])
                    for doc, relevant in [(d, True) for d in positive] + [(d, False) for d in negative]:
                        key = (family, document_key(doc))
                        if pair_judgments.setdefault(key, relevant) != relevant:
                            raise ReviewConflictError("conflicting human judgments; review these examples before export")
                    prior_count = row_count
                    for pos in positive:
                        for neg in negative:
                            key = (family, document_key(pos), document_key(neg))
                            if key in seen_triplets:
                                continue
                            seen_triplets.add(key)
                            ph, nh = hashes[pos["document_id"]], hashes[neg["document_id"]]
                            triplet = {"triplet_id": digest([identity, pos["document_id"], neg["document_id"]]),
                                "query": query, "positive": pos["text"], "negative": neg["text"], "split": "train",
                                "group_id": project_id, "project_id": project_id, "negative_group_id": project_id,
                                "query_group_id": family, "source_id": ph, "positive_source_sha256": ph,
                                "negative_source_sha256": nh, "label_source": "human_reviewed",
                                "document_identity_mode": EXACT_CODE_MODE, "label_reference": identity, "judgment_id": identity}
                            payload = (canonical_json(triplet) + "\n").encode("utf-8")
                            writer.write(payload)
                            content_hash.update(payload)
                            row_count += 1
                    if row_count > prior_count:
                        included.append(cid)
                writer.flush()
                os.fsync(writer.fileno())
            with closing(self._connect()) as con, write_transaction(con, max_duration_seconds=5.0, rollback_label="retrieval publish"):
                # Review can run concurrently with capture, but never export
                # a label that was subsequently edited/rejected/deleted.
                for cid, expected in checked.items():
                    row = self._row(con, root, cid)
                    if row["status"] != "reviewed" or digest(row["labels_json"]) != expected:
                        raise ReviewStaleError("review changed during export; retry the reviewed selection")
                for cid in stale_ids:
                    self._invalidate_exports(con, root, cid)
                if not row_count:
                    return {"rows": 0, "stale_candidates": len(stale_ids), "path": None}
                export_id = content_hash.hexdigest()
                path, manifest = self._export_paths(export_id)
                if not path.exists():
                    created_paths.append(path)
                if not manifest.exists():
                    created_paths.append(manifest)
                os.replace(temporary, path)
                _write_atomic_text(manifest, canonical_json({"schema": "retrieval-reviewed-train-v1", "rows": row_count,
                    "content_sha256": export_id, "candidate_ids": included,
                    "label_source": "human_reviewed", "document_identity_mode": EXACT_CODE_MODE,
                    "independent_evaluation_required": True}) + "\n")
                con.execute("INSERT OR IGNORE INTO retrieval_candidate_exports VALUES(?,?,?,?)",
                            (export_id, root, canonical_json(included), time.time()))
            return {"rows": row_count, "stale_candidates": len(stale_ids), "path": str(path), "manifest": str(manifest)}
        except Exception:
            for path in created_paths:
                path.unlink(missing_ok=True)
            raise
        finally:
            temporary.unlink(missing_ok=True)
