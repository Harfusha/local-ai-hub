"""Root-scoped Laya training-candidate lifecycle in local state storage."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import tempfile
import threading
import time
import unicodedata
import uuid
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from .agent_tasks import _canonical_repository_root, _task_matches_scope
from .evidence import is_evidence_id
from .json_utils import dumps as json_dumps
from .laya_evaluation_policy import assess_evaluation_policy, validate_evaluation_policy
from .laya_decisions import (
    ContextSourceEvidence,
    DecisionCategory,
    DecisionInput,
    DecisionRequest,
    DecisionResult,
    _CATEGORY_INSTRUCTIONS,
    _CATEGORY_OPTIONS,
)
from .sqlite_support import connect_sqlite, write_transaction

_SCHEMA_VERSION = 1
_CHECKPOINT = "convaiinnovations/laya-multilingual"
_CHECKPOINT_REVISION = "1720e3e3357cfe1e281542e223f8273b0890ca34"
_TOKENIZER_SHA256 = "609d8f4c067cd3950f88594c5a802616cea245823836ef5848ee4fc40aab5b6f"
_MAX_STATE_BYTES = 16 * 1024
# 32 typed fields plus four raw fields and three training-capture metadata fields.
_MAX_DECISION_CANDIDATE_STATE_FIELDS = 39
_MAX_CANDIDATE_BYTES = 64 * 1024
_MAX_CANDIDATE_LIST_PAGE_SIZE = 1000
_MAX_RUNTIME_OUTPUT_HISTORY_PAGE_SIZE = 10
_RUNTIME_CAPTURE_TOKEN = object()


def _dispatch_hash(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _candidate_dispatch_digest(candidate: Mapping[str, Any]) -> str | None:
    category = candidate.get("category")
    state, questions = candidate.get("state"), candidate.get("questions")
    if type(category) is not str or type(questions) is not dict or set(questions) != {category}:
        return None
    if category == DecisionCategory.CONTEXT_SOURCE.value:
        if type(state) is not dict or type(candidate.get("evidence_ids")) is not list:
            return None
        state = {**state, "evidence_ids": candidate["evidence_ids"]}
    serialized = json.dumps(state, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return _dispatch_hash([serialized, questions])


def _valid_execution_receipt(runtime: Mapping[str, Any], decision_id: Any, category: Any,
                             suggestion: Any, input_digest: str | None = None) -> bool:
    """Accept only a matching managed NPU dispatch receipt, bound to this outcome."""
    receipt = runtime.get("execution_receipt")
    if not isinstance(receipt, dict):
        return False
    if (not input_digest or receipt.get("schema") != "laya-npu-dispatch/1" or not decision_id
            or receipt.get("decision_id") != decision_id or receipt.get("category") != category
            or receipt.get("suggestion") != suggestion or receipt.get("execution_devices") != ["NPU"]
            or runtime.get("provider") != "openvino" or runtime.get("device") != "NPU"
            or runtime.get("device_class") != "npu" or runtime.get("parameter_device") != "NPU"):
        return False
    for field in ("model_id", "revision", "model_digest", "tokenizer_digest", "provider", "device", "runtime_version"):
        if not runtime.get(field) or receipt.get(field) != runtime.get(field):
            return False
    from .openvino_npu_placement import is_openvino51, npu_placement_matches

    if is_openvino51(runtime["runtime_version"]) and (not npu_placement_matches(
            runtime["runtime_version"], receipt.get("native_execution_devices"), receipt.get("npu_placement"))
            or receipt["npu_placement"]["device_name"] != runtime.get("device_name")):
        return False
    if any(type(receipt.get(field)) is not str or re.fullmatch(r"[0-9a-f]{64}", receipt[field]) is None
           for field in ("input_sha256", "result_sha256")):
        return False
    return (receipt["input_sha256"] == input_digest
            and receipt["result_sha256"] == _dispatch_hash({"category": category, "suggestion": suggestion}))


def _telemetry_execution_receipt(execution: Any, metadata: Mapping[str, Any]) -> dict[str, Any] | None:
    """Project a receipt only for the actual typed request and dispatched input."""
    from .laya_runtime import LayaRuntimeAdapter, LayaRuntimeMetadata, _ManagedNpuReceipt, _dispatch_digest

    if type(execution) is not tuple or len(execution) != 3:
        return None
    runtime, request, evidence = execution
    if (type(runtime) is not LayaRuntimeMetadata or runtime.execution_verification != "VERIFIED"
            or type(request) is not DecisionRequest):
        return None
    expected_type = ContextSourceEvidence if request.category is DecisionCategory.CONTEXT_SOURCE else DecisionInput
    if type(evidence) is not expected_type:
        return None
    if (isinstance(evidence, ContextSourceEvidence)
            and (request.evidence_ids != evidence.evidence_ids or request.options != evidence.decision_options)):
        return None
    if (metadata.get("status") != "success" or metadata.get("decision_id") != request.decision_id
            or metadata.get("category") != request.category.value or metadata.get("mode") != request.mode.value
            or metadata.get("evidence_ids") != list(request.evidence_ids)
            or metadata.get("suggestion") not in request.options
            or any(metadata.get(field) != getattr(request, field)
                   for field in ("repository_id", "task_id", "session_id"))):
        return None
    receipt = runtime.execution_receipt
    if type(receipt) is not _ManagedNpuReceipt:
        return None
    if any(receipt.get(field) != getattr(request, field) for field in ("repository_id", "task_id", "session_id")):
        return None
    if receipt.get("evidence_ids") != list(request.evidence_ids):
        return None
    state, questions = LayaRuntimeAdapter._decision_input(request, evidence)
    if not _valid_execution_receipt(vars(runtime), request.decision_id, request.category.value,
                                    metadata.get("suggestion"), _dispatch_digest([state, questions])):
        return None
    return dict(receipt)


def _runtime_evaluation_identity(runtime: Mapping[str, Any]) -> dict[str, str] | None:
    """Identify the measured checkpoint and execution route for comparisons."""
    fields = ("model_id", "revision", "model_digest", "tokenizer_digest", "provider",
              "runtime_version", "device", "device_class", "parameter_device", "execution_verification")
    values = {field: runtime.get(field) for field in fields}
    if any(type(value) is not str or not value or len(value) > 160
           or any(ord(char) < 32 for char in value) for value in values.values()):
        return None
    if any(re.fullmatch(r"[0-9a-f]{64}", values[field]) is None for field in ("model_digest", "tokenizer_digest")):
        return None
    return values
_RUNTIME_BASELINE_METHODS = {
    DecisionCategory.MODEL_ROUTE: "model_router_classify",
    DecisionCategory.CONTEXT_BUDGET: "repo_context_token_budget",
    DecisionCategory.DELEGATION: "pipeline_worker_escalation",
    DecisionCategory.SUBAGENT_BUDGET: "request_delegation_budget",
    DecisionCategory.COMPLETION_GAP: "agent_os_completion_gate",
    DecisionCategory.WATCHDOG: "agent_os_task_lifecycle",
    DecisionCategory.REDUNDANT_STEP: "command_broker_dedup",
    DecisionCategory.NEXT_STEP: "pipeline_step_progress",
    DecisionCategory.RETRIEVAL_STRATEGY: "hybrid_context_default",
}
_MAX_CANDIDATES_PER_EXPORT = 20_000
_MAX_SPLIT_SHINGLES = 1_000_000
_MAX_DUPLICATE_COMPARISONS = 250_000
_NEAR_DUPLICATE_JACCARD = 0.80
_LABEL_RUBRIC_VERSION = "laya-source-label-v1"
_DECISION_REVIEW_RUBRIC_VERSION = "laya-decision-review-v1"
_IDENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
_LANG = re.compile(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*\Z")
_STATES = {"captured", "pending", "reviewed", "verified", "rejected", "ambiguous", "exported"}


@dataclass(frozen=True)
class LocalModelReviewResult:
    """Typed result returned only by the Hub's configured local reviewer."""

    decision: str
    confidence: float | None
    provider: str
    model_id: str
    model_revision: str
    runtime_version: str
    device: str
    is_local: bool = True

    def __post_init__(self) -> None:
        if type(self.decision) is not str or not self.decision or len(self.decision) > 128:
            raise ValueError("local model review decision is invalid")
        if self.confidence is not None and (
            type(self.confidence) not in {int, float}
            or not math.isfinite(self.confidence)
            or not 0 <= self.confidence <= 1
        ):
            raise ValueError("local model review confidence is invalid")
        for name in ("provider", "model_id", "model_revision", "runtime_version", "device"):
            value = getattr(self, name)
            if (
                type(value) is not str
                or not value
                or len(value) > 160
                or any(ord(char) < 32 for char in value)
            ):
                raise ValueError(f"local model review {name} is invalid")
        if type(self.is_local) is not bool or self.is_local is not True:
            raise ValueError("local model review must have local execution provenance")


def _canonical_json(value: Any) -> str:
    # Keep insertion order: Laya choice criteria are positional model inputs.
    return json_dumps(value, ensure_ascii=False, separators=(",", ":"))


def _candidate_content_hash(repository_scope: str, task_id: str, session_id: str, candidate_json: str) -> str:
    identity_bound_content = "\0".join(
        (repository_scope, task_id, session_id, _captured_candidate_hash(candidate_json))
    )
    return hashlib.sha256(identity_bound_content.encode("utf-8")).hexdigest()


def _captured_candidate_hash(candidate_json: str) -> str:
    """Hash immutable captured input while excluding later review/label metadata."""
    candidate = json.loads(candidate_json)
    if type(candidate) is not dict:
        raise ValueError("stored candidate is invalid")
    captured = dict(candidate)
    captured["targets"] = {}
    captured["label_status"] = "pending"
    captured["label_provenance"] = {"events": []}
    captured.pop("model_reviews", None)
    captured.pop("language_annotation", None)
    return hashlib.sha256(_canonical_json(captured).encode("utf-8")).hexdigest()


def _candidate_hash_matches(
    stored_hash: str,
    repository_scope: str,
    task_id: str,
    session_id: str,
    candidate_json: str,
) -> bool:
    return stored_hash == _candidate_content_hash(repository_scope, task_id, session_id, candidate_json)


def _strict_object(value: Any, fields: set[str], label: str) -> dict[str, Any]:
    if type(value) is not dict or set(value) != fields:
        raise ValueError(f"{label} fields invalid")
    return value


def _identity(value: Any, label: str) -> str:
    if type(value) is not str or not _IDENT.fullmatch(value):
        raise ValueError(f"{label} invalid")
    return value


def _export_label_provenance(
    candidate: Mapping[str, Any],
    targets: Mapping[str, Any],
    *,
    confirmation_event_id: str | None = None,
) -> dict[str, Any]:
    """Project verified human-label provenance without exporting reviewer identifiers."""
    if candidate.get("label_status") == "model_reviewed":
        raise ValueError("model review is not a human-confirmed training label")
    if candidate.get("label_status") != "verified":
        raise ValueError("Laya training export requires a verified human label")
    provenance = candidate.get("label_provenance")
    if not isinstance(provenance, Mapping):
        raise ValueError("verified Laya candidate has no label provenance")
    if provenance.get("method") != "local_operator_confirmation":
        raise ValueError("Laya training export requires local operator confirmation")
    if provenance.get("rubric_version") != _LABEL_RUBRIC_VERSION:
        raise ValueError("verified Laya candidate has no current label rubric version")
    canonical_targets = json.dumps(targets, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    target_hash = hashlib.sha256(canonical_targets.encode("utf-8")).hexdigest()
    if provenance.get("target_sha256") != target_hash:
        raise ValueError("verified Laya label no longer matches its confirmation")
    exported = {
        "status": "verified",
        "method": "local_operator_confirmation",
        "rubric_version": _LABEL_RUBRIC_VERSION,
        "target_sha256": target_hash,
    }
    if confirmation_event_id is not None:
        if type(confirmation_event_id) is not str or re.fullmatch(r"evt_[0-9a-f]{32}", confirmation_event_id) is None:
            raise ValueError("verified Laya label confirmation event ID is invalid")
        exported["confirmation_event_id"] = confirmation_event_id
    return exported


def _require_bound_label(con: sqlite3.Connection, scope: str, task_id: str, candidate_id: str,
                         candidate: Mapping[str, Any]) -> dict[str, Any]:
    """Require the current label to match an explicit persisted operator confirmation."""
    category = candidate.get("category")
    targets = candidate.get("targets")
    if not isinstance(category, str) or not isinstance(targets, Mapping) or category not in targets:
        raise ValueError("verified candidate has no valid Laya label")
    _export_label_provenance(candidate, {category: targets[category]})
    row = con.execute(
        "SELECT event_id,metadata_json FROM laya_candidate_events WHERE repository_scope=? AND task_id=? "
        "AND candidate_id=? AND action='label' ORDER BY rowid DESC LIMIT 1",
        (scope, task_id, candidate_id),
    ).fetchone()
    if row is None:
        raise ValueError("Laya label requires explicit operator re-review to bind its target")
    provenance = _export_label_provenance(
        candidate,
        {category: targets[category]},
        confirmation_event_id=row["event_id"],
    )
    event = json.loads(row["metadata_json"])
    if not isinstance(event, dict) or any(
        event.get(key) != value
        for key, value in provenance.items()
        if key not in {"status", "confirmation_event_id"}
    ):
        raise ValueError("Laya label requires explicit operator re-review to bind its target")
    return provenance


def _language_annotation(candidate: Mapping[str, Any], language: str) -> dict[str, Any]:
    evidence_ids = candidate.get("evidence_ids")
    if type(evidence_ids) is not list or not evidence_ids or any(type(item) is not str for item in evidence_ids):
        raise ValueError("language annotation requires captured evidence IDs")
    return {
        "method": "local_operator_confirmation", "language": language,
        "captured_sha256": _captured_candidate_hash(_canonical_json(candidate)),
        "evidence_ids": list(evidence_ids),
    }


def _bound_language(con: sqlite3.Connection, scope: str, task_id: str, candidate_id: str,
                    candidate: Mapping[str, Any]) -> str:
    """Return only an explicitly confirmed language bound to this captured evidence."""
    annotation = candidate.get("language_annotation")
    if annotation is None:
        return "und"
    language = annotation.get("language") if type(annotation) is dict else None
    if (type(language) is not str or language.split("-", 1)[0] in {"und", "mul", "zxx"} or not _LANG.fullmatch(language)
            or language != language.lower() or annotation != _language_annotation(candidate, language)):
        raise ValueError("Laya language annotation does not match captured evidence")
    row = con.execute(
        "SELECT metadata_json FROM laya_candidate_events WHERE repository_scope=? AND task_id=? "
        "AND candidate_id=? AND action='annotate_language' ORDER BY rowid DESC LIMIT 1",
        (scope, task_id, candidate_id),
    ).fetchone()
    if row is None or json.loads(row["metadata_json"]) != annotation:
        raise ValueError("Laya language requires a persisted operator confirmation")
    return language


def _human_label_locked(candidate: Mapping[str, Any], status: str) -> bool:
    if status not in {"verified", "exported"}:
        return False
    category = candidate.get("category")
    targets = candidate.get("targets")
    if not isinstance(category, str) or not isinstance(targets, Mapping) or category not in targets:
        return False
    try:
        _export_label_provenance(candidate, {category: targets[category]})
    except (ValueError, TypeError):
        return False
    return True


def _state_text(candidate: Mapping[str, Any]) -> str:
    state = candidate.get("state")
    if isinstance(state, Mapping):
        text = " ".join(f"{key} {state[key]}" for key in sorted(state))
    else:
        text = str(state or "")
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(re.findall(r"[^\W_]+", normalized, flags=re.UNICODE))


def _near_duplicate_clusters(rows: list[sqlite3.Row]) -> tuple[dict[str, str], int, int]:
    """Join task/session groups and conservatively merge near-identical states."""
    parents: dict[str, str] = {}

    def find(group_id: str) -> str:
        parent = parents.setdefault(group_id, group_id)
        while parent != parents[parent]:
            parents[parent] = parents[parents[parent]]
            parent = parents[parent]
        return parent

    def union(left: str, right: str) -> bool:
        a, b = find(left), find(right)
        if a != b:
            low, high = sorted((a, b))
            parents[high] = low
            return True
        return False

    buckets: dict[str, list[int]] = defaultdict(list)
    shingle_sets: list[set[str]] = []
    group_ids: list[str] = []
    identity_groups: dict[tuple[str, str], str] = {}
    related_group_merges = 0
    near_duplicate_merges = 0
    shingle_count = 0
    comparisons = 0
    for index, row in enumerate(rows):
        group_id = str(row["group_id"])
        group_ids.append(group_id)
        find(group_id)
        for identity in (("task", str(row["task_id"])), ("session", str(row["session_id"]))):
            previous_group = identity_groups.setdefault(identity, group_id)
            if union(group_id, previous_group):
                related_group_merges += 1
        candidate = json.loads(row["candidate_json"])
        text = _state_text(candidate)
        shingles = {text[start:start + 3] for start in range(len(text) - 2)} if len(text) >= 3 else ({text} if text else set())
        shingle_sets.append(shingles)
        shingle_count += len(shingles)
        if shingle_count > _MAX_SPLIT_SHINGLES:
            raise ValueError("split duplicate scan exceeds bounded shingle limit")
        previous: set[int] = set()
        for shingle in shingles:
            previous.update(buckets[shingle])
        for prior in previous:
            if group_ids[prior] == group_id:
                continue
            comparisons += 1
            if comparisons > _MAX_DUPLICATE_COMPARISONS:
                raise ValueError("split duplicate scan exceeds comparison limit; review candidates before retry")
            union_size = len(shingles | shingle_sets[prior])
            similarity = len(shingles & shingle_sets[prior]) / union_size if union_size else 1.0
            if similarity >= _NEAR_DUPLICATE_JACCARD:
                if union(group_id, group_ids[prior]):
                    near_duplicate_merges += 1
        for shingle in shingles:
            buckets[shingle].append(index)
    roots = {group_id: find(group_id) for group_id in parents}
    return roots, related_group_merges, near_duplicate_merges


def _split_for_group(cluster_id: str) -> str:
    bucket = int(hashlib.sha256(cluster_id.encode("utf-8")).hexdigest()[:8], 16) % 100
    if bucket < 80:
        return "train"
    if bucket < 90:
        return "calibration"
    return "test"


class LayaCandidateStore:
    """Stores bounded, explicitly captured candidates in the existing Agent State database."""

    def __init__(
        self,
        state_dir: str | Path,
        *,
        reviewer_public_keys: list[str] | tuple[str, ...] = (),
        local_model_reviewer: Callable[[Mapping[str, Any]], LocalModelReviewResult] | None = None,
    ):
        if local_model_reviewer is not None and not callable(local_model_reviewer):
            raise TypeError("local_model_reviewer must be callable")
        self.state_dir = Path(state_dir).resolve()
        self.path: Path | None = None
        self._lock = threading.RLock()
        self._schema_database_identity: tuple[str, int, int] | None = None
        self._local_model_reviewer = local_model_reviewer
        if type(reviewer_public_keys) not in (list, tuple):
            raise ValueError("laya reviewer public keys must be a list")
        if reviewer_public_keys:
            raise ValueError("SSH reviewer keys are retired; Laya review is local-only")

    def _connect(self, task_store: Any) -> sqlite3.Connection:
        state_store = getattr(task_store, "state_store", None)
        database = getattr(state_store, "db_path", None)
        if state_store is None or getattr(state_store, "enabled", False) is not True or database is None:
            raise RuntimeError("Laya candidates require the existing enabled Agent State database")
        path = Path(database).resolve(strict=False)
        if path.parent != self.state_dir:
            raise ValueError("Agent State database must remain inside configured state_dir")
        ensure_schema = getattr(state_store, "_ensure_schema", None)
        if not callable(ensure_schema):
            raise RuntimeError("Agent State schema initializer is unavailable")
        with self._lock:
            try:
                stat = path.stat()
                database_identity = (str(path), int(stat.st_dev), int(stat.st_ino))
            except FileNotFoundError:
                database_identity = None
            initialize_schema = (
                database_identity is None
                or database_identity != self._schema_database_identity
            )
            if initialize_schema:
                ensure_schema()
            self.path = path
            con = connect_sqlite(
                path,
                timeout_seconds=2.0,
                isolation_level=None,
                row_factory=sqlite3.Row,
                foreign_keys=True,
                wal=True,
            )
            try:
                con.execute("PRAGMA secure_delete=ON")
                if initialize_schema:
                    con.executescript(
            """
            CREATE TABLE IF NOT EXISTS laya_candidates (
                candidate_id TEXT PRIMARY KEY,
                repository_scope TEXT NOT NULL,
                task_id TEXT NOT NULL,
                session_id TEXT NOT NULL,
                group_id TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN
                    ('captured','pending','reviewed','verified','rejected','ambiguous','exported')),
                candidate_json TEXT NOT NULL,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                UNIQUE(repository_scope, content_hash)
            );
            CREATE INDEX IF NOT EXISTS idx_laya_candidates_scope_status
                ON laya_candidates(repository_scope, status, task_id);
            CREATE TABLE IF NOT EXISTS laya_candidate_events (
                event_id TEXT PRIMARY KEY,
                candidate_id TEXT NOT NULL,
                repository_scope TEXT NOT NULL,
                task_id TEXT NOT NULL,
                action TEXT NOT NULL,
                metadata_json TEXT NOT NULL,
                created_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_laya_candidate_events_scope_time
                ON laya_candidate_events(repository_scope, created_at);
            CREATE INDEX IF NOT EXISTS idx_laya_candidate_runtime_event
                ON laya_candidate_events(repository_scope, candidate_id, task_id, action, created_at DESC, event_id DESC);
            CREATE TABLE IF NOT EXISTS laya_dataset_snapshots (
                snapshot_id TEXT PRIMARY KEY,
                repository_scope TEXT NOT NULL,
                snapshot_hash TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN ('prepared','exported','invalidated')),
                manifest_json TEXT NOT NULL,
                created_at REAL NOT NULL,
                UNIQUE(repository_scope, snapshot_hash)
            );
            CREATE TABLE IF NOT EXISTS laya_dataset_assignments (
                snapshot_id TEXT NOT NULL,
                candidate_id TEXT NOT NULL,
                group_id TEXT NOT NULL,
                split_name TEXT NOT NULL CHECK(split_name IN ('train','calibration','test')),
                content_hash TEXT NOT NULL,
                PRIMARY KEY(snapshot_id, candidate_id)
            );
            CREATE INDEX IF NOT EXISTS idx_laya_dataset_assignments_candidate
                ON laya_dataset_assignments(candidate_id, snapshot_id);
            CREATE TABLE IF NOT EXISTS laya_snapshot_runtime_bindings (
                snapshot_id TEXT NOT NULL,
                candidate_id TEXT NOT NULL,
                event_id TEXT NOT NULL,
                metadata_sha256 TEXT NOT NULL,
                PRIMARY KEY(snapshot_id, candidate_id)
            );
            CREATE TABLE IF NOT EXISTS laya_evaluation_policies (
                policy_id TEXT PRIMARY KEY,
                repository_scope TEXT NOT NULL,
                policy_json TEXT NOT NULL,
                created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS laya_evaluation_order (
                sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL CHECK(kind IN ('policy','runtime_output')),
                reference TEXT NOT NULL,
                UNIQUE(kind, reference)
            );
            """
                    )
                    stat = path.stat()
                    self._schema_database_identity = (
                        str(path), int(stat.st_dev), int(stat.st_ino)
                    )
            except Exception:
                con.close()
                raise
            return con

    def _purge_snapshot_export(self, snapshot_id: str) -> None:
        if (
            type(snapshot_id) is not str
            or len(snapshot_id) != len("laya_snapshot_") + 32
            or not snapshot_id.startswith("laya_snapshot_")
            or any(char not in "0123456789abcdef" for char in snapshot_id[len("laya_snapshot_"):])
        ):
            raise ValueError("candidate snapshot ID is invalid")

        data_dir = self.state_dir / "experiments" / "model-training" / "data"
        current = self.state_dir
        for part in ("experiments", "model-training", "data"):
            current = current / part
            is_junction = getattr(current, "is_junction", None)
            if current.is_symlink() or (callable(is_junction) and is_junction()):
                raise ValueError("candidate export directory cannot contain a symlink or junction")
        resolved_data_dir = data_dir.resolve(strict=False)
        if not resolved_data_dir.is_relative_to(self.state_dir):
            raise ValueError("candidate export directory escaped configured state_dir")

        output = resolved_data_dir / f"laya-{snapshot_id}.train.jsonl"
        is_junction = getattr(output, "is_junction", None)
        if output.is_symlink() or (callable(is_junction) and is_junction()):
            raise ValueError("candidate export cannot be a symlink or junction")
        resolved_output = output.resolve(strict=False)
        if not resolved_output.is_relative_to(resolved_data_dir):
            raise ValueError("candidate export path escaped its data directory")
        if output.exists():
            if not output.is_file():
                raise ValueError("candidate export path is not a regular file")
            output.unlink()

    @staticmethod
    def _repo_scope(root: str) -> str:
        canonical = _canonical_repository_root(root)
        return hashlib.sha256(os.path.normcase(canonical).encode("utf-8")).hexdigest()

    @staticmethod
    def _session_for_task(task: Any) -> str:
        context = getattr(task, "context", None)
        if isinstance(context, Mapping):
            value = context.get("session_id")
        else:
            value = getattr(context, "session_id", None)
        return _identity(value, "task session_id")

    @staticmethod
    def _find_task(task_store: Any, root: str, task_id: str) -> Any:
        task = task_store.get(task_id)
        if task is not None and not task.is_stale and _task_matches_scope(task, root, None):
            return task
        raise ValueError("task_id is outside the authorized repository scope")

    def _require_current_candidate(self, row: Mapping[str, Any], task_store: Any, root: str, scope: str) -> None:
        task_id, session_id = str(row["task_id"]), str(row["session_id"])
        task = self._find_task(task_store, root, task_id)
        if self._session_for_task(task) != session_id:
            raise ValueError("candidate session identity no longer matches its task")
        if not _candidate_hash_matches(row["content_hash"], scope, task_id, session_id, row["candidate_json"]):
            raise ValueError("candidate content changed")

    @staticmethod
    def _candidate_input(value: Any) -> dict[str, Any]:
        candidate_fields = {
            "decision_schema_version", "category", "state", "options", "language",
            "preprocessing", "evidence_ids",
        }
        if type(value) is not dict or set(value) not in (candidate_fields, candidate_fields | {"source_record_ids"}):
            raise ValueError("candidate fields invalid")
        row = value
        schema_version = row["decision_schema_version"]
        if type(schema_version) is not str or not _IDENT.fullmatch(schema_version):
            raise ValueError("decision_schema_version invalid")
        try:
            category = DecisionCategory(row["category"])
        except (TypeError, ValueError) as exc:
            raise ValueError("candidate category invalid") from exc
        state = row["state"]
        context_source = None
        if category is DecisionCategory.CONTEXT_SOURCE:
            expected_state_fields = {"gap_code", "source_codes", "freshness_codes", "coverage_codes"}
            raw_fields = {"raw_task_input", "raw_context_excerpt"}
            metadata_fields = {
                "training_redacted_fields", "training_missing_fields", "training_missing_reason",
            }
            if type(state) is not dict or set(state) - (expected_state_fields | raw_fields | metadata_fields) or not expected_state_fields <= set(state):
                raise ValueError("context_source state fields invalid")
            if any(type(state.get(key)) is not str for key in metadata_fields if key in state):
                raise ValueError("context_source training-content metadata invalid")
            context_input = {
                **{key: value for key, value in state.items() if key in expected_state_fields},
                "evidence_ids": row["evidence_ids"],
                **(
                    {"source_record_ids": row["source_record_ids"]}
                    if "source_record_ids" in row else {}
                ),
                "training_content": {
                    key.removeprefix("raw_"): value
                    for key, value in state.items()
                    if key in raw_fields
                },
            }
            try:
                context_source = ContextSourceEvidence.from_mapping(context_input)
            except ValueError as exc:
                if "evidence ID" in str(exc) or "evidence_ids" in str(exc):
                    raise ValueError("context_source evidence_ids invalid") from exc
                raise ValueError("context_source state codes invalid") from exc
            state = {
                **{key: value for key, value in state.items() if key in expected_state_fields},
                **{f"raw_{key}": value for key, value in context_source.training_content.items()},
                **{
                    key: context_source.model_input()[key]
                    for key in metadata_fields
                },
            }
            if len(_canonical_json(state).encode("utf-8")) > _MAX_CANDIDATE_BYTES - 4096:
                raise ValueError("context_source state is too large")
        elif type(state) is str:
            if not state.strip() or len(state.encode("utf-8")) > _MAX_STATE_BYTES or "\x00" in state:
                raise ValueError("candidate state invalid or too large")
        elif type(state) is dict:
            if not state or len(state) > _MAX_DECISION_CANDIDATE_STATE_FIELDS or any(
                type(key) is not str or not _IDENT.fullmatch(key)
                or type(item) is not str or not item.strip() or "\x00" in item
                for key, item in state.items()
            ):
                raise ValueError("candidate state fields invalid")
            # DecisionInput bounds typed signals and raw training content
            # independently; candidate persistence applies the combined
            # serialized-candidate limit below instead of rejecting useful
            # examples once their merged Laya input exceeds the typed-only cap.
            if len(_canonical_json(state).encode("utf-8")) > _MAX_CANDIDATE_BYTES - 4096:
                raise ValueError("candidate state is too large")
        else:
            raise ValueError("candidate state must be a string or flat string object")
        options = row["options"]
        if (type(options) is not list or not 2 <= len(options) <= 32
                or any(type(item) is not str for item in options)
                or len(set(options)) != len(options)
                or any(item not in _CATEGORY_OPTIONS[category] for item in options)):
            raise ValueError("candidate options invalid for category")
        if context_source is not None:
            allowed_context_options = set(context_source.decision_options) | {"more_evidence"}
            if any(item not in allowed_context_options for item in options):
                raise ValueError("candidate option not present in context_source codes")
        language = row["language"]
        if type(language) is not str or not _LANG.fullmatch(language):
            raise ValueError("candidate language invalid")
        preprocessing = _strict_object(row["preprocessing"], {"name", "version"}, "preprocessing")
        if (
            type(preprocessing["name"]) is not str
            or not _IDENT.fullmatch(preprocessing["name"])
            or type(preprocessing["version"]) is not str
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:+-]{0,127}\Z", preprocessing["version"])
        ):
            raise ValueError("preprocessing identity invalid")
        evidence_ids = row["evidence_ids"]
        source_record_ids = row.get("source_record_ids")
        if category is DecisionCategory.CONTEXT_SOURCE:
            if (
                type(evidence_ids) is not list
                or len(evidence_ids) != len(state["source_codes"])
                or any(type(item) is not str or not is_evidence_id(item) for item in evidence_ids)
            ):
                raise ValueError("context_source evidence_ids invalid")
            if source_record_ids is not None and (
                type(source_record_ids) is not list
                or len(source_record_ids) != len(evidence_ids)
                or any(
                    type(record_id) is not str or not _IDENT.fullmatch(record_id)
                    if source_code == "memory"
                    else record_id is not None
                    for source_code, record_id in zip(state["source_codes"], source_record_ids, strict=False)
                )
            ):
                raise ValueError("context_source source_record_ids invalid")
            if "memory" in state["source_codes"] and source_record_ids is None:
                raise ValueError("context_source memory source_record_ids are required")
        else:
            if source_record_ids is not None:
                raise ValueError("candidate source_record_ids invalid for category")
            if type(evidence_ids) is not list or len(evidence_ids) > 64:
                raise ValueError("candidate evidence_ids invalid")
            evidence_ids = [_identity(item, "evidence_id") for item in evidence_ids]
        if len(set(evidence_ids)) != len(evidence_ids):
            raise ValueError("duplicate evidence_id")
        question = {
            "id": category.value,
            "type": "choice",
            "instructions": _CATEGORY_INSTRUCTIONS[category],
            "criteria": {option: option.replace("_", " ") for option in options},
        }
        candidate = {
            "schema_version": _SCHEMA_VERSION,
            "decision_schema_version": schema_version,
            "category": category.value,
            "state": state,
            "questions": {category.value: question},
            "language": language,
            "preprocessing": preprocessing,
            "checkpoint": {"repository": _CHECKPOINT, "revision": _CHECKPOINT_REVISION},
            "tokenizer": {"sha256": _TOKENIZER_SHA256},
            "serialization": "laya-python-input-v1",
            "evidence_ids": evidence_ids,
            "targets": {},
            "label_status": "pending",
            "label_provenance": {"events": []},
            "model_output": None,
        }
        if source_record_ids is not None:
            candidate["source_record_ids"] = list(source_record_ids)
        if len(_canonical_json(candidate).encode("utf-8")) > _MAX_CANDIDATE_BYTES:
            raise ValueError("candidate exceeds byte limit")
        return candidate

    @staticmethod
    def _validate_context_source_evidence(
        candidate: Mapping[str, Any],
        *,
        evidence_store: Any,
        canonical_root: str,
        memory_store: Any = None,
        task_id: str = "",
        session_id: str = "",
        coordination_id: str | None = None,
    ) -> None:
        evidence_ids = candidate["evidence_ids"]
        if not evidence_ids:
            return
        is_context_source = candidate.get("category") == DecisionCategory.CONTEXT_SOURCE.value
        if not is_context_source and evidence_store is None:
            return
        evidence_error = (
            "context_source evidence is not authorized and current"
            if is_context_source
            else "Laya evidence is not authorized and current"
        )
        get_many = getattr(evidence_store, "get_many", None)
        if not callable(get_many):
            raise ValueError(evidence_error)
        try:
            rows = get_many(evidence_ids, verify=True, root=canonical_root)
        except Exception as exc:
            raise ValueError(evidence_error) from exc
        if type(rows) is not list or len(rows) != len(evidence_ids) or any(
            type(row) is not dict
            or row.get("success") is not True
            or row.get("evidence_id") != evidence_id
            or row.get("root") != canonical_root
            or row.get("stale") is not False
            for row, evidence_id in zip(rows, evidence_ids, strict=True)
        ):
            raise ValueError(evidence_error)
        if not is_context_source:
            return
        source_codes = candidate["state"]["source_codes"]
        source_record_ids = candidate.get("source_record_ids", [None] * len(evidence_ids))
        if type(source_record_ids) is not list or len(source_record_ids) != len(evidence_ids):
            raise ValueError("context_source source_record_ids invalid")
        memory_indices = [index for index, code in enumerate(source_codes) if code == "memory"]
        if memory_indices:
            find_memory = getattr(memory_store, "find", None)
            if not callable(find_memory):
                raise ValueError("context_source memory source provenance is unavailable")
            try:
                from .agent_identity import AgentScope
                from .agent_memory import MemoryStatus

                scoped_queries = []
                if task_id and session_id:
                    scoped_queries.extend([
                        (AgentScope.TASK, {"root": canonical_root, "task_id": task_id}),
                        (
                            AgentScope.SESSION,
                            {"root": canonical_root, "task_id": task_id, "session_id": session_id},
                        ),
                    ])
                if coordination_id:
                    scoped_queries.append((
                        AgentScope.REPOSITORY,
                        {"root": canonical_root, "repository_id": coordination_id},
                    ))
                records = []
                for scope, context_args in scoped_queries:
                    for status in (MemoryStatus.ACTIVE, MemoryStatus.CONFIRMED):
                        records.extend(find_memory(
                            scope=scope,
                            status=status,
                            semantic=False,
                            limit=20,
                            **context_args,
                        ))
            except Exception as exc:
                raise ValueError("context_source memory source provenance is unavailable") from exc
            if type(records) is not list:
                raise ValueError("context_source memory source provenance is unavailable")
            records_by_id = {
                getattr(record, "record_id", None): record
                for record in records
                if type(getattr(record, "record_id", None)) is str
                and getattr(getattr(record, "scope", None), "value", None)
                in {"repository", "task", "session"}
            }
            for index in memory_indices:
                record_id = source_record_ids[index]
                record = records_by_id.get(record_id) if type(record_id) is str else None
                linked_evidence_ids = getattr(record, "evidence_ids", ()) if record is not None else ()
                if (
                    record is None
                    or type(linked_evidence_ids) not in (list, tuple)
                    or any(type(linked_id) is not str for linked_id in linked_evidence_ids)
                    or evidence_ids[index] not in linked_evidence_ids
                ):
                    raise ValueError("context_source memory source provenance does not match scoped memory")
        elif any(record_id is not None for record_id in source_record_ids):
            raise ValueError("context_source source_record_ids invalid")

        non_memory_indices = [index for index, code in enumerate(source_codes) if code != "memory"]
        if non_memory_indices:
            validate_provenance = getattr(evidence_store, "validate_source_provenance", None)
            if not callable(validate_provenance):
                raise ValueError("context_source evidence source provenance is unavailable")
            try:
                provenance_valid = validate_provenance(
                    [evidence_ids[index] for index in non_memory_indices],
                    [source_codes[index] for index in non_memory_indices],
                    root=canonical_root,
                )
            except Exception as exc:
                raise ValueError("context_source evidence source provenance is unavailable") from exc
            if provenance_valid is not True:
                raise ValueError("context_source source codes do not match recorded provenance")

    def _revalidate_context_source_candidate(
        self,
        candidate: Mapping[str, Any],
        *,
        task_store: Any,
        canonical_root: str,
        evidence_store: Any,
        task_id: str,
        session_id: str,
    ) -> None:
        task = self._find_task(task_store, canonical_root, task_id)
        if self._session_for_task(task) != session_id:
            raise ValueError("candidate session identity no longer matches its task")
        if candidate.get("evidence_ids") and evidence_store is None:
            raise ValueError("Laya evidence is not authorized and current")
        candidate_state = candidate.get("state")
        source_codes = (
            candidate_state.get("source_codes", [])
            if isinstance(candidate_state, Mapping)
            else []
        )
        memory_store = None
        if "memory" in source_codes:
            from .agent_memory import MemoryStore

            memory_store = MemoryStore(task_store.state_store)
        task_context = getattr(task, "context", None)
        coordination_id = (
            task_context.get("repository_id")
            if isinstance(task_context, Mapping)
            else getattr(task_context, "repository_id", None)
        )
        self._validate_context_source_evidence(
            candidate,
            evidence_store=evidence_store,
            canonical_root=canonical_root,
            memory_store=memory_store,
            task_id=task_id,
            session_id=session_id,
            coordination_id=coordination_id if type(coordination_id) is str else None,
        )

    def handle(
        self,
        operation: Any,
        *,
        root: str,
        task_store: Any,
        evidence_store: Any = None,
        _runtime_capture_token: object | None = None,
        local_operator: bool = False,
    ) -> dict[str, Any]:
        if type(operation) is not dict or type(operation.get("action")) is not str:
            raise ValueError("laya_operation must be an object with an action")
        action = operation["action"]
        if operation.get("_runtime_capture_token") is _RUNTIME_CAPTURE_TOKEN:
            if _runtime_capture_token is None:
                _runtime_capture_token = _RUNTIME_CAPTURE_TOKEN
            operation = {key: value for key, value in operation.items() if key != "_runtime_capture_token"}
        canonical_root = _canonical_repository_root(root)
        scope = self._repo_scope(canonical_root)
        if action == "capture":
            if _runtime_capture_token is not _RUNTIME_CAPTURE_TOKEN:
                raise ValueError("candidate capture is available only from an actual Laya runtime callback")
            op = _strict_object(
                operation,
                {"action", "task_id", "session_id", "candidate"},
                "capture",
            )
            task_id = _identity(op["task_id"], "task_id")
            task = self._find_task(task_store, canonical_root, task_id)
            session_id = _identity(op["session_id"], "session_id")
            if self._session_for_task(task) != session_id:
                raise ValueError("session_id does not match the scoped task")
            candidate = self._candidate_input(op["candidate"])
            memory_store = None
            coordination_id = None
            task_context = getattr(task, "context", None)
            if isinstance(task_context, Mapping):
                coordination_id = task_context.get("repository_id")
            else:
                coordination_id = getattr(task_context, "repository_id", None)
            candidate_state = candidate.get("state")
            if isinstance(candidate_state, Mapping) and "memory" in candidate_state.get("source_codes", ()):
                from .agent_memory import MemoryStore

                memory_store = MemoryStore(task_store.state_store)
            self._validate_context_source_evidence(
                candidate,
                evidence_store=evidence_store,
                canonical_root=canonical_root,
                memory_store=memory_store,
                task_id=task_id,
                session_id=session_id,
                coordination_id=coordination_id if type(coordination_id) is str else None,
            )
            candidate_json = _canonical_json(candidate)
            content_hash = _candidate_content_hash(scope, task_id, session_id, candidate_json)
            group_id = "grp_" + hashlib.sha256(f"{scope}\0{task_id}\0{session_id}".encode()).hexdigest()[:32]
            now = time.time()
            with self._lock, closing(self._connect(task_store)) as con:
                with write_transaction(con, max_duration_seconds=5.0, rollback_label="Laya candidate capture"):
                    existing = con.execute(
                        "SELECT candidate_id,status FROM laya_candidates "
                        "WHERE repository_scope=? AND task_id=? AND session_id=? AND content_hash=?",
                        (scope, task_id, session_id, content_hash),
                    ).fetchone()
                    candidate_id = str(existing["candidate_id"]) if existing else "laya_" + uuid.uuid4().hex
                    if existing:
                        self._event(
                            con, candidate_id, scope, task_id, "duplicate_capture",
                            {"schema_version": _SCHEMA_VERSION, "data_class": "local_scoped"}, now,
                        )
                        return {"success": True, "duplicate": True, "candidate_id": candidate_id, "status": existing["status"]}
                    con.execute(
                        "INSERT INTO laya_candidates VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (candidate_id, scope, task_id, session_id, group_id, content_hash,
                         "pending", candidate_json, now, now),
                    )
                    self._event(
                        con, candidate_id, scope, task_id, "captured",
                        {"schema_version": _SCHEMA_VERSION, "data_class": "local_scoped"}, now,
                    )
                    self._event(con, candidate_id, scope, task_id, "pending", {"label_status": "pending"}, now)
            return {"success": True, "duplicate": False, "candidate_id": candidate_id, "status": "pending"}
        if action == "capture_batch":
            raise ValueError("capture_batch is unavailable; only actual per-decision runtime callbacks may capture")
        if action == "get":
            op = _strict_object(operation, {"action", "candidate_id"}, "get")
            candidate_id = _identity(op["candidate_id"], "candidate_id")
            with closing(self._connect(task_store)) as con:
                row = con.execute(
                    "SELECT candidate_id,task_id,candidate_json,created_at,updated_at "
                    "FROM laya_candidates WHERE repository_scope=? AND candidate_id=?",
                    (scope, candidate_id),
                ).fetchone()
            if row is None:
                raise ValueError("candidate not found in authorized repository scope")
            self._find_task(task_store, canonical_root, row["task_id"])
            candidate = json.loads(row["candidate_json"])
            if type(candidate) is not dict:
                raise ValueError("stored candidate is invalid")
            # Reviewers need bounded source context, but must not see Laya's
            # answer or earlier human or model review results.
            for field in ("model_output", "targets", "label_status", "label_provenance", "model_reviews"):
                candidate.pop(field, None)
            return {
                "success": True,
                "candidate_id": str(row["candidate_id"]),
                "task_id": str(row["task_id"]),
                "created_at": float(row["created_at"]),
                "updated_at": float(row["updated_at"]),
                "candidate": candidate,
            }
        if action == "model_review_history":
            op = _strict_object(operation, {"action", "candidate_id"}, action)
            candidate_id = _identity(op["candidate_id"], "candidate_id")
            with self._lock, closing(self._connect(task_store)) as con:
                row = con.execute(
                    "SELECT task_id,status,candidate_json FROM laya_candidates WHERE repository_scope=? AND candidate_id=?",
                    (scope, candidate_id),
                ).fetchone()
            if row is None:
                raise ValueError("candidate not found in authorized repository scope")
            self._find_task(task_store, canonical_root, row["task_id"])
            candidate = json.loads(row["candidate_json"])
            if not _human_label_locked(candidate, row["status"]):
                return {"success": True, "candidate_id": candidate_id, "model_reviews": [], "blinded": True}
            model_reviews = candidate.get("model_reviews", [])
            if type(model_reviews) is not list:
                raise ValueError("stored model review history is invalid")
            return {"success": True, "candidate_id": candidate_id, "model_reviews": model_reviews}
        if action == "runtime_output_history":
            allowed = {"action", "candidate_id", "after_event_id", "limit"}
            if type(operation) is not dict or set(operation) - allowed or not {"action", "candidate_id"} <= set(operation):
                raise ValueError("runtime_output_history fields invalid")
            op = operation
            candidate_id = _identity(op["candidate_id"], "candidate_id")
            after_event_id = op.get("after_event_id")
            if after_event_id is not None:
                after_event_id = _identity(after_event_id, "after_event_id")
            limit = op.get("limit", 5)
            if type(limit) is not int or not 1 <= limit <= _MAX_RUNTIME_OUTPUT_HISTORY_PAGE_SIZE:
                raise ValueError("runtime output history limit invalid")
            with self._lock, closing(self._connect(task_store)) as con:
                candidate_row = con.execute(
                    "SELECT task_id,session_id,content_hash,status,candidate_json FROM laya_candidates "
                    "WHERE repository_scope=? AND candidate_id=?",
                    (scope, candidate_id),
                ).fetchone()
                if candidate_row is None:
                    raise ValueError("candidate not found in authorized repository scope")
                task = self._find_task(task_store, canonical_root, candidate_row["task_id"])
                if self._session_for_task(task) != candidate_row["session_id"]:
                    raise ValueError("candidate session identity no longer matches its task")
                if not _candidate_hash_matches(
                    candidate_row["content_hash"], scope, str(candidate_row["task_id"]),
                    str(candidate_row["session_id"]), candidate_row["candidate_json"],
                ):
                    raise ValueError("candidate content hash mismatch")
                candidate = json.loads(candidate_row["candidate_json"])
                blinded = not _human_label_locked(candidate, candidate_row["status"])
                cursor = None
                if after_event_id is not None:
                    cursor = con.execute(
                        "SELECT event_id,created_at FROM laya_candidate_events "
                        "WHERE repository_scope=? AND candidate_id=? AND task_id=? "
                        "AND action IN ('runtime_output','completion_outcome') AND event_id=?",
                        (scope, candidate_id, candidate_row["task_id"], after_event_id),
                    ).fetchone()
                    if cursor is None:
                        raise ValueError("runtime history cursor is outside the authorized candidate scope")
                query = (
                    "SELECT event_id,action,metadata_json,created_at FROM laya_candidate_events "
                    "WHERE repository_scope=? AND candidate_id=? AND task_id=? "
                    "AND action IN ('runtime_output','completion_outcome')"
                )
                params: tuple[Any, ...] = (scope, candidate_id, candidate_row["task_id"])
                if cursor is not None:
                    query += " AND (created_at>? OR (created_at=? AND event_id>?))"
                    params += (cursor["created_at"], cursor["created_at"], cursor["event_id"])
                query += " ORDER BY created_at,event_id LIMIT ?"
                rows = con.execute(query, (*params, limit + 1)).fetchall()
            has_more = len(rows) > limit
            events = []
            for row in rows[:limit]:
                event_id = _identity(row["event_id"], "event_id")
                if type(row["created_at"]) not in (int, float) or not math.isfinite(row["created_at"]):
                    raise ValueError("runtime history timestamp is invalid")
                raw_metadata = row["metadata_json"]
                if not isinstance(raw_metadata, str) or len(raw_metadata.encode("utf-8")) > 16 * 1024:
                    raise ValueError("runtime output history event is too large")
                try:
                    metadata = json.loads(raw_metadata)
                except (json.JSONDecodeError, UnicodeError) as exc:
                    raise ValueError("runtime output history event is invalid") from exc
                if type(metadata) is not dict:
                    raise ValueError("runtime output history event is invalid")
                if blinded and row["action"] == "runtime_output":
                    metadata = {"redacted": True, "reason": "human_label_required"}
                events.append({
                    "event_id": event_id,
                    "event_type": str(row["action"]),
                    "created_at": float(row["created_at"]),
                    "metadata": metadata,
                })
            return {
                "success": True,
                "candidate_id": candidate_id,
                "events": events,
                "has_more": has_more,
                "next_event_id": events[-1]["event_id"] if has_more and events else None,
            }
        if action == "list":
            allowed = {"action", "task_id", "status", "limit", "after_candidate_id"}
            if set(operation) - allowed or "action" not in operation:
                raise ValueError("list fields invalid")
            task_id = operation.get("task_id")
            if task_id is not None:
                task_id = _identity(task_id, "task_id")
                self._find_task(task_store, canonical_root, task_id)
            status = operation.get("status")
            if status is not None and (type(status) is not str or status not in _STATES):
                raise ValueError("candidate status invalid")
            limit = operation.get("limit", _MAX_CANDIDATE_LIST_PAGE_SIZE)
            if type(limit) is not int or not 1 <= limit <= _MAX_CANDIDATE_LIST_PAGE_SIZE:
                raise ValueError("list limit invalid")
            after_candidate_id = operation.get("after_candidate_id")
            if after_candidate_id is not None:
                after_candidate_id = _identity(after_candidate_id, "after_candidate_id")
            filters = " FROM laya_candidates WHERE repository_scope=?"
            args: list[Any] = [scope]
            if task_id is not None:
                filters += " AND task_id=?"
                args.append(task_id)
            if status is not None:
                filters += " AND status=?"
                args.append(status)
            with closing(self._connect(task_store)) as con:
                # Read total and page from one snapshot. The cursor only narrows the page.
                con.execute("BEGIN")
                total_count = con.execute("SELECT COUNT(*)" + filters, args).fetchone()[0]
                query = "SELECT candidate_id,task_id,session_id,group_id,status,created_at,updated_at" + filters
                if after_candidate_id is not None:
                    # A review may have changed the cursor row's status between requests.
                    cursor_query = (
                        "SELECT created_at FROM laya_candidates "
                        "WHERE repository_scope=? AND candidate_id=?"
                    )
                    cursor_args: list[Any] = [scope, after_candidate_id]
                    if task_id is not None:
                        cursor_query += " AND task_id=?"; cursor_args.append(task_id)
                    cursor = con.execute(cursor_query, cursor_args).fetchone()
                    if cursor is None:
                        raise ValueError("candidate cursor is outside the authorized repository scope")
                    query += " AND (created_at>? OR (created_at=? AND candidate_id>?))"
                    args.extend((cursor["created_at"], cursor["created_at"], after_candidate_id))
                query += " ORDER BY created_at,candidate_id LIMIT ?"
                rows = con.execute(query, [*args, limit + 1]).fetchall()
            has_more = len(rows) > limit
            page = rows[:limit]
            return {
                "success": True,
                "count": len(page),
                "total_count": total_count,
                "candidates": [dict(row) for row in page],
                "has_more": has_more,
                "next_candidate_id": page[-1]["candidate_id"] if has_more and page else None,
            }
        if action == "review_challenge":
            raise ValueError("SSH reviewer challenges are retired; Laya review is local-only")
        if action == "verify":
            raise ValueError("reviewer verification is retired; use local operator label")
        if action == "annotate_language":
            if local_operator is not True:
                raise PermissionError("Laya language annotation requires the local operator")
            return self._annotate_language(operation, scope=scope, root=canonical_root, task_store=task_store)
        if action in {"model_review", "label", "reject", "delete"}:
            return self._transition(operation, action=action, scope=scope, root=canonical_root, task_store=task_store)
        if action == "declare_evaluation_policy":
            op = _strict_object(operation, {"action", "evaluation_policy"}, action)
            policy = validate_evaluation_policy(op["evaluation_policy"])
            with self._lock, closing(self._connect(task_store)) as con:
                with write_transaction(con, max_duration_seconds=5.0, rollback_label="Laya policy declaration"):
                    created_at = time.time()
                    policy_id = self._evaluation_policy_id(scope, policy, created_at)
                    con.execute("INSERT INTO laya_evaluation_policies VALUES(?,?,?,?)",
                                (policy_id, scope, _canonical_json(policy), created_at))
                    con.execute("INSERT INTO laya_evaluation_order(kind,reference) VALUES('policy',?)", (policy_id,))
            return {"success": True, "evaluation_policy_id": policy_id, "created_at": created_at}
        if action == "prepare_splits":
            return self._prepare_splits(operation, scope=scope, task_store=task_store)
        if action == "evaluate_snapshot":
            return self._evaluate_snapshot(
                operation,
                scope=scope,
                root=canonical_root,
                task_store=task_store,
                evidence_store=evidence_store,
            )
        if action == "export":
            op = _strict_object(operation, {"action", "snapshot_id"}, "export")
            snapshot_id = _identity(op["snapshot_id"], "snapshot_id")
            out_dir = (self.state_dir / "experiments" / "model-training" / "data").resolve()
            if not out_dir.is_relative_to(self.state_dir):
                raise ValueError("candidate export path escaped configured state_dir")
            out_file = out_dir / f"laya-{snapshot_id}.train.jsonl"
            with self._lock, closing(self._connect(task_store)) as con:
                con.execute("BEGIN")
                self._validated_snapshot(con, scope, snapshot_id)
                snapshot = con.execute(
                    "SELECT status,manifest_json FROM laya_dataset_snapshots WHERE snapshot_id=? AND repository_scope=?",
                    (snapshot_id, scope),
                ).fetchone()
                if snapshot is None:
                    raise ValueError("snapshot_id is outside the authorized repository scope")
                if snapshot["status"] == "invalidated":
                    raise ValueError("dataset snapshot is invalidated")
                assignments = con.execute(
                    "SELECT a.candidate_id,a.group_id,a.content_hash,c.candidate_json,c.status,c.task_id,c.session_id,"
                    "c.content_hash AS current_hash "
                    "FROM laya_dataset_assignments a JOIN laya_candidates c ON c.candidate_id=a.candidate_id "
                    "WHERE a.snapshot_id=? AND a.split_name='train' AND c.repository_scope=? "
                    "ORDER BY c.created_at,c.candidate_id LIMIT ?",
                    (snapshot_id, scope, _MAX_CANDIDATES_PER_EXPORT + 1),
                ).fetchall()
                if any(row["status"] not in {"verified", "exported"} for row in assignments):
                    raise ValueError("dataset snapshot contains a candidate no longer verified")
                if any(hashlib.sha256(row["candidate_json"].encode("utf-8")).hexdigest() != row["content_hash"] for row in assignments):
                    raise ValueError("dataset snapshot candidate content changed")
                if any(not _candidate_hash_matches(row["current_hash"], scope, str(row["task_id"]),
                                                   str(row["session_id"]), row["candidate_json"]) for row in assignments):
                    raise ValueError("dataset snapshot candidate scope changed")
                rows = []
                for row in assignments:
                    candidate = json.loads(row["candidate_json"])
                    task = self._find_task(task_store, canonical_root, str(row["task_id"]))
                    if self._session_for_task(task) != row["session_id"]:
                        raise ValueError("candidate session identity no longer matches its task")
                    if candidate.get("evidence_ids"):
                        self._revalidate_context_source_candidate(
                            candidate,
                            task_store=task_store,
                            canonical_root=canonical_root,
                            evidence_store=evidence_store,
                            task_id=str(row["task_id"]),
                            session_id=str(row["session_id"]),
                        )
                    label_provenance = _require_bound_label(
                        con, scope, str(row["task_id"]), str(row["candidate_id"]), candidate
                    )
                    question_id = candidate["category"]
                    target = candidate.get("targets", {}).get(question_id)
                    if not isinstance(target, str) or target not in candidate["questions"][question_id]["criteria"]:
                        raise ValueError("verified candidate has no valid Laya training target")
                    state_value = candidate.get("state")
                    if isinstance(state_value, str):
                        training_state = state_value
                    elif isinstance(state_value, Mapping):
                        training_state = _canonical_json(state_value)
                    else:
                        raise ValueError("verified candidate state must be text or an object")
                    rows.append({
                        "id": str(row["candidate_id"]),
                        "group_id": str(row["group_id"]),
                        "source_sha256": str(row["content_hash"]),
                        "state": training_state,
                        "questions": candidate["questions"],
                        "expected": {question_id: target},
                        "provenance": {
                            "source": "laya_candidate_store",
                            "data_class": "local_scoped",
                            "candidate_id": str(row["candidate_id"]),
                            "candidate_sha256": str(row["content_hash"]),
                            "repository_scope_sha256": scope,
                            "task_id": str(row["task_id"]),
                            "session_id": str(row["session_id"]),
                            "evidence_ids": list(candidate["evidence_ids"]),
                            **(
                                {"source_record_ids": list(candidate["source_record_ids"])}
                                if "source_record_ids" in candidate else {}
                            ),
                            "label_provenance": label_provenance,
                        },
                    })
                if len(rows) > _MAX_CANDIDATES_PER_EXPORT:
                    raise ValueError("candidate export exceeds row limit")
                payload = "".join(_canonical_json(row) + "\n" for row in rows)
                if len(payload.encode("utf-8")) > 16 * 1024 * 1024:
                    raise ValueError("candidate export exceeds byte limit")
                if not rows:
                    raise ValueError("dataset snapshot has no train candidates to export")
                # End the read snapshot before touching the filesystem. SQLite stays
                # open for the later short status transition, but no lock spans I/O.
                con.commit()
                out_file.parent.mkdir(parents=True, exist_ok=True)
                out_file = out_file.resolve(strict=False)
                if not out_file.is_relative_to(self.state_dir):
                    raise ValueError("candidate export path escaped configured state_dir")
                fd, tmp_name = tempfile.mkstemp(prefix=".laya-export-", dir=out_file.parent)
                try:
                    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                        stream.write(payload); stream.flush(); os.fsync(stream.fileno())
                    os.replace(tmp_name, out_file)
                except BaseException:
                    try: os.unlink(tmp_name)
                    except OSError: pass
                    raise
                try:
                    now = time.time()
                    # Task sessions, evidence and scoped memory can change while
                    # the export file is being written. Recheck external bindings
                    # before committing the snapshot as exported.
                    for row in assignments:
                        task = self._find_task(task_store, canonical_root, str(row["task_id"]))
                        if self._session_for_task(task) != row["session_id"]:
                            raise ValueError("candidate session identity changed during export")
                        candidate = json.loads(row["candidate_json"])
                        if candidate.get("evidence_ids"):
                            self._revalidate_context_source_candidate(
                                candidate,
                                task_store=task_store,
                                canonical_root=canonical_root,
                                evidence_store=evidence_store,
                                task_id=str(row["task_id"]),
                                session_id=str(row["session_id"]),
                            )
                    with write_transaction(con, max_duration_seconds=5.0, rollback_label="Laya candidate export"):
                        self._validated_snapshot(con, scope, snapshot_id)
                        current_snapshot = con.execute(
                            "SELECT status FROM laya_dataset_snapshots WHERE snapshot_id=? AND repository_scope=?",
                            (snapshot_id, scope),
                        ).fetchone()
                        if current_snapshot is None or current_snapshot["status"] == "invalidated":
                            raise ValueError("dataset snapshot changed during export")
                        current_assignments = con.execute(
                            "SELECT a.candidate_id,a.content_hash,c.status,c.task_id,c.session_id,"
                            "c.candidate_json,c.content_hash AS current_hash "
                            "FROM laya_dataset_assignments a JOIN laya_candidates c ON c.candidate_id=a.candidate_id "
                            "WHERE a.snapshot_id=? AND a.split_name='train' AND c.repository_scope=? "
                            "ORDER BY c.created_at,c.candidate_id",
                            (snapshot_id, scope),
                        ).fetchall()
                        if len(current_assignments) != len(assignments) or any(
                            current["candidate_id"] != original["candidate_id"]
                            or current["content_hash"] != original["content_hash"]
                            or current["status"] not in {"verified", "exported"}
                            for current, original in zip(current_assignments, assignments)
                        ):
                            raise ValueError("train candidate changed during export")
                        for row in current_assignments:
                            encoded = str(row["candidate_json"])
                            if (hashlib.sha256(encoded.encode("utf-8")).hexdigest() != row["content_hash"]
                                    or not _candidate_hash_matches(row["current_hash"], scope, str(row["task_id"]),
                                                                   str(row["session_id"]), encoded)):
                                raise ValueError("train candidate changed during export")
                            _require_bound_label(con, scope, str(row["task_id"]), str(row["candidate_id"]),
                                                 json.loads(encoded))
                            changed = con.execute(
                                "UPDATE laya_candidates SET status='exported',updated_at=? "
                                "WHERE candidate_id=? AND status IN ('verified','exported')",
                                (now, row["candidate_id"]),
                            ).rowcount
                            if changed != 1:
                                raise ValueError("train candidate changed during export")
                            self._event(con, row["candidate_id"], scope, row["task_id"], "exported", {"format": "jsonl", "snapshot_id": snapshot_id}, now)
                        con.execute(
                            "UPDATE laya_dataset_snapshots SET status='exported' "
                            "WHERE snapshot_id=? AND repository_scope=?",
                            (snapshot_id, scope),
                        )
                except BaseException as export_error:
                    try:
                        self._purge_snapshot_export(snapshot_id)
                    except Exception as cleanup_error:
                        export_error.add_note(
                            f"Laya export cleanup pending: {type(cleanup_error).__name__}: {cleanup_error}"
                        )
                        raise export_error from cleanup_error
                    raise
            return {"success": True, "count": len(rows), "output_path": str(out_file), "format": "jsonl", "dataset_kind": "laya_candidates", "split": "train", "snapshot_id": snapshot_id}
        raise ValueError("unsupported laya_operation action")

    def capture_runtime_outcome(
        self,
        request: DecisionRequest,
        evidence: ContextSourceEvidence | DecisionInput,
        outcome: Any,
        *,
        root: str,
        task_store: Any,
        evidence_store: Any,
        baseline: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Persist a real runtime result through the normal scoped candidate lifecycle."""
        if not isinstance(request, DecisionRequest):
            raise ValueError("validated Laya request is required")
        if request.category is DecisionCategory.CONTEXT_SOURCE:
            if not isinstance(evidence, ContextSourceEvidence):
                raise ValueError("validated context-source evidence is required")
        elif not isinstance(evidence, DecisionInput):
            raise ValueError("validated typed decision input is required")
        decision = getattr(outcome, "decision", None)
        runtime = getattr(outcome, "runtime", None)
        if not isinstance(decision, DecisionResult) or decision.request != request or runtime is None:
            raise ValueError("only an executed Laya runtime outcome can be captured")
        if request.task_id is None or request.session_id is None:
            raise ValueError("runtime capture requires server-bound task and session identity")
        if isinstance(evidence, ContextSourceEvidence) and (
            request.evidence_ids != evidence.evidence_ids or request.options != evidence.decision_options
        ):
            raise ValueError("runtime request does not match its validated evidence")
        if baseline is None:
            baseline_record = {"status": "not_available"}
        else:
            baseline = _strict_object(baseline, {"method", "suggestion", "evidence_id"}, "baseline")
            suggestion = _identity(baseline["suggestion"], "baseline suggestion")
            evidence_id = _identity(baseline["evidence_id"], "baseline evidence_id")
            if evidence_id not in request.evidence_ids:
                raise ValueError("deterministic baseline must match a request evidence ID")
            if isinstance(evidence, ContextSourceEvidence):
                if (
                    suggestion not in request.options
                    or baseline["method"] != "retrieval_rank_order"
                    or suggestion not in evidence.source_codes
                    or evidence_id != evidence.evidence_ids[evidence.source_codes.index(suggestion)]
                ):
                    raise ValueError("deterministic baseline does not match validated context-source evidence")
            else:
                if baseline["method"] != _RUNTIME_BASELINE_METHODS.get(request.category):
                    raise ValueError("deterministic baseline method is not registered for this Laya category")
                if request.category is DecisionCategory.COMPLETION_GAP and suggestion not in {"ready", "not_ready"}:
                    raise ValueError("completion-gap baseline suggestion must be ready or not_ready")
                if (
                    request.category is not DecisionCategory.COMPLETION_GAP
                    and suggestion not in request.options
                ):
                    raise ValueError("baseline suggestion is not allowed for this category")
            baseline_record = {
                "status": "recorded",
                "method": baseline["method"],
                "suggestion": suggestion,
                "evidence_id": evidence_id,
            }
        canonical_root = _canonical_repository_root(root)
        task_id = _identity(request.task_id, "task_id")
        session_id = _identity(request.session_id, "session_id")
        task = self._find_task(task_store, canonical_root, task_id)
        if self._session_for_task(task) != session_id:
            raise ValueError("runtime session identity does not match its scoped task")
        if isinstance(evidence, ContextSourceEvidence):
            evidence_mapping = evidence.model_input()
            state = {key: value for key, value in evidence_mapping.items() if key != "evidence_ids"}
        else:
            state = evidence.model_state()
        runtime_version = str(getattr(runtime, "runtime_version", ""))
        candidate = {
            "decision_schema_version": "laya-decision-v1",
            "category": request.category.value,
            "state": state,
            "options": list(request.options),
            "language": "und",
            "preprocessing": {"name": "laya-runtime", "version": runtime_version},
            "evidence_ids": list(request.evidence_ids),
        }
        if isinstance(evidence, ContextSourceEvidence) and "memory" in evidence.source_codes:
            candidate["source_record_ids"] = list(evidence.source_record_ids)
        captured = self.handle(
            {
                "action": "capture", "task_id": task_id, "session_id": session_id,
                "candidate": candidate,
            },
            root=canonical_root,
            task_store=task_store,
            evidence_store=evidence_store,
            _runtime_capture_token=_RUNTIME_CAPTURE_TOKEN,
        )
        candidate_id = _identity(captured.get("candidate_id"), "candidate_id")
        runtime_record = {
            "decision_id": request.decision_id,
            "success": decision.success,
            "status": decision.status.value,
            "suggestion": decision.suggestion,
            "reason_codes": list(decision.reason_codes),
            "baseline": baseline_record,
            "downstream_outcome": {
                "status": "not_observed",
                "reason": "advisory_not_applied",
            },
            "runtime": {
                "model_id": runtime.model_id,
                "revision": runtime.revision,
                "model_digest": getattr(runtime, "model_digest", None),
                "tokenizer_digest": getattr(runtime, "tokenizer_digest", None),
                "provider": runtime.provider,
                "runtime_version": runtime.runtime_version,
                "device": runtime.device,
                "device_class": runtime.device_class,
                "device_name": runtime.device_name,
                "parameter_device": runtime.parameter_device,
                "execution_verification": runtime.execution_verification,
                "execution_receipt": getattr(runtime, "execution_receipt", None),
                "quality_status": runtime.quality_status,
                "latency_ms": runtime.latency_ms,
                "adapter_queue_wait_ms": getattr(runtime, "adapter_queue_wait_ms", None),
                "inference_latency_ms": getattr(runtime, "inference_latency_ms", None),
                "input_tokens": runtime.input_tokens,
                "output_tokens": runtime.output_tokens,
                "fallback_reason": runtime.fallback_reason,
            },
        }
        if runtime_record["runtime"]["execution_verification"] == "VERIFIED":
            from .laya_runtime import LayaRuntimeAdapter, LayaRuntimeMetadata, _ManagedNpuReceipt, _dispatch_digest
            dispatched_state, dispatched_questions = LayaRuntimeAdapter._decision_input(request, evidence)
            if (type(runtime) is not LayaRuntimeMetadata
                    or type(getattr(runtime, "execution_receipt", None)) is not _ManagedNpuReceipt
                    or any(runtime.execution_receipt.get(field) != getattr(request, field)
                           for field in ("repository_id", "task_id", "session_id"))
                    or runtime.execution_receipt.get("evidence_ids") != list(request.evidence_ids)
                    or not _valid_execution_receipt(runtime_record["runtime"], request.decision_id,
                                            request.category.value, decision.suggestion,
                                            _dispatch_digest([dispatched_state, dispatched_questions]))):
                runtime_record["runtime"]["execution_verification"] = "NOT_VERIFIED"
                runtime_record["runtime"]["execution_receipt"] = None
        _canonical_json(runtime_record)
        scope = self._repo_scope(canonical_root)
        now = time.time()
        with self._lock, closing(self._connect(task_store)) as con:
            with write_transaction(con, max_duration_seconds=5.0, rollback_label="Laya runtime outcome"):
                row = con.execute(
                    "SELECT task_id,session_id,content_hash,candidate_json FROM laya_candidates "
                    "WHERE candidate_id=? AND repository_scope=?",
                    (candidate_id, scope),
                ).fetchone()
                if row is None or row["task_id"] != task_id or row["session_id"] != session_id:
                    raise ValueError("captured runtime candidate escaped its repository/task/session scope")
                if not _candidate_hash_matches(
                    row["content_hash"], scope, task_id, session_id, row["candidate_json"]
                ):
                    raise ValueError("captured runtime candidate content changed")
                self._event(con, candidate_id, scope, task_id, "runtime_output", runtime_record, now)
        return {**captured, "runtime_output_recorded": True}

    def record_completion_outcome(self, operation: Any, *, root: str, task_store: Any) -> dict[str, Any]:
        """Attach a typed Agent OS completion-gate outcome to existing scoped candidates."""
        if type(operation) is not dict or set(operation) != {"task_id", "session_id", "outcome"}:
            raise ValueError("completion outcome fields are invalid")
        canonical_root = _canonical_repository_root(root)
        task_id = _identity(operation["task_id"], "task_id")
        session_id = _identity(operation["session_id"], "session_id")
        task = self._find_task(task_store, canonical_root, task_id)
        if self._session_for_task(task) != session_id:
            raise ValueError("completion outcome session identity does not match its scoped task")

        raw_outcome = operation["outcome"]
        fields = {"status", "reason_code", "duration_ms", "repository_revision", "mutation_generation"}
        if type(raw_outcome) is not dict or set(raw_outcome) != fields:
            raise ValueError("completion outcome metadata fields are invalid")
        status_reason = {
            "passed": "completion_gate_passed",
            "rejected": "completion_gate_rejected",
            "waived": "operator_waiver",
        }
        status = raw_outcome["status"]
        if not isinstance(status, str) or status not in status_reason:
            raise ValueError("completion outcome status is invalid")
        if raw_outcome["reason_code"] != status_reason[status]:
            raise ValueError("completion outcome reason does not match status")
        duration_ms = raw_outcome["duration_ms"]
        if type(duration_ms) not in (int, float) or not math.isfinite(duration_ms) or duration_ms < 0:
            raise ValueError("completion outcome duration is invalid")
        repository_revision = raw_outcome["repository_revision"]
        if not isinstance(repository_revision, str) or len(repository_revision) > 128:
            raise ValueError("completion outcome repository revision is invalid")
        mutation_generation = raw_outcome["mutation_generation"]
        if type(mutation_generation) is not int or mutation_generation < 0:
            raise ValueError("completion outcome mutation generation is invalid")
        outcome = {
            "status": status,
            "reason_code": status_reason[status],
            "duration_ms": float(duration_ms),
            "repository_revision": repository_revision,
            "mutation_generation": mutation_generation,
        }
        _canonical_json(outcome)

        scope = self._repo_scope(canonical_root)
        now = time.time()
        with self._lock, closing(self._connect(task_store)) as con:
            with write_transaction(con, max_duration_seconds=5.0, rollback_label="Laya completion outcome"):
                rows = con.execute(
                    "SELECT candidate_id,content_hash,candidate_json FROM laya_candidates "
                    "WHERE repository_scope=? AND task_id=? AND session_id=? ORDER BY created_at,candidate_id",
                    (scope, task_id, session_id),
                ).fetchall()
                for row in rows:
                    candidate_json = row["candidate_json"]
                    if not _candidate_hash_matches(
                        row["content_hash"], scope, task_id, session_id, candidate_json
                    ):
                        raise ValueError("completion candidate content hash mismatch")
                    self._event(con, row["candidate_id"], scope, task_id, "completion_outcome", outcome, now)
        return {"success": True, "candidate_count": len(rows), "event_count": len(rows)}

    def export_train_payload(
        self,
        operation: Any,
        *,
        root: str,
        task_store: Any,
        evidence_store: Any = None,
    ) -> bytes:
        """Build an explicit, scope-checked upstream training JSONL payload in memory."""
        op = _strict_object(operation, {"snapshot_id"}, "candidate ZIP export")
        canonical_root = _canonical_repository_root(root)
        scope = self._repo_scope(canonical_root)
        snapshot_id = _identity(op["snapshot_id"], "snapshot_id")
        with self._lock, closing(self._connect(task_store)) as con:
            con.execute("BEGIN")
            self._validated_snapshot(con, scope, snapshot_id)
            snapshot = con.execute(
                "SELECT status FROM laya_dataset_snapshots WHERE snapshot_id=? AND repository_scope=?",
                (snapshot_id, scope),
            ).fetchone()
            if snapshot is None:
                raise ValueError("snapshot_id is outside the authorized repository scope")
            if snapshot["status"] == "invalidated":
                raise ValueError("dataset snapshot is invalidated")
            assignments = con.execute(
                    "SELECT a.candidate_id,a.group_id,a.content_hash,c.candidate_json,c.status,c.task_id,c.session_id,"
                    "c.content_hash AS current_hash "
                "FROM laya_dataset_assignments a JOIN laya_candidates c ON c.candidate_id=a.candidate_id "
                "WHERE a.snapshot_id=? AND a.split_name='train' AND c.repository_scope=? "
                "ORDER BY c.created_at,c.candidate_id LIMIT ?",
                (snapshot_id, scope, _MAX_CANDIDATES_PER_EXPORT + 1),
            ).fetchall()
            if len(assignments) > _MAX_CANDIDATES_PER_EXPORT:
                raise ValueError("candidate export exceeds row limit")
            if not assignments:
                raise ValueError("dataset snapshot has no train candidates to export")
            export_evidence_store = evidence_store
            rows: list[dict[str, Any]] = []
            for row in assignments:
                if row["status"] not in {"verified", "exported"}:
                    raise ValueError("dataset snapshot contains a candidate no longer verified")
                if hashlib.sha256(row["candidate_json"].encode("utf-8")).hexdigest() != row["content_hash"]:
                    raise ValueError("dataset snapshot candidate content changed")
                if not _candidate_hash_matches(row["current_hash"], scope, str(row["task_id"]),
                                               str(row["session_id"]), row["candidate_json"]):
                    raise ValueError("dataset snapshot candidate scope changed")
                task = self._find_task(task_store, canonical_root, row["task_id"])
                if self._session_for_task(task) != row["session_id"]:
                    raise ValueError("candidate session identity no longer matches its task")
                candidate = json.loads(row["candidate_json"])
                if candidate.get("evidence_ids"):
                    if export_evidence_store is None:
                        from .evidence import EvidenceStore

                        export_evidence_store = EvidenceStore(self.state_dir)
                    self._revalidate_context_source_candidate(
                        candidate,
                        task_store=task_store,
                        canonical_root=canonical_root,
                        evidence_store=export_evidence_store,
                        task_id=str(row["task_id"]),
                        session_id=str(row["session_id"]),
                    )
                label_provenance = _require_bound_label(
                    con, scope, str(row["task_id"]), str(row["candidate_id"]), candidate
                )
                question_id = candidate["category"]
                target = candidate.get("targets", {}).get(question_id)
                if not isinstance(target, str) or target not in candidate["questions"][question_id]["criteria"]:
                    raise ValueError("verified candidate has no valid Laya training target")
                state_value = candidate.get("state")
                if isinstance(state_value, str):
                    training_state = state_value
                elif isinstance(state_value, Mapping):
                    training_state = _canonical_json(state_value)
                else:
                    raise ValueError("verified candidate state must be text or an object")
                rows.append({
                    "id": str(row["candidate_id"]),
                    "group_id": str(row["group_id"]),
                    "source_sha256": str(row["content_hash"]),
                    "state": training_state,
                    "questions": candidate["questions"],
                    "expected": {question_id: target},
                    "provenance": {
                        "source": "laya_candidate_store",
                            "data_class": "local_scoped",
                        "candidate_id": str(row["candidate_id"]),
                        "candidate_sha256": str(row["content_hash"]),
                        "repository_scope_sha256": scope,
                        "task_id": str(row["task_id"]),
                        "session_id": str(row["session_id"]),
                        "evidence_ids": list(candidate["evidence_ids"]),
                        "label_provenance": label_provenance,
                    },
                })
            payload = "".join(_canonical_json(row) + "\n" for row in rows).encode("utf-8")
            if len(payload) > 16 * 1024 * 1024:
                raise ValueError("candidate export exceeds byte limit")
            for row in assignments:
                task = self._find_task(task_store, canonical_root, str(row["task_id"]))
                if self._session_for_task(task) != row["session_id"]:
                    raise ValueError("candidate session identity changed during export")
                candidate = json.loads(row["candidate_json"])
                if candidate.get("evidence_ids"):
                    self._revalidate_context_source_candidate(
                        candidate,
                        task_store=task_store,
                        canonical_root=canonical_root,
                        evidence_store=export_evidence_store,
                        task_id=str(row["task_id"]),
                        session_id=str(row["session_id"]),
                    )
            return payload

    @staticmethod
    def _evaluation_policy_id(scope: str, policy: Mapping[str, Any], created_at: float) -> str:
        material = _canonical_json({"scope": scope, "policy": policy, "created_at": created_at})
        return "laya_policy_" + hashlib.sha256(material.encode("utf-8")).hexdigest()

    @classmethod
    def _load_evaluation_policy(cls, con: sqlite3.Connection, scope: str, policy_id: str) -> tuple[dict[str, Any], int]:
        row = con.execute(
            "SELECT policy_json,created_at FROM laya_evaluation_policies WHERE policy_id=? AND repository_scope=?",
            (policy_id, scope),
        ).fetchone()
        if row is None:
            raise ValueError("evaluation policy is outside the authorized repository scope")
        policy = validate_evaluation_policy(json.loads(row["policy_json"]))
        created_at = row["created_at"]
        if not math.isfinite(created_at) or cls._evaluation_policy_id(scope, policy, created_at) != policy_id:
            raise ValueError("evaluation policy fingerprint does not match")
        order = con.execute(
            "SELECT sequence FROM laya_evaluation_order WHERE kind='policy' AND reference=?", (policy_id,),
        ).fetchone()
        if order is None:
            raise ValueError("evaluation policy order is unavailable")
        return policy, int(order["sequence"])

    @staticmethod
    def _require_policy_before_observation(con: sqlite3.Connection, scope: str, candidate_id: str,
                                           task_id: str, policy_order: int) -> None:
        counts = con.execute(
            "SELECT COUNT(*) AS total, COUNT(o.sequence) AS ordered, MIN(o.sequence) AS first "
            "FROM laya_candidate_events e LEFT JOIN laya_evaluation_order o "
            "ON o.kind='runtime_output' AND o.reference=e.event_id WHERE e.repository_scope=? "
            "AND e.candidate_id=? AND e.task_id=? AND e.action='runtime_output'",
            (scope, candidate_id, task_id),
        ).fetchone()
        if counts["total"] != counts["ordered"] or (counts["first"] is not None and counts["first"] <= policy_order):
            raise ValueError("evaluation policy must precede the first recorded test observation")
        if counts["first"] is not None:
            active = con.execute(
                "SELECT MAX(o.sequence) FROM laya_evaluation_policies p JOIN laya_evaluation_order o "
                "ON o.kind='policy' AND o.reference=p.policy_id WHERE p.repository_scope=? AND o.sequence<?",
                (scope, counts["first"]),
            ).fetchone()[0]
            if active != policy_order:
                raise ValueError("evaluation policy was superseded before the test observation")

    def _prepare_splits(self, operation: dict[str, Any], *, scope: str, task_store: Any) -> dict[str, Any]:
        fields = {"action", "evaluation_policy_id"} if "evaluation_policy_id" in operation else {"action"}
        _strict_object(operation, fields, "prepare_splits")
        with self._lock, closing(self._connect(task_store)) as con:
            con.execute("BEGIN")
            policy_id = (_identity(operation["evaluation_policy_id"], "evaluation_policy_id")
                         if "evaluation_policy_id" in operation else None)
            policy, policy_order = self._load_evaluation_policy(con, scope, policy_id) if policy_id else (None, None)
            status_counts = {
                row["status"]: row["count"]
                for row in con.execute(
                    "SELECT status,COUNT(*) AS count FROM laya_candidates WHERE repository_scope=? GROUP BY status",
                    (scope,),
                ).fetchall()
            }
            rows = con.execute(
                "SELECT candidate_id,task_id,session_id,group_id,content_hash,candidate_json FROM laya_candidates "
                "WHERE repository_scope=? AND status IN ('verified','exported') "
                "ORDER BY candidate_id LIMIT ?",
                (scope, _MAX_CANDIDATES_PER_EXPORT + 1),
            ).fetchall()
            if len(rows) > _MAX_CANDIDATES_PER_EXPORT:
                raise ValueError("candidate split preparation exceeds row limit")
            if not rows:
                con.commit()
                return {
                    "success": True,
                    "snapshot_id": None,
                    "candidate_count": 0,
                    "split_counts": {"train": 0, "calibration": 0, "test": 0},
                    "status_counts": status_counts,
                    "sufficiency_status": "INSUFFICIENT DATA",
                    "sufficiency_reasons": ["no_verified_candidates"],
                }

            group_roots, related_group_merges, near_duplicate_merges = _near_duplicate_clusters(rows)
            split_counts = {"train": 0, "calibration": 0, "test": 0}
            group_counts = {"train": set(), "calibration": set(), "test": set()}
            category_language_counts: dict[str, dict[str, dict[str, int]]] = {}
            category_language_groups: dict[str, dict[str, dict[str, set[str]]]] = {}
            label_distributions: dict[str, dict[str, dict[str, int]]] = {}
            assignment_rows = []
            manifest_entries = []
            runtime_bindings = []
            for row in rows:
                candidate = json.loads(row["candidate_json"])
                _require_bound_label(con, scope, str(row["task_id"]), str(row["candidate_id"]), candidate)
                group_root = group_roots[row["group_id"]]
                split_name = _split_for_group(group_root)
                record_hash = hashlib.sha256(row["candidate_json"].encode("utf-8")).hexdigest()
                assignment_rows.append((row["candidate_id"], record_hash, group_root, split_name))
                manifest_entries.append((row["candidate_id"], record_hash, row["group_id"], group_root, split_name))
                if split_name == "test":
                    if policy_order is not None:
                        self._require_policy_before_observation(con, scope, row["candidate_id"], row["task_id"], policy_order)
                    event = con.execute(
                        "SELECT e.event_id,e.metadata_json FROM laya_candidate_events e "
                        "LEFT JOIN laya_evaluation_order o ON o.kind='runtime_output' AND o.reference=e.event_id "
                        "WHERE e.repository_scope=? AND e.candidate_id=? AND e.task_id=? AND e.action='runtime_output' "
                        "ORDER BY o.sequence DESC,e.created_at DESC,e.event_id DESC LIMIT 1",
                        (scope, row["candidate_id"], row["task_id"]),
                    ).fetchone()
                    if event is not None:
                        runtime_bindings.append((row["candidate_id"], event["event_id"],
                            hashlib.sha256(event["metadata_json"].encode("utf-8")).hexdigest()))
                split_counts[split_name] += 1
                group_counts[split_name].add(group_root)
                category = candidate["category"]
                language = _bound_language(con, scope, str(row["task_id"]), str(row["candidate_id"]), candidate)
                category_language_counts.setdefault(category, {}).setdefault(
                    language, {"train": 0, "calibration": 0, "test": 0}
                )[split_name] += 1
                category_language_groups.setdefault(category, {}).setdefault(
                    language, {"train": set(), "calibration": set(), "test": set()}
                )[split_name].add(group_root)
                target = candidate.get("targets", {}).get(category)
                if target is not None:
                    label_distributions.setdefault(category, {}).setdefault(language, {}).setdefault(target, 0)
                    label_distributions[category][language][target] += 1

            insufficiency_reasons = []
            for category, languages in category_language_groups.items():
                for language, by_split in languages.items():
                    if not by_split["train"]:
                        insufficiency_reasons.append(f"missing_train_groups:{category}:{language}")
                    for heldout in ("calibration", "test"):
                        if len(by_split[heldout]) < 2:
                            insufficiency_reasons.append(f"fewer_than_two_{heldout}_groups:{category}:{language}")
            sufficiency_status = "INSUFFICIENT DATA" if insufficiency_reasons else "UNASSESSED"
            assessment_reasons = insufficiency_reasons or ["predeclared_case_count_and_quality_thresholds_not_set"]
            manifest = {
                "schema_version": _SCHEMA_VERSION,
                "split_policy": "group_hash_80_10_10_near_duplicate_jaccard_0.80_v1",
                "candidate_count": len(rows),
                "split_counts": split_counts,
                "independent_group_counts": {name: len(groups) for name, groups in group_counts.items()},
                "category_language_counts": category_language_counts,
                "label_distributions": label_distributions,
                "status_counts_at_snapshot": status_counts,
                "related_group_merges": related_group_merges,
                "near_duplicate_group_merges": near_duplicate_merges,
                "sufficiency_status": sufficiency_status,
                "sufficiency_reasons": assessment_reasons,
            }
            snapshot_material = {
                "schema_version": _SCHEMA_VERSION,
                "split_policy": manifest["split_policy"],
                "entries": sorted(manifest_entries),
                "runtime_bindings": sorted(runtime_bindings),
            }
            if policy is not None:
                manifest["evaluation_policy"] = policy
                manifest["evaluation_policy_id"] = policy_id
                snapshot_material["evaluation_policy"] = policy
                snapshot_material["evaluation_policy_id"] = policy_id
            manifest["runtime_binding_count"] = len(runtime_bindings)
            manifest["runtime_bindings_version"] = 1
            snapshot_hash = hashlib.sha256(_canonical_json(snapshot_material).encode("utf-8")).hexdigest()
            snapshot_id = "laya_snapshot_" + snapshot_hash[:32]
            existing = con.execute(
                "SELECT status,manifest_json FROM laya_dataset_snapshots WHERE repository_scope=? AND snapshot_hash=?",
                (scope, snapshot_hash),
            ).fetchone()
            if existing:
                con.commit()
                return {
                    "success": True,
                    "snapshot_id": snapshot_id,
                    **json.loads(existing["manifest_json"]),
                    "snapshot_status": existing["status"],
                    "status_counts": status_counts,
                    "reused": True,
                }
            manifest["snapshot_hash"] = snapshot_hash
            now = time.time()
            con.commit()
            with write_transaction(con, max_duration_seconds=5.0, rollback_label="Laya dataset split preparation"):
                existing = con.execute(
                    "SELECT status,manifest_json FROM laya_dataset_snapshots WHERE repository_scope=? AND snapshot_hash=?",
                    (scope, snapshot_hash),
                ).fetchone()
                if existing:
                    return {
                        "success": True,
                        "snapshot_id": snapshot_id,
                        **json.loads(existing["manifest_json"]),
                        "snapshot_status": existing["status"],
                        "status_counts": status_counts,
                        "reused": True,
                    }
                for candidate_id, record_hash, _group_id, _split_name in assignment_rows:
                    current = con.execute(
                        "SELECT candidate_json,status FROM laya_candidates "
                        "WHERE repository_scope=? AND candidate_id=?",
                        (scope, candidate_id),
                    ).fetchone()
                    if (
                        current is None
                        or hashlib.sha256(current["candidate_json"].encode("utf-8")).hexdigest() != record_hash
                        or current["status"] not in {"verified", "exported"}
                    ):
                        raise ValueError("candidate changed during split preparation")
                con.execute(
                    "INSERT INTO laya_dataset_snapshots VALUES(?,?,?,?,?,?)",
                    (snapshot_id, scope, snapshot_hash, "prepared", _canonical_json(manifest), now),
                )
                con.executemany(
                    "INSERT INTO laya_snapshot_runtime_bindings VALUES(?,?,?,?)",
                    [(snapshot_id, *binding) for binding in runtime_bindings],
                )
                con.executemany(
                    "INSERT INTO laya_dataset_assignments(snapshot_id,candidate_id,group_id,split_name,content_hash) "
                    "VALUES(?,?,?,?,?)",
                    [
                        (snapshot_id, candidate_id, group_id, split_name, record_hash)
                        for candidate_id, record_hash, group_id, split_name in assignment_rows
                    ],
                )
            return {
                "success": True,
                "snapshot_id": snapshot_id,
                **manifest,
                "status_counts": status_counts,
                "snapshot_status": "prepared",
                "reused": False,
            }

    def _validated_snapshot(self, con: sqlite3.Connection, scope: str, snapshot_id: str) -> tuple[Any, ...]:
        """Verify the frozen identity before evaluation or either training export."""
        snapshot = con.execute(
            "SELECT status,manifest_json,snapshot_hash FROM laya_dataset_snapshots "
            "WHERE snapshot_id=? AND repository_scope=?",
            (snapshot_id, scope),
        ).fetchone()
        if snapshot is None:
            raise ValueError("snapshot_id is outside the authorized repository scope")
        if snapshot["status"] == "invalidated":
            raise ValueError("dataset snapshot is invalidated")
        if snapshot["status"] not in {"prepared", "exported"}:
            raise ValueError("dataset snapshot status is invalid")
        manifest = json.loads(snapshot["manifest_json"])
        if type(manifest) is not dict:
            raise ValueError("dataset snapshot manifest is invalid")
        assignments = con.execute(
            "SELECT a.candidate_id,a.group_id,a.split_name,a.content_hash,"
            "c.group_id AS candidate_group_id,c.task_id,c.session_id,c.candidate_json,"
            "c.content_hash AS current_hash,c.status "
            "FROM laya_dataset_assignments a JOIN laya_candidates c ON c.candidate_id=a.candidate_id "
            "WHERE a.snapshot_id=? AND c.repository_scope=? ORDER BY a.candidate_id",
            (snapshot_id, scope),
        ).fetchall()
        if not assignments:
            # prepare_splits never persists an empty snapshot.
            raise ValueError("dataset snapshot assignments are missing")
        split_counts = {name: 0 for name in ("train", "calibration", "test")}
        for row in assignments:
            split_name = str(row["split_name"])
            if split_name not in split_counts:
                raise ValueError("snapshot contains an invalid split")
            split_counts[split_name] += 1
        if (
            manifest.get("candidate_count") != len(assignments)
            or manifest.get("split_counts") != split_counts
        ):
            raise ValueError("dataset snapshot assignments do not match its manifest")
        if manifest.get("runtime_bindings_version") != 1:
            raise ValueError("snapshot lacks frozen runtime bindings; prepare a new snapshot")
        bindings = con.execute(
            "SELECT candidate_id,event_id,metadata_sha256 FROM laya_snapshot_runtime_bindings "
            "WHERE snapshot_id=? ORDER BY candidate_id", (snapshot_id,),
        ).fetchall()
        runtime_bindings = [(row["candidate_id"], row["event_id"], row["metadata_sha256"]) for row in bindings]
        if manifest.get("runtime_binding_count") != len(runtime_bindings):
            raise ValueError("snapshot runtime bindings do not match its manifest")
        bound_events = {candidate_id: (event_id, digest) for candidate_id, event_id, digest in runtime_bindings}
        snapshot_material = {
            "schema_version": _SCHEMA_VERSION,
            "split_policy": manifest.get("split_policy"),
            "entries": sorted(
                (
                    str(row["candidate_id"]),
                    str(row["content_hash"]),
                    str(row["candidate_group_id"]),
                    str(row["group_id"]),
                    str(row["split_name"]),
                )
                for row in assignments
            ),
            "runtime_bindings": sorted(runtime_bindings),
        }
        policy = None
        policy_order = None
        if "evaluation_policy" in manifest:
            policy = validate_evaluation_policy(manifest["evaluation_policy"])
            snapshot_material["evaluation_policy"] = policy
            policy_id = _identity(manifest.get("evaluation_policy_id"), "evaluation_policy_id")
            stored_policy, policy_order = self._load_evaluation_policy(con, scope, policy_id)
            if policy != stored_policy:
                raise ValueError("snapshot evaluation policy does not match its declaration")
            snapshot_material["evaluation_policy_id"] = policy_id
        recomputed_snapshot_hash = hashlib.sha256(_canonical_json(snapshot_material).encode("utf-8")).hexdigest()
        if (
            recomputed_snapshot_hash != snapshot["snapshot_hash"]
            or manifest.get("snapshot_hash") != recomputed_snapshot_hash
            or snapshot_id != "laya_snapshot_" + recomputed_snapshot_hash[:32]
        ):
            raise ValueError("dataset snapshot fingerprint does not match its assignments")
        group_splits: dict[str, set[str]] = {}
        for row in assignments:
            group_splits.setdefault(str(row["group_id"]), set()).add(str(row["split_name"]))
        if any(len(splits) != 1 for splits in group_splits.values()):
            raise ValueError("snapshot group leakage detected")
        return snapshot, manifest, assignments, bound_events, policy, policy_order

    def _evaluate_snapshot(
        self,
        operation: dict[str, Any],
        *,
        scope: str,
        root: str,
        task_store: Any,
        evidence_store: Any,
    ) -> dict[str, Any]:
        """Compare saved Laya and deterministic outputs on paired labeled test rows only."""
        op = _strict_object(operation, {"action", "snapshot_id"}, "evaluate_snapshot")
        snapshot_id = _identity(op["snapshot_id"], "snapshot_id")
        with self._lock, closing(self._connect(task_store)) as con:
            con.execute("BEGIN")
            snapshot, manifest, assignments, bound_events, policy, policy_order = self._validated_snapshot(
                con, scope, snapshot_id,
            )

            # The frozen identity covers every split. Validate non-test content
            # too, even though only test rows contribute to paired metrics.
            for row in assignments:
                if row["split_name"] == "test":
                    continue
                encoded = str(row["candidate_json"])
                if (row["status"] not in {"verified", "exported"}
                        or hashlib.sha256(encoded.encode("utf-8")).hexdigest() != row["content_hash"]
                        or not _candidate_hash_matches(row["current_hash"], scope, str(row["task_id"]),
                                                       str(row["session_id"]), encoded)):
                    raise ValueError("non-test candidate content changed since snapshot")
                _require_bound_label(con, scope, str(row["task_id"]), str(row["candidate_id"]), json.loads(encoded))

            category_rows: dict[str, list[dict[str, Any]]] = {}
            category_tests: dict[str, int] = {}
            language_tests: dict[str, dict[str, int]] = {}
            language_abstentions: dict[str, dict[str, int]] = {}
            excluded_reasons: dict[str, int] = {}
            test_count = 0
            for row in assignments:
                if row["split_name"] != "test":
                    continue
                if policy_order is not None:
                    self._require_policy_before_observation(con, scope, row["candidate_id"], row["task_id"], policy_order)
                test_count += 1
                if row["status"] not in {"verified", "exported"}:
                    raise ValueError("test candidate is no longer locally verified")
                encoded = str(row["candidate_json"])
                if (
                    hashlib.sha256(encoded.encode("utf-8")).hexdigest() != row["content_hash"]
                    or not _candidate_hash_matches(
                        row["current_hash"], scope, str(row["task_id"]), str(row["session_id"]), encoded
                    )
                ):
                    raise ValueError("test candidate content changed since snapshot")
                candidate = json.loads(encoded)
                _require_bound_label(con, scope, str(row["task_id"]), str(row["candidate_id"]), candidate)
                category = candidate.get("category")
                if type(category) is not str or type(candidate.get("targets")) is not dict:
                    raise ValueError("test candidate label is malformed")
                category_tests[category] = category_tests.get(category, 0) + 1
                language = _bound_language(con, scope, str(row["task_id"]), str(row["candidate_id"]), candidate)
                counts = language_tests.setdefault(category, {})
                counts[language] = counts.get(language, 0) + 1
                target = candidate["targets"].get(category)
                if (
                    candidate.get("label_status") != "verified"
                    or type(target) is not str
                    or target not in candidate.get("questions", {}).get(category, {}).get("criteria", {})
                    or _export_label_provenance(candidate, {category: target}).get("method") != "local_operator_confirmation"
                ):
                    raise ValueError("test candidate lacks a current local operator label")
                task_id, session_id = str(row["task_id"]), str(row["session_id"])
                task = self._find_task(task_store, root, task_id)
                if self._session_for_task(task) != session_id:
                    raise ValueError("candidate session identity no longer matches its task")
                if candidate.get("evidence_ids"):
                    self._revalidate_context_source_candidate(
                        candidate,
                        task_store=task_store,
                        canonical_root=root,
                        evidence_store=evidence_store,
                        task_id=task_id,
                        session_id=session_id,
                    )
                binding = bound_events.get(row["candidate_id"])
                if binding is None:
                    excluded_reasons["missing_runtime_output"] = excluded_reasons.get("missing_runtime_output", 0) + 1
                    continue
                event = con.execute(
                    "SELECT metadata_json FROM laya_candidate_events WHERE event_id=? AND candidate_id=? "
                    "AND repository_scope=? AND task_id=? AND action='runtime_output'",
                    (binding[0], row["candidate_id"], scope, task_id),
                ).fetchone()
                if event is None or hashlib.sha256(event["metadata_json"].encode("utf-8")).hexdigest() != binding[1]:
                    raise ValueError("frozen runtime output is missing or changed")
                output = json.loads(event["metadata_json"])
                baseline = output.get("baseline")
                runtime = output.get("runtime")
                suggestion = output.get("suggestion")
                if type(runtime) is dict and runtime.get("execution_verification") == "VERIFIED":
                    receipt = runtime.get("execution_receipt")
                    if (type(receipt) is not dict or receipt.get("task_id") != task_id
                            or receipt.get("session_id") != session_id
                            or receipt.get("evidence_ids") != candidate.get("evidence_ids")
                            or not _valid_execution_receipt(runtime, output.get("decision_id"), category, suggestion,
                                                            _candidate_dispatch_digest(candidate))):
                        runtime["execution_verification"] = "NOT_VERIFIED"
                if suggestion == "abstain":
                    counts = language_abstentions.setdefault(category, {})
                    counts[language] = counts.get(language, 0) + 1
                    excluded_reasons["runtime_abstained"] = excluded_reasons.get("runtime_abstained", 0) + 1
                    continue
                question = candidate.get("questions", {}).get(category, {})
                options = list(question.get("criteria", {})) if type(question) is dict and type(question.get("criteria")) is dict else []
                baseline_suggestion = baseline.get("suggestion") if type(baseline) is dict else None
                baseline_method = baseline.get("method") if type(baseline) is dict else None
                baseline_evidence_id = baseline.get("evidence_id") if type(baseline) is dict else None
                if category == DecisionCategory.CONTEXT_SOURCE.value:
                    state = candidate.get("state")
                    source_codes = state.get("source_codes", []) if type(state) is dict else []
                    evidence_ids = candidate.get("evidence_ids", [])
                    expected_baseline = (
                        baseline_method == "retrieval_rank_order"
                        and type(source_codes) is list
                        and type(evidence_ids) is list
                        and baseline_suggestion in source_codes
                        and source_codes.index(baseline_suggestion) < len(evidence_ids)
                        and evidence_ids[source_codes.index(baseline_suggestion)] == baseline_evidence_id
                    )
                else:
                    expected_method = _RUNTIME_BASELINE_METHODS.get(category)
                    allowed_baseline = {"ready", "not_ready"} if category == DecisionCategory.COMPLETION_GAP.value else set(options)
                    expected_baseline = baseline_method == expected_method and baseline_suggestion in allowed_baseline
                # A completion gate predicts readiness; Laya predicts which action to take.
                # These labels have different meanings and cannot support paired accuracy.
                if category == DecisionCategory.COMPLETION_GAP.value and expected_baseline:
                    excluded_reasons["baseline_task_mismatch"] = excluded_reasons.get("baseline_task_mismatch", 0) + 1
                    continue
                if (
                    output.get("success") is not True
                    or type(suggestion) is not str
                    or type(options) is not list
                    or suggestion not in options
                    or type(baseline) is not dict
                    or baseline.get("status") != "recorded"
                    or type(baseline_suggestion) is not str
                    or not expected_baseline
                    or baseline_evidence_id not in candidate.get("evidence_ids", [])
                    or type(runtime) is not dict
                ):
                    excluded_reasons["invalid_or_missing_pair"] = excluded_reasons.get("invalid_or_missing_pair", 0) + 1
                    continue
                category_rows.setdefault(category, []).append({
                    "split_name": row["split_name"],
                    "target": target,
                    "language": language,
                    "laya": suggestion,
                    "baseline": baseline_suggestion,
                    "group_id": str(row["group_id"]),
                    "latency_ms": runtime.get("latency_ms"),
                    "adapter_queue_wait_ms": runtime.get("adapter_queue_wait_ms"),
                    "inference_latency_ms": runtime.get("inference_latency_ms"),
                    "input_tokens": runtime.get("input_tokens"),
                    "output_tokens": runtime.get("output_tokens"),
                    "device_class": runtime.get("device_class"),
                    "runtime_identity": _runtime_evaluation_identity(runtime),
                })
            con.commit()

        def accuracy(rows: list[dict[str, Any]], field: str) -> float:
            return sum(item[field] == item["target"] for item in rows) / len(rows)

        def paired_correctness(rows: list[dict[str, Any]]) -> dict[str, int]:
            counts = dict.fromkeys(("both_correct", "laya_only_correct",
                                    "baseline_only_correct", "neither_correct"), 0)
            for item in rows:
                laya_correct = item["laya"] == item["target"]
                baseline_correct = item["baseline"] == item["target"]
                key = ("both_correct" if laya_correct and baseline_correct else
                       "laya_only_correct" if laya_correct else
                       "baseline_only_correct" if baseline_correct else "neither_correct")
                counts[key] += 1
            return counts

        def confusion(rows: list[dict[str, Any]], field: str) -> dict[str, dict[str, int]]:
            counts: dict[str, dict[str, int]] = {}
            for item in rows:
                predictions = counts.setdefault(item["target"], {})
                predictions[item[field]] = predictions.get(item[field], 0) + 1
            return counts

        categories: dict[str, Any] = {}
        for category, rows in sorted(category_rows.items()):
            def measurements(field: str) -> list[float]:
                return sorted(
                    float(value) for item in rows
                    if type(value := item[field]) in (int, float) and math.isfinite(value) and value >= 0
                )

            def percentile(values: list[float], fraction: float) -> float | None:
                if not values:
                    return None
                return values[min(len(values) - 1, math.ceil(fraction * len(values)) - 1)]

            end_to_end_latencies = measurements("latency_ms")
            adapter_queue_waits = measurements("adapter_queue_wait_ms")
            inference_latencies = measurements("inference_latency_ms")
            input_counts = [v for item in rows if type(v := item["input_tokens"]) is int and v >= 0]
            output_counts = [v for item in rows if type(v := item["output_tokens"]) is int and v >= 0]
            correctness = paired_correctness(rows)
            categories[category] = {
                "paired_rows": len(rows),
                "test_groups": len({item["group_id"] for item in rows}),
                "laya_accuracy": accuracy(rows, "laya"),
                "deterministic_accuracy": accuracy(rows, "baseline"),
                "accuracy_delta": accuracy(rows, "laya") - accuracy(rows, "baseline"),
                "laya_errors": sum(item["laya"] != item["target"] for item in rows),
                "deterministic_errors": sum(item["baseline"] != item["target"] for item in rows),
                "paired_correctness": correctness,
                "confusion": {"laya": confusion(rows, "laya"), "deterministic": confusion(rows, "baseline")},
                "measurement_counts": {"latency": len(end_to_end_latencies),
                    "adapter_queue_wait": len(adapter_queue_waits), "inference_latency": len(inference_latencies),
                    "input_tokens": len(input_counts), "output_tokens": len(output_counts)},
                "laya_latency_ms_p50": percentile(end_to_end_latencies, 0.50),
                "laya_latency_ms_p95": percentile(end_to_end_latencies, 0.95),
                "laya_adapter_queue_wait_ms_p50": percentile(adapter_queue_waits, 0.50),
                "laya_adapter_queue_wait_ms_p95": percentile(adapter_queue_waits, 0.95),
                "laya_inference_latency_ms_p50": percentile(inference_latencies, 0.50),
                "laya_inference_latency_ms_p95": percentile(inference_latencies, 0.95),
                "input_tokens_total": sum(input_counts) if input_counts else None,
                "output_tokens_total": sum(output_counts) if output_counts else None,
                "device_classes": sorted({item["device_class"] for item in rows if type(item["device_class"]) is str}),
            }
            by_identity: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for item in rows:
                if item["runtime_identity"] is not None:
                    by_identity[_canonical_json(item["runtime_identity"])].append(item)
            identity_groups = []
            for identity, group in sorted(by_identity.items())[:32]:
                latencies = sorted(float(item["latency_ms"]) for item in group
                                   if type(item["latency_ms"]) in (int, float)
                                   and math.isfinite(item["latency_ms"]) and item["latency_ms"] >= 0)
                identity_groups.append({
                    "identity": json.loads(identity), "paired_rows": len(group),
                    "test_groups": len({item["group_id"] for item in group}),
                    "laya_accuracy": accuracy(group, "laya"), "deterministic_accuracy": accuracy(group, "baseline"),
                    "paired_correctness": paired_correctness(group),
                    "latency_measurements": len(latencies), "latency_ms_p50": percentile(latencies, .50),
                    "latency_ms_p95": percentile(latencies, .95),
                })
            categories[category]["runtime_identity_coverage"] = {
                "identified_rows": sum(map(len, by_identity.values())),
                "unidentified_rows": sum(item["runtime_identity"] is None for item in rows),
                "identity_count": len(by_identity), "omitted_identity_groups": max(0, len(by_identity) - 32),
                "groups": identity_groups,
                "aggregate_scope": "all_paired_rows_descriptive_only",
            }
        language_coverage = {}
        for category, languages in sorted(language_tests.items()):
            language_coverage[category] = {}
            for language, total in sorted(languages.items()):
                rows = [item for item in category_rows.get(category, []) if item["language"] == language]
                language_coverage[category][language] = {
                    "test_rows": total, "paired_rows": len(rows),
                    "abstentions": language_abstentions.get(category, {}).get(language, 0),
                    "test_groups": len({item["group_id"] for item in rows}),
                    "laya_accuracy": accuracy(rows, "laya") if rows else None,
                    "deterministic_accuracy": accuracy(rows, "baseline") if rows else None,
                    "laya_errors": sum(item["laya"] != item["target"] for item in rows),
                    "deterministic_errors": sum(item["baseline"] != item["target"] for item in rows),
                    "paired_correctness": paired_correctness(rows),
                    "confusion": {"laya": confusion(rows, "laya"), "deterministic": confusion(rows, "baseline")},
                }
        paired_count = sum(item["paired_rows"] for item in categories.values())
        assessment = assess_evaluation_policy(policy, language_coverage, category_rows) if policy is not None else None
        return {
            "success": True,
            "snapshot_status": snapshot["status"],
            "evaluation_provenance": {
                "split_policy": manifest["split_policy"],
                "verified_test_labels": test_count,
                "label_method": "local_operator_confirmation" if test_count else None,
                "label_rubric_version": _LABEL_RUBRIC_VERSION if test_count else None,
                "independent_review": "NOT_VERIFIED",
            },
            "unmeasured_fields": ["protocol_schema_tokens", "cache_state"],
            "evaluation_status": "DESCRIPTIVE_ONLY" if paired_count else "INSUFFICIENT DATA",
            "promotion_status": "NOT_EVALUATED",
            "threshold_status": assessment["status"] if assessment else "NOT_PREDECLARED",
            **({"threshold_assessment": assessment} if assessment else {}),
            "test_rows": test_count,
            "paired_rows": paired_count,
            "unpaired_rows": test_count - paired_count,
            "pair_coverage": paired_count / test_count if test_count else None,
            "excluded_reasons": excluded_reasons,
            "category_coverage": {
                category: {"test_rows": count, "paired_rows": len(category_rows.get(category, [])),
                           "unpaired_rows": count - len(category_rows.get(category, [])),
                           "abstentions": sum(language_abstentions.get(category, {}).values()),
                           "pair_coverage": len(category_rows.get(category, [])) / count}
                for category, count in sorted(category_tests.items())
            },
            "language_coverage": language_coverage,
            "categories": categories,
        }

    def _local_model_review(
        self,
        operation: dict[str, Any],
        *,
        scope: str,
        root: str,
        task_store: Any,
    ) -> dict[str, Any]:
        op = _strict_object(operation, {"action", "candidate_id"}, "model_review")
        reviewer = self._local_model_reviewer
        if not callable(reviewer):
            raise RuntimeError("trusted local model reviewer is not configured")
        candidate_id = _identity(op["candidate_id"], "candidate_id")
        with self._lock, closing(self._connect(task_store)) as con:
            row = con.execute(
                "SELECT task_id,session_id,candidate_json,content_hash,status FROM laya_candidates "
                "WHERE repository_scope=? AND candidate_id=?",
                (scope, candidate_id),
            ).fetchone()
            if row is None:
                raise ValueError("candidate not found in authorized repository scope")
            self._require_current_candidate(row, task_store, root, scope)
            if row["status"] not in {"pending", "reviewed", "ambiguous", "verified"}:
                raise ValueError("candidate cannot receive a model review in current state")
            candidate_json = str(row["candidate_json"])
            candidate = json.loads(candidate_json)
            if type(candidate) is not dict:
                raise ValueError("stored candidate is invalid")
            candidate_fingerprint = hashlib.sha256(candidate_json.encode("utf-8")).hexdigest()
            candidate_sha256 = str(row["content_hash"])
            review_input = json.loads(candidate_json)
            for field in ("model_output", "targets", "label_status", "label_provenance", "model_reviews"):
                review_input.pop(field, None)
            request = {
                "candidate_id": candidate_id,
                "task_id": str(row["task_id"]),
                "candidate_sha256": candidate_sha256,
                "candidate": review_input,
            }

        try:
            result = reviewer(request)
        except Exception as exc:
            raise RuntimeError("configured local model reviewer failed") from exc
        if not isinstance(result, LocalModelReviewResult):
            raise RuntimeError("configured local model reviewer returned an invalid result")
        allowed = candidate["questions"][candidate["category"]]["criteria"]
        if result.decision != "abstain" and result.decision not in allowed:
            raise RuntimeError("configured local model reviewer returned an unsupported decision")
        if result.decision == "abstain":
            if result.confidence is not None:
                raise RuntimeError("abstaining local model review confidence must be null")
            target_sha256 = None
        else:
            if result.confidence is None:
                raise RuntimeError("local model review confidence is required")
            target_sha256 = hashlib.sha256(
                _canonical_json({candidate["category"]: result.decision}).encode("utf-8")
            ).hexdigest()

        with self._lock, closing(self._connect(task_store)) as con:
            with write_transaction(con, max_duration_seconds=5.0, rollback_label="Laya model review"):
                row = con.execute(
                    "SELECT task_id,session_id,candidate_json,content_hash,status FROM laya_candidates "
                    "WHERE repository_scope=? AND candidate_id=?",
                    (scope, candidate_id),
                ).fetchone()
                if row is None:
                    raise ValueError("candidate not found in authorized repository scope")
                self._require_current_candidate(row, task_store, root, scope)
                if hashlib.sha256(str(row["candidate_json"]).encode("utf-8")).hexdigest() != candidate_fingerprint:
                    raise ValueError("candidate changed during local model review")
                if row["status"] not in {"pending", "reviewed", "ambiguous", "verified"}:
                    raise ValueError("candidate cannot receive a model review in current state")
                candidate = json.loads(row["candidate_json"])
                model_reviews = candidate.setdefault("model_reviews", [])
                if type(model_reviews) is not list or len(model_reviews) >= 16:
                    raise ValueError("candidate model review history is invalid or full")
                now = time.time()
                review_id = "lyr_" + uuid.uuid4().hex
                rubric_version = (
                    _LABEL_RUBRIC_VERSION
                    if candidate.get("category") == DecisionCategory.CONTEXT_SOURCE.value
                    else _DECISION_REVIEW_RUBRIC_VERSION
                )
                model_reviews.append({
                    "review_id": review_id,
                    "kind": "local_model_review",
                    "reviewer_identity_status": "attested",
                    "reviewer_model": result.model_id,
                    "reviewer_revision": result.model_revision,
                    "provider": result.provider,
                    "runtime_version": result.runtime_version,
                    "device": result.device,
                    "execution_scope": "local",
                    "rubric_version": rubric_version,
                    "decision": result.decision,
                    "confidence": result.confidence,
                    "target_sha256": target_sha256,
                    "candidate_sha256": candidate_sha256,
                    "evidence_ids": list(candidate["evidence_ids"]),
                    "recorded_at": now,
                })
                changed = con.execute(
                    "UPDATE laya_candidates SET candidate_json=?,updated_at=? "
                    "WHERE repository_scope=? AND candidate_id=?",
                    (_canonical_json(candidate), now, scope, candidate_id),
                ).rowcount
                if changed != 1:
                    raise ValueError("candidate changed during local model review")
                self._event(
                    con,
                    candidate_id,
                    scope,
                    row["task_id"],
                    "model_review",
                    {
                        "review_id": review_id,
                        "decision": result.decision,
                        "confidence": result.confidence,
                        "reviewer_model": result.model_id,
                        "reviewer_revision": result.model_revision,
                        "execution_scope": "local",
                        "rubric_version": rubric_version,
                    },
                    now,
                )
                return {
                    "success": True,
                    "candidate_id": candidate_id,
                    "status": row["status"],
                    "review_id": review_id,
                }

    def _annotate_language(self, operation: dict[str, Any], *, scope: str, root: str, task_store: Any) -> dict[str, Any]:
        op = _strict_object(operation, {"action", "candidate_id", "language", "evidence_ids"}, "annotate_language")
        candidate_id = _identity(op["candidate_id"], "candidate_id")
        language = op["language"]
        if (type(language) is not str or language.split("-", 1)[0] in {"und", "mul", "zxx"}
                or language != language.lower() or not _LANG.fullmatch(language)):
            raise ValueError("language must be an explicit lowercase language identifier")
        with self._lock, closing(self._connect(task_store)) as con:
            with write_transaction(con, max_duration_seconds=5.0, rollback_label="Laya language annotation"):
                row = con.execute(
                    "SELECT task_id,session_id,content_hash,candidate_json FROM laya_candidates "
                    "WHERE repository_scope=? AND candidate_id=?", (scope, candidate_id),
                ).fetchone()
                if row is None:
                    raise ValueError("candidate not found in authorized repository scope")
                task_id, session_id = str(row["task_id"]), str(row["session_id"])
                task = self._find_task(task_store, root, task_id)
                if self._session_for_task(task) != session_id:
                    raise ValueError("candidate session identity no longer matches its task")
                candidate = json.loads(row["candidate_json"])
                if not _candidate_hash_matches(row["content_hash"], scope, task_id, session_id, row["candidate_json"]):
                    raise ValueError("candidate content changed")
                if type(op["evidence_ids"]) is not list or op["evidence_ids"] != candidate.get("evidence_ids"):
                    raise ValueError("language annotation evidence IDs do not match captured evidence")
                annotation = _language_annotation(candidate, language)
                existing = candidate.get("language_annotation")
                if existing == annotation:
                    _bound_language(con, scope, task_id, candidate_id, candidate)
                    return {"success": True, "candidate_id": candidate_id, "language": language, "unchanged": True}
                if con.execute("SELECT 1 FROM laya_dataset_assignments WHERE candidate_id=? LIMIT 1",
                               (candidate_id,)).fetchone() is not None:
                    raise ValueError("frozen dataset language annotation is immutable")
                candidate["language_annotation"] = annotation
                now = time.time()
                con.execute("UPDATE laya_candidates SET candidate_json=?,updated_at=? WHERE candidate_id=?",
                            (_canonical_json(candidate), now, candidate_id))
                self._event(con, candidate_id, scope, task_id, "annotate_language", annotation, now)
                return {"success": True, "candidate_id": candidate_id, "language": language,
                        "provenance": "local_operator_confirmation"}


    def _transition(self, operation: dict[str, Any], *, action: str, scope: str, root: str, task_store: Any) -> dict[str, Any]:
        if action == "model_review":
            return self._local_model_review(operation, scope=scope, root=root, task_store=task_store)
        fields = {
            "label": {"action", "candidate_id", "target"},
            "reject": {"action", "candidate_id", "status", "reason_code"},
            "delete": {"action", "candidate_id"},
        }[action]
        op = _strict_object(operation, fields, action)
        candidate_id = _identity(op["candidate_id"], "candidate_id")
        with self._lock, closing(self._connect(task_store)) as con:
            if action == "delete":
                row = con.execute(
                    "SELECT candidate_id FROM laya_candidates WHERE repository_scope=? AND candidate_id=?",
                    (scope, candidate_id),
                ).fetchone()
                if row is None:
                    pending_exports = con.execute(
                        "SELECT DISTINCT s.snapshot_id FROM laya_dataset_assignments a "
                        "JOIN laya_dataset_snapshots s ON s.snapshot_id=a.snapshot_id "
                        "WHERE a.candidate_id=? AND s.repository_scope=? AND s.status='invalidated'",
                        (candidate_id, scope),
                    ).fetchall()
                    if pending_exports:
                        cleanup_failures = []
                        for snapshot in pending_exports:
                            try:
                                self._purge_snapshot_export(str(snapshot["snapshot_id"]))
                            except Exception:
                                cleanup_failures.append(snapshot["snapshot_id"])
                        try:
                            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                        except sqlite3.Error:
                            cleanup_failures.append("wal_checkpoint")
                        if cleanup_failures:
                            return {
                                "success": False,
                                "candidate_id": candidate_id,
                                "deleted": True,
                                "cleanup_pending": True,
                                "error": "candidate deletion committed; retry delete to finish local export cleanup",
                            }
                        return {
                            "success": True,
                            "candidate_id": candidate_id,
                            "deleted": True,
                            "cleanup_pending": False,
                            "already_deleted": True,
                        }
                    raise ValueError("candidate not found in authorized repository scope")

            snapshots = []
            new_status = ""
            with write_transaction(con, max_duration_seconds=5.0, rollback_label=f"Laya candidate {action}"):
                row = con.execute(
                    "SELECT * FROM laya_candidates WHERE repository_scope=? AND candidate_id=?",
                    (scope, candidate_id),
                ).fetchone()
                if row is None:
                    raise ValueError("candidate not found in authorized repository scope")
                if action == "delete":
                    self._find_task(task_store, root, row["task_id"])
                else:
                    self._require_current_candidate(row, task_store, root, scope)
                candidate = json.loads(row["candidate_json"])
                current = row["status"]
                now = time.time()
                if action == "label":
                    if current in {"verified", "exported"}:
                        target = _identity(op["target"], "review target")
                        if (candidate.get("targets") != {candidate["category"]: target}
                                or target not in candidate["questions"][candidate["category"]]["criteria"]):
                            raise ValueError("re-review must confirm the existing allowed label")
                        provenance = _export_label_provenance(candidate, {candidate["category"]: target})
                        self._event(con, candidate_id, scope, row["task_id"], action,
                                    {key: value for key, value in provenance.items() if key != "status"}, now)
                        return {"success": True, "candidate_id": candidate_id, "status": current}
                    if current not in {"pending", "reviewed", "ambiguous"}:
                        raise ValueError("candidate cannot be labeled in current state")
                    target = _identity(op["target"], "review target")
                    if target not in candidate["questions"][candidate["category"]]["criteria"]:
                        raise ValueError("review target is not an allowed option")
                    targets = {candidate["category"]: target}
                    targets_sha256 = hashlib.sha256(
                        json.dumps(targets, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
                    ).hexdigest()
                    candidate["targets"] = targets
                    candidate["label_status"] = "verified"
                    candidate["label_provenance"] = {
                        "method": "local_operator_confirmation",
                        "rubric_version": _LABEL_RUBRIC_VERSION,
                        "target_sha256": targets_sha256,
                    }
                    con.execute(
                        "UPDATE laya_candidates SET status='verified',candidate_json=?,updated_at=? WHERE candidate_id=?",
                        (_canonical_json(candidate), now, candidate_id),
                    )
                    self._event(
                        con, candidate_id, scope, row["task_id"], action,
                        {"method": "local_operator_confirmation", "rubric_version": _LABEL_RUBRIC_VERSION,
                         "target_sha256": targets_sha256}, now,
                    )
                    return {"success": True, "candidate_id": candidate_id, "status": "verified"}
                if action == "reject":
                    if current not in {"pending", "reviewed", "ambiguous"}:
                        raise ValueError("reject requires a reviewable candidate")
                    new_status = op["status"]
                    if new_status not in {"rejected", "ambiguous"}:
                        raise ValueError("reject status must be rejected or ambiguous")
                    reason_code = _identity(op["reason_code"], "reason_code")
                    candidate["label_status"] = new_status
                    candidate["label_provenance"].setdefault("events", []).append(
                        {"status": new_status, "reason_code": reason_code}
                    )
                    details = {"reason_code": reason_code}
                else:
                    snapshots = con.execute(
                        "SELECT DISTINCT snapshot_id FROM laya_dataset_assignments WHERE candidate_id=?",
                        (candidate_id,),
                    ).fetchall()
                    con.execute(
                        "UPDATE laya_dataset_snapshots SET status='invalidated' "
                        "WHERE snapshot_id IN (SELECT snapshot_id FROM laya_dataset_assignments WHERE candidate_id=?)",
                        (candidate_id,),
                    )
                    con.execute(
                        "DELETE FROM laya_evaluation_order WHERE kind='runtime_output' AND reference IN "
                        "(SELECT event_id FROM laya_candidate_events WHERE candidate_id=?)", (candidate_id,),
                    )
                    con.execute("DELETE FROM laya_candidate_events WHERE candidate_id=?", (candidate_id,))
                    con.execute("DELETE FROM laya_snapshot_runtime_bindings WHERE candidate_id=?", (candidate_id,))
                    self._event(con, candidate_id, scope, row["task_id"], "deleted", {"status": "deleted"}, now)
                    con.execute("DELETE FROM laya_candidates WHERE candidate_id=?", (candidate_id,))
                    new_status = "deleted"
                if action == "reject":
                    con.execute(
                        "UPDATE laya_candidates SET status=?,candidate_json=?,updated_at=? WHERE candidate_id=?",
                        (new_status, _canonical_json(candidate), now, candidate_id),
                    )
                    self._event(con, candidate_id, scope, row["task_id"], action, details, now)
            if action == "delete":
                cleanup_failures = []
                for snapshot in snapshots:
                    try:
                        self._purge_snapshot_export(str(snapshot["snapshot_id"]))
                    except Exception:
                        cleanup_failures.append(snapshot["snapshot_id"])
                try:
                    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except sqlite3.Error:
                    cleanup_failures.append("wal_checkpoint")
                if cleanup_failures:
                    return {
                        "success": False,
                        "candidate_id": candidate_id,
                        "deleted": True,
                        "cleanup_pending": True,
                        "error": "candidate deletion committed; retry delete to finish local export cleanup",
                    }
                return {"success": True, "candidate_id": candidate_id, "deleted": True, "cleanup_pending": False}
        return {"success": True, "candidate_id": candidate_id, "status": new_status}

    @staticmethod
    def _event(con: sqlite3.Connection, candidate_id: str, scope: str, task_id: str, action: str, metadata: Mapping[str, Any], now: float) -> None:
        event_id = "evt_" + uuid.uuid4().hex
        con.execute(
            "INSERT INTO laya_candidate_events VALUES(?,?,?,?,?,?,?)",
            (event_id, candidate_id, scope, task_id, action, _canonical_json(metadata), now),
        )
        if action == "runtime_output":
            con.execute("INSERT INTO laya_evaluation_order(kind,reference) VALUES('runtime_output',?)", (event_id,))
