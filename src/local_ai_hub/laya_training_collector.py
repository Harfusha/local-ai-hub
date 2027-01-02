"""Scoped automatic training observations.

Metadata mode counts events without capturing content. Personal mode only
stages unlabeled, source-bound RAG examples for local human review.
Typed Laya and DPO data remain metadata-only pending a separate evidence-bound
content authorization. Existing curated dataset processing is independent.
"""

from __future__ import annotations

from collections import Counter, deque
from contextlib import contextmanager
from contextvars import ContextVar
import hashlib
import json
import logging
import math
import os
import queue
import re
import sqlite3
import stat
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Mapping, Sequence

logger = logging.getLogger(__name__)


def _persist_shared_embedding(pipeline, sample) -> str:
    """Retry only SQLite contention. Both writes are idempotent."""
    record = None
    for attempt in range(3):
        try:
            if record is None:
                record = pipeline.record(sample, capture_authorized=True)
            if record["stage"] in {"raw", "normalized"}:
                pipeline.enqueue_teacher(record["record_id"], "embedding", capture_authorized=True)
            return "duplicate" if record["duplicate"] else "persisted"
        except sqlite3.OperationalError as exc:
            code = getattr(exc, "sqlite_errorcode", 0) & 0xff
            if code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or attempt == 2:
                raise
            time.sleep(0.02 * (attempt + 1))
    raise RuntimeError("unreachable capture retry state")
# This scope is internal to the RAG retrieval call. A root or client-supplied
# document ID alone is insufficient to write training content.
_CAPTURE_SCOPE: ContextVar[tuple[str, tuple[str, ...]] | None] = ContextVar("training_capture_verified_code_scope", default=None)
_CODE_EXTENSIONS = frozenset(".py .rs .ts .tsx .js .jsx .cs .c .cpp .h .hpp .java .kt .go .rb .php .sh .ps1 .swift .vue .lua .gd".split())
_EXCLUDED_COMPONENTS = frozenset("docs doc documentation uploads upload imports import assets asset sourceassets source_assets media images image sounds audio video scenarios scenario campaigns campaign saves save logs log evidence reports report benchmarks benchmark snapshots fixtures fixture test-data test_data generated gen build dist bin obj target node_modules vendor third_party third-party data dataset datasets cache scratch temp tmp private secrets secret credentials credential config configs configuration settings env models".split())
_SENSITIVE_FILENAME = re.compile(r"(?:^|[_-])(secrets?|credentials?|passwords?|api[_-]?keys?|private[_-]?keys?|auth[_-]?tokens?|access[_-]?tokens?|config(?:uration)?|settings)(?:$|[_-])", re.I)
_APPROVED_PERSONAL_ROOT_NAMES = frozenset({
    ".local-ai-hub", "local-ai-hub", "scan2cad", "drd-os", "woodtycoon",
    "shpotify", "home", "home dashboard", "home crypto",
})

_CANDIDATE_SKIP_REASONS = frozenset({
    "scope_unavailable", "source_binding_unavailable", "source_identity_unavailable",
    "source_metadata_invalid", "source_path_excluded", "source_path_unverified",
    "source_changed", "source_unavailable", "query_rejected", "ranking_incomplete",
    "ranking_unverified", "excerpt_rejected", "document_identity_duplicate",
    "capture_stopped", "deadline_or_cancelled", "decision_unavailable",
    "workspace_binding_changed", "insufficient_verified_documents", "teacher_identity_unavailable",
    "chunk_binding_unavailable",
})


def _excluded_components(parts: Sequence[str]) -> bool:
    return any(part.startswith(".") or part.casefold() in _EXCLUDED_COMPONENTS for part in parts)


def _strict_relative(child: str, parent: str) -> Path | None:
    try:
        relative = Path(child).relative_to(parent)
        return relative if relative.parts else None
    except ValueError:
        return None


def _canonical_personal_root(root: Any) -> str | None:
    if not isinstance(root, (str, Path)) or not Path(root).is_absolute():
        return None
    try:
        path = Path(root)
        resolved = path.resolve(strict=True)
        if (not resolved.is_dir() or path.is_symlink()
                or os.path.normcase(str(path.absolute())) != os.path.normcase(str(resolved))):
            return None
        return os.path.normcase(str(resolved))
    except (OSError, RuntimeError, ValueError):
        return None

_SENSITIVE_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"bearer\s+[A-Za-z0-9._~+/-]{20,}", re.IGNORECASE),
    re.compile(r"ghp_[A-Za-z0-9]{30,}"),
    re.compile(r"gho_[A-Za-z0-9]{30,}"),
    re.compile(r"(?:password|passwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token)\s*[:=]\s*[^\s,;]+", re.IGNORECASE),
    re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----", re.IGNORECASE),
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
]


def _redact_sensitive(text: str) -> str:
    if not text or not isinstance(text, str):
        return text
    res = text
    for pat in _SENSITIVE_PATTERNS:
        res = pat.sub("[REDACTED_SECRET]", res)
    return res


def _safe_capture_query(value: Any) -> bool:
    return (isinstance(value, str) and bool(value.strip()) and len(value) <= 512
            and all(32 <= ord(char) != 127 for char in value)
            and _redact_sensitive(value) == value
            and not re.search(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|https?://[^/\s]*:[^/\s]*@", value))


def _determine_split(key: str) -> str:
    val = int(hashlib.sha256(key.encode("utf-8")).hexdigest()[:8], 16) % 10
    if val == 9:
        return "test"
    if val == 8:
        return "val"
    return "train"


@dataclass(frozen=True)
class LayaTrainingSample:
    sample_id: str
    category: str
    state: dict[str, Any]
    questions: dict[str, str]
    expected: str
    gold: dict[str, float]
    label_source: str = "verified_receipt"
    prediction: str | None = None
    observed_outcome: str | None = None
    verification_receipt: dict[str, Any] | None = None
    human_label: str | None = None
    teacher_model: str | None = None
    split: str = "train"
    schema_version: int = 2
    timestamp: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DPOPairSample:
    pair_id: str
    category: str
    prompt: str
    chosen: str
    rejected: str
    verification_passed: bool
    metadata: dict[str, Any]
    split: str = "train"
    schema_version: int = 2
    timestamp: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RetrievalTripletSample:
    triplet_id: str
    query: str
    positive: str
    negative: str
    metadata: dict[str, Any]
    split: str = "train"
    schema_version: int = 2
    timestamp: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class LayaTrainingCollector:
    """Universal persistent collector for continuous self-improving dataset generation.

    Uses an asynchronous non-blocking memory queue with background batch writing
    and a bounded LRU ring buffer for deduplication to ensure zero request-thread latency.
    """

    def __init__(
        self,
        laya_inbox_path: str | Path | None = None,
        dpo_inbox_path: str | Path | None = None,
        triplet_inbox_path: str | Path | None = None,
        enabled: bool = False,
        *, mode: str = "metadata", personal_roots: list[str] | tuple[str, ...] = (),
        personal_code_roots: list[str] | tuple[str, ...] = (),
        manual_personal_roots: list[str] | tuple[str, ...] = (),
    ) -> None:
        self.enabled = bool(enabled)
        self.mode = mode if mode in ("metadata", "personal") else "metadata"
        manual_roots = frozenset(
            resolved for root in manual_personal_roots
            if (resolved := _canonical_personal_root(root)) is not None
        ) if self.enabled and self.mode == "personal" else frozenset()
        self._manual_personal_roots = manual_roots
        requested_roots = frozenset(
            resolved for root in (*personal_roots, *manual_personal_roots)
            if (resolved := _canonical_personal_root(root)) is not None
        ) if self.enabled and self.mode == "personal" else frozenset()
        # Typed Decision capture binds registered project roots independently of retrieval code paths.
        self._requested_personal_roots = requested_roots
        self.decision_personal_roots: frozenset[str] = frozenset()
        code_routes: dict[str, set[str]] = {}
        for item in personal_code_roots if requested_roots else ():
            code_root = _canonical_personal_root(item)
            if code_root is None:
                continue
            matches = [(root, _strict_relative(code_root, root)) for root in requested_roots]
            matches = [(root, relative) for root, relative in matches if relative is not None]
            if len(matches) == 1 and not _excluded_components(matches[0][1].parts):
                code_routes.setdefault(matches[0][0], set()).add(code_root)
        self._personal_code_routes = {root: frozenset(paths) for root, paths in code_routes.items()}
        self.personal_roots = frozenset(self._personal_code_routes)
        self.laya_inbox = Path(laya_inbox_path or "state/laya_training_inbox.jsonl")
        self.dpo_inbox = Path(dpo_inbox_path or "state/dpo_training_inbox.jsonl")
        self.triplet_inbox = Path(triplet_inbox_path or "state/retrieval_triplets.jsonl")
        self._lock = threading.Lock()
        self._laya_count = 0
        self._dpo_count = 0
        self._triplet_count = 0
        self._metadata_counts = {"laya": 0, "dpo": 0, "retrieval": 0}

        # Bounded LRU ring buffer for deduplication (O(1) lookup, fixed memory footprint)
        self._seen_hashes_queue: deque[str] = deque(maxlen=20000)
        self._seen_hashes_set: set[str] = set()

        # Asynchronous non-blocking queue & background worker
        self._queue: queue.Queue[tuple[Path | None, dict[str, Any]] | None] = queue.Queue(maxsize=128)
        self._stop_event = threading.Event()
        self._worker_thread: threading.Thread | None = None

        self._retrieval_store = None
        self._shared_embedding_counts = {"queued": 0, "persisted": 0, "duplicate": 0, "dropped": 0}
        self._candidate_counts = {"queued": 0, "persisted": 0, "duplicate": 0, "dropped": 0,
                                  "full_ranked_observations": 0, "full_ranked_documents": 0}
        self._candidate_skips: Counter[str] = Counter()
        self._candidate_omissions: Counter[str] = Counter()

    def restrict_personal_roots(self, registered_roots: Sequence[str | Path]) -> None:
        """Keep only configured roots that are registered and explicitly approved."""
        registered = frozenset(
            canonical for root in registered_roots
            if (canonical := _canonical_personal_root(root)) is not None
            and (Path(canonical).name.casefold() in _APPROVED_PERSONAL_ROOT_NAMES
                 or canonical in self._manual_personal_roots)
        )
        self.decision_personal_roots = self._requested_personal_roots & registered
        self._personal_code_routes = {
            root: paths for root, paths in self._personal_code_routes.items() if root in registered
        }
        self.personal_roots = frozenset(self._personal_code_routes)

    def bind_retrieval_store(self, store: Any) -> None:
        if not self.personal_roots or not store.state_store.enabled:
            return
        self._retrieval_store = store
        if self._worker_thread is None:
            self._worker_thread = threading.Thread(
                target=self._worker_loop, name="laya-collector-writer", daemon=True
            )
            self._worker_thread.start()

    def content_allowed(self, root: str | Path | None = None) -> bool:
        """Only a server-bound, verified code-row scope may write retrieval content."""
        scope = _CAPTURE_SCOPE.get()
        return bool(scope and scope[0] in self.personal_roots
                    and (root is None or _canonical_personal_root(root) == scope[0]))

    def typed_content_allowed(self, root: str | Path | None = None) -> bool:
        """Task/evidence content authorization is not yet available; remain metadata-only."""
        return False

    def _verified_code_path(
        self, root: str, row: tuple[str, int, int], *, check_metadata: bool = True,
        on_reject: Callable[[str], Any] | None = None,
    ) -> str | None:
        # The source records come from the server's indexed file table, not a
        # user's document payload. Check current file metadata, not content hashes.
        def reject(reason: str) -> None:
            if on_reject is not None:
                on_reject(reason)
            return None

        if not isinstance(row, (tuple, list)) or len(row) != 3:
            return reject("source_metadata_invalid")
        path, mtime_ns, size = row
        if (type(path) is not str or not path or "\\" in path or ":" in path
                or any(ord(char) < 32 or ord(char) == 127 for char in path)
                or type(mtime_ns) is not int or type(size) is not int or size < 0):
            return reject("source_metadata_invalid")
        relative = PurePosixPath(path)
        if (relative.is_absolute() or relative.as_posix() != path or ".." in relative.parts
                or _excluded_components(relative.parts) or relative.suffix.casefold() not in _CODE_EXTENSIONS
                or _SENSITIVE_FILENAME.search(relative.stem)
                or relative.stem.casefold().startswith("generated_")
                or relative.stem.casefold().endswith(("_generated", ".g", ".designer", ".min", ".bundle"))):
            return reject("source_path_excluded")
        original = Path(root).joinpath(*relative.parts)
        try:
            resolved = original.resolve(strict=True)
            canonical = os.path.normcase(str(resolved))
            if os.path.normcase(str(original.absolute())) != canonical or original.is_symlink():
                return reject("source_path_unverified")
            info = original.stat()
            if not stat.S_ISREG(info.st_mode):
                return reject("source_path_unverified")
            if check_metadata and (info.st_mtime_ns != mtime_ns or info.st_size != size):
                return reject("source_changed")
            if not any(_strict_relative(canonical, directory) is not None
                       for directory in self._personal_code_routes[root]):
                return reject("source_path_excluded")
            return path
        except (OSError, RuntimeError, ValueError):
            return reject("source_unavailable")

    @contextmanager
    def scoped_code_rows(self, root: str | Path | None, rows: Sequence[tuple[str, int, int]] = ()):
        # Only the RAG store's authoritatively bound ordinary indexed file rows
        # invoke this scope. All candidates must qualify; no partial teacher pair.
        canonical = _canonical_personal_root(root) if self.personal_roots and root is not None else None
        paths = (tuple(self._verified_code_path(canonical, row) for row in rows)
                 if canonical in self.personal_roots and 1 <= len(rows) <= 128 else ())
        scope = (canonical, paths) if paths and all(path is not None for path in paths) else None
        token = _CAPTURE_SCOPE.set(scope)
        try:
            yield
        finally:
            _CAPTURE_SCOPE.reset(token)

    def observe_metadata(self, kind: str) -> None:
        """Counts only, no request identifiers, text, hashes, timestamps or raw records."""
        if self.enabled and kind in self._metadata_counts:
            with self._lock:
                self._metadata_counts[kind] += 1

    def _allow_content(self, kind: str, root: str | Path | None) -> bool:
        allowed = self.content_allowed(root) if kind == "retrieval" else self.typed_content_allowed(root)
        if allowed:
            return True
        self.observe_metadata(kind)
        return False

    def _ensure_dirs(self) -> None:
        """Create storage directories if they do not exist."""
        if not self.enabled:
            return
        try:
            self.laya_inbox.parent.mkdir(parents=True, exist_ok=True)
            self.dpo_inbox.parent.mkdir(parents=True, exist_ok=True)
            self.triplet_inbox.parent.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            logger.debug("Failed ensuring directories for training collector: %s", exc)

    def _is_and_mark_seen(self, h: str) -> bool:
        """Check if hash was already recorded and register it in bounded LRU buffer."""
        with self._lock:
            if h in self._seen_hashes_set:
                return True
            if len(self._seen_hashes_queue) == self._seen_hashes_queue.maxlen:
                oldest = self._seen_hashes_queue.popleft()
                self._seen_hashes_set.discard(oldest)
            self._seen_hashes_queue.append(h)
            self._seen_hashes_set.add(h)
            return False

    def record_laya_decision(
        self,
        category: str,
        state: Mapping[str, Any],
        question_text: str,
        expected_choice: str,
        confidence_distribution: Mapping[str, float] | None = None,
        *,
        label_source: str | None = None,
        prediction: str | None = None,
        observed_outcome: str | None = None,
        verification_receipt: Mapping[str, Any] | None = None,
        human_label: str | None = None,
        teacher_model: str | None = None,
        split: str | None = None,
        root: str | Path | None = None,
    ) -> LayaTrainingSample | None:
        """Record one typed routing/context decision for Laya ModernBERT fine-tuning."""
        if not self._allow_content("laya", root):
            return None

        clean_question = _redact_sensitive(question_text)
        state_dict = {
            k: _redact_sensitive(v) if isinstance(v, str) else v
            for k, v in state.items()
        }
        receipt_dict = dict(verification_receipt) if verification_receipt is not None else None

        # Determine effective split (deterministic across repos/tasks)
        effective_split = split or _determine_split(f"{category}:{clean_question}")

        # LAH-014: Ground-truth contamination prevention.
        # Populate gold labels ONLY from verified test/retrieval-oracle/human correction.
        # Failed predictions or unverified model outputs must NEVER become gold truth.
        if receipt_dict is not None:
            if receipt_dict.get("passed", False):
                effective_source = label_source or "verified_receipt"
                effective_gold = dict(confidence_distribution or {expected_choice: 1.0})
                pred = prediction or expected_choice
                outcome = observed_outcome or "passed_verification"
            else:
                effective_source = label_source or "failed_verification"
                effective_gold = {}
                pred = prediction or expected_choice
                outcome = observed_outcome or "failed_verification"
        elif human_label:
            effective_source = label_source or "human_correction"
            effective_gold = {human_label: 1.0}
            expected_choice = human_label
            pred = prediction or expected_choice
            outcome = observed_outcome or "human_verified"
        elif label_source in ("retrieval_oracle", "oracle", "ground_truth", "synthetic_oracle"):
            effective_source = label_source
            effective_gold = dict(confidence_distribution or {expected_choice: 1.0})
            pred = prediction or expected_choice
            outcome = observed_outcome or "oracle_verified"
        else:
            effective_source = label_source or "model_prediction"
            pred = prediction or expected_choice
            outcome = observed_outcome or "unverified_prediction"
            effective_gold = {}

        raw_repr = f"{category}:{clean_question}:{expected_choice}:{effective_source}:{sorted(state_dict.items())}"
        h = hashlib.sha256(raw_repr.encode("utf-8")).hexdigest()
        sid = f"laya_{h[:16]}"

        sample = LayaTrainingSample(
            sample_id=sid,
            category=category,
            state=state_dict,
            questions={"category": category, "query": clean_question},
            expected=expected_choice,
            gold=effective_gold,
            label_source=effective_source,
            prediction=pred,
            observed_outcome=outcome,
            verification_receipt=receipt_dict,
            human_label=human_label,
            teacher_model=teacher_model,
            split=effective_split,
            schema_version=2,
            timestamp=time.time(),
        )

        if self._is_and_mark_seen(h):
            return sample

        with self._lock:
            self._laya_count += 1

        try:
            self._queue.put_nowait((self.laya_inbox, sample.to_dict()))
        except queue.Full:
            logger.debug("Laya collector queue full, dropping sample")

        return sample

    def record_dpo_pair(
        self,
        category: str,
        prompt: str,
        chosen: str,
        rejected: str,
        verification_passed: bool = True,
        metadata: Mapping[str, Any] | None = None,
        split: str | None = None,
        *, root: str | Path | None = None,
    ) -> DPOPairSample | None:
        """Record a chosen vs rejected code pair derived from verification receipts."""
        if not self._allow_content("dpo", root):
            return None

        clean_prompt = _redact_sensitive(prompt)
        clean_chosen = _redact_sensitive(chosen)
        clean_rejected = _redact_sensitive(rejected)
        meta = dict(metadata or {})
        if not verification_passed:
            meta["failed_verification"] = True
        effective_split = split or _determine_split(clean_prompt)

        raw_repr = f"{category}:{clean_prompt[:100]}:{clean_chosen[:100]}:{clean_rejected[:100]}"
        h = hashlib.sha256(raw_repr.encode("utf-8")).hexdigest()
        pid = f"dpo_{h[:16]}"

        sample = DPOPairSample(
            pair_id=pid,
            category=category,
            prompt=clean_prompt,
            chosen=clean_chosen,
            rejected=clean_rejected,
            verification_passed=verification_passed,
            metadata=meta,
            split=effective_split,
            schema_version=2,
            timestamp=time.time(),
        )

        if self._is_and_mark_seen(h):
            return sample

        with self._lock:
            self._dpo_count += 1

        try:
            self._queue.put_nowait((self.dpo_inbox, sample.to_dict()))
        except queue.Full:
            logger.debug("DPO collector queue full, dropping sample")

        return sample

    def record_retrieval_triplet(self, *args: Any, **kwargs: Any) -> None:
        """Retired unbound teacher pair intake: never write training labels."""
        self.observe_metadata("retrieval")
        return None

    @staticmethod
    def capture_query_allowed(query: Any) -> bool:
        return _safe_capture_query(query)

    @property
    def retrieval_capture_enabled(self) -> bool:
        return self._retrieval_store is not None and not self._stop_event.is_set()

    def _skip_retrieval_candidate(self, reason: str) -> bool:
        """Volatile counters of internal decision codes only; never rows or identifiers."""
        if self.enabled and self.mode == "personal":
            code = reason if reason in _CANDIDATE_SKIP_REASONS else "decision_unavailable"
            with self._lock:
                self._candidate_skips[code] += 1
        return False

    def _omit_retrieval_source(self, reason: str) -> bool:
        """Count excluded source/chunk gates separately from whole-attempt skips."""
        if self.enabled and self.mode == "personal":
            code = reason if reason in _CANDIDATE_SKIP_REASONS else "decision_unavailable"
            with self._lock:
                self._candidate_omissions[code] += 1
        return False

    def _retrieval_row_qualified(self, canonical: str, row: tuple, reject: Callable[[str], Any] | None) -> bool:
        if not (isinstance(row, (tuple, list)) and len(row) == 4
                and type(row[3]) is str and re.fullmatch(r"[a-f0-9]{40}", row[3])):
            if reject is not None:
                reject("source_identity_unavailable")
            return False
        return self._verified_code_path(canonical, row[:3], on_reject=reject) is not None

    def can_stage_retrieval(self, root: str | Path | None, rows: Sequence[tuple], *, observe_skip: bool = False) -> bool:
        canonical = _canonical_personal_root(root) if root is not None and self.retrieval_capture_enabled else None
        reject = self._skip_retrieval_candidate if observe_skip else None
        if canonical not in self.personal_roots:
            return reject("scope_unavailable") if reject else False
        if not 1 <= len(rows) <= 128:
            return reject("source_binding_unavailable") if reject else False
        return all(self._retrieval_row_qualified(canonical, row, reject) for row in rows)

    def qualified_retrieval_sources(self, root: str | Path, rows: Sequence[tuple]) -> dict[str, tuple]:
        """Individually qualify ordinary source rows inside one authorized workspace."""
        canonical = _canonical_personal_root(root) if self.retrieval_capture_enabled else None
        if canonical not in self.personal_roots or not 1 <= len(rows) <= 128:
            return {}
        qualified: dict[str, tuple] = {}
        for row in rows:
            if self._retrieval_row_qualified(canonical, row, self._omit_retrieval_source):
                if row[0] in qualified:
                    return {}  # Ambiguous path provenance, never choose one silently.
                qualified[row[0]] = row
        return qualified

    @staticmethod
    def _rank_spread_positions(count: int) -> list[int]:
        return sorted(set(range(min(4, count))) | set(range(max(0, count-4), count))
                      | set(range(max(0, count//2-2), min(count, count//2+2))))

    def _queue_shared_embedding(self, sample: dict[str, Any]) -> bool:
        """Queue a source-bound observation for persistence, without running a teacher."""
        if (not self.retrieval_capture_enabled or self._retrieval_store is None
                or self._retrieval_store.model_pipeline is None):
            return False
        with self._lock:
            if self._stop_event.is_set():
                return False
            try:
                self._queue.put_nowait((None, {"_shared_embedding_sample": sample}))
            except queue.Full:
                self._shared_embedding_counts["dropped"] += 1
                return False
            self._shared_embedding_counts["queued"] += 1
        return True

    def record_retrieval_candidate(self, root: str | Path, query: str, candidates: Sequence[Mapping],
                                   rows: Sequence[tuple], ranking: Sequence[Mapping], teacher: Mapping,
                                   *, verified_indices: Sequence[int] | None = None) -> bool:
        """Stage a source-bound sample of one complete document-level teacher ranking.

        Only the RAG binder supplies verified_indices, after checking the exact
        current indexed chunks. A direct unqualified call retains its strict
        all-source contract. Excluded candidates never enter the review payload.
        """
        from .retrieval_candidates import digest, observation_identity
        if not _safe_capture_query(query):
            return self._skip_retrieval_candidate("query_rejected")
        canonical = _canonical_personal_root(root) if self.retrieval_capture_enabled else None
        if canonical not in self.personal_roots:
            return self._skip_retrieval_candidate("scope_unavailable")
        count = len(candidates)
        if not 2 <= count <= 128 or len(ranking) != count:
            return self._skip_retrieval_candidate("ranking_incomplete")
        if (any(not isinstance(item, Mapping)
                or type(item.get("index")) is not int or type(item.get("score")) not in (int, float)
                or not math.isfinite(item["score"]) for item in ranking)
                or {item["index"] for item in ranking} != set(range(count))
                or any(a["score"] < b["score"] for a, b in zip(ranking, ranking[1:]))):
            return self._skip_retrieval_candidate("ranking_unverified")
        # Only bounded actual provider identifiers, never arbitrary client metadata.
        teacher_info = {key: value for key in ("model", "backend", "device", "ranking_protocol", "query_variant")
                        if isinstance(value := teacher.get(key), str) and len(value) <= 128
                        and re.fullmatch(r"[A-Za-z0-9_./:+ -]+", value)}
        if any(not teacher_info.get(key) or teacher_info[key].strip().casefold() in {"unknown", "none", "unavailable"}
               for key in ("model", "backend", "device")):
            return self._skip_retrieval_candidate("teacher_identity_unavailable")
        partial_allowed = verified_indices is not None
        if partial_allowed:
            if (not 2 <= len(verified_indices) <= count
                    or any(type(i) is not int or not 0 <= i < count for i in verified_indices)
                    or len(set(verified_indices)) != len(verified_indices)):
                return self._skip_retrieval_candidate("insufficient_verified_documents")
            verified = set(verified_indices)
            # Recheck each path's authorization and current metadata after the
            # teacher call. A path that changed during inference is omitted.
            bound = self.qualified_retrieval_sources(root, rows)
        else:
            if not self.can_stage_retrieval(root, rows, observe_skip=True):
                return False
            bound = {row[0]: row for row in rows}
            verified = set(range(count))
            if {v.get("path") for v in candidates} != set(bound):
                return self._skip_retrieval_candidate("ranking_unverified")
        with self._lock:
            self._candidate_counts["full_ranked_observations"] += 1
            self._candidate_counts["full_ranked_documents"] += count
        source_bound = [(rank, item, candidates[item["index"]]) for rank, item in enumerate(ranking)
                        if item["index"] in verified and candidates[item["index"]].get("path") in bound]
        source_count = len(source_bound)
        if source_count < 2:
            return self._skip_retrieval_candidate("insufficient_verified_documents")
        # In a partial RAG sample select from the eligible ranks (not arbitrary
        # positions in the excluded slate). The original absolute rank survives.
        if not partial_allowed:
            source_bound = [source_bound[i] for i in self._rank_spread_positions(source_count)]
        reviewable, seen = [], set()
        for rank, item, candidate in source_bound:
            path, mtime, size, source_sha1 = bound[candidate["path"]]
            excerpt = candidate.get("text")
            chunk_hash, chunk = candidate.get("content_hash"), candidate.get("chunk_no")
            if (not isinstance(excerpt, str) or not excerpt.strip() or len(excerpt.encode("utf-8")) > 8192
                    or _redact_sensitive(excerpt) != excerpt or "\x00" in excerpt
                    or re.search(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", excerpt)
                    or type(chunk) is not int or chunk < 0 or not isinstance(chunk_hash, str)
                    or not re.fullmatch(r"[0-9a-f]{40,64}", chunk_hash)):
                if not partial_allowed:
                    return self._skip_retrieval_candidate("excerpt_rejected")
                self._omit_retrieval_source("excerpt_rejected")
                continue
            doc = {"path": path, "chunk_no": chunk, "chunk_hash": chunk_hash, "text": excerpt,
                   "source_sha1": source_sha1, "mtime_ns": mtime, "size": size}
            doc["document_id"] = digest([canonical, path, source_sha1, chunk, chunk_hash, excerpt])
            if doc["document_id"] in seen:
                if not partial_allowed:
                    return self._skip_retrieval_candidate("document_identity_duplicate")
                self._omit_retrieval_source("document_identity_duplicate")
                continue
            seen.add(doc["document_id"])
            reviewable.append((doc, {"rank": rank, "score": item["score"]}))
        if len(reviewable) < 2:
            return self._skip_retrieval_candidate("insufficient_verified_documents")
        chosen = ([reviewable[i] for i in self._rank_spread_positions(len(reviewable))]
                  if partial_allowed else reviewable)
        documents = sorted((doc for doc, _ in chosen), key=lambda d: d["document_id"])
        hints = {doc["document_id"]: hint for doc, hint in chosen}
        collection_scope = {"kind": "partial" if len(documents) < count else "complete",
                            "teacher_documents": count, "source_verified_documents": source_count,
                            "reviewable_documents": len(reviewable), "retained_documents": len(documents),
                            "full_rank_verified": True}
        observation = {"repository_scope": canonical, "query": query, "documents": documents,
                       "teacher": {**teacher_info, "ranking": hints}, "collection_scope": collection_scope,
                       "candidate_id": observation_identity(canonical, query, documents)}
        with self._lock:
            if self._stop_event.is_set():
                self._candidate_skips["capture_stopped"] += 1
                return False
            try:
                self._queue.put_nowait((None, observation))
            except queue.Full:
                self._candidate_counts["dropped"] += 1
                return False
            self._candidate_counts["queued"] += 1
        return True

    def _worker_loop(self) -> None:
        """Background daemon loop batching writes to disk."""
        batch: list[tuple[Path | None, dict[str, Any]]] = []
        while not self._stop_event.is_set() or not self._queue.empty() or batch:
            try:
                if not batch:
                    try:
                        item = self._queue.get(timeout=0.2)
                        if item is None:
                            self._queue.task_done()
                            break
                        batch.append(item)
                    except queue.Empty:
                        pass

                while len(batch) < 64:
                    try:
                        item = self._queue.get_nowait()
                        if item is None:
                            self._queue.task_done()
                            break
                        batch.append(item)
                    except queue.Empty:
                        break

                if batch:
                    self._write_batch(batch)
                    for _ in batch:
                        self._queue.task_done()
                    batch.clear()

            except Exception as exc:
                logger.debug("Error in training collector worker loop: %s", exc)
                time.sleep(0.05)

    def _write_batch(self, batch: list[tuple[Path | None, dict[str, Any]]]) -> None:
        """Batch write formatted samples grouped by inbox target file."""
        grouped: dict[Path, list[str]] = {}
        for path, data in batch:
            if path is None and "_shared_embedding_sample" in data:
                try:
                    pipeline = self._retrieval_store.model_pipeline
                    disposition = _persist_shared_embedding(pipeline, data["_shared_embedding_sample"])
                except Exception:
                    disposition = "dropped"
                with self._lock:
                    self._shared_embedding_counts[disposition] += 1
                continue
            if path is None:
                try:
                    disposition = self._retrieval_store.insert(data)
                except Exception:
                    disposition = "dropped"
                with self._lock:
                    self._candidate_counts[disposition] += 1
                continue
            grouped.setdefault(path, []).append(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n")

        for path, lines in grouped.items():
            try:
                with open(path, "a", encoding="utf-8") as f:
                    f.writelines(lines)
            except Exception as exc:
                logger.debug("Failed writing batch to %s: %s", path, exc)

    def flush(self, timeout: float = 2.0) -> bool:
        """Wait until all queued samples are persisted to disk."""
        if not self.enabled:
            return True
        deadline = time.monotonic() + max(0.05, float(timeout))
        while time.monotonic() < deadline:
            if self._queue.unfinished_tasks == 0:
                return True
            time.sleep(0.01)
        return self._queue.unfinished_tasks == 0

    def close(self, timeout: float = 5.0) -> bool:
        """Stop intake, drain pending observations, report unresolved writes."""
        with self._lock:
            self._stop_event.set()
        worker = self._worker_thread
        if worker is not None and worker.is_alive():
            worker.join(timeout=max(0.0, timeout))
        return (worker is None or not worker.is_alive()) and self._queue.unfinished_tasks == 0

    def get_stats(self) -> dict[str, Any]:
        """Return cumulative training samples collected in session."""
        with self._lock:
            return {
                "enabled": self.enabled,
                "mode": self.mode if self.enabled else "off",
                # Configuration readiness only. Each request still requires a verified scope.
                "retrieval_capture_gate": (
                    "disabled" if not self.enabled else
                    "personal_mode_required" if self.mode != "personal" else
                    "authorized_scope_required" if not self.personal_roots else
                    "stopped" if self._stop_event.is_set() else
                    "store_unavailable" if self._retrieval_store is None else
                    "scope_configured"
                ),
                "metadata_observations": dict(self._metadata_counts),
                "authorized_personal_roots_count": len(self.personal_roots),
                "authorized_personal_code_roots_count": sum(len(v) for v in self._personal_code_routes.values()),
                "laya_samples_collected": self._laya_count,
                "dpo_pairs_collected": self._dpo_count,
                "retrieval_triplets_collected": self._triplet_count,
                "shared_embedding_capture": dict(self._shared_embedding_counts),
                "retrieval_candidates": {**self._candidate_counts, "capture_ready": self.retrieval_capture_enabled,
                                         "skipped": dict(self._candidate_skips), "omitted": dict(self._candidate_omissions)},
                "total_samples": self._laya_count + self._dpo_count + self._triplet_count,
                "laya_inbox_path": str(self.laya_inbox),
                "dpo_inbox_path": str(self.dpo_inbox),
                "triplet_inbox_path": str(self.triplet_inbox),
                "queue_pending": self._queue.qsize() if self.enabled else 0,
            }
