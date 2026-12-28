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
from typing import Any, Callable

from .cache import SQLiteCache, SingleFlightGroup, SingleFlightWaitCancelled, TieredCache, stable_hash
from .priority_gate import CooperativePriorityGate
from .npu_static_shapes import BUCKET_PROTOCOL, NpuStaticShape, exact_token_inventory, exact_token_max, model_static_shape, sequence_buckets_enabled
from .accelerators import (
    automatic_embedding_candidates, onnx_model_kwargs, openvino_cache_dir,
    openvino_device_candidates, verify_pinned_onnx_device,
)
from .state_paths import configured_state_dir
from .model_file_identity import (
    SNAPSHOT_MAX_BYTES as _SNAPSHOT_MAX_BYTES, snapshot_digest_info as _snapshot_digest_info,
    snapshot_digest_info_for_load,
)
from .model_lifecycle import acquire_locks, load_model, release_model, uses_torch_cuda
from .execution_admission import request_budgeted
from .request_budget import BudgetExceededError, current_execution_budget
from .auxiliary_execution import (
    AuxiliaryAdmissionError, admit_auxiliary, auxiliary_call, auxiliary_identity,
    auxiliary_model_tokens, auxiliary_preflight, auxiliary_timeout, check_auxiliary_budget,
    reject_auxiliary_model_input_too_long, run_auxiliary_shared,
)
from .telemetry_attempts import run_auxiliary_inference_attempt

_DEFERRED_RELEASE_ATTEMPTS = 30
_DEFERRED_RELEASE_WAIT_SECONDS = 0.1
_RERANKER_DEADLINE_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="reranker-deadline")
_RERANKER_DEADLINE_ADMISSION = threading.BoundedSemaphore(4)
_LOAD_RETRY_SECONDS = 15.0
_MEMORY_LOAD_RETRY_SECONDS = 300.0


class _DirectPredictionReceipt:
    """One direct GPU lease owner's last synchronous prediction receipt."""

    returned = False
    cleanup_captured = False
    cleanup_event: threading.Event | None = None


def _reranker_load_retry_seconds(error: Exception) -> float:
    message = str(error).casefold()
    if (isinstance(error, MemoryError) or getattr(error, "winerror", None) == 1455
            or "os error 1455" in message or "out of memory" in message):
        return _MEMORY_LOAD_RETRY_SECONDS
    return _LOAD_RETRY_SECONDS


def _deadline_expired(deadline: float | None) -> bool:
    return deadline is not None and time.perf_counter() >= deadline


def _deadline_failure() -> dict[str, Any]:
    return {"success": False, "error_code": "deadline_exceeded",
            "error": "reranker request deadline was exceeded", "timed_out": True,
            "retryable": True, "results": []}


def _cancelled_result() -> dict[str, Any]:
    return {"success": False, "cancelled": True, "terminal": True,
            "retryable": False, "error": "reranker request was cancelled", "results": []}


def _bounded_rerank(reranker: Any, query: str, documents: list[str], options: dict[str, Any],
                    deadline: float | None, cancel_event: Any | None) -> dict[str, Any]:
    from .client import CURRENT_REQUEST_CANCEL_EVENT
    from .async_jobs import capture_job_cancellation

    inherited_cancel = CURRENT_REQUEST_CANCEL_EVENT.get()
    job_cancel = capture_job_cancellation()

    def cancelled() -> bool:
        return bool((cancel_event is not None and cancel_event.is_set())
                    or (inherited_cancel is not None and inherited_cancel.is_set())
                    or (job_cancel is not None and job_cancel()))

    while True:
        if cancelled():
            return _cancelled_result()
        remaining = deadline - time.perf_counter() if deadline is not None else 0.05
        if deadline is not None and remaining <= 0:
            return _deadline_failure()
        if _RERANKER_DEADLINE_ADMISSION.acquire(timeout=min(remaining, 0.05)):
            break

    try:
        context = copy_context()

        class CombinedCancellation:
            def is_set(self) -> bool:
                return cancelled()

        worker_options = {**options, "cancel_event": CombinedCancellation()}

        def execute() -> dict[str, Any]:
            if deadline is None:
                return reranker.rerank(query, documents, **worker_options)
            from .monotonic_deadline import MonotonicDeadline, deadline_scope

            # Public rerank deadlines use perf_counter; deadline scopes use monotonic.
            remaining = max(0.0, deadline - time.perf_counter())
            with deadline_scope(MonotonicDeadline.from_timeout(remaining)):
                return reranker.rerank(query, documents, **worker_options)

        future = _RERANKER_DEADLINE_EXECUTOR.submit(context.run, execute)
    except Exception:
        _RERANKER_DEADLINE_ADMISSION.release()
        raise
    future.add_done_callback(lambda _future: _RERANKER_DEADLINE_ADMISSION.release())

    def accepted_result(result: Any) -> dict[str, Any]:
        if cancelled():
            return stopped_result(_cancelled_result(), observed=result)
        if _deadline_expired(deadline):
            return stopped_result(_deadline_failure(), observed=result)
        return result if isinstance(result, dict) else {"success": False, "error": "reranker failed"}

    def stopped_result(result: dict[str, Any], *, observed: Any = None) -> dict[str, Any]:
        from .auxiliary_execution import auxiliary_result_is_terminal

        not_started = future.cancel()
        done = future.done()
        if done and not not_started and observed is None:
            try:
                observed = future.result(timeout=0)
            except Exception:
                observed = None
        uncertain = not done or (not not_started and not auxiliary_result_is_terminal(observed))
        return {**result, "terminal": not uncertain, "retryable": False,
                "operation_not_started": not_started, "request_not_sent": not_started,
                "outcome_unknown": uncertain, "cleanup_unconfirmed": uncertain}

    while True:
        if cancelled():
            return stopped_result(_cancelled_result())
        remaining = deadline - time.perf_counter() if deadline is not None else 0.05
        if deadline is not None and remaining <= 0:
            return stopped_result(_deadline_failure())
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


def _snapshot_digest(snapshot: Path) -> str | None:
    info = _snapshot_digest_info(snapshot)
    return info[0] if info is not None else None


def _onnx_model_file(root: Path) -> tuple[str, Path] | None:
    """Return the supported CrossEncoder ONNX file without following links."""
    for relative in ("onnx/model.onnx", "model.onnx"):
        candidate = root.joinpath(*relative.split("/"))
        try:
            if candidate.is_symlink() or not candidate.is_file() or candidate.stat().st_size <= 0:
                continue
        except OSError:
            continue
        return relative, candidate
    return None


def _onnx_file_digest(path: Path) -> str | None:
    """Hash the exact local ONNX file while checking it stayed stable."""
    try:
        if path.is_symlink():
            return None
        before = path.stat()
        if not path.is_file() or before.st_size <= 0:
            return None
        digest = hashlib.sha256()
        with path.open("rb") as source:
            opened = os.fstat(source.fileno())
            if (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns) != (
                before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns,
            ):
                return None
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
            after = os.fstat(source.fileno())
        final = path.stat()
        identity = (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
        if identity != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
            return None
        if identity != (final.st_dev, final.st_ino, final.st_size, final.st_mtime_ns):
            return None
        return digest.hexdigest()
    except OSError:
        return None


def _onnx_snapshot_digest_once(snapshot: Path) -> str | None:
    from .model_file_identity import MODEL_VERIFICATION_CACHE, _SNAPSHOT_MAX_FILES
    from .onnx_export_cache import _tree_observation

    try:
        return MODEL_VERIFICATION_CACHE.verify(
            ("onnx-reranker-source-digest", str(snapshot.resolve(strict=True)), _SNAPSHOT_MAX_BYTES),
            observe=lambda: _tree_observation(snapshot, max_files=_SNAPSHOT_MAX_FILES,
                max_bytes=_SNAPSHOT_MAX_BYTES, deadline=float("inf"), allow_hf_blob_links=True),
            verify=lambda: _snapshot_digest(snapshot),
        )
    except BudgetExceededError:
        raise
    except (OSError, ValueError, RuntimeError):
        return None


def _onnx_file_digest_once(path: Path) -> str | None:
    from .model_file_identity import MODEL_VERIFICATION_CACHE, model_file_stat_identity
    from .onnx_export_cache import _reject_reparse_chain

    try:
        resolved = path.resolve(strict=True)
        def observe() -> tuple[int, ...]:
            _reject_reparse_chain(path.absolute())
            if path.resolve(strict=True) != resolved or not path.is_file() or path.stat().st_size <= 0:
                raise ValueError("unsafe ONNX artifact")
            return model_file_stat_identity(resolved)

        return MODEL_VERIFICATION_CACHE.verify(("onnx-reranker-file-digest", str(resolved)),
                                               observe=observe, verify=lambda: _onnx_file_digest(path))
    except BudgetExceededError:
        raise
    except (OSError, ValueError, RuntimeError):
        return None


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

        raw_model = models_cfg.get("reranker", "BAAI/bge-reranker-base")
        self.model_name = raw_model.strip() if isinstance(raw_model, str) and "\x00" not in raw_model else ""
        self.device = str(models_cfg.get("reranker_device", "cpu")).replace("\x00", "").strip() or "cpu"
        self.backend = str(models_cfg.get("reranker_backend", "torch")).replace("\x00", "").strip().lower() or "torch"
        self.active_backend: str | None = None
        self.active_device: str | None = None
        self._candidates: list[tuple[str, str]] | None = None
        self._candidate_index = -1
        # Prewarm must obey the same explicit retrieval feature switches as requests.
        self.enabled = bool(self.model_name) and all(
            features_cfg.get(name, True) is True for name in ("rag", "local_models", "reranker")
        )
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
        self._budgeted_setup_lock = threading.Lock()
        self._predict_lock = threading.Lock()
        self._npu_rank_lock = threading.Lock()
        self._cpu_gate = CooperativePriorityGate(_safe_int(cpu_cfg.get("foreground_priority"), 3))
        self._load_error: str | None = None
        self._load_error_time: float = 0.0
        self._load_retry_seconds = _LOAD_RETRY_SECONDS
        self._last_load_attempt: tuple[str, float, float, float | None] | None = None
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

    def prewarm(self) -> bool:
        """Load the configured local reranker through the normal resource path."""
        if not self.enabled or self._release_is_pending():
            return False
        if self._model is not None or not self._needs_gpu_admission():
            return self._ensure_model()
        reservation = self._claim_gpu_reservation()
        if not isinstance(reservation, tuple):
            return False
        from .gpu_sharing import capacity_guard

        lost = threading.Event()
        cleanup_confirmed = True
        try:
            with capacity_guard(self._gpu_reservation_store, *reservation) as lost:
                if lost is not None and lost.is_set():
                    return False
                cleanup_confirmed = False
                ready = self._ensure_model()
                cleanup_confirmed = "cleanup unconfirmed" not in (self._load_error or "").casefold()
            if lost is not None and lost.is_set():
                cleanup_confirmed = self.release()
                return False
            return ready
        finally:
            if cleanup_confirmed and lost is not None and not lost.is_set():
                self._release_gpu_reservation(reservation)
            elif not cleanup_confirmed:
                self._retain_gpu_until_drained(reservation, getattr(self._model, "cleanup_event", None))

    def active_model_name(self) -> str:
        return self.model_name

    def active_model_digest(self) -> str | None:
        return self._snapshot_digest_value if self.is_loaded() else None

    def active_runtime_fingerprint(self) -> str | None:
        return self._runtime_fingerprint_value if self.is_loaded() else None

    def _static_batch_size(self, backend: str, device: str) -> int:
        ov = self.config.get("openvino", {})
        configured = ov.get("npu_reranker_batch_size") if isinstance(ov, dict) else None
        if backend == "openvino" and str(device).upper().startswith("NPU") and type(configured) is int and configured == 1:
            return 1
        return self.batch_size

    def _runtime_fingerprint(self, backend: str, device: str) -> str:
        packages = ["sentence-transformers", "transformers"]
        if backend == "torch":
            packages.append("torch")
        elif backend == "openvino":
            packages.append("optimum-intel")
        elif backend.startswith("onnx-"):
            packages.append({
                "onnx-directml": "onnxruntime-directml", "onnx-cuda": "onnxruntime-gpu",
                "onnx-vitisai": "onnxruntime-vitisai",
            }.get(backend, "onnxruntime"))
            packages.append("optimum")
        identity = {
            "backend": backend, "device": str(device).casefold(),
            "max_length": self.max_length, "batch_size": self._static_batch_size(backend, device),
            "packages": {name: _package_version(name) for name in packages},
        }
        payload = json.dumps(identity, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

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
                try:
                    released = self.release(timeout_seconds=0.1)
                except Exception:
                    # Keep ownership and retry within the bounded cleanup window.
                    released = False
                if released:
                    with self._release_state_lock:
                        self._deferred_cleanup_state = "released"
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

    def _qualified_snapshot(self, expected_digest: str) -> tuple[Path, str, Callable[[], bool]] | None:
        check_auxiliary_budget("reranker snapshot identity")
        candidates: list[Path] = []
        configured_path = Path(self.model_name).expanduser()
        if configured_path.is_dir():
            candidates.append(configured_path)
        if self.model_name == "BAAI/bge-reranker-v2-m3":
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
            verified = snapshot_digest_info_for_load(candidate, max_bytes=total_budget,
                check=lambda: check_auxiliary_budget("reranker snapshot identity"), full_postcheck_if_unavailable=True)
            if verified is None:
                return None
            (digest, size), still_matches = verified
            total_budget -= size
            if digest == expected_digest:
                return candidate.resolve(strict=True), digest, still_matches
            if total_budget <= 0:
                return None
        return None

    def _capture_snapshot_max_bytes(self, snapshot: Path) -> int:
        """Runtime and ordinary explicit capture retain the existing tree bound."""
        return _SNAPSHOT_MAX_BYTES

    def _local_snapshot_for_model(self) -> Path | None:
        """Resolve one already-installed canonical snapshot; never downloads."""
        configured_path = Path(self.model_name).expanduser()
        if configured_path.is_dir() and not configured_path.is_symlink():
            return configured_path.resolve(strict=True)
        if self.model_name == "BAAI/bge-reranker-v2-m3":
            models_cfg = self.config.get("models", {}) if isinstance(self.config, dict) else {}
            try:
                from .trained_models import resolve_runtime_trained_model

                path = Path(resolve_runtime_trained_model(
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
        # Normal runtime loads do not hash every model file. The loaded revision
        # and runtime fingerprint scope cached scores; retain a digest when an
        # explicit evaluation captured one. Unknown identities bypass caching.
        revision = self._loaded_model_revision()
        if (
            type(revision) is not str
            or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", revision)
            or (snapshot_digest is not None and (
                type(snapshot_digest) is not str or not re.fullmatch(r"[0-9a-f]{64}", snapshot_digest)
            ))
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
        candidate_override = getattr(getattr(self, "_execution_local", None), "candidate_specs_override", None)
        if isinstance(candidate_override, list):
            return list(candidate_override)
        onnx_providers = {
            "cpu": "CPUExecutionProvider",
            "cpuexecutionprovider": "CPUExecutionProvider",
            "directml": "DmlExecutionProvider",
            "dml": "DmlExecutionProvider",
            "dmlexecutionprovider": "DmlExecutionProvider",
            "vitisai": "VitisAIExecutionProvider",
            "vitisaiexecutionprovider": "VitisAIExecutionProvider",
            "cuda": "CUDAExecutionProvider",
            "cudaexecutionprovider": "CUDAExecutionProvider",
            "rocm": "ROCMExecutionProvider",
            "rocmexecutionprovider": "ROCMExecutionProvider",
            "openvino": "OpenVINOExecutionProvider",
            "openvinoexecutionprovider": "OpenVINOExecutionProvider",
        }
        if self.backend == "onnx" or self.backend.startswith("onnx-"):
            requested = str(self.device).strip()
            pinned_directml = bool(re.fullmatch(r"DmlExecutionProvider:\d+", requested, re.IGNORECASE))
            requested_provider = "DmlExecutionProvider" if pinned_directml else onnx_providers.get(requested.casefold())
            if self.backend == "onnx":
                if requested.casefold() == "auto":
                    candidates = [
                        (backend, provider)
                        for backend, provider in automatic_embedding_candidates(self.config)
                        if backend.startswith("onnx-")
                    ]
                    candidates.append(("onnx-cpu", "CPUExecutionProvider"))
                    return list(dict.fromkeys(candidates))
                if requested_provider is None:
                    return []
                return [(f"onnx-{requested_provider.removesuffix('ExecutionProvider').casefold()}",
                         requested if pinned_directml else requested_provider)]

            backend_provider = onnx_providers.get(self.backend.removeprefix("onnx-").casefold())
            if backend_provider is None:
                return []
            if requested.casefold() not in {"auto", ""} and requested_provider != backend_provider:
                return []
            return [(self.backend, requested if pinned_directml else backend_provider)]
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
                if re.fullmatch(r"DmlExecutionProvider:\d+", requested, re.IGNORECASE):
                    return [("onnx-directml", requested)]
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

    def _discard_failed_owned_load(self, backend: str, device: str) -> bool:
        model = self._model
        if model is None or getattr(model, "owned_process", False) is not True:
            self._model = None
            return True
        try:
            model.close()
            release_model(self, used_cuda=uses_torch_cuda(backend, device))
        except Exception:
            # Keep the exact worker reachable until release confirms cleanup.
            self.active_backend, self.active_device = backend, device
            self._queue_deferred_release()
            return False
        self._model = None
        return True

    def _load_candidate(self, index: int, *, qualification: dict[str, Any] | None = None) -> bool:
        candidates = self._candidate_specs()
        if index < 0 or index >= len(candidates):
            return False
        backend, device = candidates[index]
        from .gpu_sharing import ordinary_cuda_route_allowed

        if not ordinary_cuda_route_allowed("reranker", backend, device, self._uses_gpu_route(backend, device)):
            return False
        previous_candidates, previous_index = getattr(self, "_candidates", None), getattr(self, "_candidate_index", -1)
        self._candidates = candidates
        self._candidate_index = index
        from .monotonic_deadline import current_deadline

        started = time.monotonic()
        deadline = current_deadline()
        remaining = deadline.remaining_seconds if deadline is not None else None
        if remaining is not None and not math.isfinite(remaining):
            remaining = None
        try:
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
            before_digest: str | None = None
            snapshot_current: Callable[[], bool] | None = None
            capture_digest = self.config.get("_capture_reranker_digest") is True
            if isinstance(qualification, dict):
                expected_digest = qualification.get("model_digest")
                if type(expected_digest) is not str or len(expected_digest) != 64:
                    raise ValueError("qualified reranker requires an exact SHA-256 snapshot digest")
                qualified = self._qualified_snapshot(expected_digest)
                if qualified is None:
                    raise ValueError("qualified reranker snapshot is unavailable or changed")
                qualified_snapshot, before_digest, snapshot_current = qualified
                resolved_model_name = str(qualified_snapshot)
            elif capture_digest:
                qualified_snapshot = self._local_snapshot_for_model()
                if qualified_snapshot is None:
                    raise ValueError("evaluation requires a canonical locally installed reranker snapshot")
                resolved_model_name = str(qualified_snapshot)
                verified = snapshot_digest_info_for_load(qualified_snapshot,
                    max_bytes=self._capture_snapshot_max_bytes(qualified_snapshot),
                    check=lambda: check_auxiliary_budget("reranker snapshot identity"), full_postcheck_if_unavailable=True)
                if verified is not None:
                    (before_digest, _), snapshot_current = verified
            if qualified_snapshot is not None and before_digest is None:
                raise ValueError("reranker snapshot digest unavailable within the bounded hash limit")
            if (self.model_name == "BAAI/bge-reranker-v2-m3"
                    and qualified_snapshot is None):
                models_cfg = self.config.get("models", {})
                from .trained_models import resolve_runtime_trained_model
                resolved_model_name = str(resolve_runtime_trained_model(
                    self.model_name,
                    models_cfg.get("reranker_revision", ""),
                    models_cfg.get("reranker_sha256", ""),
                    allow_download=(models_cfg.get("allow_hf_downloads") is True
                                    and not backend.startswith("onnx-")),
                ))
            onnx_artifact_path: Path | None = None
            onnx_artifact_digest: str | None = None
            reuse_onnx_identity = not capture_digest and not isinstance(qualification, dict)
            if backend.casefold() == "onnx" or backend.casefold().startswith("onnx-"):
                try:
                    from importlib import import_module
                    import_module("optimum.onnxruntime")
                except ImportError as exc:
                    raise RuntimeError(
                        "ONNX reranking requires the optional local-nlp-onnx dependency extra"
                    ) from exc
                if qualified_snapshot is None:
                    qualified_snapshot = self._local_snapshot_for_model()
                if qualified_snapshot is None:
                    raise ValueError("ONNX reranking requires an already-installed local model snapshot")
                resolved_model_name = str(qualified_snapshot)
                if reuse_onnx_identity:
                    before_digest = _onnx_snapshot_digest_once(qualified_snapshot)
                if before_digest is None:
                    raise ValueError("local reranker snapshot identity is unavailable")

                from .onnx_export_cache import OnnxExportCache

                def export_onnx(snapshot: Path, output: Path) -> None:
                    from sentence_transformers import CrossEncoder

                    exported = CrossEncoder(
                        str(snapshot),
                        local_files_only=True,
                        device="cpu",
                        max_length=self.max_length,
                        backend="onnx",
                        model_kwargs={
                            **onnx_model_kwargs(str(device)),
                            "file_name": "onnx/model.onnx",
                            "export": True,
                        },
                    )
                    exported.save_pretrained(str(output))

                def validate_onnx_export(output: Path) -> bool:
                    return (
                        _onnx_model_file(output) is not None
                        and (output / "config.json").is_file()
                        and any((output / name).is_file() for name in (
                            "tokenizer.json", "tokenizer_config.json", "vocab.txt", "spiece.model",
                        ))
                    )

                cache = OnnxExportCache(configured_state_dir(self.config))
                cached_export = cache.export(
                    qualified_snapshot,
                    provider=str(device),
                    runtime=self._runtime_fingerprint(backend, str(device)),
                    purpose="cross-encoder-reranker.onnx-export.v1",
                    exporter=export_onnx,
                    validator=validate_onnx_export,
                )
                selected_onnx = _onnx_model_file(cached_export.path)
                if selected_onnx is None:
                    raise ValueError("cached CrossEncoder export does not contain model.onnx")
                onnx_relative_path, onnx_artifact_path = selected_onnx
                onnx_artifact_digest = (_onnx_file_digest_once(onnx_artifact_path) if reuse_onnx_identity
                                        else _onnx_file_digest(onnx_artifact_path))
                if onnx_artifact_digest is None:
                    raise ValueError("cached CrossEncoder ONNX artifact changed or is unreadable")
                kwargs["device"] = "cpu"
                kwargs["backend"] = "onnx"
                kwargs["model_kwargs"] = {
                    **onnx_model_kwargs(str(device)),
                    "file_name": onnx_relative_path,
                    "export": False,
                }
                resolved_model_name = str(cached_export.path)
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
                # The verified cache path and explicit file_name were selected
                # above; CrossEncoder must not choose or create another export.
                pass
            def _create_cross_encoder():
                nonlocal resolved_model_name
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
                        model = CrossEncoder(snapshot_found, local_files_only=True, **kwargs)
                        resolved_model_name = snapshot_found
                        if qualified_snapshot is not None and Path(snapshot_found).resolve() != qualified_snapshot.resolve():
                            raise ValueError("loaded reranker snapshot differs from the qualified snapshot")
                    else:
                        models_cfg = self.config.get("models") if isinstance(self.config, dict) else None
                        allow_hf = models_cfg.get("allow_hf_downloads") is True if isinstance(models_cfg, dict) else False
                        if backend.startswith("onnx-") or not allow_hf:
                            raise
                        model = CrossEncoder(self.model_name, **kwargs)
                if qualified_snapshot is not None:
                    if snapshot_current is not None:
                        after_digest = before_digest if snapshot_current() else None
                    else:
                        after_digest = (_onnx_snapshot_digest_once(qualified_snapshot)
                                        if onnx_artifact_path is not None and reuse_onnx_identity
                                        else _snapshot_digest(qualified_snapshot))
                    if after_digest != before_digest:
                        raise ValueError("reranker snapshot changed between verification and load")
                    if isinstance(qualification, dict) and after_digest != qualification.get("model_digest"):
                        raise ValueError("qualified reranker snapshot changed while loading")
                    self._snapshot_path = qualified_snapshot
                    self._snapshot_digest_value = after_digest
                if onnx_artifact_path is not None:
                    loaded_digest = (_onnx_file_digest_once(onnx_artifact_path) if reuse_onnx_identity
                                     else _onnx_file_digest(onnx_artifact_path))
                    if loaded_digest is None or loaded_digest != onnx_artifact_digest:
                        raise ValueError("cached ONNX artifact changed while CrossEncoder loaded it")
                    self._loaded_onnx_artifact_sha256 = loaded_digest
                if backend == "onnx-directml" and ":" in str(device):
                    verify_pinned_onnx_device(getattr(model, "transformers_model", None), str(device))
                if backend == "openvino" and str(device).upper().startswith("NPU"):
                    ov_model = getattr(model, "transformers_model", None)
                    if ov_model is None:
                        raise RuntimeError("OpenVINO NPU reranker does not expose a reshapeable transformer")
                    batch = self._static_batch_size(backend, device)
                    ov_model.reshape(batch, self.max_length)
                    if cache_dir is not None and sequence_buckets_enabled(self.config, backend, device, role="reranker") and callable(getattr(ov_model, "clear_requests", None)):
                        model._lah_npu_static_shape = NpuStaticShape(ov_model, max_length=self.max_length, batch_size=batch)
                    else:
                        ov_model.compile()
                return model

            self._model = load_model(
                self,
                uses_cuda=uses_torch_cuda(backend, device),
                factory=_create_cross_encoder,
            )
            if isinstance(qualification, dict) and self._snapshot_digest_value != qualification.get("model_digest"):
                raise ValueError("loaded reranker digest does not match qualification")
            if isinstance(qualification, dict) and backend.startswith("onnx-"):
                if self._loaded_onnx_artifact_sha256 != qualification.get("onnx_artifact_sha256"):
                    raise ValueError("loaded reranker ONNX artifact does not match qualification")
            self.active_backend = backend
            self.active_device = str(device)
            self._loaded_model_path = resolved_model_name
            runtime_fingerprint = self._runtime_fingerprint(backend, str(device))
            if isinstance(qualification, dict) and runtime_fingerprint != qualification.get("runtime_fingerprint"):
                raise ValueError("loaded reranker runtime differs from qualification")
            self._runtime_fingerprint_value = runtime_fingerprint
            self._fallback_reason = self._load_error if index > 0 else None
            self._load_error = None
            self._load_retry_seconds = _LOAD_RETRY_SECONDS
            self._last_load_attempt = ("ready", started, time.monotonic(), remaining)
            return True
        except BudgetExceededError:
            # A cancelled/expired verification is not a failed model identity or
            # a reason to block the next independently funded physical load.
            self._candidates, self._candidate_index = previous_candidates, previous_index
            cleanup_confirmed = self._discard_failed_owned_load(backend, device)
            self._snapshot_path = None
            self._loaded_model_path = None
            self._snapshot_digest_value = None
            self._runtime_fingerprint_value = None
            self._loaded_onnx_artifact_sha256 = None
            if cleanup_confirmed:
                self.active_backend = None
                self.active_device = None
            raise
        except Exception as exc:
            from .owned_model import ModelLoadCleanupUnconfirmed
            if isinstance(exc, ModelLoadCleanupUnconfirmed):
                self._model = exc.owner
            cleanup_confirmed = self._discard_failed_owned_load(backend, device)
            self._snapshot_path = None
            self._loaded_model_path = None
            self._snapshot_digest_value = None
            self._runtime_fingerprint_value = None
            self._loaded_onnx_artifact_sha256 = None
            self._load_error = f"{backend}/{device}: {exc}" + ("; cleanup unconfirmed" if not cleanup_confirmed else "")
            self._load_error_time = time.time()
            self._load_retry_seconds = _reranker_load_retry_seconds(exc)
            outcome = ("reranker_load_timeout" if isinstance(exc, TimeoutError)
                       else "reranker_load_resource_pressure" if self._load_retry_seconds == _MEMORY_LOAD_RETRY_SECONDS
                       else "reranker_load_failed")
            self._last_load_attempt = (outcome, started, time.monotonic(), remaining)
            from .owned_model import DrainedModelLoadTimeout
            self._execution_local.load_drained = isinstance(exc, DrainedModelLoadTimeout)
            self._execution_local.load_failure_code = outcome
            if cleanup_confirmed:
                self.active_backend = None
                self.active_device = None
            return False

    def _load_failure_result(self) -> dict[str, Any]:
        # Request-local reason: a previous worker error is not proof that this
        # call attempted a load. Do not classify an idle/cooldown refusal as a
        # fresh timeout or change the existing retry/capacity policy.
        return {"success": False, "results": [],
                "error": self._load_error or "reranker disabled",
                "error_code": getattr(self._execution_local, "load_failure_code", "reranker_load_unavailable"),
                **({"cleanup_unconfirmed": True, "outcome_unknown": True} if self._release_is_pending() else {})}

    def _last_load_attempt_status(self) -> dict[str, Any] | None:
        attempt = self._last_load_attempt
        if attempt is None:
            return None
        outcome, started, finished, remaining = attempt
        return {"outcome": outcome, "duration_ms": round(max(0.0, finished - started) * 1000, 3),
                "age_seconds": round(max(0.0, time.monotonic() - finished), 3),
                "deadline_remaining_at_start_seconds": round(remaining, 3) if remaining is not None else None}

    def _ensure_model(self, *, allow_cpu_fallback: bool = True,
                      qualification: dict[str, Any] | None = None,
                      deadline: float | None = None) -> bool:
        self._execution_local.load_failure_code = "reranker_load_unavailable"
        if not self.enabled or self._release_is_pending():
            return False
        if _deadline_expired(deadline):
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
            if not allow_cpu_fallback:
                attempts = [index for index in attempts if index == 0 or
                            not str(candidates[index][1]).strip().lower().startswith("cpu")]
            if qualification is not None and not attempts:
                return False
            if (qualification is not None and self._load_error is not None
                    and self._candidates == candidates and attempts == [self._candidate_index]
                    and time.time() - self._load_error_time < self._load_retry_seconds):
                self._execution_local.load_failure_code = "reranker_load_backoff"
                return False
            if self._load_error is not None and not attempts:
                if time.time() - self._load_error_time < self._load_retry_seconds:
                    self._execution_local.load_failure_code = "reranker_load_backoff"
                    return False
                # All candidates failed. Start a new cycle after the cooldown
                # so a transient resource failure does not disable reranking
                # for the lifetime of the process.
                attempts = [index for index, (_, device) in enumerate(candidates)
                            if allow_cpu_fallback or index == 0 or
                            not str(device).strip().lower().startswith("cpu")]
            for index in attempts:
                if _deadline_expired(deadline):
                    return False
                if (
                    not allow_cpu_fallback
                    and index > 0
                    and str(candidates[index][1]).strip().lower().startswith("cpu")
                ):
                    continue
                self._execution_local.load_drained = False
                if self._load_candidate(index, qualification=qualification):
                    return not _deadline_expired(deadline)
                if self._release_is_pending():
                    return False
            return False

    def expire_idle_cuda_worker(self) -> bool:
        """Keep the lazy wrapper and its identity. Never block an active prediction."""
        with acquire_locks((self._predict_lock, self._load_lock), 0.0) as acquired:
            if (not acquired or self._release_is_pending()
                    or not uses_torch_cuda(self.active_backend, self.active_device)):
                return False
            from .owned_model import OwnedNLPModel
            model = self._model
            return isinstance(model, OwnedNLPModel) and model.expire_idle_worker()

    def release(self, timeout_seconds: float = 3.0) -> bool:
        """Detach the reranker model; CUDA allocator cleanup remains best-effort."""
        with acquire_locks((self._predict_lock, self._load_lock), timeout_seconds) as acquired:
            if not acquired:
                self._queue_deferred_release()
                return False
            model = self._model
            if model is None:
                return False
            owned_process = getattr(model, "owned_process", False) is True
            if owned_process:
                model.close()
                # Preserve the owner until the lifecycle registration is cleared.
                release_model(self, used_cuda=uses_torch_cuda(self.active_backend, self.active_device))
            shape = model_static_shape(model)
            if shape is not None:
                shape.release()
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
            if not owned_process:
                release_model(self, used_cuda=used_cuda)
            with self._release_state_lock:
                self._release_pending = False
                if self._deferred_cleanup_state in {"pending", "pending_timeout"}:
                    self._deferred_cleanup_state = "released"
            return True

    def close(self, timeout_seconds: float = 3.0) -> bool:
        if self._model is None:
            return True
        return self.release(timeout_seconds) or self._model is None

    def _predict(
        self, pairs: list[tuple[str, str]], *, priority: int, allow_cpu_fallback: bool = True,
        qualification: dict[str, Any] | None = None,
        deadline: float | None = None, cancel_event: Any | None = None,
        static_sequence_length: int | None = None,
    ) -> Any | None:
        receipt = getattr(self._execution_local, "direct_prediction_receipt", None)
        while True:
            if receipt is not None:
                # A subsequent load, prediction or fallback cannot inherit an
                # earlier completed physical call's receipt.
                receipt.returned = False
                receipt.cleanup_captured = False
                receipt.cleanup_event = None
            if ((cancel_event is not None and cancel_event.is_set()) or _deadline_expired(deadline)):
                return None
            if not self._ensure_model(allow_cpu_fallback=allow_cpu_fallback, qualification=qualification,
                                      **({"deadline": deadline} if deadline is not None else {})):
                return None

            if self._model is None:
                continue
            dispatched = False
            try:
                with ExitStack() as stack:
                    if deadline is None and cancel_event is None:
                        stack.enter_context(self._cpu_gate.slot(priority, timeout=0.0 if priority <= 1 else auxiliary_timeout(120.0)))
                        stack.enter_context(self._predict_lock)
                    else:
                        while True:
                            if ((cancel_event is not None and cancel_event.is_set())
                                    or _deadline_expired(deadline)):
                                return None
                            remaining = max(0.0, deadline - time.perf_counter()) if deadline is not None else 0.05
                            try:
                                stack.enter_context(self._cpu_gate.slot(priority, timeout=0.0 if priority <= 1 else min(remaining, 0.05)))
                                break
                            except TimeoutError:
                                if priority <= 1:
                                    raise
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
                    from .gpu_sharing import ordinary_cuda_route_allowed

                    if not ordinary_cuda_route_allowed("reranker", self.active_backend, self.active_device,
                                                       self._uses_gpu_route(self.active_backend, self.active_device)):
                        return None
                    is_openvino_npu = (
                        self.active_backend == "openvino"
                        and str(self.active_device or "").upper().startswith("NPU")
                    )
                    predict_pairs = pairs
                    batch = self._static_batch_size(self.active_backend or self.backend, str(self.active_device or self.device))
                    predict_kwargs: dict[str, Any] = {"batch_size": batch}
                    shape = model_static_shape(model) if is_openvino_npu else None
                    width = None
                    inventory = None
                    if is_openvino_npu:
                        remainder = len(pairs) % batch
                        if pairs and remainder:
                            predict_pairs = pairs + [pairs[-1]] * (batch - remainder)
                        if shape is not None:
                            inventory = exact_token_inventory(model, pairs)
                            exact = inventory.maximum if inventory is not None else None
                            width = static_sequence_length if static_sequence_length is not None else shape.plan(exact)
                            if (exact is None and width != self.max_length) or (exact is not None and exact > width):
                                raise RuntimeError("NPU reranking input exceeds its frozen shape without exact token evidence")
                        predict_kwargs["processing_kwargs"] = {
                            "text": {"padding": "max_length", "max_length": width if width is not None else self.max_length, "truncation": width is None}
                        }
                    shape_options = {"static_sequence_length": width} if width is not None else {}
                    payload = self._prediction_payload(pairs, **shape_options)
                    if inventory is not None and payload["input"] == predict_pairs:
                        if inventory.maximum > self.max_length:
                            reject_auxiliary_model_input_too_long()
                        # Static padding repeats the exact last pair under this
                        # tokenizer/lock. Charge every physical padded item as
                        # before, without tokenizing identical text a second time.
                        input_tokens = inventory.total + (len(predict_pairs) - len(pairs)) * inventory.last
                    else:
                        input_tokens = self._reranking_input_tokens(payload)
                    self._admit_pairs(pairs, **shape_options, payload=payload, input_tokens=input_tokens)
                    if shape is not None and width is not None:
                        check_auxiliary_budget("NPU reranker shape compilation")
                        shape.ensure(width)
                        check_auxiliary_budget("NPU reranker shape compilation completion")
                    if (cancel_event is not None and cancel_event.is_set()) or _deadline_expired(deadline):
                        return None
                    with auxiliary_call(model=self.model_name, kind="rerank", input_tokens=input_tokens):
                        dispatched = True
                        try:
                            scores = run_auxiliary_inference_attempt(
                                getattr(self, "telemetry", None), action="auxiliary.reranking", model=self.model_name,
                                operation=lambda: model.predict(
                                    predict_pairs, show_progress_bar=False, **predict_kwargs,
                                ),
                            )
                        except BaseException:
                            if receipt is not None:
                                # Snapshot only this exact failed model while
                                # prediction ownership is still held.
                                receipt.cleanup_captured = True
                                try:
                                    receipt.cleanup_event = getattr(model, "cleanup_event", None)
                                except Exception:
                                    receipt.cleanup_event = None
                            raise
                        if receipt is not None:
                            # CrossEncoder or the owned worker returned its
                            # score response. A later caller deadline does not
                            # make this physical handoff remain in flight.
                            receipt.returned = True
                if (cancel_event is not None and cancel_event.is_set()) or _deadline_expired(deadline):
                    return None
                if self._release_is_pending():
                    self.release(timeout_seconds=0.1)
                return scores[:len(pairs)] if is_openvino_npu else scores
            except (AuxiliaryAdmissionError, BudgetExceededError):
                raise
            except Exception as exc:
                if isinstance(exc, TimeoutError) and not dispatched:
                    # Slot contention does not invalidate the loaded model.
                    raise
                if dispatched and (isinstance(exc, TimeoutError) or "cleanup unconfirmed" in str(exc).casefold()):
                    raise AuxiliaryAdmissionError({"success": False, "results": [], "error": str(exc),
                        "error_code": "reranker_outcome_unknown", "terminal": True, "retryable": False,
                        "cleanup_unconfirmed": True, "outcome_unknown": True}) from exc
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
        from .opencode_priority import opencode_has_priority
        store = getattr(self, "_gpu_reservation_store", None)
        if store is None:
            return False
        opencode_priority = opencode_has_priority()
        ordinary_cuda = False
        if not opencode_priority and getattr(self, "backend", None) in {"auto", "torch"}:
            from .reranker_contracts import BGE_RERANKER, BGE_REVISION, BGE_WEIGHT_SHA256
            from .gpu_sharing import ordinary_cuda_route_matches

            models = self.config.get("models", {})
            if (getattr(self, "model_name", None) == BGE_RERANKER
                    and models.get("reranker_revision") == BGE_REVISION
                    and models.get("reranker_sha256") == BGE_WEIGHT_SHA256):
                active_backend = getattr(self, "active_backend", None)
                configured_device = str(getattr(self, "device", "")).casefold()
                route = (active_backend or "torch", getattr(self, "active_device", None) or self.device)
                if active_backend is None and configured_device == "auto":
                    candidates = self._candidate_specs()
                    index = max(0, self._candidate_index + 1) if self._candidates == candidates else 0
                    route = candidates[index] if index < len(candidates) else (None, None)
                ordinary_cuda = configured_device in {"auto", "cuda", "cuda:0"} and ordinary_cuda_route_matches("reranker", *route)
        if opencode_priority or ordinary_cuda:
            from .gpu_sharing import claim_shared_capacity, estimate_weight_budget, local_weight_bytes

            from .reranker_contracts import BGE_RERANKER, BGE_REVISION, BGE_WEIGHT_SHA256, local_bge_weight_bytes

            models = self.config.get("models", {})
            if (getattr(self, "model_name", None) == BGE_RERANKER and isinstance(models, dict)
                    and models.get("reranker_revision") == BGE_REVISION and models.get("reranker_sha256") == BGE_WEIGHT_SHA256):
                weight_bytes = local_bge_weight_bytes()
            else:
                weight_bytes = local_weight_bytes(self._local_snapshot_for_model())
            requested = estimate_weight_budget(weight_bytes)
            resident, since = self._resident_cuda_storage()
            return claim_shared_capacity(store, requested, self.config, "reranker",
                resident_bytes=min(weight_bytes or 0, resident), resident_since=since,
                **({"ordinary_cuda": True,
                    **({"native_floor": self._native_auxiliary_floor} if callable(getattr(self, "_native_auxiliary_floor", None)) else {}),
                    **({"native_reclaim": self._native_auxiliary_reclaim} if callable(getattr(self, "_native_auxiliary_reclaim", None)) else {})} if ordinary_cuda else {}))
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

    def _resident_cuda_storage(self) -> tuple[int, float | None]:
        if self.active_backend != "torch" or self._model is None:
            return 0, None
        from .owned_model import OwnedNLPModel

        if isinstance(self._model, OwnedNLPModel):
            return self._model.resident_cuda_storage()
        return 0, None

    def _retain_gpu_until_drained(self, reservation: tuple[str, str], drained: Any) -> None:
        """Continue lease renewal until this exact worker confirms cleanup."""
        from .gpu_sharing import capacity_guard

        def drain() -> None:
            with capacity_guard(self._gpu_reservation_store, *reservation) as lost:
                # Without a cleanup event, retain the lease until it is lost or
                # the process exits. No unverified release is safe.
                event = drained if isinstance(drained, threading.Event) else threading.Event()
                while not event.wait(1.0):
                    if lost is not None and lost.is_set():
                        return
                if lost is None or not lost.is_set():
                    self._release_gpu_reservation(reservation)

        threading.Thread(target=drain, name="reranker-gpu-drain", daemon=True).start()

    def _release_gpu_reservation(self, reservation: tuple[str, str]) -> bool:
        store = getattr(self, "_gpu_reservation_store", None)
        if store is None:
            return False
        digest, generation = reservation
        from .gpu_sharing import release_shared_capacity

        shared = release_shared_capacity(store, digest, generation)
        if shared is not None:
            return shared
        try:
            return bool(
                store.renew(digest, generation, state="idle")
                and store.release(digest, generation)
            )
        except (OSError, ValueError):
            return False

    def _prediction_payload(self, pairs: list[tuple[str, str]], *, static_sequence_length: int | None = None) -> dict[str, Any]:
        npu = self.active_backend == "openvino" and str(self.active_device or "").upper().startswith("NPU")
        batch = self._static_batch_size(self.active_backend or self.backend, str(self.active_device or self.device))
        padded = pairs
        if npu and pairs and len(pairs) % batch:
            padded = pairs + [pairs[-1]] * (batch - len(pairs) % batch)
        return {"input": padded, "options": {"batch_size": batch,
            "max_length": self.max_length, "padding": "max_length" if npu else "longest",
            "truncation": static_sequence_length is None,
            **({"static_sequence_length": static_sequence_length} if static_sequence_length is not None else {})}}

    def _admit_pairs(self, pairs: list[tuple[str, str]], *, static_sequence_length: int | None = None,
                     payload: dict[str, Any] | None = None, input_tokens: int | None = None) -> dict[str, Any]:
        if payload is None:
            payload = self._prediction_payload(pairs, **({"static_sequence_length": static_sequence_length} if static_sequence_length is not None else {}))
        if input_tokens is None:
            input_tokens = self._reranking_input_tokens(payload)
        execution = auxiliary_identity(model_digest=self._loaded_model_revision(),
            provider=self.active_backend or self.backend, device=str(self.active_device or self.device),
            payload=payload, contract="reranking-v1")
        decision = admit_auxiliary(self.config, kind="reranking", model=self.model_name,
            purpose="relevance", payload=payload, execution=execution,
            input_tokens=input_tokens, resource_counts={"candidates": len(payload["input"])})
        self._execution_local.qualification_id = decision["qualification"].get("qualification_id", "")
        return decision

    def rag_window_identity_matches(self) -> bool:
        from .reranker_contracts import BGE_RERANKER, BGE_REVISION

        return self.model_name == BGE_RERANKER and self._model is not None and self._loaded_model_revision() == BGE_REVISION

    def rag_window_tokenizer(self) -> Any:
        from .reranker_contracts import BGE_RERANKER, BGE_REVISION, local_bge_reranker_tokenizer

        models = self.config.get("models", {})
        if self.model_name != BGE_RERANKER or (self._model is None and models.get("reranker_revision") != BGE_REVISION):
            return None
        if self._model is not None and not self.rag_window_identity_matches():
            return None
        return local_bge_reranker_tokenizer()

    def _reranking_input_tokens(self, payload: dict[str, Any]) -> int:
        model = self._model
        if (getattr(model, "owned_process", False) is True
                and not callable(getattr(getattr(model, "tokenizer", None), "encode", None))
                and self.rag_window_identity_matches()):
            from types import SimpleNamespace
            try:
                model = SimpleNamespace(tokenizer=self.rag_window_tokenizer())
            except Exception:
                # Preserve the conservative byte guard when the exact local
                # tokenizer cannot be verified; never authorize guessed tokens.
                model = self._model
        return auxiliary_model_tokens(model, payload["input"], max_length=self.max_length)

    @request_budgeted
    def rerank(
        self, query: str, documents: list[str], top_k: int | None = None,
        priority: int = 3, allow_cpu_fallback: bool | None = None,
        qualification: dict[str, Any] | None = None, cancel_event: Any | None = None,
        deadline: float | None = None, execution_budget: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if documents and not self.model_name:
            return {"success": False, "results": [], "error_code": "reranking_route_unavailable",
                    "error": "No reranking model is configured.", "operation_not_started": True,
                    "request_not_sent": True, "terminal": True, "retryable": False}
        # Older evaluation receipts may still exist in config, but they no
        # longer select or authorize the configured runtime route.
        qualification = None
        from .monotonic_deadline import current_deadline

        inherited_deadline = current_deadline()
        if inherited_deadline is not None and math.isfinite(inherited_deadline.remaining_seconds):
            scoped_deadline = time.perf_counter() + inherited_deadline.remaining_seconds
            deadline = min(deadline, scoped_deadline) if deadline is not None else scoped_deadline
        budget = current_execution_budget()
        if budget is not None:
            budget_deadline = time.perf_counter() + max(0.0, budget.deadline.deadline - time.monotonic())
            deadline = min(deadline, budget_deadline) if deadline is not None else budget_deadline
        if cancel_event is not None and cancel_event.is_set():
            return _cancelled_result()
        if _deadline_expired(deadline):
            return _deadline_failure()
        from .client import CURRENT_REQUEST_CANCEL_EVENT
        from .async_jobs import capture_job_cancellation

        cancellable = (cancel_event is not None or CURRENT_REQUEST_CANCEL_EVENT.get() is not None
                       or capture_job_cancellation() is not None)
        if ((deadline is not None or cancellable)
                and not threading.current_thread().name.startswith("reranker-deadline")):
            return _bounded_rerank(self, query, documents, {
                "top_k": top_k, "priority": priority, "allow_cpu_fallback": allow_cpu_fallback,
                "qualification": qualification, "cancel_event": cancel_event, "deadline": deadline,
            }, deadline, cancel_event)
        if not isinstance(documents, (list, tuple)) or not any(document is not None for document in documents):
            return {"success": True, "model": self.model_name, "results": []}
        if not self.enabled:
            return {"success": False, "results": [], "error": self._load_error or "reranker disabled"}
        return self._rerank_owned(query, documents, top_k, priority, allow_cpu_fallback,
                                  qualification, cancel_event, deadline)

    def _rerank_budgeted(
        self, query: str, documents: list[str], top_k: int | None, priority: int,
        allow_cpu_fallback: bool | None, qualification: dict[str, Any] | None,
        cancel_event: Any | None, deadline: float | None,
    ) -> dict[str, Any]:
        from .client import CURRENT_REQUEST_CANCEL_EVENT

        try:
            auxiliary_preflight(self.config, kind="reranking", model=self.model_name, purpose="relevance")
            needs_setup = self._model is None or self._release_is_pending()
            if needs_setup:
                # Exact tokenizer and route evidence require a loaded model.
                # Cold setup owns its admission only until setup completes;
                # no subscriber may retain that lease across shared execution.
                timeout = auxiliary_timeout(120.0)
                if deadline is not None:
                    timeout = min(timeout, max(0.0, deadline - time.perf_counter()))
                with acquire_locks((self._budgeted_setup_lock,), timeout) as acquired:
                    if not acquired or _deadline_expired(deadline):
                        return {**_deadline_failure(), "operation_not_started": True, "request_not_sent": True}
                    if cancel_event is not None and cancel_event.is_set():
                        return _cancelled_result()
                    check_auxiliary_budget("reranking cold setup wait")
                    if self._model is None or self._release_is_pending():
                        setup = self._rerank_owned(query, documents, top_k, priority,
                            allow_cpu_fallback, qualification, cancel_event, deadline, _phase="setup")
                        if setup.get("success") is not True:
                            return setup
            loaded_model = self._model
            execution = self._execution_identity()
            configured = (self.config, self.backend, self.device, self.model_name)
            route = (self.active_backend, self.active_device,
                     self._snapshot_digest_value, self._runtime_fingerprint_value)

            def owner_current() -> bool:
                return (
                    loaded_model is not None and self._model is loaded_model and not self._release_is_pending()
                    and self.config is configured[0]
                    and (self.backend, self.device, self.model_name) == configured[1:]
                    and (self.active_backend, self.active_device,
                         self._snapshot_digest_value, self._runtime_fingerprint_value) == route
                    and self._execution_identity() == execution
                )

            def route_changed() -> dict[str, Any]:
                return {"success": False, "error_code": "reranker_route_changed",
                        "error": "Reranker route changed before shared execution began",
                        "operation_not_started": True, "request_not_sent": True, "retryable": True, "results": []}

            clean_query = str(query or "").replace("\x00", "").strip()
            clean_docs = [str(document or "").replace("\x00", "") for document in documents if document is not None]
            if top_k is not None:
                top_k = _safe_int(top_k, len(clean_docs), 1)
            pairs = [(clean_query, document) for document in clean_docs]
            batches = [pairs[start:start + 2] for start in range(0, len(pairs), 2)]
            if self._uses_gpu_route(route[0], route[1]):
                # The warm request already tried its exact locked cache path.
                # A newly loaded route can try once as well; never reuse an
                # unlocked GPU cache read after removing subscriber admission.
                cached = (self._resident_gpu_cache_hit(clean_query, clean_docs, top_k=top_k,
                    priority=priority, allow_cpu_fallback=allow_cpu_fallback is not False,
                    cancel_event=cancel_event, deadline=deadline) if needs_setup else None)
            else:
                cached = self._rerank_uncached(clean_query, clean_docs, top_k=top_k, priority=priority,
                    allow_cpu_fallback=allow_cpu_fallback is not False, cache_only=True,
                    qualification=qualification)
            if isinstance(cached, dict):
                if not owner_current():
                    return route_changed()
                check_auxiliary_budget("cached reranking")
                return cached
            batch_input_tokens = [self._reranking_input_tokens(self._prediction_payload(batch)) for batch in batches]
            if not owner_current():
                return route_changed()
            key = stable_hash({"execution": execution, "loaded_owner": id(loaded_model),
                "runtime_fingerprint": route[3], "snapshot_digest": route[2], "query": clean_query,
                "documents": clean_docs, "top_k": top_k, "allow_cpu_fallback": allow_cpu_fallback,
                "qualification": getattr(self._execution_local, "qualification_id", "")})
            shared_cleanup: list[Any] = []

            def compute() -> dict[str, Any]:
                if not owner_current():
                    return route_changed()
                # SingleFlight invokes this in an empty Context. Own the GPU
                # lease here so its keepalive and exact route capability bind
                # the physical thread, not whichever subscriber still waits.
                worker_cancel = CURRENT_REQUEST_CANCEL_EVENT.get()
                return self._rerank_owned(clean_query, clean_docs, top_k, priority,
                    allow_cpu_fallback is not False, qualification, worker_cancel, deadline,
                    _phase="physical", _shared_cleanup=shared_cleanup, _shared_owner_current=owner_current)

            wait_timeout = None if deadline is None else max(0.0, deadline - time.perf_counter())
            if wait_timeout is not None and wait_timeout <= 0:
                return _deadline_failure()
            return run_auxiliary_shared(self.flight_group, key, compute,
                model=self.model_name, kind="rerank", batch_input_tokens=batch_input_tokens,
                wait_timeout=wait_timeout,
                drain_event=lambda: shared_cleanup[0] if shared_cleanup else None,
                cancel_event=cancel_event)
        except (AuxiliaryAdmissionError, BudgetExceededError) as error:
            return {**error.result(), "results": []}

    def _rerank_admitted(self, query: str, documents: list[str], *, top_k: int | None,
                         priority: int, allow_cpu_fallback: bool | None,
                         qualification: dict[str, Any] | None, cancel_event: Any | None,
                         deadline: float | None) -> dict[str, Any]:
        if current_execution_budget() is not None:
            return self._rerank_budgeted(query, documents, top_k, priority, allow_cpu_fallback,
                                         qualification, cancel_event, deadline)
        return self._rerank_without_admission(query, documents, top_k=top_k, priority=priority,
            allow_cpu_fallback=allow_cpu_fallback is not False, qualification=qualification,
            cancel_event=cancel_event, deadline=deadline)

    def _resident_gpu_cache_hit(self, query: str, documents: list[str], *, top_k: int | None,
                                priority: int, allow_cpu_fallback: bool,
                                cancel_event: Any | None, deadline: float | None) -> dict[str, Any] | None:
        """Return only a fully cached result bound to the exact loaded GPU owner."""
        model = getattr(self, "_model", None)
        if (model is None or not getattr(self, "cache_enabled", False)
                or not isinstance(self.active_backend, str) or not self.active_backend
                or not isinstance(self.active_device, str) or not self.active_device
                or not self._uses_gpu_route(self.active_backend, self.active_device)
                or model_static_shape(model) is not None
                or getattr(getattr(self, "_execution_local", None), "qualification_id", "")):
            return None
        # Never wait for an active prediction, load or deferred release just to
        # try the cache. A miss or owner drift takes the ordinary admission path.
        with acquire_locks((self._predict_lock, self._load_lock), 0.0) as acquired:
            if (not acquired or self._model is not model or self._release_is_pending()
                    or not isinstance(self.active_backend, str) or not self.active_backend
                    or not isinstance(self.active_device, str) or not self.active_device
                    or not self._uses_gpu_route(self.active_backend, self.active_device)
                    or model_static_shape(model) is not None):
                return None
            clean_docs = [str(d or "").replace("\x00", "") for d in documents if d is not None]
            if not clean_docs:
                return None
            clean_query = str(query or "").replace("\x00", "").strip()
            clean_top_k = _safe_int(top_k, len(clean_docs), 1) if top_k is not None else None
            backend, device = self.active_backend, self.active_device
            configured_route, config = (self.backend, self.device), self.config
            digest, fingerprint = self._snapshot_digest_value, self._runtime_fingerprint_value
            onnx_digest = getattr(self, "_loaded_onnx_artifact_sha256", None)
            qualification_id = getattr(self._execution_local, "qualification_id", "")
            budgeted = current_execution_budget() is not None
            accepted = False

            def owner_current() -> bool:
                return (self._model is model and self.enabled and self.cache_enabled and not self._release_is_pending()
                        and self.config is config and (self.backend, self.device) == configured_route
                        and self.active_backend == backend and self.active_device == device
                        and self._snapshot_digest_value == digest and self._runtime_fingerprint_value == fingerprint
                        and getattr(self, "_loaded_onnx_artifact_sha256", None) == onnx_digest
                        and getattr(self._execution_local, "qualification_id", "") == qualification_id)

            def authorize_hit(execution_identity: str, cache_identity: str | None) -> bool:
                nonlocal accepted
                if cache_identity is None or not owner_current():
                    return False
                if budgeted:
                    auxiliary_preflight(self.config, kind="reranking", model=self.model_name, purpose="relevance")
                    check_auxiliary_budget("cached reranking")
                accepted = owner_current() and self._execution_identity() == execution_identity
                return accepted

            result = self._rerank_uncached_impl(
                clean_query, clean_docs, top_k=clean_top_k, priority=_safe_int(priority, 3),
                allow_cpu_fallback=allow_cpu_fallback, cache_only=True,
                cancel_event=cancel_event, deadline=deadline, resident_cache_guard=authorize_hit,
            )
            if result is None or result.get("success") is not True:
                return result
            if not accepted:
                return None
            result["backend"], result["device"] = backend, device
            if not budgeted:
                result["reranker_backend"], result["reranker_device"] = backend, device
                if self._fallback_reason:
                    result["fallback_reason"] = self._fallback_reason
        # As in the ordinary direct path, record only metadata after releasing
        # model ownership locks, never keep prediction blocked for telemetry.
        if not budgeted:
            collector = getattr(self, "training_collector", None)
            if collector:
                collector.observe_metadata("retrieval")
        return result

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
        *, _phase: str = "request", _shared_cleanup: list[Any] | None = None,
        _shared_owner_current: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        qualification = None
        if cancel_event is not None and cancel_event.is_set():
            return _cancelled_result()
        if _deadline_expired(deadline):
            return _deadline_failure()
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
            return self._rerank_admitted(
                query,
                documents,
                top_k=top_k,
                priority=priority,
                allow_cpu_fallback=allow_cpu_fallback,
                qualification=qualification,
                cancel_event=cancel_event,
                deadline=deadline,
            )
        def shared_route_changed() -> dict[str, Any]:
            return {"success": False, "error_code": "reranker_route_changed",
                    "error": "Reranker route changed before shared execution began",
                    "operation_not_started": True, "request_not_sent": True, "retryable": True, "results": []}

        if _shared_owner_current is not None and not _shared_owner_current():
            return shared_route_changed()
        if _phase != "setup":
            try:
                cached = self._resident_gpu_cache_hit(
                    query, documents, top_k=top_k, priority=priority,
                    allow_cpu_fallback=allow_cpu_fallback is not False, cancel_event=cancel_event, deadline=deadline,
                )
            except (AuxiliaryAdmissionError, BudgetExceededError) as error:
                return {**error.result(), "results": []}
            if cached is not None:
                if _shared_owner_current is not None and not _shared_owner_current():
                    return shared_route_changed()
                return cached
        if _phase == "request" and current_execution_budget() is not None:
            return self._rerank_budgeted(query, documents, top_k, priority, allow_cpu_fallback,
                                         qualification, cancel_event, deadline)

        def admitted() -> dict[str, Any]:
            if _shared_owner_current is not None and not _shared_owner_current():
                return shared_route_changed()
            if _phase == "setup":
                ready = self._ensure_model(allow_cpu_fallback=allow_cpu_fallback is not False,
                    qualification=qualification, **({"deadline": deadline} if deadline is not None else {}))
                if not ready:
                    return _deadline_failure() if _deadline_expired(deadline) else self._load_failure_result()
                return {"success": True}
            if _phase == "physical":
                return self._rerank_without_admission(query, documents, top_k=top_k, priority=priority,
                    allow_cpu_fallback=allow_cpu_fallback is not False, qualification=qualification,
                    cancel_event=cancel_event, deadline=deadline)
            return self._rerank_admitted(query, documents, top_k=top_k, priority=priority,
                allow_cpu_fallback=allow_cpu_fallback, qualification=qualification,
                cancel_event=cancel_event, deadline=deadline)

        reservation = self._claim_gpu_reservation() if self._needs_gpu_admission() else None
        if reservation is False:
            if _shared_owner_current is not None and not _shared_owner_current():
                return shared_route_changed()
            if allow_cpu_fallback:
                candidates = self._candidate_specs()
                cpu_candidates = [
                    candidate for candidate in candidates
                    if str(candidate[1]).strip().casefold().startswith("cpu")
                    or str(candidate[0]).strip().casefold().endswith("-cpu")
                ]
                if cpu_candidates:
                    if (self._model is not None
                            and self._uses_gpu_route(self.active_backend, self.active_device)
                            and not self.release()):
                        return {
                            "success": False,
                            "error_code": "gpu_reserved",
                            "error": "GPU admission is unavailable and the loaded accelerator model could not be released",
                            "retryable": True,
                            "results": [],
                        }
                    previous_override = getattr(self._execution_local, "candidate_specs_override", None)
                    self._execution_local.candidate_specs_override = cpu_candidates
                    try:
                        if not self._ensure_model(
                            allow_cpu_fallback=True,
                            **({"deadline": deadline} if deadline is not None else {}),
                        ):
                            return {
                                "success": False,
                                "error_code": "gpu_reserved",
                                "error": self._load_error or "GPU admission is unavailable and CPU fallback failed",
                                "fallback_reason": "GPU admission unavailable; CPU fallback failed",
                                "retryable": True,
                                "results": [],
                            }
                        self._fallback_reason = "GPU admission unavailable; used CPU fallback"
                        if _phase == "setup":
                            return {"success": True}
                        return self._rerank_without_admission(
                            query,
                            documents,
                            top_k=top_k,
                            priority=priority,
                            allow_cpu_fallback=True,
                            qualification=qualification,
                            cancel_event=cancel_event,
                            deadline=deadline,
                        )
                    finally:
                        if previous_override is None:
                            try:
                                del self._execution_local.candidate_specs_override
                            except AttributeError:
                                pass
                        else:
                            self._execution_local.candidate_specs_override = previous_override
            return {
                "success": False,
                "error_code": "gpu_reserved",
                "error": "GPU admission is unavailable",
                "retryable": True,
                "results": [],
            }
        result: dict[str, Any] | None = None
        lease_lost: threading.Event | None = None
        self._execution_local.load_drained = False
        previous_receipt = getattr(self._execution_local, "direct_prediction_receipt", None)
        direct_receipt = (_DirectPredictionReceipt() if isinstance(reservation, tuple)
                          and (_phase == "physical" or (current_execution_budget() is None
                               and (deadline is not None or cancel_event is not None))) else None)
        self._execution_local.direct_prediction_receipt = direct_receipt
        try:
            if isinstance(reservation, tuple):
                store = getattr(self, "_gpu_reservation_store", None)
                if store is None:
                    return {
                        "success": False,
                        "error_code": "gpu_reservation_lost",
                        "error": "GPU reservation store is unavailable",
                        "operation_not_started": True,
                        "retryable": True,
                        "results": [],
                    }
                from .gpu_sharing import capacity_guard

                with capacity_guard(store, reservation[0], reservation[1]) as lease_lost:
                    if lease_lost.is_set():
                        return {
                            "success": False,
                            "error_code": "gpu_reservation_lost",
                            "error": "GPU reservation was lost before reranking started",
                        "operation_not_started": True,
                            "retryable": True,
                            "results": [],
                        }
                    result = admitted()
                    if lease_lost.is_set():
                        result = {
                            "success": False,
                            "error_code": "gpu_reservation_lost",
                            "error": "GPU reservation was lost during reranking; results were discarded",
                            "outcome_unknown": True,
                            "retryable": False,
                            "results": [],
                        }
                return result
            result = admitted()
            return result
        except (AuxiliaryAdmissionError, BudgetExceededError) as error:
            result = {**error.result(), "results": []}
            return result
        finally:
            from .auxiliary_execution import auxiliary_result_is_terminal

            # A failed constructor never populates self._model. Keep the caller's
            # timeout, but release this call's capacity after verified worker exit.
            drained_load = (getattr(self._execution_local, "load_drained", False) is True
                            and self._model is None and isinstance(result, dict)
                            and result.get("error_code") == "deadline_exceeded")
            self._execution_local.load_drained = False
            # This direct request ran synchronously on the lease-owning thread.
            # A caller-visible timeout/cancel still discards the result; only
            # release capacity when the exact physical prediction returned.
            # Shared physical workers have their own distinct receipt; subscriber
            # cancellation and unconfirmed cleanup never authorize release.
            drained_prediction = (
                direct_receipt is not None and direct_receipt.returned
                and getattr(self._execution_local, "direct_prediction_receipt", None) is direct_receipt
                and isinstance(result, dict)
                and (result.get("error_code") == "deadline_exceeded" or result.get("cancelled") is True)
                and not any(flag in result and result[flag] is not False for flag in (
                    "outcome_unknown", "cleanup_unconfirmed", "in_progress", "preempted",
                    "_lah_partial_response", "output_truncated", "partial",
                ))
                and not self._release_is_pending()
            )
            self._execution_local.direct_prediction_receipt = previous_receipt
            uncertain = not auxiliary_result_is_terminal(result) and not (drained_load or drained_prediction)
            if isinstance(reservation, tuple) and not uncertain and not (lease_lost is not None and lease_lost.is_set()):
                self._release_gpu_reservation(reservation)
            elif isinstance(reservation, tuple) and uncertain:
                event = (direct_receipt.cleanup_event if direct_receipt is not None and direct_receipt.cleanup_captured
                         else getattr(self._model, "cleanup_event", None))
                if _shared_cleanup is not None:
                    _shared_cleanup.append(event)
                self._retain_gpu_until_drained(reservation, event)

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
        if not documents or not isinstance(documents, (list, tuple)):
            return {"success": True, "model": self.model_name, "results": []}
        clean_docs = [str(d or "").replace("\x00", "") for d in documents if d is not None]
        if not clean_docs:
            return {"success": True, "model": self.model_name, "results": []}
        if not self._ensure_model(allow_cpu_fallback=allow_cpu_fallback, qualification=qualification,
                                  **({"deadline": deadline} if deadline is not None else {})):
            if _deadline_expired(deadline):
                return _deadline_failure()
            return self._load_failure_result()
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

        # Only RAG can bind ranking results to current source documents.
        # Low-level/windowed reranking must never write content itself.
        collector = getattr(self, "training_collector", None)
        scoring_top_k = clean_top_k
        def request_key() -> str:
            return stable_hash({
                "execution": self._execution_identity(),
                "query": clean_query,
                "documents": clean_docs,
                "top_k": scoring_top_k,
                "allow_cpu_fallback": allow_cpu_fallback,
            })

        if deadline is not None or cancel_event is not None:
            # This path does not enter the inner single-flight group. Preserve
            # its previous strict UTF-8 input check without serializing and
            # hashing the entire ranking request.
            try:
                for text in (clean_query, *clean_docs):
                    if not text.isascii():
                        text.encode("utf-8")
            except UnicodeEncodeError:
                # The canonical key reproduces the previous malformed-input
                # exception (including its serialized field position).
                request_key()
                raise
            result = self._rerank_uncached(
                    clean_query,
                    clean_docs,
                    top_k=scoring_top_k,
                    priority=clean_priority,
                    allow_cpu_fallback=allow_cpu_fallback,
                    qualification=qualification,
                    cancel_event=cancel_event,
                    deadline=deadline,
                )
        else:
            key = request_key()
            try:
                result, _coalesced = self.flight_group.do(
                    key,
                    lambda: self._rerank_uncached(
                        clean_query,
                        clean_docs,
                        top_k=scoring_top_k,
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
        output = dict(result)
        if isinstance(output.get("results"), list):
            output["results"] = [dict(item) if isinstance(item, dict) else item for item in output["results"]]
        output.setdefault("reranker_backend", self.active_backend)
        output.setdefault("reranker_device", self.active_device)
        if self._fallback_reason:
            output.setdefault("fallback_reason", self._fallback_reason)

        if collector and output.get("success") is True:
            collector.observe_metadata("retrieval")

        if clean_top_k is not None and isinstance(output.get("results"), list):
            output["results"] = output["results"][:clean_top_k]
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
        args = (query, documents, top_k, priority, allow_cpu_fallback)
        kwargs = dict(cache_only=cache_only, qualification=qualification, cancel_event=cancel_event, deadline=deadline)
        if model_static_shape(self._model) is None:
            return self._rerank_uncached_impl(*args, **kwargs)
        # Preserve one score shape across every microbatch and cache lookup.
        # An interleaved request cannot change the active compiled shape.
        until = deadline if deadline is not None else time.perf_counter() + auxiliary_timeout(120.0)
        while True:
            if cancel_event is not None and cancel_event.is_set():
                return _cancelled_result()
            if _deadline_expired(deadline):
                return _deadline_failure()
            remaining = max(0.0, until - time.perf_counter())
            with acquire_locks((self._npu_rank_lock,), min(remaining, 0.05)) as acquired:
                if acquired:
                    return self._rerank_uncached_impl(*args, **kwargs)
            if remaining <= 0:
                return None if cache_only else {"success": False, "error": "NPU ranking shape is busy", "retryable": True, "results": []}

    def _rerank_uncached_impl(
        self,
        query: str,
        documents: list[str],
        top_k: int | None = None,
        priority: int = 3,
        allow_cpu_fallback: bool = True,
        *, cache_only: bool = False, qualification: dict[str, Any] | None = None,
        cancel_event: Any | None = None, deadline: float | None = None,
        resident_cache_guard: Callable[[str, str | None], bool] | None = None,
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
        max_restarts = 1 if cache_only else max(1, len(self._candidate_specs()) + 1)
        for _restart in range(max_restarts):
            result = stopped()
            if result is not None:
                return result
            execution_identity = self._execution_identity()
            cache_identity = self._cache_identity(allow_cpu_fallback=allow_cpu_fallback)
            shape = model_static_shape(self._model)
            width = None
            if shape is not None:
                all_pairs = [(query, doc) for doc in documents]
                exact = exact_token_max(self._model, all_pairs)
                if exact is not None and exact > self.max_length:
                    # Preserve the existing structured overlength rejection.
                    auxiliary_model_tokens(self._model, all_pairs, max_length=self.max_length)
                width = shape.plan(exact)
                if cache_identity is not None:
                    cache_identity = stable_hash({"identity": cache_identity, "sequence_protocol": BUCKET_PROTOCOL, "static_sequence_length": width})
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
                get_many = getattr(self.cache, "get_many", None)
                if callable(get_many):
                    cached_scores = get_many(cache_keys)
                else:
                    for key in dict.fromkeys(cache_keys):
                        cached = self.cache.get(key)
                        if cached is not None:
                            cached_scores[key] = cached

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
                    try:
                        predicted = self._predict(
                            missing_pairs[start:stop],
                            priority=priority,
                            allow_cpu_fallback=allow_cpu_fallback,
                            qualification=qualification,
                            deadline=deadline,
                            cancel_event=cancel_event,
                            **({"static_sequence_length": width} if width is not None else {}),
                        )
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
                if pending_writes:
                    set_many = getattr(self.cache, "set_many", None)
                    if callable(set_many):
                        set_many(dict(pending_writes))
                    else:
                        for key, value in pending_writes:
                            self.cache.set(key, value)
            if resident_cache_guard is None:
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
            if resident_cache_guard is not None:
                if not resident_cache_guard(execution_identity, cache_identity):
                    return None
                result = stopped()
                if result is not None:
                    return result
                self._cache_hits += local_cache_hits
                self._computed += len(pending_writes)
            return {
                "success": True, "model": self.model_name, "backend": self.active_backend or self.backend,
                "device": self.active_device or self.device, "results": ranked,
                "cache_hits": local_cache_hits, "computed": len(pending_writes),
                "cache_enabled": use_cache,
                **({} if use_cache else {"cache_bypass_reason": (
                    "loaded_model_identity_unavailable" if self.cache_enabled else "cache_disabled"
                )}),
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
            "last_load_attempt": self._last_load_attempt_status(),
            "fallback_reason": self._fallback_reason,
            "cache_enabled": self.cache_enabled,
            "cache": self.cache.stats(),
            "cache_hits_runtime": self._cache_hits,
            "computed_runtime": self._computed,
            "batch_size": self.batch_size,
            "effective_batch_size": self._static_batch_size(self.active_backend or self.backend, str(self.active_device or self.device)) if self.active_device else None,
            "npu_static_sequence_length": shape.compiled_width if (shape := model_static_shape(self._model)) is not None else None,
            "npu_static_compile_pending": shape.compiled_width is None if shape is not None else None,
            "max_length": self.max_length,
            "priority_gate": self._cpu_gate.status(),
        }
