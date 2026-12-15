from __future__ import annotations

import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from contextlib import ExitStack
from contextvars import copy_context
from typing import Any

from .cache import SQLiteCache, SingleFlightGroup, SingleFlightWaitCancelled, TieredCache, stable_hash
from .priority_gate import CooperativePriorityGate
from .accelerators import automatic_embedding_candidates, openvino_cache_dir, openvino_device_candidates
from .state_paths import configured_state_dir
from .model_lifecycle import acquire_locks, load_model, release_model, uses_torch_cuda
from .execution_admission import installed_policy, request_budgeted
from .request_budget import BudgetExceededError, current_execution_budget
from .auxiliary_execution import (
    AuxiliaryAdmissionError, admit_auxiliary, auxiliary_call, auxiliary_identity,
    auxiliary_model_tokens, auxiliary_preflight, auxiliary_timeout, auxiliary_tokens, check_auxiliary_budget, run_auxiliary_shared,
)

_SNAPSHOT_MAX_BYTES = 2 * 1024 * 1024 * 1024
_SNAPSHOT_MAX_FILES = 8192
_DEFERRED_RELEASE_ATTEMPTS = 30
_DEFERRED_RELEASE_WAIT_SECONDS = 0.1
_RERANKER_DEADLINE_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="reranker-deadline")
_RERANKER_DEADLINE_ADMISSION = threading.BoundedSemaphore(4)


class _QualificationRevoked(RuntimeError):
    pass


def _deadline_expired(deadline: float | None) -> bool:
    return deadline is not None and time.perf_counter() >= deadline


def _deadline_failure() -> dict[str, Any]:
    return {"success": False, "error_code": "deadline_exceeded",
            "error": "reranker request deadline was exceeded", "retryable": True, "results": []}


def _cancelled_result() -> dict[str, Any]:
    return {"success": False, "cancelled": True, "terminal": True,
            "retryable": False, "error": "reranker request was cancelled", "results": []}


def _bounded_rerank(reranker: Any, query: str, documents: list[str], options: dict[str, Any],
                    deadline: float | None, cancel_event: Any | None) -> dict[str, Any]:
    while True:
        if cancel_event is not None and cancel_event.is_set():
            return _cancelled_result()
        remaining = deadline - time.perf_counter() if deadline is not None else 0.05
        if deadline is not None and remaining <= 0:
            return _deadline_failure()
        if _RERANKER_DEADLINE_ADMISSION.acquire(timeout=min(remaining, 0.05)):
            break

    try:
        context = copy_context()

        def execute() -> dict[str, Any]:
            if deadline is None:
                return reranker.rerank(query, documents, **options)
            from .monotonic_deadline import MonotonicDeadline, deadline_scope

            with deadline_scope(MonotonicDeadline.from_deadline(deadline)):
                return reranker.rerank(query, documents, **options)

        future = _RERANKER_DEADLINE_EXECUTOR.submit(context.run, execute)
    except Exception:
        _RERANKER_DEADLINE_ADMISSION.release()
        raise
    future.add_done_callback(lambda _future: _RERANKER_DEADLINE_ADMISSION.release())

    def accepted_result(result: Any) -> dict[str, Any]:
        if cancel_event is not None and cancel_event.is_set():
            return _cancelled_result()
        if _deadline_expired(deadline):
            return _deadline_failure()
        return result if isinstance(result, dict) else {"success": False, "error": "reranker failed"}

    while True:
        if cancel_event is not None and cancel_event.is_set():
            future.cancel()
            return _cancelled_result()
        remaining = deadline - time.perf_counter() if deadline is not None else 0.05
        if deadline is not None and remaining <= 0:
            future.cancel()
            return _deadline_failure()
        try:
            result = future.result(timeout=min(remaining, 0.05))
            return accepted_result(result)
        except FutureTimeoutError:
            if future.done():
                return accepted_result(future.result())


def _package_version(name: str) -> str:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return "unavailable"


def _snapshot_digest_info(snapshot: Path, *, max_bytes: int = _SNAPSHOT_MAX_BYTES) -> tuple[str, int] | None:
    """Hash a bounded local snapshot, rejecting unsafe links and concurrent edits."""
    try:
        if snapshot.is_symlink():
            return None
        root = snapshot.resolve(strict=True)
        if not root.is_dir():
            return None
        allowed_root = root.parent.parent.resolve(strict=True) if root.parent.name == "snapshots" else root
        if os.path.commonpath((str(allowed_root), str(root))) != str(allowed_root):
            return None
        entries: list[dict[str, Any]] = []
        total_bytes = 0
        for directory, dirs, files in os.walk(root, topdown=True, followlinks=False):
            base = Path(directory)
            for name in dirs:
                child = base / name
                if child.is_symlink():
                    return None
            dirs.sort()
            for name in sorted(files):
                path = base / name
                resolved = path.resolve(strict=True)
                if os.path.commonpath((str(allowed_root), str(resolved))) != str(allowed_root):
                    return None
                before = resolved.stat()
                if not resolved.is_file():
                    return None
                total_bytes += before.st_size
                if len(entries) >= _SNAPSHOT_MAX_FILES or total_bytes > max_bytes:
                    return None
                digest = hashlib.sha256()
                with resolved.open("rb") as source:
                    opened = os.fstat(source.fileno())
                    if (opened.st_size, opened.st_mtime_ns, opened.st_ino) != (
                        before.st_size, before.st_mtime_ns, before.st_ino,
                    ):
                        return None
                    for chunk in iter(lambda: source.read(1024 * 1024), b""):
                        digest.update(chunk)
                    after = os.fstat(source.fileno())
                final = resolved.stat()
                identity_before = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
                if identity_before != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
                    return None
                if identity_before != (final.st_dev, final.st_ino, final.st_size, final.st_mtime_ns):
                    return None
                entries.append({"path": path.relative_to(root).as_posix(), "size": before.st_size,
                                "sha256": digest.hexdigest()})
        if not entries:
            return None
        payload = json.dumps(entries, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest(), total_bytes
    except (OSError, ValueError, RuntimeError):
        return None


def _snapshot_digest(snapshot: Path) -> str | None:
    info = _snapshot_digest_info(snapshot)
    return info[0] if info is not None else None


def _safe_int(val: Any, default: int, min_val: int = 0) -> int:
    if val is None or isinstance(val, bool):
        return default
    try:
        if isinstance(val, float) and not math.isfinite(val):
            return default
        i = int(val)
        return max(min_val, i)
    except (ValueError, TypeError, OverflowError):
        return default


class Reranker:
    def __init__(self, config: dict[str, Any] | None = None, *, training_collector: Any = None):
        cfg = config if isinstance(config, dict) else {}
        self.config = cfg
        self.training_collector = training_collector
        models_cfg = cfg.get("models", {}) if isinstance(cfg.get("models"), dict) else {}
        features_cfg = cfg.get("features", {}) if isinstance(cfg.get("features"), dict) else {}
        cpu_cfg = cfg.get("cpu_retrieval", {}) if isinstance(cfg.get("cpu_retrieval"), dict) else {}
        cache_cfg = cfg.get("cache", {}) if isinstance(cfg.get("cache"), dict) else {}

        raw_model = models_cfg.get("reranker")
        self.model_name = str(raw_model or "BAAI/bge-reranker-base").replace("\x00", "").strip() or "BAAI/bge-reranker-base"
        self.device = str(models_cfg.get("reranker_device", "cpu")).replace("\x00", "").strip() or "cpu"
        self.backend = str(models_cfg.get("reranker_backend", "torch")).replace("\x00", "").strip().lower() or "torch"
        self.active_backend: str | None = None
        self.active_device: str | None = None
        self._candidates: list[tuple[str, str]] | None = None
        self._candidate_index = -1
        self.enabled = bool(features_cfg.get("reranker", True))
        self.batch_size = max(1, _safe_int(cpu_cfg.get("reranker_batch_size"), 16))
        self.max_length = max(128, _safe_int(cpu_cfg.get("reranker_max_length"), 1024))
        self._model = None
        self._snapshot_path: Path | None = None
        self._loaded_model_path: str | None = None
        self._snapshot_digest_value: str | None = None
        self._runtime_fingerprint_value: str | None = None
        # Set only when the runtime's actual ONNX session artifact has been
        # independently bound to the route attestation. The current
        # CrossEncoder loader does not expose that proof.
        self._loaded_onnx_artifact_sha256: str | None = None
        self._load_lock = threading.Lock()
        self._predict_lock = threading.Lock()
        self._cpu_gate = CooperativePriorityGate(_safe_int(cpu_cfg.get("foreground_priority"), 3))
        self._load_error: str | None = None
        self._load_error_time: float = 0.0
        self._fallback_reason: str | None = None
        self.flight_group = SingleFlightGroup(shards=16, default_timeout_seconds=60.0)
        self._gpu_reservation_path = configured_state_dir(cfg) / "external-gpu-reservation"
        from .external_gpu_reservation import ExternalGpuReservationStore

        self._gpu_reservation_store = ExternalGpuReservationStore(self._gpu_reservation_path)
        self.cache_enabled = bool(cache_cfg.get("reranker", True))
        self.cache = TieredCache(
            SQLiteCache(
                configured_state_dir(cfg) / "cache.sqlite",
                namespace=f"rerank:{self.model_name}",
                ttl_seconds=_safe_int(cache_cfg.get("reranker_ttl_seconds"), 14 * 86400),
                max_entries=_safe_int(cache_cfg.get("reranker_max_entries"), 100_000),
            ),
            l1_entries=_safe_int(cache_cfg.get("l1_reranker_entries"), 4096),
            l1_ttl_seconds=_safe_int(cache_cfg.get("l1_reranker_ttl_seconds"), 3600),
        )
        self._cache_hits = 0
        self._computed = 0
        self._execution_local = threading.local()
        self._prewarm_request_lock = threading.Lock()
        self._prewarm_request_thread: threading.Thread | None = None
        self._prewarm_pending: dict[str, Any] | None = None
        self._prewarm_waiting_release: dict[str, Any] | None = None
        self._prewarm_attempted_generations: list[str] = []
        self._prewarm_request_state: dict[str, Any] = {"state": "idle"}
        self._release_state_lock = threading.Lock()
        self._release_pending = False
        self._deferred_cleanup_thread: threading.Thread | None = None
        self._deferred_cleanup_state = "idle"

    def set_training_collector(self, collector: Any) -> None:
        self.training_collector = collector

    def is_enabled(self) -> bool:
        return self.enabled

    def is_loaded(self) -> bool:
        return self._model is not None and not self._release_is_pending()

    def prewarm(self, qualification: dict[str, Any] | None = None) -> bool:
        """Load the configured local reranker through the normal resource path."""
        if not self.enabled or self._release_is_pending():
            return False
        return self._ensure_model()

    def _qualification_required(self) -> bool:
        return False

    def active_model_name(self) -> str:
        return self.model_name

    def active_model_digest(self) -> str | None:
        return self._snapshot_digest_value if self.is_loaded() else None

    def active_runtime_fingerprint(self) -> str | None:
        return self._runtime_fingerprint_value if self.is_loaded() else None

    def _runtime_fingerprint(self, backend: str, device: str) -> str:
        packages = ["sentence-transformers", "transformers"]
        if backend == "torch":
            packages.append("torch")
        elif backend == "openvino":
            packages.append("optimum-intel")
        elif backend.startswith("onnx-"):
            packages.append("onnxruntime")
        identity = {
            "backend": backend, "device": str(device).casefold(),
            "max_length": self.max_length, "batch_size": self.batch_size,
            "packages": {name: _package_version(name) for name in packages},
        }
        payload = json.dumps(identity, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _configured_qualification(self) -> dict[str, Any] | None:
        if not isinstance(self.config, dict):
            return None
        try:
            from .model_capability_matrix import load_assist_manifest

            manifest = load_assist_manifest(self.config)
            self.config["_assist_manifest"] = manifest
        except Exception:
            return None
        capabilities = manifest.get("capabilities", {}) if isinstance(manifest, dict) else {}
        cell = capabilities.get("reranking", {}) if isinstance(capabilities, dict) else {}
        routes = cell.get("routes", []) if isinstance(cell, dict) and cell.get("state") == "green" else []
        route = next((route for route in routes if isinstance(route, dict)
                      and route.get("model") == self.model_name
                      and isinstance(route.get("model_digest"), str)), None) if isinstance(routes, list) else None
        if route is None:
            return None
        return {**route, "generation_id": manifest.get("generation_id")}

    @staticmethod
    def _qualification_key(qualification: dict[str, Any]) -> str:
        keys = ("generation_id", "model", "model_digest", "receipt_id", "host_fingerprint",
                "runtime_fingerprint", "backend", "device", "max_candidates", "max_length",
                "onnx_artifact_sha256", "onnx_export_contract", "onnx_export_contract_id",
                "onnx_export_contract_sha256")
        return stable_hash({key: qualification.get(key) for key in keys})

    @classmethod
    def _same_qualification(cls, left: Any, right: Any) -> bool:
        return (isinstance(left, dict) and isinstance(right, dict)
                and cls._qualification_key(left) == cls._qualification_key(right))

    def _active_route_matches(self, qualification: dict[str, Any]) -> bool:
        qualified_backend = str(qualification.get("backend") or "").casefold()
        if qualified_backend == "onnx" or qualified_backend.startswith("onnx-"):
            expected_artifact = qualification.get("onnx_artifact_sha256")
            if (type(expected_artifact) is not str
                    or not re.fullmatch(r"[0-9a-f]{64}", expected_artifact)
                    or self._loaded_onnx_artifact_sha256 != expected_artifact):
                return False
        return bool(
            self.is_loaded()
            and self._snapshot_digest_value == qualification.get("model_digest")
            and self._runtime_fingerprint_value == qualification.get("runtime_fingerprint")
            and self.active_backend == qualification.get("backend")
            and str(self.active_device or "").casefold() == str(qualification.get("device") or "").casefold()
        )

    def _release_is_pending(self) -> bool:
        with self._release_state_lock:
            return self._release_pending

    def _queue_deferred_release(self) -> None:
        with self._release_state_lock:
            self._release_pending = True
            self._deferred_cleanup_state = "pending"
            if self._deferred_cleanup_thread is not None and self._deferred_cleanup_thread.is_alive():
                return
            worker = threading.Thread(target=self._deferred_release_worker,
                                      name="reranker-deferred-release", daemon=True)
            self._deferred_cleanup_thread = worker
            worker.start()

    def _deferred_release_worker(self) -> None:
        try:
            for _attempt in range(_DEFERRED_RELEASE_ATTEMPTS):
                if not self._release_is_pending():
                    return
                if self.release(timeout_seconds=0.1):
                    with self._release_state_lock:
                        self._deferred_cleanup_state = "released"
                    self._resume_qualified_prewarm_after_release()
                    return
                if self._model is None:
                    with self._release_state_lock:
                        self._release_pending = False
                        self._deferred_cleanup_state = "released"
                    return
                threading.Event().wait(_DEFERRED_RELEASE_WAIT_SECONDS)
            with self._release_state_lock:
                if self._release_pending:
                    self._deferred_cleanup_state = "pending_timeout"
        finally:
            with self._release_state_lock:
                self._deferred_cleanup_thread = None

    def deferred_cleanup_status(self) -> str:
        with self._release_state_lock:
            return self._deferred_cleanup_state

    def _resume_qualified_prewarm_after_release(self) -> None:
        """Resume one generation parked behind a physical release."""
        with self._prewarm_request_lock:
            qualification = self._prewarm_waiting_release
            if qualification is None:
                return
            if self._prewarm_request_thread is not None and self._prewarm_request_thread.is_alive():
                return
            self._prewarm_waiting_release = None
            self._prewarm_pending = qualification
            self._prewarm_request_state = {
                "state": "queued", "generation_id": qualification.get("generation_id")
            }
            thread = threading.Thread(target=self._run_qualified_prewarm,
                                      name="reranker-qualified-prewarm", daemon=True)
            self._prewarm_request_thread = thread
            thread.start()

    def _park_qualified_prewarm_for_release(self, qualification: dict[str, Any], key: str) -> None:
        with self._prewarm_request_lock:
            self._prewarm_attempted_generations = [
                attempted for attempted in self._prewarm_attempted_generations if attempted != key
            ]
            self._prewarm_waiting_release = dict(qualification)
            self._prewarm_request_state = {
                "state": "waiting_release", "generation_id": qualification.get("generation_id")
            }
            self._prewarm_request_thread = None
        # Close the race where release completed after the failed lock acquire
        # but before the waiting generation was recorded.
        if not self._release_is_pending():
            self._resume_qualified_prewarm_after_release()

    def _qualification_is_live(self, qualification: dict[str, Any] | None) -> bool:
        if qualification is None:
            return not self._qualification_required()
        current = self._configured_qualification()
        return self._same_qualification(current, qualification) and self._active_route_matches(qualification)

    def request_qualified_prewarm(self, qualification: dict[str, Any]) -> str:
        """Queue one bounded background load per evidence generation.

        A single worker owns model loading. While it runs, a newer generation
        replaces the one pending item. Failed generations are not retried on
        every search; new evidence creates a new key and may be attempted.
        """
        if not isinstance(qualification, dict):
            return "unqualified"
        current = self._configured_qualification()
        if not self._same_qualification(current, qualification):
            return "revoked"
        key = self._qualification_key(current)
        if self._active_route_matches(current):
            return "ready"
        with self._prewarm_request_lock:
            if self._prewarm_waiting_release is not None:
                waiting_key = self._qualification_key(self._prewarm_waiting_release)
                if key == waiting_key:
                    return "waiting_release"
                # Keep only the newest qualified generation while the prior
                # model is physically busy and cannot yet be detached.
                self._prewarm_waiting_release = dict(current)
                self._prewarm_request_state = {
                    "state": "waiting_release", "generation_id": current.get("generation_id")
                }
                return "waiting_release"
            if key in self._prewarm_attempted_generations:
                return str(self._prewarm_request_state.get("state", "failed"))
            self._prewarm_pending = dict(current)
            self._prewarm_request_state = {"state": "queued", "generation_id": current.get("generation_id")}
            if self._prewarm_request_thread is None or not self._prewarm_request_thread.is_alive():
                thread = threading.Thread(target=self._run_qualified_prewarm, name="reranker-qualified-prewarm", daemon=True)
                self._prewarm_request_thread = thread
                thread.start()
        return "queued"

    def qualified_prewarm_status(self) -> dict[str, Any]:
        with self._prewarm_request_lock:
            state = dict(self._prewarm_request_state)
        state["cleanup_state"] = self.deferred_cleanup_status()
        return state

    def _run_qualified_prewarm(self) -> None:
        while True:
            with self._prewarm_request_lock:
                qualification = self._prewarm_pending
                self._prewarm_pending = None
                if qualification is None:
                    self._prewarm_request_thread = None
                    return
                key = self._qualification_key(qualification)
            try:
                current = self._configured_qualification()
                if not self._same_qualification(current, qualification):
                    loaded = False
                else:
                    if self._model is not None and not self._active_route_matches(qualification):
                        if not self.release(timeout_seconds=0.1):
                            if self._release_is_pending():
                                self._park_qualified_prewarm_for_release(qualification, key)
                                return
                            loaded = False
                        else:
                            loaded = False
                    else:
                        loaded = False
                    if not self._release_is_pending() and self._model is None:
                        with self._prewarm_request_lock:
                            if key not in self._prewarm_attempted_generations:
                                self._prewarm_attempted_generations.append(key)
                                del self._prewarm_attempted_generations[:-32]
                            self._prewarm_request_state = {
                                "state": "loading", "generation_id": qualification.get("generation_id")
                            }
                        current = self._configured_qualification()
                        loaded = self._same_qualification(current, qualification) and self.prewarm(current)
                current_after = self._configured_qualification()
                if not self._same_qualification(current_after, qualification):
                    if self._active_route_matches(qualification):
                        self.release()
                    loaded = False
                    state = "revoked"
                elif not loaded and self._release_is_pending():
                    self._park_qualified_prewarm_for_release(qualification, key)
                    return
                else:
                    state = "ready" if loaded and self._active_route_matches(qualification) else "failed"
            except Exception:
                try:
                    if self._active_route_matches(qualification):
                        self.release()
                except Exception:
                    pass
                state = "failed"
            with self._prewarm_request_lock:
                self._prewarm_request_state = {"state": state, "generation_id": qualification.get("generation_id")}

    def _qualified_snapshot(self, expected_digest: str) -> tuple[Path, str] | None:
        candidates: list[Path] = []
        configured_path = Path(self.model_name).expanduser()
        if configured_path.is_dir():
            candidates.append(configured_path)
        if self.model_name == "Harfusha/local-ai-hub-bge-reranker-v2-m3-code":
            models_cfg = self.config.get("models", {}) if isinstance(self.config, dict) else {}
            try:
                from .trained_models import download_trained_model

                local_snapshot = download_trained_model(
                    self.model_name, models_cfg.get("reranker_revision", ""),
                    models_cfg.get("reranker_sha256", ""),
                    allow_download=False,
                )
                candidates.append(Path(local_snapshot))
            except (OSError, ValueError, RuntimeError):
                pass
        clean_name = self.model_name.replace("/", "--")
        bases = []
        if os.environ.get("HF_HOME"):
            bases.append(Path(os.environ["HF_HOME"]) / "hub")
        bases.extend([Path.home() / ".cache" / "huggingface" / "hub"])
        if os.environ.get("USERPROFILE"):
            bases.append(Path(os.environ["USERPROFILE"]) / ".cache" / "huggingface" / "hub")
        seen: set[str] = set()
        for base in bases:
            try:
                hub_dir = base / f"models--{clean_name}"
                key = str(hub_dir.resolve(strict=False))
                if key in seen:
                    continue
                seen.add(key)
                snapshots = hub_dir / "snapshots"
                if not snapshots.is_dir():
                    continue
                for child in sorted(snapshots.iterdir(), key=lambda item: item.name, reverse=True):
                    if child.is_dir() and (child / "config.json").is_file():
                        candidates.append(child)
                        if len(candidates) >= 4:
                            break
            except OSError:
                continue
            if len(candidates) >= 4:
                break
        total_budget = _SNAPSHOT_MAX_BYTES
        unique: set[str] = set()
        for candidate in candidates[:4]:
            try:
                key = str(candidate.resolve(strict=True))
            except OSError:
                continue
            if key in unique:
                continue
            unique.add(key)
            info = _snapshot_digest_info(candidate, max_bytes=total_budget)
            if info is None:
                return None
            digest, size = info
            total_budget -= size
            if digest == expected_digest:
                return candidate.resolve(strict=True), digest
            if total_budget <= 0:
                return None
        return None

    def _local_snapshot_for_model(self) -> Path | None:
        """Resolve one already-installed canonical snapshot; never downloads."""
        configured_path = Path(self.model_name).expanduser()
        if configured_path.is_dir() and not configured_path.is_symlink():
            return configured_path.resolve(strict=True)
        if self.model_name == "Harfusha/local-ai-hub-bge-reranker-v2-m3-code":
            models_cfg = self.config.get("models", {}) if isinstance(self.config, dict) else {}
            try:
                from .trained_models import download_trained_model

                path = Path(download_trained_model(
                    self.model_name, models_cfg.get("reranker_revision", ""),
                    models_cfg.get("reranker_sha256", ""),
                    allow_download=False,
                ))
                return path if path.is_dir() and not path.is_symlink() else None
            except (OSError, ValueError, RuntimeError):
                return None
        clean_name = self.model_name.replace("/", "--")
        bases = [Path(os.environ["HF_HOME"]) / "hub"] if os.environ.get("HF_HOME") else []
        bases.append(Path.home() / ".cache" / "huggingface" / "hub")
        if os.environ.get("USERPROFILE"):
            bases.append(Path(os.environ["USERPROFILE"]) / ".cache" / "huggingface" / "hub")
        for base in bases:
            repo = base / f"models--{clean_name}"
            ref = repo / "refs" / "main"
            try:
                revision = ref.read_text(encoding="ascii").strip()
                if not re.fullmatch(r"[0-9a-f]{40}", revision):
                    continue
                snapshot = repo / "snapshots" / revision
                if snapshot.is_dir() and not snapshot.is_symlink() and (snapshot / "config.json").is_file():
                    return snapshot.resolve(strict=True)
            except (OSError, UnicodeError, RuntimeError):
                continue
        return None

    def _loaded_model_revision(self) -> str | None:
        model = self._model
        for candidate in (model, getattr(model, "model", None)):
            config = getattr(candidate, "config", None)
            revision = getattr(config, "_commit_hash", None)
            if isinstance(revision, str) and revision.strip():
                value = revision.strip().lower()
                if len(value) in {40, 64} and all(char in "0123456789abcdef" for char in value):
                    return value
            name_or_path = getattr(config, "_name_or_path", None)
            if not isinstance(name_or_path, (str, os.PathLike)):
                name_or_path = getattr(candidate, "name_or_path", None)
            if isinstance(name_or_path, (str, os.PathLike)):
                try:
                    parts = Path(name_or_path).resolve(strict=True).parts
                except (OSError, RuntimeError, TypeError, ValueError):
                    parts = ()
                for index, part in enumerate(parts[:-1]):
                    revision = parts[index + 1].lower()
                    if (part.casefold() == "snapshots" and len(revision) == 40
                            and all(char in "0123456789abcdef" for char in revision)):
                        return revision
        for snapshot_path in (getattr(self, "_snapshot_path", None), getattr(self, "_loaded_model_path", None)):
            if snapshot_path is None:
                continue
            try:
                parts = Path(snapshot_path).resolve(strict=True).parts
            except (OSError, RuntimeError, TypeError, ValueError):
                parts = ()
            for index, part in enumerate(parts[:-1]):
                revision = parts[index + 1].lower()
                if (part.casefold() == "snapshots" and len(revision) == 40
                        and all(char in "0123456789abcdef" for char in revision)):
                    return revision
        return None

    def _execution_identity(self) -> str:
        backend = self.active_backend or self.backend
        device = str(self.active_device or self.device or "cpu").strip().lower()
        revision = self._loaded_model_revision() or ""
        return stable_hash({
            "backend": backend,
            "device": device,
            "model": self.model_name,
            "revision": revision,
            "max_length": self.max_length,
        })

    def _cache_identity(self, *, allow_cpu_fallback: bool = True) -> str | None:
        snapshot_digest = self._snapshot_digest_value
        runtime_fingerprint = self._runtime_fingerprint_value
        if (
            self._loaded_model_revision() is None
            or type(snapshot_digest) is not str
            or not re.fullmatch(r"[0-9a-f]{64}", snapshot_digest)
            or type(runtime_fingerprint) is not str
            or not re.fullmatch(r"[0-9a-f]{64}", runtime_fingerprint)
        ):
            return None
        return stable_hash({
            "execution": self._execution_identity(),
            "snapshot_digest": snapshot_digest,
            "runtime_fingerprint": runtime_fingerprint,
            "allow_cpu_fallback": allow_cpu_fallback,
            "qualification": getattr(getattr(self, "_execution_local", None), "qualification_id", ""),
        })

    def _candidate_specs(self) -> list[tuple[str, str]]:
        if self.backend == "auto":
            requested = str(self.device).strip()
            if requested.lower() != "auto":
                if requested.lower() == "cpu":
                    return [("torch", "cpu")]
                if requested.upper().startswith(("NPU", "GPU")):
                    selected = [("openvino", item) for item in openvino_device_candidates(self.config, requested)]
                    if requested.upper().startswith("NPU") and not selected:
                        selected = [candidate for candidate in automatic_embedding_candidates(self.config)
                                    if candidate[0] == "onnx-vitisai"]
                    return selected
                if requested.lower() in {"directml", "dml", "dmlexecutionprovider"}:
                    return [("onnx-directml", "DmlExecutionProvider")]
                if requested.lower() in {"vitisai", "vitisai-executionprovider"}:
                    return [("onnx-vitisai", "VitisAIExecutionProvider")]
                return [("torch", requested)]
            routed = automatic_embedding_candidates(self.config)
            candidates = [("torch" if backend == "sentence-transformers" else backend, device)
                          for backend, device in routed]
            candidates.append(("torch", "cpu"))
            return candidates
        if self.backend == "openvino":
            candidates = [("openvino", device) for device in openvino_device_candidates(self.config, self.device)]
            openvino_cfg = self.config.get("openvino") if isinstance(self.config, dict) else None
            cpu_fallback = bool(openvino_cfg.get("cpu_fallback", False)) if isinstance(openvino_cfg, dict) else False
            if cpu_fallback:
                candidates.append(("torch", "cpu"))
            result: list[tuple[str, str]] = []
            seen: set[tuple[str, str]] = set()
            for backend, device in candidates:
                key = (backend, str(device).upper())
                if key not in seen:
                    seen.add(key)
                    result.append((backend, device))
            return result
        candidates = [("torch", self.device)]
        if str(self.device).lower().startswith("cuda"):
            candidates.append(("torch", "cpu"))
        return candidates

    def _cpu_device_is_explicit(self) -> bool:
        """Treat configured CPU placement as a primary route, not a fallback."""
        return str(self.device or "").strip().casefold() == "cpu"

    def _load_candidate(self, index: int, *, qualification: dict[str, Any] | None = None) -> bool:
        candidates = self._candidate_specs()
        if index < 0 or index >= len(candidates):
            return False
        backend, device = candidates[index]
        self._candidates = candidates
        self._candidate_index = index
        try:
            if (isinstance(qualification, dict)
                    and (backend.casefold() == "onnx" or backend.casefold().startswith("onnx-"))):
                # The export cache validates its own manifest, but this loader
                # currently consumes CrossEncoder's implicit ONNX selection
                # and cannot prove which bytes the runtime actually opened.
                raise ValueError("qualified ONNX reranker is unavailable: loaded artifact bytes are not bound to route attestation")
            if (backend == "torch" or str(device).lower() == "cpu") and not uses_torch_cuda(backend, device):
                try:
                    import torch
                    if hasattr(torch, "set_num_threads") and torch.get_num_threads() > 4:
                        torch.set_num_threads(max(1, min(4, (os.cpu_count() or 4) // 2)))
                except Exception:
                    pass
            kwargs: dict[str, Any] = {
                "device": str(device).lower(),
                "max_length": self.max_length,
            }
            resolved_model_name = self.model_name
            qualified_snapshot: Path | None = None
            capture_digest = self.config.get("_capture_reranker_digest") is True
            if isinstance(qualification, dict):
                expected_digest = qualification.get("model_digest")
                if type(expected_digest) is not str or len(expected_digest) != 64:
                    raise ValueError("qualified reranker requires an exact SHA-256 snapshot digest")
                qualified = self._qualified_snapshot(expected_digest)
                if qualified is None:
                    raise ValueError("qualified reranker snapshot is unavailable or changed")
                qualified_snapshot, qualified_digest = qualified
                resolved_model_name = str(qualified_snapshot)
            elif capture_digest:
                qualified_snapshot = self._local_snapshot_for_model()
                if qualified_snapshot is None:
                    raise ValueError("evaluation requires a canonical locally installed reranker snapshot")
                resolved_model_name = str(qualified_snapshot)
            before_digest = (qualified_digest if isinstance(qualification, dict) else
                             _snapshot_digest(qualified_snapshot) if qualified_snapshot is not None else None)
            if qualified_snapshot is not None and before_digest is None:
                raise ValueError("reranker snapshot digest unavailable within the bounded hash limit")
            if (self.model_name == "Harfusha/local-ai-hub-bge-reranker-v2-m3-code"
                    and qualified_snapshot is None):
                models_cfg = self.config.get("models", {})
                from .trained_models import download_trained_model
                resolved_model_name = str(download_trained_model(
                    self.model_name,
                    models_cfg.get("reranker_revision", ""),
                    models_cfg.get("reranker_sha256", ""),
                    allow_download=(models_cfg.get("allow_hf_downloads") is True
                                    and not backend.startswith("onnx-")),
                ))
            if backend == "openvino":
                # See EmbeddingModel: accelerator placement belongs to the
                # Optimum/OpenVINO model, while the SentenceTransformers wrapper
                # remains on CPU. This works even when torch has no native NPU
                # device registered.
                kwargs["device"] = "cpu"
                kwargs["backend"] = "openvino"
                ov_model_kwargs: dict[str, Any] = {"device": str(device).lower()}
                npu_static = str(device).upper().startswith("NPU")
                if npu_static:
                    # OpenVINO's NPU plugin requires static shapes. Defer its
                    # first compile until the CrossEncoder transformer is reshaped.
                    ov_model_kwargs["compile"] = False
                cache_dir = openvino_cache_dir(self.config)
                if cache_dir is not None:
                    ov_model_kwargs["ov_config"] = {"CACHE_DIR": str(cache_dir)}
                kwargs["model_kwargs"] = ov_model_kwargs
            elif backend.startswith("onnx-"):
                kwargs["device"] = "cpu"
                kwargs["backend"] = "onnx"
                kwargs["model_kwargs"] = {"provider": str(device)}
            def _create_cross_encoder():
                if uses_torch_cuda(backend, device):
                    from .owned_model import OwnedNLPModel
                    models_cfg = self.config.get("models", {})
                    return OwnedNLPModel("reranker", resolved_model_name, kwargs,
                        max_length=self.max_length,
                        allow_downloads=(resolved_model_name == self.model_name
                                         and models_cfg.get("allow_hf_downloads") is True))
                from sentence_transformers import CrossEncoder
                try:
                    model = CrossEncoder(resolved_model_name, local_files_only=True, **kwargs)
                except Exception:
                    if resolved_model_name != self.model_name:
                        raise
                    # Check local snapshot cache across standard directories
                    clean_name = str(self.model_name).replace("/", "--")
                    bases = []
                    if os.environ.get("HF_HOME"):
                        bases.append(Path(os.environ["HF_HOME"]) / "hub")
                    bases.extend([
                        Path.home() / ".cache" / "huggingface" / "hub",
                        Path(os.path.expanduser("~")) / ".cache" / "huggingface" / "hub",
                    ])
                    user_prof = os.environ.get("USERPROFILE")
                    if user_prof:
                        bases.append(Path(user_prof) / ".cache" / "huggingface" / "hub")
                    if os.name == "nt":
                        sys_drive = os.environ.get("SystemDrive", "C:")
                        if not sys_drive.endswith(("\\", "/")):
                            sys_drive += "\\"
                        usr_name = os.environ.get("USERNAME")
                        if usr_name:
                            bases.append(Path(sys_drive) / "Users" / usr_name / ".cache" / "huggingface" / "hub")
                    snapshot_found = None
                    seen = set()
                    for base in bases:
                        b_str = str(base.resolve(strict=False))
                        if b_str in seen:
                            continue
                        seen.add(b_str)
                        hub_dir = base / f"models--{clean_name}" / "snapshots"
                        if hub_dir.is_dir():
                            for snapshot in hub_dir.iterdir():
                                if snapshot.is_dir() and (snapshot / "config.json").exists() and ((snapshot / "model.safetensors").exists() or (snapshot / "pytorch_model.bin").exists()):
                                    snapshot_found = str(snapshot)
                                    break
                        if snapshot_found:
                            break
                    if snapshot_found:
                        if backend.startswith("onnx-"):
                            model = CrossEncoder(snapshot_found, local_files_only=True, **kwargs)
                        else:
                            model = CrossEncoder(snapshot_found, **kwargs)
                        if qualified_snapshot is not None and Path(snapshot_found).resolve() != qualified_snapshot.resolve():
                            raise ValueError("loaded reranker snapshot differs from the qualified snapshot")
                    else:
                        models_cfg = self.config.get("models") if isinstance(self.config, dict) else None
                        allow_hf = models_cfg.get("allow_hf_downloads") is True if isinstance(models_cfg, dict) else False
                        if backend.startswith("onnx-") or not allow_hf:
                            raise
                        model = CrossEncoder(self.model_name, **kwargs)
                if qualified_snapshot is not None:
                    after_digest = _snapshot_digest(qualified_snapshot)
                    if after_digest != before_digest:
                        raise ValueError("reranker snapshot changed between verification and load")
                    if isinstance(qualification, dict) and after_digest != qualification.get("model_digest"):
                        raise ValueError("qualified reranker snapshot changed while loading")
                    self._snapshot_path = qualified_snapshot
                    self._snapshot_digest_value = after_digest
                if backend == "openvino" and str(device).upper().startswith("NPU"):
                    ov_model = getattr(model, "transformers_model", None)
                    if ov_model is None:
                        raise RuntimeError("OpenVINO NPU reranker does not expose a reshapeable transformer")
                    ov_model.reshape(self.batch_size, self.max_length)
                    ov_model.compile()
                return model

            self._model = load_model(
                self,
                uses_cuda=uses_torch_cuda(backend, device),
                factory=_create_cross_encoder,
            )
            if isinstance(qualification, dict) and self._snapshot_digest_value != qualification.get("model_digest"):
                raise ValueError("loaded reranker digest does not match qualification")
            self.active_backend = backend
            self.active_device = str(device)
            self._loaded_model_path = resolved_model_name
            runtime_fingerprint = self._runtime_fingerprint(backend, str(device))
            if isinstance(qualification, dict) and runtime_fingerprint != qualification.get("runtime_fingerprint"):
                raise ValueError("loaded reranker runtime differs from qualification")
            self._runtime_fingerprint_value = runtime_fingerprint
            self._fallback_reason = self._load_error if index > 0 else None
            self._load_error = None
            return True
        except Exception as exc:
            self._model = None
            self._snapshot_path = None
            self._loaded_model_path = None
            self._snapshot_digest_value = None
            self._runtime_fingerprint_value = None
            self._loaded_onnx_artifact_sha256 = None
            self._load_error = f"{backend}/{device}: {exc}"
            self._load_error_time = time.time()
            self.active_backend = None
            self.active_device = None
            return False

    def _ensure_model(self, *, allow_cpu_fallback: bool = True,
                      qualification: dict[str, Any] | None = None,
                      deadline: float | None = None) -> bool:
        if not self.enabled or self._release_is_pending():
            return False
        if _deadline_expired(deadline):
            return False
        if self._qualification_required():
            qualification = qualification or self._configured_qualification()
            if qualification is None:
                return False
        if self._model is not None:
            if qualification is None:
                return True
            return self._active_route_matches(qualification)
        timeout = max(0.0, deadline - time.perf_counter()) if deadline is not None else threading.TIMEOUT_MAX
        with acquire_locks((self._load_lock,), timeout) as acquired:
            if not acquired or _deadline_expired(deadline):
                return False
            if self._model is not None:
                if qualification is None:
                    return True
                return self._active_route_matches(qualification)
            candidates = self._candidate_specs()
            attempts = list(range(max(0, self._candidate_index + 1) if self._candidates == candidates else 0,
                                  len(candidates)))
            if qualification is not None:
                if (type(qualification.get("model_digest")) is not str
                        or not re.fullmatch(r"[0-9a-f]{64}", qualification["model_digest"])):
                    return False
                exact = [index for index, candidate in enumerate(candidates)
                         if candidate[0] == qualification.get("backend")
                         and str(candidate[1]).casefold() == str(qualification.get("device") or "").casefold()]
                attempts = exact[:1]
                if not attempts:
                    return False
            start = attempts[0] if attempts else len(candidates)
            if self._load_error is not None and start >= len(candidates) and time.time() - self._load_error_time < 15.0:
                return False
            for index in attempts:
                if _deadline_expired(deadline):
                    return False
                if (
                    not allow_cpu_fallback
                    and index > 0
                    and str(candidates[index][1]).strip().lower().startswith("cpu")
                ):
                    continue
                if self._load_candidate(index, qualification=qualification):
                    return not _deadline_expired(deadline)
            return False

    def release(self, timeout_seconds: float = 3.0) -> bool:
        """Detach the reranker model; CUDA allocator cleanup remains best-effort."""
        with acquire_locks((self._predict_lock, self._load_lock), timeout_seconds) as acquired:
            if not acquired:
                self._queue_deferred_release()
                return False
            model = self._model
            if model is None:
                return False
            if getattr(model, "owned_process", False) is True:
                model.close()
            used_cuda = uses_torch_cuda(self.active_backend, self.active_device)
            self._model = None
            self._snapshot_path = None
            self._snapshot_digest_value = None
            self._runtime_fingerprint_value = None
            self._loaded_onnx_artifact_sha256 = None
            self.active_backend = None
            self.active_device = None
            self._fallback_reason = None
            self._candidates = None
            self._candidate_index = -1
            del model
            release_model(self, used_cuda=used_cuda)
            with self._release_state_lock:
                self._release_pending = False
                if self._deferred_cleanup_state in {"pending", "pending_timeout"}:
                    self._deferred_cleanup_state = "released"
            self._resume_qualified_prewarm_after_release()
            return True

    def close(self, timeout_seconds: float = 3.0) -> bool:
        if self._model is None:
            return True
        return self.release(timeout_seconds) or self._model is None

    def _predict(
        self, pairs: list[tuple[str, str]], *, priority: int, allow_cpu_fallback: bool = True,
        qualification: dict[str, Any] | None = None,
        deadline: float | None = None, cancel_event: Any | None = None,
    ) -> Any | None:
        while True:
            if ((cancel_event is not None and cancel_event.is_set()) or _deadline_expired(deadline)):
                return None
            if not self._ensure_model(allow_cpu_fallback=allow_cpu_fallback, qualification=qualification,
                                      **({"deadline": deadline} if deadline is not None else {})):
                return None

            if self._model is None:
                continue
            try:
                with ExitStack() as stack:
                    if deadline is None and cancel_event is None:
                        stack.enter_context(self._cpu_gate.slot(priority, timeout=auxiliary_timeout(120.0)))
                        stack.enter_context(self._predict_lock)
                    else:
                        while True:
                            if ((cancel_event is not None and cancel_event.is_set())
                                    or _deadline_expired(deadline)):
                                return None
                            remaining = max(0.0, deadline - time.perf_counter()) if deadline is not None else 0.05
                            try:
                                stack.enter_context(self._cpu_gate.slot(priority, timeout=min(remaining, 0.05)))
                                break
                            except TimeoutError:
                                if (cancel_event is not None and cancel_event.is_set()) or _deadline_expired(deadline):
                                    return None
                        while not self._predict_lock.acquire(timeout=min(
                            max(0.0, deadline - time.perf_counter()) if deadline is not None else 0.05, 0.05,
                        )):
                            if ((cancel_event is not None and cancel_event.is_set())
                                    or _deadline_expired(deadline)):
                                return None
                        stack.callback(self._predict_lock.release)
                    model = self._model
                    if model is None:
                        continue
                    is_openvino_npu = (
                        self.active_backend == "openvino"
                        and str(self.active_device or "").upper().startswith("NPU")
                    )
                    predict_pairs = pairs
                    predict_kwargs: dict[str, Any] = {"batch_size": self.batch_size}
                    if is_openvino_npu:
                        remainder = len(pairs) % self.batch_size
                        if pairs and remainder:
                            predict_pairs = pairs + [pairs[-1]] * (self.batch_size - remainder)
                        predict_kwargs["processing_kwargs"] = {
                            "text": {"padding": "max_length", "max_length": self.max_length, "truncation": True}
                        }
                    payload = self._prediction_payload(pairs)
                    self._admit_pairs(pairs)
                    if not self._qualification_is_live(qualification):
                        raise _QualificationRevoked("reranker qualification changed while waiting for inference")
                    if (cancel_event is not None and cancel_event.is_set()) or _deadline_expired(deadline):
                        return None
                    with auxiliary_call(model=self.model_name, kind="rerank", input_tokens=self._reranking_input_tokens(payload)):
                        scores = model.predict(predict_pairs, show_progress_bar=False, **predict_kwargs)
                if (cancel_event is not None and cancel_event.is_set()) or _deadline_expired(deadline):
                    return None
                if self._release_is_pending():
                    self.release(timeout_seconds=0.1)
                return scores[:len(pairs)] if is_openvino_npu else scores
            except _QualificationRevoked:
                if self._release_is_pending():
                    self.release(timeout_seconds=0.1)
                raise
            except (AuxiliaryAdmissionError, BudgetExceededError):
                raise
            except Exception as exc:
                if self._release_is_pending():
                    self.release(timeout_seconds=0.1)
                    return None
                if current_execution_budget() is not None:
                    raise AuxiliaryAdmissionError({"success": False, "results": [], "error": str(exc),
                        "error_code": "reranker_backend_failed", "terminal": True, "retryable": False,
                        "cleanup_unconfirmed": "cleanup unconfirmed" in str(exc),
                        "outcome_unknown": "cleanup unconfirmed" in str(exc)}) from exc
                failed = self.active_device or self.backend
                self._load_error = f"{self.active_backend or self.backend}/{failed} inference failed: {exc}"
                self._load_error_time = time.time()
                self._model = None
                self.active_backend = None
                self.active_device = None
                if self._ensure_model(allow_cpu_fallback=allow_cpu_fallback, qualification=qualification):
                    continue
                return None

    @staticmethod
    def _uses_gpu_route(backend: Any, device: Any) -> bool:
        backend_name = str(backend or "").lower()
        device_name = str(device or "").upper()
        return (
            uses_torch_cuda(backend_name, device)
            or (backend_name == "openvino" and device_name.startswith("GPU"))
            or backend_name == "onnx-directml"
        )

    def _needs_gpu_admission(self) -> bool:
        if self._uses_gpu_route(self.active_backend, self.active_device):
            return True
        if self.active_backend is not None:
            return False
        candidates = self._candidate_specs()
        index = self._candidate_index if self._candidates == candidates else 0
        return 0 <= index < len(candidates) and self._uses_gpu_route(*candidates[index])

    def _claim_gpu_reservation(self) -> tuple[str, str] | bool:
        store = getattr(self, "_gpu_reservation_store", None)
        if store is None:
            return False
        digest = hashlib.sha256(os.urandom(32)).hexdigest()
        try:
            from .external_gpu_reservation import conservative_gpu_capacity_budget_bytes

            owner_budget = conservative_gpu_capacity_budget_bytes()
            if owner_budget is None:
                return False
            record = store.reserve(
                digest,
                owner=f"reranker:{os.getpid()}:{threading.get_ident()}",
                owner_vram_budget_bytes=owner_budget,
            )
            generation = record.get("generation") if isinstance(record, dict) else None
            if not isinstance(generation, str) or not generation:
                return False
            if not store.renew(digest, generation, state="active"):
                store.release(digest, generation)
                return False
        except (OSError, ValueError):
            return False
        return digest, generation

    def _release_gpu_reservation(self, reservation: tuple[str, str]) -> bool:
        store = getattr(self, "_gpu_reservation_store", None)
        if store is None:
            return False
        digest, generation = reservation
        try:
            return bool(
                store.renew(digest, generation, state="idle")
                and store.release(digest, generation)
            )
        except (OSError, ValueError):
            return False

    def _prediction_payload(self, pairs: list[tuple[str, str]]) -> dict[str, Any]:
        npu = self.active_backend == "openvino" and str(self.active_device or "").upper().startswith("NPU")
        padded = pairs
        if npu and pairs and len(pairs) % self.batch_size:
            padded = pairs + [pairs[-1]] * (self.batch_size - len(pairs) % self.batch_size)
        return {"input": padded, "options": {"batch_size": self.batch_size,
            "max_length": self.max_length, "padding": "max_length" if npu else "longest",
            "truncation": True}}

    def _admit_pairs(self, pairs: list[tuple[str, str]]) -> dict[str, Any]:
        payload = self._prediction_payload(pairs)
        execution = auxiliary_identity(model_digest=self._loaded_model_revision(),
            provider=self.active_backend or self.backend, device=str(self.active_device or self.device),
            payload=payload, contract="reranking-v1")
        decision = admit_auxiliary(self.config, kind="reranking", model=self.model_name,
            purpose="relevance", payload=payload, execution=execution,
            input_tokens=self._reranking_input_tokens(payload), resource_counts={"candidates": len(payload["input"])})
        self._execution_local.qualification_id = decision["qualification"].get("qualification_id", "")
        return decision

    def _reranking_input_tokens(self, payload: dict[str, Any]) -> int:
        if installed_policy(self.config):
            return auxiliary_model_tokens(self._model, payload["input"], max_length=self.max_length)
        return auxiliary_tokens(payload["input"])

    @request_budgeted
    def rerank(
        self, query: str, documents: list[str], top_k: int | None = None,
        priority: int = 3, allow_cpu_fallback: bool | None = None,
        qualification: dict[str, Any] | None = None, cancel_event: Any | None = None,
        deadline: float | None = None,
    ) -> dict[str, Any]:
        # Older evaluation receipts may still exist in config, but they no
        # longer select or authorize the configured runtime route.
        qualification = None
        if cancel_event is not None and cancel_event.is_set():
            return _cancelled_result()
        if _deadline_expired(deadline):
            return _deadline_failure()
        if ((deadline is not None or cancel_event is not None)
                and not threading.current_thread().name.startswith("reranker-deadline")):
            return _bounded_rerank(self, query, documents, {
                "top_k": top_k, "priority": priority, "allow_cpu_fallback": allow_cpu_fallback,
                "qualification": qualification, "cancel_event": cancel_event, "deadline": deadline,
            }, deadline, cancel_event)
        if not isinstance(documents, (list, tuple)) or not any(document is not None for document in documents):
            return {"success": True, "model": self.model_name, "results": []}
        if not self.enabled:
            return {"success": False, "results": [], "error": self._load_error or "reranker disabled"}
        if current_execution_budget() is None:
            return self._rerank_owned(query, documents, top_k, priority, allow_cpu_fallback,
                                      qualification, cancel_event, deadline)
        try:
            if qualification is None and self._qualification_required():
                return {"success": False, "error_code": "reranker_unqualified",
                        "error": "reranker lacks exact model, host and retrieval evaluation evidence",
                        "retryable": False, "results": []}
            if qualification is not None:
                current = self._configured_qualification()
                if not self._same_qualification(current, qualification):
                    return {"success": False, "error_code": "reranker_unqualified",
                            "error": "reranker qualification was revoked or replaced",
                            "retryable": False, "results": []}
                qualification = current
                if not self._active_route_matches(qualification):
                    self.request_qualified_prewarm(qualification)
                    return {"success": False, "error_code": "reranker_prewarming",
                            "error": "qualified reranker is loading; deterministic retrieval remains available",
                            "retryable": True, "results": []}
            auxiliary_preflight(self.config, kind="reranking", model=self.model_name, purpose="relevance")
            if not self._ensure_model(allow_cpu_fallback=allow_cpu_fallback is not False,
                                      qualification=qualification, **({"deadline": deadline} if deadline is not None else {})):
                return {"success": False, "results": [], "error": self._load_error or "reranker disabled"}
            clean_query = str(query or "").replace("\x00", "").strip()
            clean_docs = [str(document or "").replace("\x00", "") for document in documents if document is not None]
            if top_k is not None:
                top_k = _safe_int(top_k, len(clean_docs), 1)
            pairs = [(clean_query, document) for document in clean_docs]
            batches = [pairs[start:start + 2] for start in range(0, len(pairs), 2)]
            for batch in batches:
                self._admit_pairs(batch)
            cached = self._rerank_uncached(clean_query, clean_docs, top_k=top_k, priority=priority,
                allow_cpu_fallback=allow_cpu_fallback is not False, cache_only=True,
                qualification=qualification)
            if isinstance(cached, dict):
                check_auxiliary_budget("cached reranking")
                return cached
            key = stable_hash({"execution": self._execution_identity(), "query": clean_query,
                "documents": clean_docs, "top_k": top_k, "allow_cpu_fallback": allow_cpu_fallback,
                "qualification": getattr(self._execution_local, "qualification_id", "")})
            return run_auxiliary_shared(self.flight_group, key,
                lambda: self._rerank_owned(clean_query, clean_docs, top_k, priority, allow_cpu_fallback,
                                           qualification, cancel_event, deadline),
                model=self.model_name, kind="rerank",
                batch_input_tokens=[self._reranking_input_tokens(self._prediction_payload(batch)) for batch in batches],
                drain_event=lambda: getattr(self._model, "cleanup_event", None),
                cancel_event=cancel_event)
        except (AuxiliaryAdmissionError, BudgetExceededError) as error:
            return {**error.result(), "results": []}

    def _rerank_owned(
        self,
        query: str,
        documents: list[str],
        top_k: int | None = None,
        priority: int = 3,
        allow_cpu_fallback: bool | None = None,
        qualification: dict[str, Any] | None = None,
        cancel_event: Any | None = None,
        deadline: float | None = None,
    ) -> dict[str, Any]:
        qualification = None
        if cancel_event is not None and cancel_event.is_set():
            return _cancelled_result()
        if _deadline_expired(deadline):
            return _deadline_failure()
        if qualification is None and self._qualification_required():
            return {"success": False, "error_code": "reranker_unqualified",
                    "error": "reranker lacks exact model, host and retrieval evaluation evidence",
                    "retryable": False, "results": []}
        if qualification is not None:
            current = self._configured_qualification()
            if not self._same_qualification(current, qualification):
                return {"success": False, "error_code": "reranker_unqualified",
                        "error": "reranker qualification was revoked or replaced",
                        "retryable": False, "results": []}
            qualification = current
            if not self._active_route_matches(qualification):
                self.request_qualified_prewarm(qualification)
                return {"success": False, "error_code": "reranker_prewarming",
                        "error": "qualified reranker is loading; deterministic retrieval remains available",
                        "retryable": True, "results": []}
        if allow_cpu_fallback is None:
            openvino_cfg = self.config.get("openvino") if isinstance(self.config, dict) else None
            allow_cpu_fallback = (
                self.device.strip().lower().startswith("cpu")
                or (self.backend == "auto" and self.device.strip().lower() == "auto")
            ) or (
                self.backend == "openvino"
                and isinstance(openvino_cfg, dict)
                and openvino_cfg.get("cpu_fallback") is True
            )
        if _deadline_expired(deadline):
            return _deadline_failure()
        if not self.enabled or not documents or not isinstance(documents, (list, tuple)):
            return self._rerank_without_admission(
                query,
                documents,
                top_k=top_k,
                priority=priority,
                allow_cpu_fallback=allow_cpu_fallback,
                qualification=qualification,
                cancel_event=cancel_event,
                deadline=deadline,
            )
        reservation = self._claim_gpu_reservation() if self._needs_gpu_admission() else None
        if reservation is False:
            return {
                "success": False,
                "error_code": "gpu_reserved",
                "error": "GPU admission is unavailable",
                "retryable": True,
                "results": [],
            }
        result: dict[str, Any] | None = None
        lease_lost: threading.Event | None = None
        try:
            if isinstance(reservation, tuple):
                store = getattr(self, "_gpu_reservation_store", None)
                if store is None:
                    return {
                        "success": False,
                        "error_code": "gpu_reservation_lost",
                        "error": "GPU reservation store is unavailable",
                        "retryable": True,
                        "results": [],
                    }
                with store.keepalive(reservation[0], reservation[1], state="active") as lease_lost:
                    if lease_lost.is_set():
                        return {
                            "success": False,
                            "error_code": "gpu_reservation_lost",
                            "error": "GPU reservation was lost before reranking started",
                            "retryable": True,
                            "results": [],
                        }
                    result = self._rerank_without_admission(
                        query,
                        documents,
                        top_k=top_k,
                        priority=priority,
                        allow_cpu_fallback=allow_cpu_fallback,
                        qualification=qualification,
                        cancel_event=cancel_event,
                        deadline=deadline,
                    )
                    if lease_lost.is_set():
                        result = {
                            "success": False,
                            "error_code": "gpu_reservation_lost",
                            "error": "GPU reservation was lost during reranking; results were discarded",
                            "retryable": True,
                            "results": [],
                        }
                return result
            result = self._rerank_without_admission(
                query,
                documents,
                top_k=top_k,
                priority=priority,
                allow_cpu_fallback=allow_cpu_fallback,
                qualification=qualification,
                cancel_event=cancel_event,
                deadline=deadline,
            )
            return result
        except (AuxiliaryAdmissionError, BudgetExceededError) as error:
            result = {**error.result(), "results": []}
            return result
        finally:
            uncertain = isinstance(result, dict) and any(result.get(key) for key in ("outcome_unknown", "cleanup_unconfirmed", "in_progress"))
            if isinstance(reservation, tuple) and not uncertain and not (lease_lost is not None and lease_lost.is_set()):
                self._release_gpu_reservation(reservation)
            elif isinstance(reservation, tuple) and uncertain:
                drained = getattr(self._model, "cleanup_event", None)
                if isinstance(drained, threading.Event):
                    def release_after_drain() -> None:
                        drained.wait()
                        self._release_gpu_reservation(reservation)
                    threading.Thread(target=release_after_drain, name="reranker-gpu-drain", daemon=True).start()

    def _rerank_without_admission(
        self,
        query: str,
        documents: list[str],
        top_k: int | None = None,
        priority: int = 3,
        allow_cpu_fallback: bool = True,
        qualification: dict[str, Any] | None = None,
        cancel_event: Any | None = None,
        deadline: float | None = None,
    ) -> dict[str, Any]:
        qualification = None
        if cancel_event is not None and cancel_event.is_set():
            return _cancelled_result()
        if _deadline_expired(deadline):
            return _deadline_failure()
        if not self._qualification_is_live(qualification):
            return {"success": False, "error_code": "reranker_unqualified",
                    "error": "reranker qualification changed while waiting for execution",
                    "retryable": False, "results": []}
        if not documents or not isinstance(documents, (list, tuple)):
            return {"success": True, "model": self.model_name, "results": []}
        clean_docs = [str(d or "").replace("\x00", "") for d in documents if d is not None]
        if not clean_docs:
            return {"success": True, "model": self.model_name, "results": []}
        if not self._ensure_model(allow_cpu_fallback=allow_cpu_fallback, qualification=qualification,
                                  **({"deadline": deadline} if deadline is not None else {})):
            if _deadline_expired(deadline):
                return _deadline_failure()
            return {"success": False, "error": self._load_error or "reranker disabled", "results": []}
        if (not allow_cpu_fallback and not self._cpu_device_is_explicit()
                and str(self.active_device or "").strip().lower().startswith("cpu")):
            return {"success": False, "error": "CPU reranking disabled for this request", "results": []}

        clean_query = str(query or "").replace("\x00", "").strip()
        clean_priority = _safe_int(priority, 3)
        clean_top_k: int | None = None
        if top_k is not None and not isinstance(top_k, bool):
            try:
                if isinstance(top_k, float) and not math.isfinite(top_k):
                    clean_top_k = len(clean_docs)
                else:
                    clean_top_k = max(1, int(top_k))
            except (ValueError, TypeError, OverflowError):
                clean_top_k = len(clean_docs)

        request_key = stable_hash({
            "execution": self._execution_identity(),
            "query": clean_query,
            "documents": clean_docs,
            "top_k": clean_top_k,
            "allow_cpu_fallback": allow_cpu_fallback,
        })
        if deadline is not None or cancel_event is not None:
            result = self._rerank_uncached(
                    clean_query,
                    clean_docs,
                    top_k=clean_top_k,
                    priority=clean_priority,
                    allow_cpu_fallback=allow_cpu_fallback,
                    qualification=qualification,
                    cancel_event=cancel_event,
                    deadline=deadline,
                )
        else:
            try:
                result, _coalesced = self.flight_group.do(
                    request_key,
                    lambda: self._rerank_uncached(
                        clean_query,
                        clean_docs,
                        top_k=clean_top_k,
                        priority=clean_priority,
                        allow_cpu_fallback=allow_cpu_fallback,
                        qualification=qualification,
                    ),
                    cancel_event=cancel_event,
                )
            except SingleFlightWaitCancelled:
                return _cancelled_result()
        if cancel_event is not None and cancel_event.is_set():
            return _cancelled_result()
        if _deadline_expired(deadline):
            return _deadline_failure()
        if not self._qualification_is_live(qualification):
            return {"success": False, "error_code": "reranker_unqualified",
                    "error": "reranker qualification changed while queued",
                    "retryable": False, "results": []}
        output = dict(result)
        if isinstance(output.get("results"), list):
            output["results"] = [dict(item) if isinstance(item, dict) else item for item in output["results"]]
        output.setdefault("reranker_backend", self.active_backend)
        output.setdefault("reranker_device", self.active_device)
        if self._fallback_reason:
            output.setdefault("fallback_reason", self._fallback_reason)

        if (
            isinstance(output, dict)
            and output.get("success") is True
            and getattr(self, "training_collector", None)
            and getattr(self.training_collector, "enabled", False)
        ):
            try:
                ranked = output.get("results")
                if isinstance(ranked, list) and len(ranked) >= 2 and len(clean_docs) >= 2 and clean_query:
                    top_item = ranked[0]
                    bot_item = ranked[-1]
                    top_idx = int(top_item.get("index", 0))
                    bot_idx = int(bot_item.get("index", len(clean_docs) - 1))
                    if 0 <= top_idx < len(clean_docs) and 0 <= bot_idx < len(clean_docs) and top_idx != bot_idx:
                        pos_text = clean_docs[top_idx]
                        neg_text = clean_docs[bot_idx]
                        if pos_text and neg_text and pos_text != neg_text:
                            self.training_collector.record_retrieval_triplet(
                                query=clean_query,
                                positive=pos_text,
                                negative=neg_text,
                                metadata={
                                    "model": str(self.model_name),
                                    "pos_score": float(top_item.get("score", 1.0)),
                                    "neg_score": float(bot_item.get("score", 0.0)),
                                },
                            )
            except Exception:
                pass

        return output

    def _rerank_uncached(
        self,
        query: str,
        documents: list[str],
        top_k: int | None = None,
        priority: int = 3,
        allow_cpu_fallback: bool = True,
        *, cache_only: bool = False, qualification: dict[str, Any] | None = None,
        cancel_event: Any | None = None, deadline: float | None = None,
    ) -> dict[str, Any] | None:

        def stopped() -> dict[str, Any] | None:
            if cancel_event is not None and cancel_event.is_set():
                return _cancelled_result()
            return _deadline_failure() if _deadline_expired(deadline) else None

        result = stopped()
        if result is not None:
            return result

        # OpenVINO may compile successfully for NPU and then reject a real input
        # shape at predict time.  Keep each logical ranking on exactly one
        # backend/device: if inference falls through NPU -> GPU -> CPU, restart
        # lookups/computation under the new identity instead of mixing scores or
        # writing GPU results into NPU cache keys.
        if not self._qualification_is_live(qualification):
            return {"success": False, "error_code": "reranker_unqualified",
                    "error": "reranker qualification changed before cache access",
                    "retryable": False, "results": []}
        max_restarts = max(1, len(self._candidate_specs()) + 1)
        for _restart in range(max_restarts):
            result = stopped()
            if result is not None:
                return result
            if installed_policy(self.config):
                for start in range(0, len(documents), 2):
                    self._admit_pairs([(query, document) for document in documents[start:start + 2]])
            if not self._qualification_is_live(qualification):
                return {"success": False, "error_code": "reranker_unqualified",
                        "error": "reranker qualification changed before cache access",
                        "retryable": False, "results": []}
            execution_identity = self._execution_identity()
            cache_identity = self._cache_identity(allow_cpu_fallback=allow_cpu_fallback)
            use_cache = self.cache_enabled and cache_identity is not None
            scores: list[float | None] = [None] * len(documents)
            missing_pairs: list[tuple[str, str]] = []
            missing_indices: list[int] = []
            missing_keys: list[str] = []
            local_cache_hits = 0

            cache_keys = [
                stable_hash({"identity": cache_identity, "q": query, "d": doc}) if use_cache else ""
                for doc in documents
            ]
            cached_scores: dict[str, Any] = {}
            if use_cache:
                result = stopped()
                if result is not None:
                    return result
                if not self._qualification_is_live(qualification):
                    return {"success": False, "error_code": "reranker_unqualified",
                            "error": "reranker qualification changed before cache read",
                            "retryable": False, "results": []}
                get_many = getattr(self.cache, "get_many", None)
                if callable(get_many):
                    cached_scores = get_many(cache_keys)
                else:
                    for key in dict.fromkeys(cache_keys):
                        if not self._qualification_is_live(qualification):
                            return {"success": False, "error_code": "reranker_unqualified",
                                    "error": "reranker qualification changed before cache read",
                                    "retryable": False, "results": []}
                        cached = self.cache.get(key)
                        if cached is not None:
                            cached_scores[key] = cached
                if not self._qualification_is_live(qualification):
                    return {"success": False, "error_code": "reranker_unqualified",
                            "error": "reranker qualification changed during cache read",
                            "retryable": False, "results": []}

            for i, doc in enumerate(documents):
                key = cache_keys[i]
                cached = cached_scores.get(key) if use_cache else None
                try:
                    cached_score = float(cached)
                except (TypeError, ValueError, OverflowError):
                    cached_score = float("nan")
                if isinstance(cached, (int, float)) and not isinstance(cached, bool) and math.isfinite(cached_score):
                    scores[i] = cached_score
                    local_cache_hits += 1
                else:
                    missing_pairs.append((query, doc))
                    missing_indices.append(i)
                    missing_keys.append(key)

            pending_writes: list[tuple[str, float]] = []
            switched = False
            if missing_pairs:
                if cache_only:
                    return None
                micro_batch_size = 2
                for start in range(0, len(missing_pairs), micro_batch_size):
                    stop = min(len(missing_pairs), start + micro_batch_size)
                    result = stopped()
                    if result is not None:
                        return result
                    if not self._qualification_is_live(qualification):
                        return {"success": False, "error_code": "reranker_unqualified",
                                "error": "reranker qualification changed before prediction",
                                "retryable": False, "results": []}
                    try:
                        predicted = self._predict(
                            missing_pairs[start:stop],
                            priority=priority,
                            allow_cpu_fallback=allow_cpu_fallback,
                            qualification=qualification,
                            deadline=deadline,
                            cancel_event=cancel_event,
                        )
                    except _QualificationRevoked:
                        return {"success": False, "error_code": "reranker_unqualified",
                                "error": "reranker qualification changed before prediction",
                                "retryable": False, "results": []}
                    except TimeoutError:
                        return _deadline_failure() if _deadline_expired(deadline) else {
                            "success": False, "error": "reranker timed out waiting for an execution slot",
                            "retryable": True, "results": [],
                        }
                    if predicted is None:
                        result = stopped()
                        if result is not None:
                            return result
                        return {"success": False, "error": self._load_error or "reranker backend unavailable", "results": []}
                    result = stopped()
                    if result is not None:
                        return result
                    if not self._qualification_is_live(qualification):
                        return {"success": False, "error_code": "reranker_unqualified",
                                "error": "reranker qualification changed during prediction",
                                "retryable": False, "results": []}
                    try:
                        predicted_count = len(predicted)
                    except TypeError:
                        predicted_count = -1
                    if predicted_count != stop - start:
                        return {"success": False, "error": "reranker returned invalid score count", "results": []}
                    if self._execution_identity() != execution_identity:
                        switched = True
                        break
                    for idx, key, score in zip(missing_indices[start:stop], missing_keys[start:stop], predicted):
                        if isinstance(score, bool):
                            return {"success": False, "error": "reranker returned invalid score", "results": []}
                        try:
                            value = float(score)
                        except (TypeError, ValueError, OverflowError):
                            return {"success": False, "error": "reranker returned invalid score", "results": []}
                        if not math.isfinite(value):
                            return {"success": False, "error": "reranker returned invalid score", "results": []}
                        scores[idx] = value
                        pending_writes.append((key, value))

            if switched:
                continue

            if any(score is None for score in scores):
                return {"success": False, "error": "reranker returned incomplete scores", "results": []}

            if use_cache:
                result = stopped()
                if result is not None:
                    return result
                if not self._qualification_is_live(qualification):
                    return {"success": False, "error_code": "reranker_unqualified",
                            "error": "reranker qualification changed before cache write",
                            "retryable": False, "results": []}
                if pending_writes:
                    set_many = getattr(self.cache, "set_many", None)
                    if callable(set_many):
                        set_many(dict(pending_writes))
                    else:
                        for key, value in pending_writes:
                            self.cache.set(key, value)
            self._cache_hits += local_cache_hits
            self._computed += len(pending_writes)

            ranked = sorted(
                ({"index": i, "score": float(score), "text": documents[i]} for i, score in enumerate(scores)),
                key=lambda x: x["score"], reverse=True,
            )
            if top_k is not None:
                ranked = ranked[: max(1, int(top_k))]
            result = stopped()
            if result is not None:
                return result
            if not self._qualification_is_live(qualification):
                return {"success": False, "error_code": "reranker_unqualified",
                        "error": "reranker qualification changed before returning scores",
                        "retryable": False, "results": []}
            return {
                "success": True, "model": self.model_name, "backend": self.active_backend or self.backend,
                "device": self.active_device or self.device, "results": ranked,
                "cache_hits": local_cache_hits, "computed": len(pending_writes),
                "cache_enabled": use_cache,
                **({} if use_cache else {"cache_bypass_reason": "loaded_model_revision_unavailable"}),
            }

        return {"success": False, "error": "reranker accelerator repeatedly changed", "results": []}

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "model": self.model_name,
            "backend": self.backend,
            "active_backend": self.active_backend,
            "device": self.device,
            "active_device": self.active_device,
            "loaded": self.is_loaded(),
            "deferred_cleanup": self.deferred_cleanup_status(),
            "load_error": self._load_error,
            "fallback_reason": self._fallback_reason,
            "cache_enabled": self.cache_enabled,
            "cache": self.cache.stats(),
            "cache_hits_runtime": self._cache_hits,
            "computed_runtime": self._computed,
            "batch_size": self.batch_size,
            "max_length": self.max_length,
            "priority_gate": self._cpu_gate.status(),
        }
