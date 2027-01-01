from __future__ import annotations

from collections.abc import Mapping

import importlib.metadata
import json
import hashlib
import logging
import math
import os
import platform
import re
import shutil
import tempfile
import threading
import time
import ctypes
from ctypes import wintypes
import uuid
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from .cache import SQLiteCache, SingleFlightGroup, TieredCache, stable_hash
from .embedding_contracts import (
    _E5_MODEL, _E5_REVISION, e5_cuda_precision_contract, local_e5_weight_bytes,
    local_e5_tokenizer as _local_e5_tokenizer, verified_local_e5_snapshot,
)
from .nomic_contract import (
    NOMIC_V2_MOE_MODEL,
    NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM,
    apply_nomic_prefix,
    is_nomic_v2_moe_model,
    nomic_input_protocol_id,
    nomic_task_prefix,
    truncate_and_normalize_vector,
)
from .priority_gate import CooperativePriorityGate
from .npu_static_shapes import BUCKET_PROTOCOL, NpuStaticShape, exact_token_inventory, model_static_shape, sequence_buckets_enabled
from .accelerators import (
    automatic_embedding_candidates, onnx_model_kwargs, openvino_cache_dir,
    openvino_device_candidates, verify_pinned_onnx_device,
)
from .state_paths import configured_state_dir
from .model_lifecycle import acquire_locks, load_model, release_model, uses_torch_cuda
from .execution_admission import request_budgeted
from .request_budget import BudgetExceededError, current_execution_budget
from .auxiliary_execution import (
    AuxiliaryAdmissionError, admit_auxiliary, auxiliary_boundary, auxiliary_call, auxiliary_identity,
    auxiliary_model_tokens, auxiliary_preflight, auxiliary_timeout, auxiliary_tokens, check_auxiliary_budget,
    reject_auxiliary_model_input_too_long, run_auxiliary_shared, auxiliary_result_is_terminal,
)
from .telemetry_attempts import run_auxiliary_inference_attempt

logger = logging.getLogger(__name__)


def embedding_runtime_identity(backend: str, device: str) -> dict[str, Any]:
    packages = ("sentence-transformers", "transformers", "torch")
    if backend == "openvino":
        packages += ("openvino", "optimum-intel")
    elif backend != "sentence-transformers":
        return {}
    try:
        versions = {name: importlib.metadata.version(name) for name in packages}
    except importlib.metadata.PackageNotFoundError:
        return {}
    return {"backend": backend, "device": device, "python": platform.python_version(), "packages": versions}


_QUALIFIED_SNAPSHOT_MAX_FILES = 20_000
_QUALIFIED_SNAPSHOT_MAX_DIRECTORIES = 4_096
_QUALIFIED_SNAPSHOT_MAX_BYTES = 2 * 1024 * 1024 * 1024
_QUALIFIED_SNAPSHOT_MAX_SECONDS = 30.0


class _WindowsModelSnapshotPin:
    """Private staged model bytes held against writes and renames on Windows."""

    def __init__(self, path: Path, root: Path, digest: str, handles: list[Any]):
        self.path, self.root, self.digest, self.handles = path, root, digest, handles
        self.closed = False

    def close(self) -> None:
        if self.closed:
            return
        handles, self.handles = self.handles, []
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True) if os.name == "nt" else None
        if kernel32 is not None:
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = ctypes.c_int
        for handle in reversed(handles):
            try:
                if hasattr(handle, "close"):
                    handle.close()
                else:
                    kernel32.CloseHandle(handle)
            except Exception:
                logger.exception("Failed to release qualified embedding snapshot handle")
        root = self.root.resolve()
        if root.parent != Path(tempfile.gettempdir()).resolve() or not root.name.startswith("lah-embed-pin-"):
            raise RuntimeError("qualified embedding snapshot cleanup root changed")
        shutil.rmtree(root)
        self.closed = True


def _check_qualified_work(deadline: float, cancel_event: Any = None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("qualified embedding request was cancelled")
    if time.monotonic() >= deadline:
        raise TimeoutError("qualified embedding snapshot exceeded its work deadline")


def _copy_qualified_file(source: Path, target: Path, max_bytes: int, deadline: float,
                         cancel_event: Any = None) -> int:
    copied = 0
    with source.open("rb") as src, target.open("xb") as dst:
        while chunk := src.read(min(1024 * 1024, max_bytes - copied + 1)):
            _check_qualified_work(deadline, cancel_event)
            copied += len(chunk)
            if copied > max_bytes:
                raise RuntimeError("qualified embedding snapshot exceeds its byte limit")
            dst.write(chunk)
    return copied


def _pin_windows_snapshot(source: Path, expected_digest: str, *, deadline: float | None = None,
                          cancel_event: Any = None,
                          expected_weight_sha256: str | None = None) -> _WindowsModelSnapshotPin:
    """Copy local model bytes, then hash and deny writes/deletes under held Win32 handles."""
    if os.name != "nt":
        raise RuntimeError("immutable embedding snapshots require Windows file-sharing enforcement")
    if not isinstance(expected_digest, str) or len(expected_digest) != 64 or any(
        char not in "0123456789abcdef" for char in expected_digest.lower()
    ):
        raise RuntimeError("qualified embedding route has no valid SHA-256 digest")
    if expected_weight_sha256 is not None and re.fullmatch(r"[0-9a-f]{64}", expected_weight_sha256) is None:
        raise RuntimeError("configured trained embedding weight has no valid SHA-256 digest")
    deadline = deadline if deadline is not None else time.monotonic() + _QUALIFIED_SNAPSHOT_MAX_SECONDS
    _check_qualified_work(deadline, cancel_event)
    source = source.resolve(strict=True)
    if not source.is_dir():
        raise RuntimeError("qualified embedding source is not a local directory")
    temp_parent = Path(tempfile.gettempdir()).resolve()
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    security_descriptor = ctypes.c_void_p()
    convert_sddl = advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert_sddl.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p),
                             ctypes.POINTER(ctypes.c_uint32)]
    convert_sddl.restype = ctypes.c_int
    if not convert_sddl("D:P(A;OICI;FA;;;OW)(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)", 1,
                        ctypes.byref(security_descriptor), None):
        raise OSError(ctypes.get_last_error(), "could not build private model snapshot ACL")

    class SecurityAttributes(ctypes.Structure):
        _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p),
                    ("bInheritHandle", wintypes.BOOL)]

    attributes = SecurityAttributes(ctypes.sizeof(SecurityAttributes), security_descriptor, False)
    create_directory = kernel32.CreateDirectoryW
    create_directory.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(SecurityAttributes)]
    create_directory.restype = ctypes.c_int
    try:
        for _attempt in range(3):
            root = temp_parent / f"lah-embed-pin-{uuid.uuid4().hex}"
            if create_directory(str(root), ctypes.byref(attributes)):
                break
            if ctypes.get_last_error() != 183:
                raise OSError(ctypes.get_last_error(), "could not create private model snapshot")
        else:
            raise FileExistsError("could not allocate unique private model snapshot")
    finally:
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        kernel32.LocalFree(security_descriptor)
    root = root.resolve()
    staged = root / "model"
    handles: list[Any] = []
    create_file = kernel32.CreateFileW
    create_file.restype = ctypes.c_void_p
    create_file.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
                            ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    kernel32.GetFileAttributesW.argtypes = [ctypes.c_wchar_p]
    kernel32.GetFileAttributesW.restype = ctypes.c_uint32
    invalid = ctypes.c_void_p(-1).value
    generic_read, share_read, open_existing, backup_semantics = 0x80000000, 0x1, 3, 0x02000000

    def locked_handle(path: Path, *, directory: bool) -> Any:
        flags = backup_semantics if directory else 0
        handle = create_file(str(path), generic_read, share_read, None, open_existing, flags, None)
        if handle == invalid:
            raise OSError(ctypes.get_last_error(), "could not lock qualified embedding snapshot")
        return handle

    try:
        file_count = directory_count = total_bytes = 0
        staged.mkdir()
        stack = [(source, staged)]
        while stack:
            current, target_dir = stack.pop()
            _check_qualified_work(deadline, cancel_event)
            with os.scandir(current) as entries:
                for entry in entries:
                    _check_qualified_work(deadline, cancel_event)
                    attrs = kernel32.GetFileAttributesW(entry.path)
                    if attrs == 0xFFFFFFFF:
                        raise RuntimeError("qualified embedding source changed during snapshot copy")
                    target = target_dir / entry.name
                    if entry.is_dir(follow_symlinks=False):
                        if entry.is_symlink() or attrs & 0x400:
                            raise RuntimeError("qualified embedding source contains a directory reparse point")
                        directory_count += 1
                        if directory_count > _QUALIFIED_SNAPSHOT_MAX_DIRECTORIES:
                            raise RuntimeError("qualified embedding snapshot exceeds its directory limit")
                        target.mkdir()
                        stack.append((Path(entry.path), target))
                    else:
                        if entry.is_dir(follow_symlinks=True):
                            raise RuntimeError("qualified embedding source contains a directory reparse point")
                        file_count += 1
                        if file_count > _QUALIFIED_SNAPSHOT_MAX_FILES:
                            raise RuntimeError("qualified embedding snapshot exceeds its file limit")
                        source_file = Path(entry.path).resolve(strict=True)
                        if not source_file.is_file():
                            raise RuntimeError("qualified embedding source contains a non-file reparse point")
                        total_bytes += _copy_qualified_file(
                            source_file, target, _QUALIFIED_SNAPSHOT_MAX_BYTES - total_bytes,
                            deadline, cancel_event,
                        )
        if file_count == 0:
            raise RuntimeError("qualified embedding snapshot is empty")
        modules_path = staged / "modules.json"
        if modules_path.stat().st_size > 1024 * 1024:
            raise RuntimeError("qualified embedding module manifest exceeds its size limit")
        _check_qualified_work(deadline, cancel_event)
        try:
            modules = json.loads(modules_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError) as exc:
            raise RuntimeError("qualified embedding snapshot has no valid SentenceTransformers manifest") from exc
        if not isinstance(modules, list):
            raise RuntimeError("qualified embedding snapshot has an invalid module manifest")
        staged_root = staged.resolve()
        for module in modules:
            relative = module.get("path") if isinstance(module, dict) else None
            if not isinstance(relative, str):
                raise RuntimeError("qualified embedding module path is missing")
            module_path = (staged / relative).resolve(strict=False)
            # Hub snapshots omit empty directories; the built-in Normalize has no weights.
            if (module.get("type") in (
                    "sentence_transformers.sentence_transformer.modules.normalize.Normalize",
                    "sentence_transformers.models.Normalize",
                )
                    and module_path.parent == staged_root and module_path.name == relative
                    and not module_path.exists()):
                directory_count += 1
                if directory_count > _QUALIFIED_SNAPSHOT_MAX_DIRECTORIES:
                    raise RuntimeError("qualified embedding snapshot exceeds its directory limit")
                module_path.mkdir()
            if (module_path != staged_root and staged_root not in module_path.parents) or not module_path.is_dir():
                raise RuntimeError("qualified embedding module path escapes its snapshot")

        # Lock root and staging parent before enumerating any child. Then lock each
        # directory before os.walk enters it, preventing concurrent rename races.
        handles.append(locked_handle(root, directory=True))
        handles.append(locked_handle(staged, directory=True))
        pinned_files: list[tuple[str, Path, Any]] = []
        pinned_bytes = 0
        directory_count = 1
        for current, dirs, files in os.walk(staged, followlinks=False):
            _check_qualified_work(deadline, cancel_event)
            current_path = Path(current)
            for name in sorted(dirs):
                directory_count += 1
                if directory_count > _QUALIFIED_SNAPSHOT_MAX_DIRECTORIES:
                    raise RuntimeError("qualified embedding snapshot exceeds its directory limit")
                child = current_path / name
                attrs = kernel32.GetFileAttributesW(str(child))
                if child.is_symlink() or attrs == 0xFFFFFFFF or attrs & 0x400:
                    raise RuntimeError("qualified embedding staging contains a reparse point")
                handles.append(locked_handle(child, directory=True))
            for name in sorted(files):
                _check_qualified_work(deadline, cancel_event)
                path = current_path / name
                attrs = kernel32.GetFileAttributesW(str(path))
                if attrs == 0xFFFFFFFF or attrs & 0x400:
                    raise RuntimeError("qualified embedding staging contains a reparse point")
                file_handle = locked_handle(path, directory=False)
                import msvcrt
                fd = msvcrt.open_osfhandle(file_handle, os.O_RDONLY | os.O_BINARY)
                stream = os.fdopen(fd, "rb")
                handles.append(stream)
                pinned_bytes += os.fstat(stream.fileno()).st_size
                if len(pinned_files) + 1 > _QUALIFIED_SNAPSHOT_MAX_FILES or pinned_bytes > _QUALIFIED_SNAPSHOT_MAX_BYTES:
                    raise RuntimeError("qualified embedding snapshot exceeds its file or byte limit")
                pinned_files.append((path.relative_to(staged).as_posix(), path, stream))
        digest = hashlib.sha256()
        weight_digest = None
        for relative_name, path, stream in sorted(pinned_files):
            _check_qualified_work(deadline, cancel_event)
            relative = relative_name.encode("utf-8")
            digest.update(len(relative).to_bytes(4, "big"))
            digest.update(relative)
            size = os.fstat(stream.fileno()).st_size
            digest.update(size.to_bytes(8, "big"))
            hashing_pinned_weight = expected_weight_sha256 is not None and relative_name == "model.safetensors"
            if hashing_pinned_weight:
                weight_digest = hashlib.sha256()
            while chunk := stream.read(1024 * 1024):
                _check_qualified_work(deadline, cancel_event)
                digest.update(chunk)
                if hashing_pinned_weight and weight_digest is not None:
                    weight_digest.update(chunk)
            stream.seek(0)
        if expected_weight_sha256 is not None:
            if weight_digest is None:
                raise RuntimeError("qualified trained embedding snapshot has no model.safetensors weight")
            if weight_digest.hexdigest() != expected_weight_sha256:
                raise RuntimeError("qualified trained embedding weight SHA-256 mismatch")
        observed = digest.hexdigest()
        if observed != expected_digest.lower():
            raise RuntimeError("qualified embedding snapshot digest differs from its evaluated route")
        return _WindowsModelSnapshotPin(staged, root, observed, handles)
    except BaseException:
        for handle in reversed(handles):
            try:
                handle.close() if hasattr(handle, "close") else kernel32.CloseHandle(handle)
            except Exception:
                pass
        shutil.rmtree(root, ignore_errors=True)
        raise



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


def _openvino_export_cache_path(
    config: dict[str, Any], model_name: str, *, revision: str | None,
    max_seq_length: int, device: str, verified_source_digest: str | None = None,
) -> Path:
    """Return a versioned local path for a reusable SentenceTransformers OpenVINO IR."""
    root = configured_state_dir(config, create=True) / "openvino-models"
    versions: dict[str, str] = {}
    for package in ("sentence-transformers", "transformers", "optimum-intel", "openvino"):
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            versions[package] = "missing"
    key = stable_hash({
        "format": 1,
        "model": str(model_name),
        "revision": revision,
        "max_seq_length": int(max_seq_length),
        "device": str(device).upper(),
        "packages": versions,
        **({"verified_source_digest": verified_source_digest} if verified_source_digest is not None else {}),
    })
    return root / key


def _openvino_export_cache_ready(path: Path) -> bool:
    """Require the SentenceTransformers manifest and a complete OpenVINO IR."""
    try:
        modules = json.loads((path / "modules.json").read_text(encoding="utf-8"))
        if not isinstance(modules, list):
            return False
        root = path.resolve()
        for module in modules:
            relative = module.get("path") if isinstance(module, dict) else None
            if not isinstance(relative, str):
                continue
            module_path = (path / relative).resolve()
            if module_path != root and root not in module_path.parents:
                continue
            xml = module_path / "openvino" / "openvino_model.xml"
            if xml.is_file() and (xml.with_suffix(".bin").is_file() or xml.with_suffix(".BIN").is_file()):
                return True
        return False
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return False


def _persist_openvino_export(model: Any, path: Path) -> bool:
    """Save a successful in-memory export atomically; cache failure stays non-fatal."""
    if _openvino_export_cache_ready(path):
        return True
    root = path.parent.resolve()
    target = path.resolve()
    if target.parent != root:
        return False
    temp_path: Path | None = None
    try:
        root.mkdir(parents=True, exist_ok=True)
        temp_path = Path(tempfile.mkdtemp(prefix=f".{path.name}.tmp-", dir=root))
        model.save(str(temp_path), create_model_card=False)
        if not _openvino_export_cache_ready(temp_path):
            raise RuntimeError("SentenceTransformers save did not produce a complete OpenVINO IR")
        if _openvino_export_cache_ready(path):
            return True
        if path.exists():
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
        os.replace(temp_path, path)
        temp_path = None
        return True
    except Exception as exc:
        logger.warning("OpenVINO export cache save failed (%s)", type(exc).__name__)
        return False
    finally:
        if temp_path is not None:
            shutil.rmtree(temp_path, ignore_errors=True)


class _EmbeddingGPUAdmissionRequired(RuntimeError):
    """Cold constructor has not entered its physical GPU admission lane."""


def _uses_gpu_route(backend: Any, device: Any) -> bool:
    backend_name = str(backend or "").lower()
    device_name = str(device or "").upper()
    return (
        uses_torch_cuda(backend_name, device)
        or (backend_name == "openvino" and device_name.startswith("GPU"))
        or backend_name == "onnx-directml"
    )


def _limit_embedding_cpu_threads(backend: Any, device: Any) -> None:
    if str(backend).lower() != "sentence-transformers" or str(device).lower() != "cpu":
        return
    try:
        import torch

        if hasattr(torch, "set_num_threads") and torch.get_num_threads() > 4:
            torch.set_num_threads(max(1, min(4, (os.cpu_count() or 4) // 2)))
    except Exception:
        pass


class EmbeddingModel:
    """Lazy local embeddings with GPU acceleration, CPU fallback and cross-workspace persistent cache."""

    @staticmethod
    def runtime_fingerprint(backend: str, device: str) -> str | None:
        identity = embedding_runtime_identity(backend, device)
        return stable_hash(identity) if identity else None

    def __init__(self, config: dict[str, Any]):
        cfg = config if isinstance(config, dict) else {}
        self.config = cfg
        models = cfg.get("models") if isinstance(cfg.get("models"), dict) else {}
        server_cfg = cfg.get("server") if isinstance(cfg.get("server"), dict) else {}
        features_cfg = cfg.get("features") if isinstance(cfg.get("features"), dict) else {}
        cpu_cfg = cfg.get("cpu_retrieval") if isinstance(cfg.get("cpu_retrieval"), dict) else {}
        cache_cfg = cfg.get("cache") if isinstance(cfg.get("cache"), dict) else {}

        raw_model = models.get("embedding", NOMIC_V2_MOE_MODEL)
        self.model_name = raw_model.strip() if isinstance(raw_model, str) and "\x00" not in raw_model else ""
        self.device = str(models.get("embedding_device", "cpu")).replace("\x00", "").strip() or "cpu"
        self.backend = str(models.get("embedding_backend", "auto")).replace("\x00", "").strip().lower() or "auto"
        if is_nomic_v2_moe_model(self.model_name):
            # Nomic has no automatic cross-backend fallback. A missing route
            # stays on the exact native model identity and fails closed.
            if self.backend == "auto":
                self.backend = "llama_cpp"
            if self.device == "auto":
                self.device = "cpu"
        self.active_backend: str | None = None
        self.active_device: str | None = None
        self._st_candidates: list[tuple[str, str]] | None = None
        self._st_candidate_index = -1
        self._st_candidate_receipt: tuple[str, str, int] | None = None
        self.ollama_url = str(server_cfg.get("ollama_url", "http://127.0.0.1:11434")).replace("\x00", "").rstrip("/")
        self.enabled = bool(features_cfg.get("rag", True)) and bool(self.model_name)
        raw_trust_remote_code = bool(cpu_cfg.get("embedding_trust_remote_code", False))
        has_pinned_review = bool(models.get("trusted_remote_code_operator_override"))
        self.trust_remote_code = raw_trust_remote_code and has_pinned_review
        self.max_seq_length = _safe_int(cpu_cfg.get("embedding_max_seq_length"), 8192, 128)
        self.batch_size = _safe_int(cpu_cfg.get("embedding_batch_size"), 32, 1)
        self._model = None
        self._nomic_candidate_owner = None
        self._nomic_candidate_active = False
        self._nomic_candidate_hold = False
        self._load_lock = threading.Lock()
        self._cpu_gate = CooperativePriorityGate(_safe_int(cpu_cfg.get("foreground_priority"), 3))
        self._embedding_gpu_gate = CooperativePriorityGate(_safe_int(cpu_cfg.get("foreground_priority"), 3))
        self._load_error: str | None = None
        self._load_error_time: float = 0.0
        self._fallback_reason: str | None = None
        self.flight_group = SingleFlightGroup(shards=16, default_timeout_seconds=90.0)
        state_dir = configured_state_dir(cfg)
        raw_state_dir = server_cfg.get("state_dir")
        self._gpu_reservation_path = (state_dir / "external-gpu-reservation"
                                      if isinstance(raw_state_dir, (str, os.PathLike)) and str(raw_state_dir).strip()
                                      else None)
        self._gpu_reservation_store = None
        if self._gpu_reservation_path is not None:
            from .external_gpu_reservation import ExternalGpuReservationStore

            self._gpu_reservation_store = ExternalGpuReservationStore(self._gpu_reservation_path)
        self.cache = TieredCache(
            SQLiteCache(
                state_dir / "cache.sqlite",
                namespace="embeddings",
                ttl_seconds=_safe_int(cache_cfg.get("embedding_ttl_seconds"), 30 * 86400),
                max_entries=_safe_int(cache_cfg.get("embedding_max_entries"), 100_000),
            ),
            l1_entries=_safe_int(cache_cfg.get("l1_embedding_entries"), 4096),
            l1_ttl_seconds=_safe_int(cache_cfg.get("l1_embedding_ttl_seconds"), 3600),
        )
        self.cache_enabled = bool(cache_cfg.get("embeddings", True))
        self._memory_hits = 0
        self._computed = 0
        self._batch_deduplicated = 0
        self._ollama_model_name = self.model_name
        self._loaded_model_name = self.model_name
        self._active_cache_identity: str | None = None
        self._active_embedding_dimension: int | None = None
        self._identity_dimension_lock = threading.Lock()
        self._dimensions_by_identity: dict[str, int] = {}
        self._model_provenance_lock = threading.Lock()
        self._model_provenance_by_identity: dict[str, dict[str, str | None]] = {}
        self._model_instance_epochs: dict[str, str] = {}
        self._loaded_model_revision: str | None = None
        self._loaded_model_digest: str | None = None
        self._snapshot_pin: _WindowsModelSnapshotPin | None = None
        self._encoder_lock_state = threading.RLock()
        self._execution_local_state = threading.local()

    @property
    def _encoder_lock(self) -> threading.RLock:
        lock = getattr(self, "_encoder_lock_state", None)
        if lock is None:
            lock = threading.RLock()
            self._encoder_lock_state = lock
        return lock

    @_encoder_lock.setter
    def _encoder_lock(self, value: threading.RLock) -> None:
        self._encoder_lock_state = value

    @property
    def _execution_local(self) -> threading.local:
        local_state = getattr(self, "_execution_local_state", None)
        if local_state is None:
            local_state = threading.local()
            self._execution_local_state = local_state
        return local_state

    @_execution_local.setter
    def _execution_local(self, value: threading.local) -> None:
        self._execution_local_state = value

    def encode_qualified(
        self, texts: list[str], *, expected_model_digest: str, query: bool = False,
        priority: int = 3, wait_timeout_seconds: float | None = None, cancel_event: Any = None,
        expected_backend: str | None = None, expected_device: str | None = None, language: str = "en",
        runtime_candidate_only: bool = False,
    ) -> dict[str, Any]:
        """Use a route-digest-bound Windows snapshot without changing ordinary loads."""
        from .nomic_candidate_execution import native_nomic_requested, native_nomic_candidate_required, run_nomic_runtime_candidate
        if native_nomic_requested(self.backend, self.model_name) or (expected_backend == "llama_cpp" and is_nomic_v2_moe_model(self.model_name)):
            if runtime_candidate_only is not True:
                return native_nomic_candidate_required()
            return run_nomic_runtime_candidate(self, texts, expected_model_digest=expected_model_digest,
                expected_backend=expected_backend, expected_device=expected_device, query=query,
                priority=priority, wait_timeout_seconds=wait_timeout_seconds, cancel_event=cancel_event, language=language)
        if runtime_candidate_only is not False:
            return native_nomic_candidate_required()
        if not isinstance(expected_model_digest, str) or len(expected_model_digest) != 64:
            return {"success": False, "error_code": "qualified_embedding_model_unavailable",
                    "error": "qualified route has no SHA-256 digest"}
        try:
            budget = _QUALIFIED_SNAPSHOT_MAX_SECONDS if wait_timeout_seconds is None else max(0.0, float(wait_timeout_seconds))
            request_budget = current_execution_budget()
            deadline = min(time.monotonic() + min(budget, _QUALIFIED_SNAPSHOT_MAX_SECONDS),
                           request_budget.deadline.deadline if request_budget is not None else float("inf"))
            with acquire_locks((self._encoder_lock,), max(0.0, deadline - time.monotonic())) as acquired:
                if not acquired:
                    return {"success": False, "error_code": "qualified_embedding_busy",
                            "error": "qualified embedding lock wait exceeded its deadline",
                            "timed_out": True, "operation_not_started": True, "retryable": True}
                if cancel_event is not None and cancel_event.is_set():
                    return {"success": False, "cancelled": True, "operation_not_started": True}
                pin = self._snapshot_pin
                if self._model is not None and (pin is None or pin.digest != expected_model_digest.lower()):
                    return {"success": False, "error_code": "qualified_embedding_model_unavailable",
                            "error": "a different embedding model is already active"}
                if self.backend not in {"sentence-transformers", "openvino", "auto"} or (
                    self.backend == "auto" and (expected_backend is None or expected_device is None)
                ):
                    return {"success": False, "error_code": "qualified_embedding_backend_unavailable",
                            "error": "qualified snapshots require SentenceTransformers/OpenVINO"}
                candidates = self._candidate_specs()
                requested = (expected_backend, expected_device)
                candidate = requested if expected_backend is not None or expected_device is not None else (
                    candidates[0] if candidates else (None, None)
                )
                if candidate[0] not in {"sentence-transformers", "openvino"} or candidate not in candidates:
                    return {"success": False, "error_code": "qualified_embedding_backend_unavailable",
                            "error": "qualified backend and device are not configured runtime candidates"}
                if self._model is not None and (self.active_backend, self.active_device) != candidate:
                    return {"success": False, "error_code": "qualified_embedding_backend_unavailable",
                            "error": "a different embedding backend or device is already active"}
                self._execution_local.qualified_pin_digest = expected_model_digest.lower()
                self._execution_local.qualified_pin_deadline = deadline
                self._execution_local.qualified_cancel_event = cancel_event
                self._execution_local.qualified_candidate = candidate
                self._execution_local.qualified_language = language
                try:
                    loaded_here = self._model is None
                    if loaded_here:
                        if _uses_gpu_route(*candidate):
                            reservation = self._claim_embedding_gpu()
                            if not isinstance(reservation, tuple):
                                return {"success": False, "error_code": "gpu_reserved",
                                        "error": "GPU admission is unavailable",
                                        "operation_not_started": True, "retryable": True}
                            cleanup_confirmed = False
                            try:
                                from .gpu_sharing import capacity_guard

                                with capacity_guard(self._gpu_reservation_store, *reservation) as lost:
                                    loaded = not lost.is_set() and self._ensure_st_model()
                                    if loaded and lost.is_set():
                                        cleanup_confirmed = self.release()
                                        loaded = False
                                    else:
                                        cleanup_confirmed = "cleanup unconfirmed" not in (self._load_error or "")
                            finally:
                                if cleanup_confirmed:
                                    self._release_embedding_gpu(reservation)
                                elif getattr(self, "_failed_owned_load", False):
                                    self._defer_failed_owned_load(reservation)
                        else:
                            cpu_gate = getattr(self, "_cpu_gate", None)
                            if cpu_gate is None:
                                loaded = self._ensure_st_model()
                            else:
                                with cpu_gate.slot(
                                    priority, timeout=max(0.0, deadline - time.monotonic()),
                                ):
                                    loaded = self._ensure_st_model()
                        if not loaded:
                            return {"success": False, "error_code": "qualified_embedding_model_unavailable",
                                    "error": "qualified immutable model snapshot could not be loaded"}
                    cancelled = cancel_event is not None and cancel_event.is_set()
                    timed_out = time.monotonic() >= deadline
                    if cancelled or timed_out:
                        cleanup = self.release() if loaded_here else True
                        return {
                            "success": False,
                            "error_code": "embedding_cancelled" if cancelled else "qualified_embedding_load_timed_out",
                            "error": (
                                "Qualified embedding was cancelled before encoding."
                                if cancelled else "Qualified embedding model setup exceeded its deadline before encoding."
                            ),
                            "cancelled": cancelled, "timed_out": timed_out,
                            "operation_not_started": True, "cleanup_confirmed": cleanup,
                            "retryable": timed_out and not cancelled and cleanup,
                        }
                    pin = self._snapshot_pin
                    if pin is None or pin.digest != expected_model_digest.lower():
                        return {"success": False, "error_code": "qualified_embedding_model_unavailable",
                                "error": "active model does not hold the qualified immutable snapshot"}
                    result = self.encode(texts, query=query, priority=priority,
                                         wait_timeout_seconds=max(0.0, deadline - time.monotonic()))
                    if cancel_event is not None and cancel_event.is_set() or time.monotonic() >= deadline:
                        result = dict(result)
                        result.update(success=False, cancelled=cancel_event is not None and cancel_event.is_set(),
                                      timed_out=time.monotonic() >= deadline, outcome_unknown=True)
                        result.pop("embeddings", None)
                    return result
                finally:
                    self._execution_local.qualified_pin_digest = None
                    self._execution_local.qualified_pin_deadline = None
                    self._execution_local.qualified_cancel_event = None
                    self._execution_local.qualified_candidate = None
                    self._execution_local.qualified_language = None
        except (OverflowError, TypeError, ValueError) as exc:
            return {"success": False, "error_code": "qualified_embedding_model_unavailable",
                    "error": f"invalid qualified embedding deadline: {exc}"}


    @staticmethod
    def _valid_cached_vector(cached: Any, identity: str, expected_dimension: int | None) -> list[float] | None:
        if not isinstance(cached, dict) or cached.get("identity") != identity:
            return None
        vector = cached.get("vector")
        dimension = cached.get("dimension")
        if not isinstance(vector, list) or not isinstance(dimension, int) or isinstance(dimension, bool) or dimension != len(vector):
            return None
        if expected_dimension is not None and dimension != expected_dimension:
            return None
        try:
            converted = [float(value) for value in vector]
        except (OverflowError, TypeError, ValueError):
            return None
        if not converted or not all(math.isfinite(value) for value in converted):
            return None
        if not any(value != 0.0 for value in converted):
            return None
        return converted

    @staticmethod
    def _resolved_model_revision(model: Any) -> str | None:
        candidates = [model]
        try:
            candidates.append(model[0])
        except (IndexError, KeyError, TypeError):
            pass
        candidates.extend(getattr(candidate, "auto_model", None) for candidate in tuple(candidates))
        for candidate in candidates:
            config = getattr(candidate, "config", None)
            revision = getattr(config, "_commit_hash", None)
            if isinstance(revision, str):
                value = revision.strip().lower()
                if len(value) in {40, 64} and all(char in "0123456789abcdef" for char in value):
                    return value
        return None

    @staticmethod
    def _snapshot_revision_from_path(value: Any) -> str | None:
        """Return a revision only when the loaded path names an HF snapshot."""
        if not isinstance(value, (str, os.PathLike)):
            return None
        try:
            parts = Path(value).resolve(strict=True).parts
        except (OSError, RuntimeError, TypeError, ValueError):
            return None
        for index, part in enumerate(parts[:-1]):
            revision = parts[index + 1].lower()
            if (part.casefold() == "snapshots" and len(revision) == 40
                    and all(char in "0123456789abcdef" for char in revision)):
                return revision
        return None

    def _record_model_provenance(
        self,
        identity: str,
        *,
        model: Any = None,
        revision: str | None = None,
        digest: str | None = None,
    ) -> dict[str, str | None]:
        resolved = {
            "revision": (revision or self._resolved_model_revision(model)
                         or self._snapshot_revision_from_path(getattr(self, "_loaded_model_name", None))),
            "digest": digest or getattr(model, "digest", None),
        }
        with self._model_provenance_lock:
            self._model_provenance_by_identity[identity] = resolved
            self._model_instance_epochs[identity] = os.urandom(16).hex()
        if identity == getattr(self, "_active_cache_identity", None) or identity.startswith(
            f"{self.active_backend or ''}:{self.active_device or ''}:"
        ):
            self._loaded_model_revision = resolved["revision"]
            self._loaded_model_digest = resolved["digest"]
        return resolved

    def _model_provenance(self, identity: str | None) -> dict[str, str | None]:
        if identity:
            lock = getattr(self, "_model_provenance_lock", None)
            if lock is not None:
                with lock:
                    known = getattr(self, "_model_provenance_by_identity", {}).get(identity)
                if isinstance(known, dict):
                    return known
        models = self.config.get("models", {})
        return {
            "revision": models.get("embedding_revision"),
            "digest": models.get("embedding_digest"),
        }

    def _record_ollama_embedding_digest(self, digest: str) -> None:
        identity = f"ollama:{self._ollama_model_name}"
        with self._model_provenance_lock:
            previous = self._model_provenance_by_identity.get(identity)
            if not isinstance(previous, dict) or previous.get("digest") != digest:
                self._model_provenance_by_identity[identity] = {"digest": digest, "revision": None}
                self._model_instance_epochs[identity] = os.urandom(16).hex()

    def _identity_cacheable(self, identity: str | None) -> bool:
        return bool(identity)

    def _embedding_cache_provenance(self, identity: str) -> tuple[dict[str, Any], str | None]:
        with self._model_provenance_lock:
            known = self._model_provenance_by_identity.get(identity)
            if isinstance(known, dict):
                provenance = dict(known)
            else:
                models = self.config.get("models", {})
                provenance = {"revision": models.get("embedding_revision"),
                              "digest": models.get("embedding_digest")}
            for key in ("revision", "digest"):
                value = known.get(key) if isinstance(known, dict) else None
                if isinstance(value, str):
                    normalized = value.removeprefix("sha256:").lower()
                    lengths = {40, 64} if key == "revision" else {64}
                    if len(normalized) in lengths and all(c in "0123456789abcdef" for c in normalized):
                        return provenance, None
            if identity not in self._model_instance_epochs:
                self._model_instance_epochs[identity] = os.urandom(16).hex()
            return provenance, self._model_instance_epochs[identity]

    def _embedding_load_generation(self, identity: str) -> str:
        with self._model_provenance_lock:
            if identity not in self._model_instance_epochs:
                self._model_instance_epochs[identity] = os.urandom(16).hex()
            return self._model_instance_epochs[identity]

    def _configured_embedding_dimension(self) -> int | None:
        models = self.config.get("models", {})
        cpu_cfg = self.config.get("cpu_retrieval", {})
        for value in (models.get("embedding_dimension"), cpu_cfg.get("embedding_dimension")):
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                return value
        return None

    def _dimension_identity_key(self, identity: str) -> str:
        provenance, instance_epoch = self._embedding_cache_provenance(identity)
        provider, _, remainder = identity.partition(":")
        model_name = remainder.partition(":")[2] if provider in {"sentence-transformers", "openvino"} else remainder
        parts = {
            "identity": identity,
            "model": model_name,
            "digest": provenance.get("digest"),
            "revision": provenance.get("revision"),
            "normalized": self._embedding_normalized(identity),
            "configured_dimension": self._configured_embedding_dimension(),
        }
        if precision := self._embedding_precision_protocol(identity):
            parts["precision_contract"] = precision
        if instance_epoch is not None:
            parts["instance_epoch"] = instance_epoch
        return stable_hash(parts)

    def _dimension_for_identity(self, identity: str) -> int | None:
        identity_key = self._dimension_identity_key(identity)
        dimensions = getattr(self, "_dimensions_by_identity", None)
        lock = getattr(self, "_identity_dimension_lock", None)
        if isinstance(dimensions, dict) and lock is not None:
            with lock:
                known = dimensions.get(identity_key)
            if known is not None:
                return known

        cache = getattr(self, "cache", None)
        if (
            cache is not None
            and bool(getattr(self, "cache_enabled", False))
            and self._identity_cacheable(identity)
            and self._embedding_cache_provenance(identity)[1] is None
        ):
            try:
                metadata = cache.get(stable_hash({"embedding_dimension_metadata": identity_key}))
            except Exception:
                metadata = None
            if isinstance(metadata, dict) and metadata.get("identity") == identity_key:
                dimension = metadata.get("dimension")
                configured = self._configured_embedding_dimension()
                if (
                    isinstance(dimension, int)
                    and not isinstance(dimension, bool)
                    and dimension > 0
                    and (configured is None or configured == dimension)
                ):
                    self._remember_dimension(identity, dimension, persist=False)
                    return dimension
        return self._configured_embedding_dimension()

    def _remember_dimension(self, identity: str, dimension: int, *, persist: bool = True,
                            persist_if_new: bool = False) -> None:
        lock = getattr(self, "_identity_dimension_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._identity_dimension_lock = lock
        dimensions = getattr(self, "_dimensions_by_identity", None)
        if not isinstance(dimensions, dict):
            dimensions = {}
            self._dimensions_by_identity = dimensions
        identity_key = self._dimension_identity_key(identity)
        with lock:
            previous_dimension = dimensions.get(identity_key)
            dimensions[identity_key] = int(dimension)
        # A cache-only hit or the final publication of an already observed
        # batch supplies no new dimension. Keep the first/new proof, not a
        # write-through refresh of identical derived metadata on every hit.
        if persist_if_new and previous_dimension == dimension:
            return
        cache = getattr(self, "cache", None)
        if (
            persist
            and cache is not None
            and bool(getattr(self, "cache_enabled", False))
            and self._identity_cacheable(identity)
            and isinstance(cache, (TieredCache, SQLiteCache))
        ):
            try:
                cache.set(
                    stable_hash({"embedding_dimension_metadata": identity_key}),
                    {"identity": identity_key, "dimension": int(dimension)},
                )
            except Exception:
                pass

    def _embedding_normalized(self, identity: str | None = None) -> bool | None:
        if identity and identity.startswith("ollama:"):
            return is_nomic_v2_moe_model(self.model_name)
        provider = identity.split(":", 1)[0] if identity else self.backend
        if provider in {"sentence-transformers", "openvino", "llama_cpp", "gguf"}:
            return True
        if provider == "ollama":
            return is_nomic_v2_moe_model(self.model_name)
        return None

    def _embedding_cache_space(
        self, identity: str, *, dimension: int | None = None,
    ) -> tuple[str, int | None]:
        provider, _, remainder = identity.partition(":")
        model_name = remainder.partition(":")[2] if provider in {"sentence-transformers", "openvino"} else remainder
        provenance, instance_epoch = self._embedding_cache_provenance(identity)
        resolved_dimension = dimension if dimension is not None else self._dimension_for_identity(identity)
        space = {
            "identity": identity,
            "provider": identity.split(":", 1)[0],
            "model": model_name,
            "digest": provenance.get("digest"),
            "revision": provenance.get("revision"),
            "dimension": resolved_dimension,
            "normalized": self._embedding_normalized(identity),
        }
        protocol = self._embedding_input_protocol(identity)
        if protocol is not None:
            space["input_protocol"] = protocol
        if precision := self._embedding_precision_protocol(identity):
            space["precision_contract"] = precision
        if sequence_buckets_enabled(self.config, provider, remainder.partition(":")[0], role="embedding"):
            # Opt-in research must not silently reuse the full-shape index until
            # cross-shape numerical equivalence has been qualified.
            space["npu_static_sequence_protocol"] = BUCKET_PROTOCOL
        if instance_epoch is not None:
            space["instance_epoch"] = instance_epoch
        return stable_hash(space), resolved_dimension

    def _embedding_key_for_space(self, space_hash: str, query: bool, text: str,
                                 *, qualification: str | None = None) -> str:
        return stable_hash({
            "space": space_hash,
            "query": query,
            "text": text,
            # Empty input is also used to identify an embedding space. Its
            # identity remains artifact-based while vector reuse follows the
            # current task qualification generation.
            "qualification": (qualification if qualification is not None
                              else getattr(self._execution_local, "qualification_id", "")) if text else "",
        })

    def _embedding_cache_key(
        self,
        identity: str,
        query: bool,
        text: str,
        *,
        dimension: int | None = None,
    ) -> str:
        space_hash, _ = self._embedding_cache_space(identity, dimension=dimension)
        return self._embedding_key_for_space(space_hash, query, text)

    def embedding_space_id(self, identity: str | None = None, *, dimension: int | None = None) -> str:
        if identity is None and dimension in (None, 256) and is_nomic_v2_moe_model(self.model_name):
            from .nomic_retrieval_config import (
                declared_nomic_device, nomic_cpu_retrieval_space_id, nomic_cuda_retrieval_space_id,
            )
            device = declared_nomic_device(self.config)
            if device == "cpu":
                return nomic_cpu_retrieval_space_id(self.config)
            if device == "cuda:0":
                # Declared namespace, not evidence that a native model is loaded.
                # Actual retrieval returns this identity only after owner/terminal proof.
                return nomic_cuda_retrieval_space_id(self.config)
        for _ in range(2):
            active_before = self._active_cache_identity
            selected = identity or active_before or f"configured:{self.backend}:{self.device}:{self.model_name}"
            generation = self._embedding_load_generation(selected)
            if dimension is not None:
                try:
                    result = self._embedding_cache_key(selected, False, "", dimension=dimension)
                except TypeError:
                    result = self._embedding_cache_key(selected, False, "")
            else:
                result = self._embedding_cache_key(selected, False, "")
            if (generation == self._embedding_load_generation(selected)
                    and (identity is not None or active_before == self._active_cache_identity)):
                return result
        raise RuntimeError("embedding identity changed while resolving its space")

    def _encode_request_key(self, texts: list[str], query: bool) -> str:
        identity = self._active_cache_identity or f"configured:{self.backend}:{self.device}:{self.model_name}"
        return stable_hash(
            {
                "identity": identity,
                "dimension": self._configured_embedding_dimension(),
                "normalized": self._embedding_normalized(identity),
                **({"input_protocol": protocol} if (protocol := self._embedding_input_protocol(identity)) else {}),
                **({"precision_contract": precision} if (precision := self._embedding_precision_protocol(identity)) else {}),
                "query": query,
                "texts": [str(text).replace("\r\n", "\n") for text in texts],
            }
        )

    def _candidate_specs(self, *, ollama_fallback: bool = False) -> list[tuple[str, str]]:
        from .nomic_candidate_execution import native_nomic_requested
        if native_nomic_requested(self.backend, self.model_name):
            return []
        if ollama_fallback:
            return [("sentence-transformers", "cpu")]
        if self.backend == "auto":
            requested = str(self.device).strip()
            if requested.lower() != "auto":
                if requested.lower() == "cpu":
                    return [("sentence-transformers", "cpu")]
                if requested.upper().startswith(("NPU", "GPU")):
                    selected = [("openvino", item) for item in openvino_device_candidates(self.config, requested)]
                    if requested.upper() == "NPU" and not selected:
                        selected = [candidate for candidate in automatic_embedding_candidates(self.config)
                                    if candidate[0] == "onnx-vitisai"]
                    return selected
                if requested.lower() in {"directml", "dml", "dmlexecutionprovider"}:
                    return [("onnx-directml", "DmlExecutionProvider")]
                if re.fullmatch(r"DmlExecutionProvider:\d+", requested, re.IGNORECASE):
                    return [("onnx-directml", requested)]
                if requested.lower() in {"vitisai", "vitisai-executionprovider"}:
                    return [("onnx-vitisai", "VitisAIExecutionProvider")]
                return [("sentence-transformers", requested)]
            candidates = automatic_embedding_candidates(self.config)
            candidates.append(("sentence-transformers", "cpu"))
            return candidates
        if self.backend == "openvino":
            candidates = [("openvino", device) for device in openvino_device_candidates(self.config, self.device)]
            openvino_cfg = self.config.get("openvino") if isinstance(self.config, dict) else None
            cpu_fallback = bool(openvino_cfg.get("cpu_fallback", False)) if isinstance(openvino_cfg, dict) else False
            if cpu_fallback:
                candidates.append(("sentence-transformers", "cpu"))
            # Keep order stable while removing duplicate logical devices.
            deduped: list[tuple[str, str]] = []
            seen: set[tuple[str, str]] = set()
            for backend, device in candidates:
                key = (backend, str(device).upper())
                if key not in seen:
                    seen.add(key)
                    deduped.append((backend, device))
            return deduped
        candidates = [("sentence-transformers", self.device)]
        return candidates

    def _finish_owned_embedding(self, model: Any, precision: str | None, device: str,
                                verified_e5: Any, snapshot_pin: Any) -> str:
        from .owned_model import ModelLoadCleanupUnconfirmed

        try:
            if precision is not None:
                observed_revision = self._resolved_model_revision(model)
                if (getattr(model, "cuda_precision_contract", None) != precision
                        or getattr(model, "cuda_device", None) != str(device).lower()
                        or (observed_revision is not None and observed_revision != _E5_REVISION)
                        or not verified_e5.still_matches()):
                    raise AuxiliaryAdmissionError({"success": False, "error": "Verified E5 CUDA receipt or source changed",
                        "error_code": "embedding_model_identity_invalid", "terminal": True,
                        "retryable": False, "operation_not_started": True})
            return self.model_name if snapshot_pin is not None or verified_e5 is not None else model.model_name
        except BaseException:
            try:
                model.close()
            except BaseException as cleanup_error:
                raise ModelLoadCleanupUnconfirmed(model) from cleanup_error
            raise

    def _load_candidate(self, index: int, *, ollama_fallback: bool = False) -> bool:
        candidates = self._candidate_specs(ollama_fallback=ollama_fallback)
        if index < 0 or index >= len(candidates):
            return False
        backend, device = candidates[index]
        # The candidate list is re-resolved here. An NPU/CPU cold-load lane
        # must stop before a newly selected GPU constructor or generation update.
        if (getattr(getattr(self, "_execution_local", None), "cold_gpu_load_admitted", None) is False
                and _uses_gpu_route(backend, device)):
            raise _EmbeddingGPUAdmissionRequired()
        from .gpu_sharing import ordinary_cuda_route_allowed

        if not ordinary_cuda_route_allowed("embedding", backend, device, _uses_gpu_route(backend, device)):
            return False
        previous_candidates = self._st_candidates
        previous_index = self._st_candidate_index
        # Record the attempted generation even if model construction fails. Without
        # this, a missing/broken optional accelerator was retried on every request
        # instead of respecting the cooldown after all fallbacks were exhausted.
        self._st_candidates = candidates
        self._st_candidate_index = index
        snapshot_pin: _WindowsModelSnapshotPin | None = None
        try:
            _limit_embedding_cpu_threads(backend, device)
            loaded_model_name = self.model_name
            kwargs: dict[str, Any] = {
                "device": str(device).lower(),
                "trust_remote_code": self.trust_remote_code,
            }
            models = self.config.get("models", {})
            configured_revision = models.get("embedding_revision")
            resolved_model_name = self.model_name
            precision = e5_cuda_precision_contract(self.config)
            if precision is not None and (backend != "sentence-transformers" or str(device).casefold() != str(self.device).casefold()):
                raise ValueError("managed CUDA E5 cannot select another device")
            verified_e5 = None
            expected_snapshot_digest = getattr(self._execution_local, "qualified_pin_digest", None)
            qualified_deadline = getattr(self._execution_local, "qualified_pin_deadline", None)
            qualified_cancel_event = getattr(self._execution_local, "qualified_cancel_event", None)
            if expected_snapshot_digest is not None:
                if precision is not None:
                    raise ValueError("managed CUDA E5 uses its exact verified source, not a different qualified snapshot")
                if self.trust_remote_code or backend not in {"sentence-transformers", "openvino"}:
                    raise RuntimeError("qualified snapshots require trusted in-process SentenceTransformers")
                source_path = Path(self.model_name)
                if not source_path.is_dir():
                    _check_qualified_work(qualified_deadline, qualified_cancel_event)
                    from huggingface_hub import snapshot_download
                    from .trained_models import selected_model_revision
                    source_path = Path(snapshot_download(
                        repo_id=self.model_name,
                        revision=selected_model_revision(configured_revision),
                        local_files_only=True,
                    ))
                    _check_qualified_work(qualified_deadline, qualified_cancel_event)
                from .trained_models import _pinned_revision
                configured_weight_sha256 = models.get("embedding_sha256")
                expected_weight_sha256 = None
                if self.model_name == "Harfusha/local-ai-hub-bge-small-en-v1-5-code":
                    if not _pinned_revision(configured_revision):
                        raise RuntimeError("trained embedding revision must be a pinned Hugging Face commit")
                    if not isinstance(configured_weight_sha256, str) or re.fullmatch(
                        r"[0-9a-f]{64}", configured_weight_sha256
                    ) is None:
                        raise RuntimeError("trained embedding model SHA-256 is missing or invalid")
                    expected_weight_sha256 = configured_weight_sha256
                snapshot_pin = _pin_windows_snapshot(
                    source_path, expected_snapshot_digest, deadline=qualified_deadline,
                    cancel_event=qualified_cancel_event,
                    expected_weight_sha256=expected_weight_sha256,
                )
                resolved_model_name = str(snapshot_pin.path)
            if snapshot_pin is None and self.model_name == "Harfusha/local-ai-hub-bge-small-en-v1-5-code":
                from .trained_models import resolve_runtime_trained_model
                resolved_model_name = str(resolve_runtime_trained_model(
                    self.model_name,
                    models.get("embedding_revision", ""),
                    models.get("embedding_sha256", ""),
                    allow_download=(models.get("allow_hf_downloads") is True
                                    and not backend.startswith("onnx-")),
                ))
                configured_revision = None
            if (snapshot_pin is None and (backend == "openvino" or precision is not None) and self.model_name == _E5_MODEL
                    and configured_revision == _E5_REVISION and models.get("allow_hf_downloads") is not True):
                try:
                    verified_e5 = verified_local_e5_snapshot(check=lambda: check_auxiliary_budget("local E5 source identity"))
                    configured_digest = models.get("embedding_digest")
                    if configured_digest and (not isinstance(configured_digest, str)
                            or configured_digest.removeprefix("sha256:").lower() != verified_e5.weight_digest):
                        raise ValueError("configured E5 source digest differs from the verified checkpoint")
                except (AuxiliaryAdmissionError, BudgetExceededError):
                    raise
                except Exception as exc:
                    # A bad source checkpoint is not a hardware failure: never
                    # let another candidate bypass the same identity check.
                    raise AuxiliaryAdmissionError({"success": False, "error": f"Local E5 source verification failed: {exc}",
                        "error_code": "embedding_model_identity_invalid", "terminal": True,
                        "retryable": False, "operation_not_started": True}) from exc
                resolved_model_name = str(verified_e5.path)
                kwargs["trust_remote_code"] = False
            if isinstance(configured_revision, str) and configured_revision.strip():
                from .trained_models import selected_model_revision
                kwargs["revision"] = selected_model_revision(configured_revision)
            if snapshot_pin is not None or verified_e5 is not None:
                kwargs.pop("revision", None)
            if backend == "openvino":
                # SentenceTransformers is still an nn.Module and calls .to(device) on
                # its pooling/output modules.  Passing "npu" there can make PyTorch
                # try to resolve a torch NPU backend before OpenVINO ever sees the
                # model.  Keep the wrapper on CPU and pass the real accelerator to
                # Optimum/OpenVINO through model_kwargs instead.
                kwargs["device"] = "cpu"
                kwargs["backend"] = "openvino"
                npu_static = str(device).upper().startswith("NPU")
                ov_model_kwargs: dict[str, Any] = {"device": str(device).lower()}
                if npu_static:
                    # OpenVINO's NPU plugin only accepts static shapes. Defer the
                    # initial compile so we can reshape the exported transformer.
                    ov_model_kwargs["compile"] = False
                cache_dir = None
                cache_root = openvino_cache_dir(self.config)
                if cache_root is not None:
                    from .openvino_cache_identity import scoped_openvino_cache_dir
                    cache_dir = scoped_openvino_cache_dir(cache_root, str(device))
                    if cache_dir is not None:
                        ov_model_kwargs["ov_config"] = {"CACHE_DIR": str(cache_dir)}
                kwargs["model_kwargs"] = ov_model_kwargs
            elif backend.startswith("onnx-"):
                # ONNX Runtime providers are optional and discovered before this
                # candidate is attempted. SentenceTransformers owns ONNX export;
                # local_files_only below prevents fetching uncached model weights.
                kwargs["device"] = "cpu"
                kwargs["backend"] = "onnx"
                kwargs["model_kwargs"] = onnx_model_kwargs(str(device))
            def _load_st(name: str, kw: dict[str, Any]) -> Any:
                from sentence_transformers import SentenceTransformer
                try:
                    return SentenceTransformer(resolved_model_name if name == self.model_name else name,
                                               local_files_only=True, **kw)
                except Exception:
                    if (backend.startswith("onnx-") or resolved_model_name != self.model_name
                            or self.config.get("models", {}).get("allow_hf_downloads") is not True):
                        raise
                    return SentenceTransformer(name, **kw)

            local_digest = None
            local_source_current = None

            def _load_openvino_or_source(name: str, kw: dict[str, Any]) -> tuple[Any, Path | None, bool]:
                nonlocal local_digest, local_source_current
                if backend != "openvino":
                    return _load_st(name, kw), None, False
                if snapshot_pin is not None:
                    return _load_st(str(snapshot_pin.path), kw), None, False
                source_name = resolved_model_name if name == self.model_name else name
                source_path = Path(source_name)
                local_source_unversioned = (
                    source_path.is_dir()
                    and self._snapshot_revision_from_path(source_path) is None
                )
                if local_source_unversioned:
                    # The IR cache key must bind the bytes at this path, not
                    # only its name. Reusing an old export after an in-place
                    # checkpoint replacement would load vectors from stale IR.
                    from .model_file_identity import snapshot_digest_for_load
                    observed = snapshot_digest_for_load(
                        source_path, check=lambda: check_auxiliary_budget("local embedding identity"),
                    )
                    local_digest, local_source_current = observed if observed is not None else (None, None)
                else:
                    local_digest = None
                    local_source_current = None
                if local_source_unversioned and local_digest is None:
                    # Unverifiable local trees may still load from source, but
                    # must not reuse or persist an identity-ambiguous IR cache.
                    return _load_st(name, kw), None, False
                if local_source_unversioned and (local_source_current is None or not local_source_current()):
                    # Source changed after digesting. Retry source-only without
                    # consulting or publishing an IR under a stale digest.
                    local_digest = None
                    local_source_current = None
                    return _load_st(name, kw), None, False
                revision = _E5_REVISION if verified_e5 is not None else kw.get("revision")
                cache_path = _openvino_export_cache_path(
                    self.config,
                    name,
                    revision=revision if isinstance(revision, str) else None,
                    max_seq_length=self.max_seq_length,
                    device=str(device),
                    **({"verified_source_digest": verified_e5.weight_digest} if verified_e5 is not None
                       else {"verified_source_digest": local_digest} if local_digest is not None else {}),
                )
                if _openvino_export_cache_ready(cache_path):
                    local_kwargs = dict(kw)
                    local_kwargs.pop("revision", None)
                    try:
                        from sentence_transformers import SentenceTransformer
                        return SentenceTransformer(str(cache_path), local_files_only=True, **local_kwargs), cache_path, True
                    except Exception as exc:
                        logger.warning("OpenVINO export cache load failed (%s); loading source model", type(exc).__name__)
                return _load_st(name, kw), cache_path, False

            def create_model():
                nonlocal loaded_model_name
                if snapshot_pin is not None:
                    _check_qualified_work(qualified_deadline, qualified_cancel_event)
                if uses_torch_cuda(backend, device):
                    from .owned_model import OwnedNLPModel
                    if precision is not None and verified_e5 is None:
                        raise RuntimeError("managed CUDA E5 source identity unavailable")
                    owned_options = ({"cuda_precision_contract": precision, "source_current": verified_e5.still_matches}
                                     if precision is not None else {})
                    model = OwnedNLPModel("embedding", resolved_model_name, kwargs,
                        max_length=self.max_seq_length,
                        allow_downloads=(resolved_model_name == self.model_name
                                         and self.config.get("models", {}).get("allow_hf_downloads") is True),
                        **owned_options)
                    loaded_model_name = self._finish_owned_embedding(
                        model, precision, device, verified_e5, snapshot_pin,
                    )
                    return model
                try:
                    model, export_cache_path, loaded_from_export_cache = _load_openvino_or_source(self.model_name, kwargs)
                except Exception:
                    if (backend.startswith("onnx-") or resolved_model_name != self.model_name
                            or self.model_name == "BAAI/bge-small-en-v1.5" or configured_revision):
                        raise
                    fallback_kwargs = dict(kwargs)
                    fallback_kwargs["trust_remote_code"] = False
                    fallback_kwargs.pop("revision", None)
                    loaded_model_name = "BAAI/bge-small-en-v1.5"
                    model, export_cache_path, loaded_from_export_cache = _load_openvino_or_source(loaded_model_name, fallback_kwargs)
                if hasattr(model, "max_seq_length"):
                    max_pos = getattr(model, "max_seq_length", 512) or 512
                    try:
                        max_pos = int(getattr(model[0].auto_model.config, "max_position_embeddings", max_pos) or max_pos)
                    except Exception:
                        pass
                    model.max_seq_length = min(self.max_seq_length, max_pos)
                    if backend == "openvino" and str(device).upper().startswith("NPU"):
                        ov_model = getattr(model[0], "auto_model", None)
                        if ov_model is None:
                            raise RuntimeError("OpenVINO NPU model does not expose a reshapeable transformer")
                        ov_model.reshape(1, int(model.max_seq_length))
                        if cache_dir is not None and sequence_buckets_enabled(self.config, backend, device, role="embedding") and callable(getattr(ov_model, "clear_requests", None)):
                            model._lah_npu_static_shape = NpuStaticShape(ov_model, max_length=int(model.max_seq_length), batch_size=1)
                        else:
                            ov_model.compile()
                if backend == "onnx-directml" and ":" in str(device):
                    verify_pinned_onnx_device(getattr(model[0], "auto_model", None), str(device))
                if verified_e5 is not None:
                    observed_revision = self._resolved_model_revision(model)
                    if (observed_revision is not None and observed_revision != _E5_REVISION) or not verified_e5.still_matches():
                        raise AuxiliaryAdmissionError({"success": False, "error": "Verified E5 source changed or loaded revision differs",
                            "error_code": "embedding_model_identity_invalid", "terminal": True,
                            "retryable": False, "operation_not_started": True})
                if backend == "openvino" and export_cache_path is not None and not loaded_from_export_cache:
                    _persist_openvino_export(model, export_cache_path)
                return model

            model = load_model(
                self,
                uses_cuda=uses_torch_cuda(backend, device),
                factory=create_model,
            )
            try:
                self._loaded_model_name = loaded_model_name
                self.active_backend = backend
                self.active_device = str(device)
                identity = f"{backend}:{device}:{loaded_model_name}"
                if local_digest is not None and (loaded_model_name != self.model_name or not local_source_current()):
                    local_digest = None
                self._record_model_provenance(
                    identity, model=model,
                    digest=snapshot_pin.digest if snapshot_pin is not None else verified_e5.weight_digest if verified_e5 is not None else local_digest,
                    revision=(_E5_REVISION if verified_e5 is not None else self._resolved_model_revision(model)
                             or self._snapshot_revision_from_path(resolved_model_name)),
                )
                self._fallback_reason = self._load_error if index > 0 else None
                self._load_error = None
                self._snapshot_pin = snapshot_pin
                self._st_candidate_receipt = (identity, self._embedding_load_generation(identity), index)
                # Publish only after all identity checks and provenance have completed.
                self._model = model
            except BaseException as error:
                if getattr(model, "owned_process", False) is True:
                    from .owned_model import ModelLoadCleanupUnconfirmed
                    try:
                        if not release_model(self, used_cuda=uses_torch_cuda(backend, device)):
                            model.close()
                    except BaseException as cleanup_error:
                        raise ModelLoadCleanupUnconfirmed(model) from cleanup_error
                self.active_backend = self.active_device = None
                self._loaded_model_name = self.model_name
                if not isinstance(error, Exception) and snapshot_pin is not None:
                    snapshot_pin.close()
                raise
            return True
        except (AuxiliaryAdmissionError, BudgetExceededError):
            if snapshot_pin is not None:
                snapshot_pin.close()
            # Admission and cancellation describe this request, not the model.
            # Keep the candidate eligible for the next independently funded call.
            self._st_candidates = previous_candidates
            self._st_candidate_index = previous_index
            raise
        except Exception as exc:
            from .owned_model import ModelLoadCleanupUnconfirmed
            if isinstance(exc, ModelLoadCleanupUnconfirmed):
                self._model = exc.owner
                self._failed_owned_load = True
                self.active_backend, self.active_device = backend, device
                self._snapshot_pin = snapshot_pin
                self._load_error = "embedding worker cleanup unconfirmed"
                self._load_error_time = time.time()
                return False
            if snapshot_pin is not None:
                snapshot_pin.close()
            self._load_error = f"{backend}/{device}: {exc}"
            self._load_error_time = time.time()
            self._model = None
            self.active_backend = None
            self.active_device = None
            return False

    def _ensure_st_model(self, *, ollama_fallback: bool = False) -> bool:
        if getattr(self, "_failed_owned_load", False):
            return False
        if self._model is not None:
            return True
        with self._load_lock:
            if self._model is not None:
                return True
            candidates = self._candidate_specs(ollama_fallback=ollama_fallback)
            qualified_candidate = getattr(self._execution_local, "qualified_candidate", None)
            if qualified_candidate is not None:
                return qualified_candidate in candidates and self._load_candidate(
                    candidates.index(qualified_candidate), ollama_fallback=ollama_fallback,
                )
            if getattr(self._execution_local, "qualified_pin_digest", None) is not None:
                candidates = candidates[:1]
            start = max(0, self._st_candidate_index + 1) if self._st_candidates == candidates else 0
            for index in range(start, len(candidates)):
                if self._load_candidate(index, ollama_fallback=ollama_fallback):
                    return True
                if getattr(self, "_failed_owned_load", False):
                    return False
            return False

    def release(self, timeout_seconds: float = 3.0) -> bool:
        """Detach the local model; CUDA allocator cleanup remains best-effort."""
        with acquire_locks((self._encoder_lock, self._load_lock), timeout_seconds) as acquired:
            if (not acquired or getattr(self, "_nomic_candidate_active", False)
                    or getattr(self, "_nomic_candidate_hold", False)
                    or getattr(self, "_nomic_candidate_owner", None) is not None):
                return False
            model = self._model
            if model is None:
                return False
            if getattr(model, "owned_process", False) is True:
                model.close()
            self._failed_owned_load = False
            shape = model_static_shape(model)
            if shape is not None:
                shape.release()
            used_cuda = uses_torch_cuda(self.active_backend, self.active_device)
            self._model = None
            self.active_backend = None
            self.active_device = None
            self._st_candidates = None
            self._st_candidate_index = -1
            self._st_candidate_receipt = None
            self._loaded_model_name = self.model_name
            self._active_cache_identity = None
            self._active_embedding_dimension = None
            snapshot_pin, self._snapshot_pin = self._snapshot_pin, None
            del model
            release_model(self, used_cuda=used_cuda)
            if snapshot_pin is not None:
                snapshot_pin.close()
            return True

    def close(self, timeout_seconds: float = 3.0) -> bool:
        if (getattr(self, "_nomic_candidate_active", False) or getattr(self, "_nomic_candidate_hold", False)
                or getattr(self, "_nomic_candidate_owner", None) is not None):
            return False
        if self._model is None:
            return True
        return self.release(timeout_seconds) or self._model is None

    def _ensure_model(self) -> bool:
        from .nomic_candidate_execution import native_nomic_requested
        if native_nomic_requested(self.backend, self.model_name):
            return False
        if getattr(self, "_failed_owned_load", False):
            return False
        if not getattr(self, "enabled", True):
            return False
        if self.backend == "ollama":
            self.active_backend = "ollama"
            self.active_device = "ollama"
            return True
        if self._model is not None:
            return True
        if self._load_error is not None:
            if time.time() - self._load_error_time < 15.0 and self._st_candidates is not None and self._st_candidate_index >= len(self._st_candidates) - 1:
                return False
        return self._ensure_st_model()

    def _selected_st_candidate_index(self, backend: str, device: str,
                                     identity: str, generation: str | None) -> int | None:
        """Use only the exact successful local candidate from this loaded model.

        Called under the encoder lock, never re-probing hardware for a result.
        An explicit qualification may select a different candidate deliberately;
        leave its existing reporting policy unchanged.
        """
        candidates = getattr(self, "_st_candidates", None)
        index = getattr(self, "_st_candidate_index", -1)
        if (getattr(self, "_model", None) is None
                or getattr(self, "_failed_owned_load", False)
                or getattr(self._execution_local, "qualified_candidate", None) is not None
                or (backend, device) != (self.active_backend, self.active_device)
                or not isinstance(candidates, list) or type(index) is not int
                or not 0 <= index < len(candidates)
                or candidates[index] != (backend, device)
                or generation is None
                or getattr(self, "_st_candidate_receipt", None) != (identity, generation, index)):
            return None
        # A first accelerator can still have loaded a different fallback
        # checkpoint. Do not newly claim that route as the preferred model.
        if index == 0 and self._loaded_model_name != self.model_name:
            return None
        return index

    def _encode_st_batch(self, batch_texts: list[str], *, query: bool, priority: int) -> tuple[list[list[float]] | None, str]:
        with self._encoder_lock:
            self._execution_local.snapshot = None
            return self._encode_st_batch_locked(batch_texts, query=query, priority=priority)

    def _discard_closed_owned_model(self, model: Any) -> None:
        """Forget a confirmed closed worker before the next request can reuse it."""
        drained = getattr(model, "cleanup_event", None)
        if (self._model is model and getattr(model, "owned_process", False) is True
                and isinstance(drained, threading.Event) and drained.is_set()):
            self.release()

    def _encode_st_batch_locked(
        self, batch_texts: list[str], *, query: bool, priority: int
    ) -> tuple[list[list[float]] | None, str]:
        attempts = 0
        while True:
            attempts += 1
            if attempts > 3:
                return None, self.active_backend or "sentence-transformers"
            if getattr(self, "_failed_owned_load", False):
                return None, self.active_backend or "sentence-transformers"
            fenced = bool(getattr(self._execution_local, "ollama_gpu_fenced", False))
            if fenced and self._model is not None and uses_torch_cuda(
                self.active_backend or "sentence-transformers", self.active_device or self.device
            ):
                return None, self.active_backend or "sentence-transformers"
            if self._model is None and not self._ensure_st_model(ollama_fallback=self.backend == "ollama" or fenced):
                return None, self.active_backend or "sentence-transformers"
            model = self._model
            if model is None:
                return None, self.active_backend or "sentence-transformers"
            backend = self.active_backend or "sentence-transformers"
            device = str(self.active_device or self.device)
            from .gpu_sharing import ordinary_cuda_route_allowed

            if not ordinary_cuda_route_allowed("embedding", backend, device, _uses_gpu_route(backend, device)):
                return None, backend
            model_name = self._loaded_model_name
            identity = f"{backend}:{device}:{model_name}"
            provenance = self._model_provenance(identity)
            load_generation = self._embedding_load_generation(identity)
            execution_snapshot = {
                "identity": identity,
                "backend": backend,
                "device": device,
                "model": model_name,
                "revision": provenance.get("revision"),
                "digest": provenance.get("digest"),
                "load_generation": load_generation,
                "candidate_index": self._selected_st_candidate_index(backend, device, identity, load_generation),
            }
            if (
                self.active_backend == "openvino"
                and str(self.active_device or "").upper().startswith("NPU")
                and len(batch_texts) > 1
            ):
                # The NPU model is compiled for batch 1. If that device rejects a
                # single input and fallback switches accelerators, finish the rest
                # of this logical batch on the new device in one call.
                vectors: list[list[float]] = []
                for text in batch_texts:
                    item_vectors, active = self._encode_st_batch([text], query=query, priority=priority)
                    if item_vectors is None:
                        return None, active
                    vectors.extend(item_vectors)
                    if not str(self.active_device or "").upper().startswith("NPU"):
                        # Earlier items may already be NPU vectors. Re-encode the
                        # whole batch on the fallback device so one batch never
                        # mixes embedding spaces or precision.
                        restarted, active = self._encode_st_batch(
                            batch_texts, query=query, priority=priority
                        )
                        if restarted is None:
                            return None, active
                        return restarted, active
                return vectors, self.active_backend or "sentence-transformers"
            prompts = getattr(model, "prompts", {}) or {}
            kwargs: dict[str, Any] = {
                "normalize_embeddings": True, "show_progress_bar": False, "batch_size": self.batch_size
            }
            kwargs["prompt"] = self._embedding_prompt(query)
            try:
                with self._cpu_gate.slot(priority, timeout=auxiliary_timeout(120.0)):
                    # The gate may wait while a model is replaced or its receipt
                    # expires. Re-read the exact payload at the physical handoff.
                    shape = model_static_shape(model)
                    inventory = (
                        exact_token_inventory(model, [self._embedding_prompt(query) + text for text in batch_texts])
                        if shape is not None else None
                    )
                    if inventory is not None:
                        actual_max = getattr(model, "max_seq_length", self.max_seq_length)
                        limit = actual_max if type(actual_max) is int and actual_max > 0 else self.max_seq_length
                        if inventory.maximum > limit:
                            reject_auxiliary_model_input_too_long()
                        input_tokens = inventory.total
                    else:
                        # Keep the existing conservative admission count when exact
                        # shape evidence is incomplete; unknown never implies a short shape.
                        input_tokens = self._embedding_input_tokens(batch_texts, query)
                    width = shape.plan(inventory.maximum if inventory is not None else None) if shape is not None else None
                    self._admit_embedding_batch(batch_texts, query=query, input_tokens=input_tokens,
                                                **({"static_sequence_length": width} if width is not None else {}))
                    with auxiliary_call(model=model_name, kind="embedding", input_tokens=input_tokens):
                        if self.active_backend == "openvino" and str(self.active_device or "").upper().startswith("NPU"):
                            encoded = run_auxiliary_inference_attempt(
                                getattr(self, "telemetry", None), action="auxiliary.embedding", model=model_name,
                                operation=lambda: self._encode_static_npu_batch(
                                    model, batch_texts, prompts=prompts, query=query,
                                    prompt_override=self._embedding_prompt(query),
                                    **({"static_sequence_length": width} if width is not None else {}),
                                ),
                            )
                        else:
                            try:
                                encoded = run_auxiliary_inference_attempt(
                                    getattr(self, "telemetry", None), action="auxiliary.embedding", model=model_name,
                                    operation=lambda: model.encode(batch_texts, **kwargs),
                                )
                            except BaseException:
                                self._discard_closed_owned_model(model)
                                raise
                vectors: list[list[float]] = []
                for vector in encoded:
                    as_list = vector.tolist() if hasattr(vector, "tolist") else list(vector)
                    vectors.append([float(v) for v in as_list])
                self._execution_local.snapshot = execution_snapshot
                return vectors, backend
            except (AuxiliaryAdmissionError, BudgetExceededError):
                raise
            except Exception as exc:
                if "cleanup unconfirmed" in str(exc).casefold():
                    # An uncertain worker termination must never fall back to a
                    # second accelerator (or CPU) and report a terminal result.
                    # Bind the drain to the exact failed owned model while the
                    # encoder lock still protects it, not to a later replacement.
                    self._execution_local.gpu_cleanup_event_bound = True
                    self._execution_local.gpu_cleanup_event = (
                        getattr(model, "cleanup_event", None)
                        if getattr(model, "owned_process", False) is True else None
                    )
                    raise AuxiliaryAdmissionError({
                        "success": False, "error": str(exc),
                        "error_code": "embedding_backend_failed", "terminal": True,
                        "retryable": False, "cleanup_unconfirmed": True,
                        "outcome_unknown": True,
                    }) from exc
                if current_execution_budget() is not None:
                    # Repeated device/model attempts require a new explicit
                    # bounded operation; the subscriber reserved this batch once.
                    raise AuxiliaryAdmissionError({"success": False, "error": str(exc),
                        "error_code": "embedding_backend_failed", "terminal": True,
                        "retryable": False, "cleanup_unconfirmed": "cleanup unconfirmed" in str(exc),
                        "outcome_unknown": "cleanup unconfirmed" in str(exc)}) from exc
                if getattr(self, "_snapshot_pin", None) is not None:
                    return None, backend
                # OpenVINO may discover an NPU but reject a particular model/shape
                # at first inference. Advance to iGPU/CPU instead of poisoning RAG.
                if (self.backend in {"auto", "openvino"} and self.active_backend == "openvino"
                        or self.backend == "auto" and str(self.active_backend or "").startswith("onnx-")):
                    failed = self.active_device or "openvino"
                    self._load_error = f"{self.active_backend}/{failed} inference failed: {exc}"
                    self._model = None
                    self.active_backend = None
                    self.active_device = None
                    if self._ensure_st_model():
                        continue
                elif self.active_backend == "sentence-transformers" and uses_torch_cuda(
                    self.active_backend, self.active_device or self.device
                ):
                    self._load_error = f"sentence-transformers/cuda inference failed: {exc}"
                    self._load_error_time = time.time()
                    self._model = None
                    self.active_backend = None
                    self.active_device = None
                    release_model(self, used_cuda=True)
                    if self._ensure_st_model():
                        continue
                return None, self.active_backend or "sentence-transformers"

    @staticmethod
    def _encode_static_npu_batch(
        model: Any, batch_texts: list[str], *, prompts: dict[str, Any], query: bool,
        prompt_override: str | None = None, static_sequence_length: int | None = None,
    ) -> Any:
        """Run one fixed-shape OpenVINO NPU batch through SentenceTransformers."""
        import torch

        max_length = int(getattr(model, "max_seq_length", 512) or 512)
        shape = model_static_shape(model)
        sequence_length = static_sequence_length if shape is not None and static_sequence_length is not None else max_length
        prompt = prompt_override if prompt_override is not None else prompts.get("query") if query and isinstance(prompts, dict) else None
        preprocess = getattr(model, "preprocess", None)
        if callable(preprocess):
            features = preprocess(batch_texts, prompt=prompt) if prompt is not None else preprocess(batch_texts)
        else:
            features = None
        if not isinstance(features, Mapping):
            inputs = [f"{prompt}{text}" for text in batch_texts] if prompt else batch_texts
            features = model.tokenize(inputs)
        if not isinstance(features, Mapping):
            raise RuntimeError("SentenceTransformers preprocessing did not return input features")
        features = dict(features)

        tokenizer = getattr(model[0], "tokenizer", None)
        pad_token_id = int(getattr(tokenizer, "pad_token_id", 0) or 0)
        mask = features.get("attention_mask")
        for name, value in list(features.items()):
            if not torch.is_tensor(value) or value.ndim != 2:
                continue
            width = int(value.shape[1])
            if width < sequence_length:
                pad_value = pad_token_id if name == "input_ids" else 0
                features[name] = torch.nn.functional.pad(
                    value, (0, sequence_length - width), value=pad_value
                )
            elif width > sequence_length:
                # A tokenizer may return pre-padded features. Remove only
                # verified masked padding, never a real source token.
                if (shape is None or not torch.is_tensor(mask) or mask.ndim != 2
                        or mask.shape != value.shape or torch.any(mask[:, sequence_length:] != 0)):
                    raise RuntimeError("NPU features exceed the admitted sequence without verified padding")
                features[name] = value[:, :sequence_length]

        if shape is not None:
            check_auxiliary_budget("NPU embedding shape compilation")
            shape.ensure(sequence_length)
            check_auxiliary_budget("NPU embedding shape compilation completion")
        with torch.inference_mode():
            output = model(features)
        embeddings = output.get("sentence_embedding") if isinstance(output, dict) else None
        if embeddings is None:
            raise RuntimeError("SentenceTransformers model returned no sentence_embedding")
        embeddings = torch.nn.functional.normalize(embeddings, p=2, dim=1)
        return embeddings.detach().cpu().numpy()

    def _claim_embedding_gpu(self, *, exclusive_only: bool = False) -> tuple[str, str] | bool | None:
        from .opencode_priority import opencode_has_priority
        execution_local = getattr(self, "_execution_local", None)
        if execution_local is not None:
            execution_local.gpu_admission_reason = None

        def denied(reason: str) -> bool:
            if execution_local is not None:
                execution_local.gpu_admission_reason = reason
            return False

        store = getattr(self, "_gpu_reservation_store", None)
        opencode_priority = opencode_has_priority()
        if exclusive_only and (opencode_priority or store is None):
            return denied("nomic_exclusive_reservation_unavailable")
        ordinary_cuda = False
        if (not opencode_priority and self.model_name == "Harfusha/local-ai-hub-bge-small-en-v1-5-code"
                and self.backend in {"auto", "sentence-transformers"}):
            from .trained_models import TRAINED_BGE_REVISION, TRAINED_BGE_WEIGHT_SHA256
            from .gpu_sharing import ordinary_cuda_route_matches

            models = self.config.get("models", {})
            if (models.get("embedding_revision") == TRAINED_BGE_REVISION
                    and models.get("embedding_sha256") == TRAINED_BGE_WEIGHT_SHA256):
                active_backend = getattr(self, "active_backend", None)
                configured_device = str(getattr(self, "device", "")).casefold()
                route = (active_backend or "sentence-transformers", getattr(self, "active_device", None) or self.device)
                if active_backend is None and configured_device == "auto":
                    route = getattr(execution_local, "qualified_candidate", None)
                    if route is None:
                        candidates = self._candidate_specs()
                        index = max(0, self._st_candidate_index + 1) if self._st_candidates == candidates else 0
                        route = candidates[index] if index < len(candidates) else (None, None)
                ordinary_cuda = configured_device in {"auto", "cuda", "cuda:0"} and ordinary_cuda_route_matches("embedding", *route)
        if exclusive_only and ordinary_cuda:
            return denied("nomic_exclusive_reservation_unavailable")
        if opencode_priority or ordinary_cuda:
            from .gpu_sharing import (cached_snapshot, claim_shared_capacity, estimate_weight_budget,
                                      local_weight_bytes, ollama_weight_bytes)

            if self.backend == "ollama" or (self.backend == "auto" and "/" not in self.model_name):
                weight = ollama_weight_bytes(self.ollama_url, self._ollama_model_name)
            elif self.model_name == "Harfusha/local-ai-hub-bge-small-en-v1-5-code":
                # The exact installed stock-code pin has a known weight size.
                # Advisory capacity must not stream 133MB per warm miss;
                # physical load still resolves and verifies the configured hash.
                from .trained_models import (TRAINED_BGE_REVISION, TRAINED_BGE_WEIGHT_SHA256,
                                             local_trained_bge_weight_bytes, resolve_runtime_trained_model)

                models = self.config.get("models", {})
                if (models.get("embedding_revision") == TRAINED_BGE_REVISION
                        and models.get("embedding_sha256") == TRAINED_BGE_WEIGHT_SHA256):
                    weight = local_trained_bge_weight_bytes()
                    if weight is None:
                        return denied("embedding_snapshot_unavailable")
                else:
                    # Other explicit pins retain their existing verified route.
                    try:
                        snapshot = resolve_runtime_trained_model(
                            self.model_name, models.get("embedding_revision", ""),
                            models.get("embedding_sha256", ""), allow_download=False,
                        )
                    except (ImportError, OSError, RuntimeError, ValueError):
                        return denied("embedding_snapshot_unavailable")
                    weight = local_weight_bytes(snapshot)
            elif e5_cuda_precision_contract(self.config) is not None:
                weight = local_e5_weight_bytes()
            else:
                weight = local_weight_bytes(cached_snapshot(self.model_name))
            claim = claim_shared_capacity(store, estimate_weight_budget(weight), self.config, "embedding",
                                          **({"ordinary_cuda": True,
                                              **({"native_floor": self._native_auxiliary_floor} if callable(getattr(self, "_native_auxiliary_floor", None)) else {}),
                                              **({"native_reclaim": self._native_auxiliary_reclaim} if callable(getattr(self, "_native_auxiliary_reclaim", None)) else {})} if ordinary_cuda else {}))
            return claim if isinstance(claim, tuple) else denied(
                "gpu_shared_capacity_unavailable" if ordinary_cuda else "opencode_gpu_headroom_or_estimate")
        if store is None:
            if getattr(self, "_gpu_reservation_path", None) is not None:
                return denied("reservation_store_unavailable")
            return None
        return self._reserve_exclusive_embedding_gpu(store, denied)

    def _claim_nomic_shadow_gpu(self, projected_config: dict[str, Any]):
        """Reserve only for the registered incumbent's explicit CUDA staging profile."""
        from .opencode_priority import opencode_has_priority
        from .nomic_retrieval_config import nomic_shadow_owner_config

        def denied(reason: str) -> bool:
            local = getattr(self, "_execution_local", None)
            if local is not None:
                local.gpu_admission_reason = reason
            return False

        store = getattr(self, "_gpu_reservation_store", None)
        try:
            current = nomic_shadow_owner_config(self.config)
            if (not current or current["models"]["embedding_device"] != "cuda:0"
                    or current != projected_config or store is None or opencode_has_priority()
                    or self._nomic_candidate_active is not True or self._nomic_candidate_hold is not False
                    or self._nomic_candidate_owner is not None or self._model is not None
                    or self._snapshot_pin is not None or self.enabled is not True
                    or self.config["models"]["embedding"] != self.model_name
                    or self._gpu_reservation_path != (
                        configured_state_dir(current, create=False) / "external-gpu-reservation")):
                return denied("nomic_exclusive_reservation_unavailable")
        except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError):
            return denied("nomic_exclusive_reservation_unavailable")
        return self._reserve_exclusive_embedding_gpu(store, denied)

    def _claim_nomic_measurement_gpu(self, projected_config: dict[str, Any], target: tuple[str, str]):
        """Only an already gated, unloaded incumbent may host this owned diagnostic."""
        from .opencode_priority import opencode_has_priority
        from .nomic_retrieval_config import nomic_cuda_measurement_owner_config

        execution_local = getattr(self, "_execution_local", None)
        def denied(reason: str) -> bool:
            if execution_local is not None:
                execution_local.gpu_admission_reason = reason
            return False

        store = getattr(self, "_gpu_reservation_store", None)
        if (type(target) is not tuple or len(target) != 2 or any(type(v) is not str for v in target)
                or opencode_has_priority() or store is None or self._nomic_candidate_active is not True
                or self._nomic_candidate_hold is not False or self._nomic_candidate_owner is not None
                or self._model is not None or self._snapshot_pin is not None
                or self.model_name != "Harfusha/local-ai-hub-bge-small-en-v1-5-code"
                or self.backend not in {"auto", "sentence-transformers"}
                or self.device not in {"auto", "cuda", "cuda:0"}):
            return denied("nomic_exclusive_reservation_unavailable")
        try:
            if self.config["models"]["embedding"] != self.model_name:
                return denied("nomic_exclusive_reservation_unavailable")
            current = nomic_cuda_measurement_owner_config(self.config, model_dir=target[0], url=target[1])
            if (current != projected_config or configured_state_dir(current, create=False) != configured_state_dir(self.config, create=False)
                    or self._gpu_reservation_path != configured_state_dir(current, create=False) / "external-gpu-reservation"):
                return denied("nomic_exclusive_reservation_unavailable")
        except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError):
            return denied("nomic_exclusive_reservation_unavailable")
        return self._reserve_exclusive_embedding_gpu(store, denied)

    def _reserve_exclusive_embedding_gpu(self, store: Any, denied: Any) -> tuple[str, str] | bool:
        digest = hashlib.sha256(os.urandom(32)).hexdigest()
        try:
            from .external_gpu_reservation import conservative_gpu_capacity_budget_bytes

            owner_budget = conservative_gpu_capacity_budget_bytes()
            if owner_budget is None:
                return denied("capacity_telemetry_unavailable")
            record = store.reserve(
                digest,
                owner=f"embedding:{os.getpid()}:{threading.get_ident()}",
                owner_vram_budget_bytes=owner_budget,
            )
            generation = record.get("generation") if isinstance(record, dict) else None
            if not isinstance(generation, str) or not generation:
                snapshot, present, reason, leases, _ = store.status_snapshot()
                if leases:
                    return denied("gpu_capacity_lease_blocked")
                if present:
                    return denied(reason or "gpu_reservation_busy")
                if leases is None:
                    return denied("gpu_capacity_store_unavailable")
                # Another owner may have released between reserve and snapshot.
                # No inference has started, so one further atomic claim is safe.
                record = store.reserve(
                    digest,
                    owner=f"embedding:{os.getpid()}:{threading.get_ident()}",
                    owner_vram_budget_bytes=owner_budget,
                )
                generation = record.get("generation") if isinstance(record, dict) else None
                if not isinstance(generation, str) or not generation:
                    return denied("reservation_claim_unconfirmed")
            if not store.renew(digest, generation, state="active"):
                store.release(digest, generation)
                return denied("reservation_activation_failed")
        except OSError:
            return denied("reservation_io_error")
        except ValueError:
            return denied("reservation_data_invalid")
        return digest, generation

    def _defer_failed_owned_load(self, reservation: tuple[str, str], failed_owner: Any = None) -> threading.Event:
        """Keep this lease and shared key until this exact failed worker is closed."""
        failed_owner = self._model if failed_owner is None else failed_owner
        drained = threading.Event()
        try:
            cleanup_event = getattr(failed_owner, "cleanup_event", None)
        except Exception:
            cleanup_event = None

        def drain() -> None:
            from .gpu_sharing import capacity_guard

            confirmed = False
            while True:
                with capacity_guard(self._gpu_reservation_store, *reservation) as lost:
                    while not confirmed:
                        try:
                            # The encoder lock is reentrant and release takes
                            # the normal encoder -> load lock order. Never use
                            # a replacement (or absent current model) as proof.
                            with acquire_locks((self._encoder_lock,), 0.1) as acquired:
                                if acquired:
                                    if self._model is failed_owner and getattr(self, "_failed_owned_load", False):
                                        confirmed = self.release(timeout_seconds=0.1)
                                    elif isinstance(cleanup_event, threading.Event) and cleanup_event.is_set():
                                        confirmed = True
                                    elif (failed_owner is not None and self._model is not failed_owner
                                          and getattr(failed_owner, "owned_process", False) is True):
                                        failed_owner.close()
                                        confirmed = True
                        except Exception:
                            pass
                        if not confirmed:
                            threading.Event().wait(1.0)
                # Releasing inside keepalive would contend with our own
                # operation lock. Only retry release after confirmed cleanup.
                if (lost is not None and lost.is_set()) or self._release_embedding_gpu(reservation):
                    drained.set()
                    return
                threading.Event().wait(1.0)

        threading.Thread(target=drain, name="embedding-failed-load-cleanup", daemon=True).start()
        return drained

    def _retain_embedding_gpu_until_drained(self, reservation: tuple[str, str], drained: Any) -> None:
        """Protect an uncertain local operation until its exact drain is acknowledged."""
        store = getattr(self, "_gpu_reservation_store", None)
        if store is None:
            return
        exclusive = re.fullmatch(r"[0-9a-f]{64}", reservation[0]) is not None

        def drain() -> None:
            if exclusive:
                # Unlike durable capacity claims, exclusive reservations can
                # otherwise expire and be reaped while a failed worker lives.
                from .gpu_sharing import capacity_guard

                with capacity_guard(store, *reservation) as lost:
                    event = drained if isinstance(drained, threading.Event) else threading.Event()
                    while not event.wait(1.0):
                        if lost is not None and lost.is_set():
                            return
                # Exclusive keepalive holds the operation lock. Release only
                # after it exits, using the original token and generation.
                if lost is None or not lost.is_set():
                    self._release_embedding_gpu(reservation)
            elif isinstance(drained, threading.Event):
                # Shared capacity claims have no TTL. Preserve their existing
                # exact-event drain without introducing periodic store probes.
                drained.wait()
                self._release_embedding_gpu(reservation)

        if exclusive or isinstance(drained, threading.Event):
            threading.Thread(target=drain, name="embedding-gpu-drain", daemon=True).start()

    def _release_embedding_gpu(self, reservation: tuple[str, str]) -> bool:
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

    def _encode_llama_cpp(self, texts: list[str], *, query: bool = False) -> list[list[float]] | None:
        """Call an explicitly configured local loopback llama-server /v1/embeddings endpoint.

        Applies Nomic v2 MoE task prefixes once and Matryoshka dimension slicing
        with L2 renormalization when configured. Never downloads models or calls
        non-loopback hosts.
        """
        import urllib.error
        import urllib.parse
        import urllib.request

        from .nomic_candidate_execution import native_nomic_requested
        if native_nomic_requested(self.backend, self.model_name):
            self._load_error = "Native Nomic requires an owned runtime candidate"
            return None
        models_cfg = self.config.get("models", {}) if isinstance(self.config.get("models"), dict) else {}
        llama_cfg = self.config.get("llama_cpp", {}) if isinstance(self.config.get("llama_cpp"), dict) else {}
        raw_url = str(models_cfg.get("embedding_url") or llama_cfg.get("embedding_url") or "").strip().rstrip("/")
        if not raw_url:
            self._load_error = "llama_cpp embedding_url is not configured"
            return None
        parsed = urllib.parse.urlparse(raw_url)
        if parsed.scheme not in {"http", "https"} or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
            self._load_error = "llama_cpp embedding_url must be a loopback endpoint"
            return None

        is_nomic = is_nomic_v2_moe_model(self.model_name)
        inputs = [apply_nomic_prefix(t, query=query) if is_nomic else str(t) for t in texts]
        payload = json.dumps({"model": self.model_name, "input": inputs}).encode("utf-8")
        endpoint = raw_url if raw_url.endswith("/embeddings") else f"{raw_url}/v1/embeddings"
        request = urllib.request.Request(
            endpoint,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        timeout = max(1.0, float(llama_cfg.get("embedding_timeout_seconds", 30.0)))
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                data = json.loads(response.read().decode("utf-8"))
        except (OSError, ValueError, urllib.error.URLError) as exc:
            self._load_error = f"llama_cpp embedding request failed: {type(exc).__name__}"
            return None

        rows = data.get("data") if isinstance(data, dict) else None
        if not isinstance(rows, list) or len(rows) != len(texts):
            self._load_error = "llama_cpp embedding response length mismatch"
            return None
        ordered = sorted(rows, key=lambda item: int(item.get("index", 0)) if isinstance(item, dict) else 0)
        target_dim = self._configured_embedding_dimension()
        vectors: list[list[float]] = []
        try:
            for row in ordered:
                emb = row.get("embedding") if isinstance(row, dict) else None
                if not isinstance(emb, list) or not emb:
                    return None
                if is_nomic:
                    dim = target_dim or len(emb)
                    vectors.append(truncate_and_normalize_vector(emb, dim))
                elif target_dim is not None and len(emb) != target_dim:
                    return None
                else:
                    vectors.append([float(v) for v in emb])
        except (TypeError, ValueError, OverflowError) as exc:
            self._load_error = f"llama_cpp embedding vector invalid: {exc}"
            return None
        self.active_backend = "llama_cpp"
        self.active_device = str(self.device or "cuda")
        return vectors

    def _encode_ollama(self, texts: list[str], *, query: bool = False) -> list[list[float]] | None:
        """Call Ollama /api/embed on GPU."""
        from .scheduler import _read_external_reservation

        path = getattr(self, "_gpu_reservation_path", None)
        local = getattr(self, "_execution_local", None)
        uses_gpu = str(getattr(self, "device", "auto")).lower() != "cpu"
        inherited = getattr(local, "gpu_fence_digest", None) if uses_gpu and local is not None else None
        owned_reservation = None
        if uses_gpu and inherited is None:
            claim = self._claim_embedding_gpu()
            if claim is False:
                if local is not None:
                    local.ollama_gpu_fenced = True
                return None
            if isinstance(claim, tuple):
                owned_reservation = claim
        from .gpu_sharing import shared_capacity_valid
        if inherited is not None and not (
            shared_capacity_valid(getattr(self, "_gpu_reservation_store", None), inherited)
            or _read_external_reservation(path) == inherited
        ):
            if local is not None:
                local.ollama_gpu_fenced = True
            return None
        dispatch_started = False
        response_received = False
        try:
            input_tokens = self._embedding_input_tokens(texts, query)
            self._admit_embedding_batch(texts, query=query, input_tokens=input_tokens)
            from .client import CURRENT_REQUEST_CANCEL_EVENT

            runtime = self._auxiliary_ollama_runtime
            from .model_policy import ollama_embedding_options

            payload = {"model": self._ollama_model_name, "input": texts, "truncate": False,
                       "options": ollama_embedding_options(self.config, self._ollama_model_name, self.device)}
            from .monotonic_deadline import current_deadline

            deadline = current_deadline()
            cancel = CURRENT_REQUEST_CANCEL_EVENT.get()
            with auxiliary_boundary(self.config, "query" if query else "document"), auxiliary_call(model=self._ollama_model_name, kind="embedding", input_tokens=input_tokens, completed=False):
                dispatch_started = True
                data = run_auxiliary_inference_attempt(
                    getattr(self, "telemetry", None), action="auxiliary.embedding",
                    model=self._ollama_model_name,
                    operation=lambda: runtime.request(
                        "/api/embed", payload, timeout=auxiliary_timeout(30.0),
                        should_stop=cancel.is_set if cancel is not None else None,
                        deadline=deadline.deadline if deadline is not None else None,
                    ),
                    success_predicate=lambda result: isinstance(result, dict)
                    and not any(result.get(flag) for flag in (
                        "outcome_unknown", "cleanup_unconfirmed", "in_progress", "timed_out", "cancelled", "partial",
                    )) and isinstance(result.get("embeddings"), list),
                )
            uncertain = any(data.get(flag) for flag in ("outcome_unknown", "cleanup_unconfirmed", "in_progress", "timed_out", "cancelled", "partial"))
            response_received = not uncertain
            vectors = data.get("embeddings")
            if not uncertain and isinstance(vectors, list) and len(vectors) == len(texts):
                check_auxiliary_budget("embedding completion")
                return vectors
            raise AuxiliaryAdmissionError({**data, "success": False, "error": data.get("error", "embedding backend failed")})
        except (AuxiliaryAdmissionError, BudgetExceededError):
            raise
        except Exception:
            return None
        finally:
            safe_to_release = not dispatch_started or response_received
            released = True
            if safe_to_release and owned_reservation is not None:
                released = self._release_embedding_gpu(owned_reservation)
            if uses_gpu and path is not None and (not safe_to_release or not released) and local is not None:
                local.ollama_gpu_fenced = True
        return None

    def _embedding_precision_protocol(self, identity: str | None) -> str | None:
        precision = e5_cuda_precision_contract(self.config)
        if precision is not None and identity in {
                f"sentence-transformers:{self.device}:{self.model_name}",
                f"configured:sentence-transformers:{self.device}:{self.model_name}"}:
            return precision
        return None

    def _embedding_input_protocol(self, identity: str) -> str | None:
        """Version the documented retrieval prompts for exact E5 and Nomic v2 MoE contracts."""
        if is_nomic_v2_moe_model(getattr(self, "model_name", None)):
            dim = self._configured_embedding_dimension() or NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM
            return nomic_input_protocol_id(dim)
        name = _E5_MODEL
        revision = _E5_REVISION
        models = self.config.get("models", {})
        if (getattr(self, "model_name", None) != name or models.get("embedding_revision") != revision
                or not identity.endswith(":" + name)
                or identity.partition(":")[0] not in {"sentence-transformers", "openvino", "configured"}):
            return None
        observed_revision = self._model_provenance(identity).get("revision")
        if observed_revision and observed_revision != revision:
            raise RuntimeError("E5 retrieval protocol checkpoint revision mismatch")
        return "multilingual-e5-small-mean-normalized-query-passage-v1"

    def _embedding_prompt(self, query: bool) -> str:
        if is_nomic_v2_moe_model(getattr(self, "model_name", None)):
            return nomic_task_prefix(query)
        identity = f"{getattr(self, 'active_backend', None) or self.backend}:{getattr(self, 'active_device', None) or self.device}:{getattr(self, '_loaded_model_name', '')}"
        if self._embedding_input_protocol(identity):
            # Explicit prompt overrides metadata/default_prompt_name, never append
            # another prefix to the input before encode/preprocess.
            return "query: " if query else "passage: "
        model = getattr(self, "_model", None)
        prompts = getattr(model, "prompts", {}) or {}
        default = getattr(model, "default_prompt_name", None)
        name = "query" if query and isinstance(prompts, dict) and "query" in prompts else default
        prefix = prompts.get(name, "") if isinstance(prompts, dict) and name is not None else ""
        if not isinstance(prefix, str) or (name is not None and (not isinstance(prompts, dict) or name not in prompts)):
            # Prompt metadata is optional. Missing hints use a stable unprefixed
            # input; they must not turn a configured model into a qualification gate.
            return ""
        return prefix

    def _embedding_input_tokens(self, texts: list[str], query: bool) -> int:
        prefix = self._embedding_prompt(query)
        packed = [str(prefix) + text for text in texts]
        if getattr(self, "_model", None) is not None:
            actual_max = getattr(self._model, "max_seq_length", self.max_seq_length)
            token_owner = self._model
            identity = f"{getattr(self, 'active_backend', None) or self.backend}:{getattr(self, 'active_device', None) or self.device}:{getattr(self, '_loaded_model_name', '')}"
            if (self._embedding_input_protocol(identity)
                    and not callable(getattr(getattr(token_owner, "tokenizer", None), "encode", None))):
                # Owned CUDA workers expose prompt/max length but not tokenizer.
                # Exact local E5 tokenizer provides the same count without loading
                # another model; missing evidence still uses the safe byte guard.
                try:
                    from types import SimpleNamespace
                    token_owner = SimpleNamespace(tokenizer=_local_e5_tokenizer())
                except Exception:
                    pass
            return auxiliary_model_tokens(token_owner, packed, max_length=actual_max if type(actual_max) is int and actual_max > 0 else self.max_seq_length)
        return auxiliary_tokens(packed)

    def _admit_embedding_batch(self, texts: list[str], *, query: bool, input_tokens: int | None = None,
                               static_sequence_length: int | None = None) -> dict[str, Any]:
        backend = self.active_backend or self.backend
        device = str(self.active_device or self.device)
        model_name = self._loaded_model_name
        if backend == "ollama" or (backend == "auto" and "/" not in self.model_name):
            from .ollama import OllamaRuntime
            from .auxiliary_execution import ollama_auxiliary_execution

            runtime = getattr(self, "_auxiliary_ollama_runtime", None)
            if runtime is None:
                runtime = self._auxiliary_ollama_runtime = OllamaRuntime(self.config)
            from .model_policy import ollama_embedding_options

            payload = {"model": self._ollama_model_name, "input": texts, "truncate": False,
                       "options": ollama_embedding_options(self.config, self._ollama_model_name, self.device)}
            execution = ollama_auxiliary_execution(runtime, self._ollama_model_name, payload, "embedding-v1")
            model_name = self._ollama_model_name
        else:
            prefix = self._embedding_prompt(query)
            payload = {"input": texts, "options": {
                "batch_size": self.batch_size, "max_seq_length": getattr(self._model, "max_seq_length", self.max_seq_length),
                "normalize_embeddings": True, "prompt": prefix,
                "static_batch_size": 1 if backend == "openvino" and device.upper().startswith("NPU") else None,
                **({"static_sequence_length": static_sequence_length} if static_sequence_length is not None else {}),
            }}
            identity = f"{backend}:{device}:{model_name}"
            if precision := self._embedding_precision_protocol(identity):
                payload["options"]["precision_contract"] = precision
            provenance = self._model_provenance(identity)
            execution = auxiliary_identity(
                model_digest=provenance.get("digest") or provenance.get("revision"),
                provider=backend, device=device, payload=payload, contract="embedding-v1", prompt=str(prefix),
            )
        if input_tokens is None:
            input_tokens = self._embedding_input_tokens(texts, query)
        decision = admit_auxiliary(self.config, kind="embedding", model=model_name,
            purpose="query" if query else "document", payload=payload, execution=execution,
            language=getattr(self._execution_local, "qualified_language", None) or "en",
            input_tokens=input_tokens, resource_counts={"items": len(texts)})
        if backend == "ollama" or (backend == "auto" and "/" not in self.model_name):
            self._record_ollama_embedding_digest(execution["model_digest"])
        self._execution_local.qualification_id = decision["qualification"].get("qualification_id", "")
        return decision

    def _load_model_for_request(
        self, wait_timeout_seconds: float | None, *, priority: int = 3,
    ) -> dict[str, Any]:
        """Bound each subscriber while retaining ownership of a cold model load."""
        from .client import CURRENT_REQUEST_CANCEL_EVENT
        from .async_jobs import capture_job_cancellation
        from .monotonic_deadline import MonotonicDeadline, current_deadline, deadline_scope

        inherited = CURRENT_REQUEST_CANCEL_EVENT.get()
        job_cancel = capture_job_cancellation()

        class Cancelled:
            def is_set(self) -> bool:
                return bool((inherited is not None and inherited.is_set())
                            or (job_cancel is not None and job_cancel()))

        timeout = auxiliary_timeout(120.0)
        inherited_deadline = current_deadline()
        wait = timeout if wait_timeout_seconds is None else min(timeout, max(0.0, float(wait_timeout_seconds)))
        if inherited_deadline is not None:
            wait = min(wait, inherited_deadline.remaining_seconds)

        if wait <= 0:
            return {"success": False, "timed_out": True, "terminal": True, "retryable": False,
                    "operation_not_started": True, "request_not_sent": True}
        def load(work: Any) -> dict[str, Any]:
            token = CURRENT_REQUEST_CANCEL_EVENT.set(work.cancel_event)
            try:
                with deadline_scope(MonotonicDeadline.from_deadline(work.deadline)):
                    cpu_gate = getattr(self, "_cpu_gate", None)
                    gpu_gate = getattr(self, "_embedding_gpu_gate", None)
                    managed = (gpu_gate is not None or getattr(self, "_gpu_reservation_store", None) is not None
                               or getattr(self, "_gpu_reservation_path", None) is not None)

                    def next_index(candidates: list[tuple[str, str]]) -> int:
                        return max(0, self._st_candidate_index + 1) if self._st_candidates == candidates else 0

                    def gpu_denied() -> dict[str, Any]:
                        return {"success": False, "error_code": "gpu_reserved",
                                "error": "GPU admission is unavailable",
                                "operation_not_started": True, "request_not_sent": True,
                                "retryable": True}

                    def load_model(gpu_admitted: bool | None, fallback_index: int | None = None) -> bool:
                        previous = getattr(self._execution_local, "cold_gpu_load_admitted", None)
                        self._execution_local.cold_gpu_load_admitted = gpu_admitted
                        try:
                            def selected_load() -> bool:
                                if work.cancel_event.is_set():
                                    return False
                                return (self._ensure_model() if fallback_index is None
                                        else self._load_candidate(fallback_index))
                            if cpu_gate is None:
                                return selected_load()
                            with cpu_gate.slot(priority, timeout=max(0.0, float(work.deadline) - time.monotonic())):
                                return selected_load()
                        finally:
                            self._execution_local.cold_gpu_load_admitted = previous

                    candidates = self._candidate_specs()
                    candidate_index = next_index(candidates)
                    gpu_load = (candidate_index < len(candidates)
                                and _uses_gpu_route(*candidates[candidate_index]))
                    ready = None
                    if not gpu_load or gpu_gate is None:
                        try:
                            with self._encoder_lock:
                                if work.cancel_event.is_set():
                                    return {"success": False, "cancelled": True}
                                ready = load_model(False if managed else None)
                        except _EmbeddingGPUAdmissionRequired:
                            # Neither the CPU slot nor encoder lock may be held
                            # when entering the normal GPU -> encoder lock order.
                            if gpu_gate is None:
                                return gpu_denied()

                    failed_owner = None
                    if ready is None and gpu_gate is not None:
                        reservation = None
                        try:
                            with gpu_gate.slot(priority, timeout=max(0.0, float(work.deadline) - time.monotonic())):
                                with self._encoder_lock:
                                    if work.cancel_event.is_set():
                                        return {"success": False, "cancelled": True}
                                    # The model/attempt generation may change
                                    # while waiting for admission. Do not claim a
                                    # GPU for a route that now resolves to CPU/NPU.
                                    if self._model is not None:
                                        ready = self._ensure_model()
                                    else:
                                        candidates = self._candidate_specs()
                                        candidate_index = next_index(candidates)
                                        if (candidate_index >= len(candidates)
                                                or not _uses_gpu_route(*candidates[candidate_index])):
                                            try:
                                                ready = load_model(False)
                                            except _EmbeddingGPUAdmissionRequired:
                                                pass
                                    if ready is None:
                                        reservation = self._claim_embedding_gpu()
                                        if reservation is False:
                                            candidates = self._candidate_specs()
                                            openvino_cfg = self.config.get("openvino") if isinstance(self.config, dict) else None
                                            cpu_fallback = (
                                                (self.backend == "auto" and str(self.device).strip().lower() == "auto")
                                                or (self.backend == "openvino" and (
                                                    not isinstance(openvino_cfg, dict) or openvino_cfg.get("cpu_fallback", True)
                                                ))
                                            )
                                            # A failed NPU/CPU candidate is not
                                            # retried merely because GPU entry is denied.
                                            fallback_index = next((i for i in range(next_index(candidates), len(candidates))
                                                                   if not _uses_gpu_route(*candidates[i])), None) if cpu_fallback else None
                                            if fallback_index is None:
                                                return gpu_denied()
                                            try:
                                                ready = load_model(False, fallback_index)
                                            except _EmbeddingGPUAdmissionRequired:
                                                return gpu_denied()
                                        else:
                                            from .gpu_sharing import capacity_guard
                                            store = getattr(self, "_gpu_reservation_store", None)
                                            guard = (capacity_guard(store, reservation[0], reservation[1])
                                                     if isinstance(reservation, tuple) and store is not None
                                                     else nullcontext(None))
                                            with guard as lost:
                                                if lost is not None and lost.is_set():
                                                    return {"success": False, "error_code": "gpu_reservation_lost",
                                                            "operation_not_started": True, "retryable": True}
                                                ready = load_model(True)
                                                if getattr(self, "_failed_owned_load", False):
                                                    failed_owner = self._model
                                                elif lost is not None and lost.is_set():
                                                    loaded_owner = self._model
                                                    try:
                                                        cleanup_confirmed = self.release()
                                                    except Exception:
                                                        cleanup_confirmed = False
                                                    if not cleanup_confirmed and loaded_owner is not None:
                                                        failed_owner = loaded_owner
                                                        if self._model is loaded_owner:
                                                            self._failed_owned_load = True
                                                    else:
                                                        return {"success": False, "error_code": "gpu_reservation_lost",
                                                                "operation_not_started": True, "retryable": True}
                        finally:
                            if isinstance(reservation, tuple):
                                if failed_owner is not None:
                                    work.retain_until(self._defer_failed_owned_load(reservation, failed_owner))
                                else:
                                    self._release_embedding_gpu(reservation)
                    if failed_owner is not None:
                        return {"success": False, "error_code": "embedding_worker_cleanup_unconfirmed",
                                "error": "embedding worker cleanup unconfirmed", "outcome_unknown": True,
                                "cleanup_unconfirmed": True, "terminal": False, "retryable": False}
                    if work.cancel_event.is_set():
                        return {"success": False, "cancelled": True}
                    return {"success": bool(ready), "error": None if ready else self._load_error or "embedding model disabled"}
            except TimeoutError:
                return {"success": False, "error_code": "embedding_admission_timeout",
                        "error": "Embedding model admission timed out before loading",
                        "timed_out": True, "operation_not_started": True,
                        "request_not_sent": True, "retryable": True}
            finally:
                CURRENT_REQUEST_CANCEL_EVENT.reset(token)

        result, _, _ = self.flight_group.get_or_compute_shared(
            "embedding-model-startup", load, work_timeout_seconds=timeout,
            subscriber_timeout_seconds=wait, cancel_event=Cancelled(),
        )
        return result

    @request_budgeted
    def prepare_document_chunking(self) -> dict[str, Any]:
        """Load the selected local encoder when RAG needs its exact input limit."""
        if not self.model_name:
            return {
                "success": False, "error_code": "embedding_route_unavailable",
                "error": "No embedding model is configured.",
                "operation_not_started": True, "request_not_sent": True,
                "terminal": True, "retryable": False,
            }
        try:
            auxiliary_preflight(
                self.config, kind="embedding", model=self.model_name, purpose="document",
            )
            configured_backend = str(self.backend).casefold()
            needs_sentence_transformer = (
                configured_backend not in {"ollama", "auto"}
                or (configured_backend == "auto" and "/" in self.model_name)
            )
            if (
                needs_sentence_transformer
                and self._model is None
                and not getattr(self._execution_local, "qualified_pin_digest", None)
            ):
                loaded = self._load_model_for_request(None)
                if loaded.get("success") is not True:
                    return loaded
            model = self._model
            return {
                "success": True,
                "loaded": model is not None,
                "model": self._loaded_model_name or self.model_name,
                "max_seq_length": getattr(model, "max_seq_length", None),
            }
        except (AuxiliaryAdmissionError, BudgetExceededError) as error:
            return error.result()

    @request_budgeted
    def encode(
        self, texts: list[str], query: bool = False, priority: int = 3,
        wait_timeout_seconds: float | None = None, *, cancel_event: Any = None,
        language: str = "und",
    ) -> dict[str, Any]:
        from .nomic_candidate_execution import native_nomic_requested
        from .nomic_managed_preset import NOMIC_Q5_SHA256
        model_config = self.config.get("models", {})
        selected_q5 = (is_nomic_v2_moe_model(self.model_name)
                       and isinstance(model_config, dict)
                       and model_config.get("embedding_digest") == NOMIC_Q5_SHA256)
        if texts and is_nomic_v2_moe_model(self.model_name) and (
                native_nomic_requested(self.backend, self.model_name) or selected_q5):
            if self.backend != "llama_cpp" or self.device.casefold() != "cuda:0":
                return {"success": False, "error_code": "nomic_provider_route_unavailable",
                        "operation_not_started": True, "request_not_sent": True,
                        "terminal": True, "retryable": False, "fallback": False}
            from .nomic_candidate_execution import run_nomic_embedding_provider
            return run_nomic_embedding_provider(
                self, texts, query=query, priority=priority,
                wait_timeout_seconds=wait_timeout_seconds, cancel_event=cancel_event,
                language=language,
            )
        if texts and not self.model_name:
            return {"success": False, "error_code": "embedding_route_unavailable",
                    "error": "No embedding model is configured.", "operation_not_started": True,
                    "request_not_sent": True, "terminal": True, "retryable": False}
        started_wait = time.monotonic()
        # Ordinary cache and single-flight identities already canonicalize CRLF.
        # Apply the same input rule before either direct or budgeted dispatch.
        clean_texts = [str(text).replace("\r\n", "\n") for text in texts]
        # A qualified caller holds the lock that pins the verified snapshot
        # through inference. Its worker cannot acquire that same lock.
        if getattr(self._execution_local, "qualified_pin_digest", None):
            return self._encode_owned(clean_texts, query=query, priority=priority, wait_timeout_seconds=wait_timeout_seconds)
        if current_execution_budget() is None and wait_timeout_seconds is None:
            from .client import CURRENT_REQUEST_CANCEL_EVENT
            from .async_jobs import capture_job_cancellation
            from .monotonic_deadline import current_deadline

            if (current_deadline() is None and CURRENT_REQUEST_CANCEL_EVENT.get() is None
                    and capture_job_cancellation() is None):
                return self._encode_owned(clean_texts, query=query, priority=priority)
        if not texts:
            return {"success": True, "model": self.model_name, "embeddings": []}
        try:
            auxiliary_preflight(self.config, kind="embedding", model=self.model_name, purpose="query" if query else "document")
            if self._model is None and (self.backend not in {"ollama", "auto"} or (self.backend == "auto" and "/" in self.model_name)):
                ready = self._load_model_for_request(wait_timeout_seconds, priority=priority)
                if ready.get("success") is not True:
                    return ready
            batch_size = 1 if self.active_backend == "openvino" and str(self.active_device).upper().startswith("NPU") else self.batch_size
            cache_preflight = self._local_cache_preflight_stamp()
            cached = (
                self._encode_uncached(clean_texts, query=query, priority=priority, cache_only=True)
                if self.cache_enabled else None
            )
            if cache_preflight != self._local_cache_preflight_stamp():
                cache_preflight = None
            if cached is not None and cached.get("success") is True:
                check_auxiliary_budget("cached embedding")
                return cached
            # Cache-only success does not need a distinct-input batch plan.
            unique = list(dict.fromkeys(clean_texts))
            key = stable_hash({"request": self._encode_request_key(clean_texts, query),
                               "qualification": getattr(self._execution_local, "qualification_id", "")})
            remaining_wait = (None if wait_timeout_seconds is None else
                              max(0.0, float(wait_timeout_seconds) - (time.monotonic() - started_wait)))
            if remaining_wait is not None and remaining_wait <= 0:
                return {"success": False, "timed_out": True, "terminal": True, "retryable": False,
                        "operation_not_started": True, "request_not_sent": True}
            # Count one ordered slice at a time; do not retain all batch lists
            # while the subscriber waits for shared embedding work.
            batch_input_tokens = [
                self._embedding_input_tokens(unique[start:start + batch_size], query)
                for start in range(0, len(unique), batch_size)
            ]
            del unique
            return run_auxiliary_shared(self.flight_group, key,
                lambda: self._encode_owned(clean_texts, query=query, priority=priority,
                                           cache_preflight=cache_preflight),
                model=self.model_name, kind="embedding",
                batch_input_tokens=batch_input_tokens,
                wait_timeout=remaining_wait, drain_event=lambda: getattr(self._model, "cleanup_event", None))
        except (AuxiliaryAdmissionError, BudgetExceededError) as error:
            return error.result()

    def _local_cache_preflight_stamp(self) -> tuple[int, str, str, str] | None:
        """Bind one local all-hit preflight to the exact resident load and qualification."""
        model = getattr(self, "_model", None)
        if (model is None or not getattr(self, "cache_enabled", False)
                or getattr(self, "_snapshot_pin", None) is not None
                or getattr(self._execution_local, "qualified_pin_digest", None)
                or not (self.backend in {"sentence-transformers", "openvino"}
                        or (self.backend == "auto" and "/" in self.model_name))):
            return None
        backend = getattr(self, "active_backend", None)
        device = getattr(self, "active_device", None)
        identity = getattr(self, "_active_cache_identity", None)
        if (backend not in {"sentence-transformers", "openvino"} or not device
                or identity != f"{backend}:{device}:{self._loaded_model_name}"):
            return None
        qualification = getattr(self._execution_local, "qualification_id", "")
        if not isinstance(qualification, str):
            return None
        return (id(model), identity, self._embedding_load_generation(identity), qualification)

    def _local_cached_preflight(self, texts: list[str], query: bool, priority: int,
                                stamp: tuple[int, str, str, str]) -> dict[str, Any] | None:
        if stamp != self._local_cache_preflight_stamp():
            return None
        identity = stamp[1]
        if not self._identity_cacheable(identity) or self._dimension_for_identity(identity) is None:
            return None
        local = self._execution_local
        previous_snapshot = getattr(local, "snapshot", None)
        local.snapshot = None
        try:
            cached = self._encode_uncached(texts, query=query, priority=priority, cache_only=True)
        finally:
            local.snapshot = previous_snapshot
        if (stamp == self._local_cache_preflight_stamp() and isinstance(cached, dict)
                and cached.get("success") is True and cached.get("computed") == 0):
            self._memory_hits += int(cached.get("cache_hits", 0))
            return cached
        return None

    def _encode_owned(
        self, texts: list[str], query: bool = False, priority: int = 3,
        wait_timeout_seconds: float | None = None,
        *, cache_preflight: tuple[int, str, str, str] | None = None,
    ) -> dict[str, Any]:
        from .nomic_candidate_execution import native_nomic_requested, native_nomic_candidate_required
        if texts and native_nomic_requested(self.backend, self.model_name):
            return native_nomic_candidate_required()
        # An exact local cache hit needs no GPU gate or physical reservation.
        # The budgeted entry already checked this same stamp; a miss will
        # still read current vectors in the ordinary admitted compute path.
        device = str(getattr(self, "device", "")).lower()
        if texts and (device == "auto" or device.startswith(("cuda", "gpu"))):
            stamp = self._local_cache_preflight_stamp()
            if stamp is not None and stamp != cache_preflight:
                result = self._local_cached_preflight(texts, query, priority, stamp)
                if result is not None:
                    return result
                cache_preflight = stamp if stamp == self._local_cache_preflight_stamp() else None
        # A loaded CPU model can satisfy requests without acquiring the GPU gate.
        # If its route changes during preflight, enter the gate before proceeding.
        if (getattr(self, "_snapshot_pin", None) is None
                and ((self.backend == "sentence-transformers" and uses_torch_cuda(self.backend, self.device))
                     or (self.backend == "auto" and str(self.device).casefold() == "auto" and "/" in self.model_name))
                and self.active_backend == "sentence-transformers" and self.active_device == "cpu"
                and self._model is not None):
            result = self._encode_owned_impl(texts, query, priority, wait_timeout_seconds,
                                             cpu_preflight_only=True, cache_preflight=cache_preflight)
            if result is not None:
                return result
        return self._encode_gpu_admitted(texts, query, priority, wait_timeout_seconds,
                                         cache_preflight=cache_preflight)

    def _encode_gpu_admitted(
        self, texts: list[str], query: bool, priority: int, wait_timeout_seconds: float | None,
        *, cache_preflight: tuple[int, str, str, str] | None = None,
    ) -> dict[str, Any]:
        # Serialize this model's GPU admission with its physical execution.
        # Separate flights otherwise race the same external reservation.
        device = str(getattr(self, "device", "")).lower()
        if device == "auto" or device.startswith(("cuda", "gpu")):
            gate = getattr(self, "_embedding_gpu_gate", None)
            if gate is not None:
                started = False
                try:
                    # Background indexing can requeue its root instead of occupying
                    # a worker while interactive inference owns the GPU.
                    # Only priority zero has a background scheduler to requeue it.
                    # Explicit document indexing (2) and search (1) must join the
                    # condition queue, retaining their priority below foreground.
                    if priority <= 0:
                        gate_timeout = 0.0
                    elif priority < gate.foreground_priority:
                        gate_timeout = auxiliary_timeout(15.0)
                    else:
                        gate_timeout = auxiliary_timeout(120.0)
                    if wait_timeout_seconds is not None:
                        gate_timeout = min(gate_timeout, max(0.0, float(wait_timeout_seconds)))
                    with gate.slot(priority, timeout=gate_timeout):
                        started = True
                        return self._encode_owned_impl(texts, query, priority, wait_timeout_seconds,
                                                       cache_preflight=cache_preflight)
                except TimeoutError:
                    if started:
                        raise
                    return {"success": False, "error_code": "gpu_reserved",
                            "error": "Embedding GPU admission timed out",
                            "gpu_admission_reason": "gpu_gate_busy",
                            "operation_not_started": True, "request_not_sent": True, "retryable": True}
        return self._encode_owned_impl(texts, query, priority, wait_timeout_seconds,
                                       cache_preflight=cache_preflight)

    def _encode_owned_impl(
        self,
        texts: list[str],
        query: bool = False,
        priority: int = 3,
        wait_timeout_seconds: float | None = None,
        *, cpu_preflight_only: bool = False,
        cache_preflight: tuple[int, str, str, str] | None = None,
    ) -> dict[str, Any] | None:
        from .nomic_candidate_execution import native_nomic_requested, native_nomic_candidate_required
        if texts and native_nomic_requested(self.backend, self.model_name):
            return native_nomic_candidate_required()
        self._execution_local.snapshot = None
        self._execution_local.ollama_gpu_fenced = False
        self._execution_local.gpu_cleanup_event_bound = False
        self._execution_local.gpu_cleanup_event = None
        self._execution_local.gpu_admission_reason = None
        backend = getattr(self, "backend", "")
        device = getattr(self, "device", None)
        pinned = getattr(self, "_snapshot_pin", None) is not None
        if pinned:
            backend, device = self.active_backend, self.active_device
        candidate_specs: list[tuple[str, str]] | None = [(backend, device)] if pinned else None

        def get_candidate_specs() -> list[tuple[str, str]]:
            nonlocal candidate_specs
            if candidate_specs is None:
                candidate_specs = self._candidate_specs()
            return candidate_specs

        def run_flight(key: str, operation: Any) -> tuple[Any, bool]:
            if getattr(self._execution_local, "qualified_pin_digest", None):
                return operation(), False
            if wait_timeout_seconds is None:
                return self.flight_group.do(key, operation)
            return self.flight_group.do(
                key, operation, timeout_seconds=max(0.0, float(wait_timeout_seconds)),
            )

        cuda_candidate = (
            (backend in {"auto", "sentence-transformers"} and uses_torch_cuda("sentence-transformers", device))
            or (backend == "auto" and not cpu_preflight_only and any(
                candidate_backend == "sentence-transformers" and uses_torch_cuda(candidate_backend, candidate_device)
                for candidate_backend, candidate_device in get_candidate_specs()
            ))
        )
        cuda_loaded = uses_torch_cuda(getattr(self, "active_backend", None), getattr(self, "active_device", None))
        active_gpu_route = _uses_gpu_route(getattr(self, "active_backend", None), getattr(self, "active_device", None))
        planned_gpu_route = False
        if texts and not cpu_preflight_only:
            try:
                planned_candidates = get_candidate_specs()
                planned_index = self._st_candidate_index if self._st_candidates == planned_candidates else 0
                if 0 <= planned_index < len(planned_candidates):
                    planned_gpu_route = _uses_gpu_route(*planned_candidates[planned_index])
            except Exception:
                planned_gpu_route = False
        cache_identity = getattr(self, "_active_cache_identity", None)
        if (texts and (cuda_candidate or cuda_loaded) and getattr(self, "cache_enabled", False)
                and not (cache_preflight is not None and cache_preflight == self._local_cache_preflight_stamp())
                and self._identity_cacheable(cache_identity)
                and self._dimension_for_identity(cache_identity) is not None):
            cache_generation = self._embedding_load_generation(cache_identity)
            cached = self._encode_uncached(texts, query=query, priority=priority, cache_only=True)
            if (self._active_cache_identity == cache_identity and isinstance(cached, dict)
                    and cached.get("success") is True and cached.get("computed") == 0
                    and self._embedding_load_generation(cache_identity) == cache_generation):
                self._memory_hits += int(cached.get("cache_hits", 0))
                return cached
        if (texts and ((backend == "sentence-transformers" and cuda_candidate)
                       or (backend == "auto" and str(device).casefold() == "auto" and "/" in self.model_name
                           and (cpu_preflight_only or cuda_candidate)))
                and getattr(self, "_model", None) is not None
                and getattr(self, "active_backend", None) == "sentence-transformers"
                and str(getattr(self, "active_device", "")).lower() == "cpu"):
            def compute_cpu():
                with self._encoder_lock:
                    if (self._model is None or self.active_backend != "sentence-transformers"
                            or str(self.active_device).lower() != "cpu"):
                        return None
                    return self._encode_uncached(texts, query=query, priority=priority)

            # Do not expose the CPU preflight sentinel to a normal GPU flight.
            result, _coalesced = run_flight(
                "cpu-fallback:" + self._encode_request_key(texts, query),
                compute_cpu,
            )
            if result is not None:
                output = dict(result)
                if isinstance(output.get("embeddings"), list):
                    output["embeddings"] = [list(v) if isinstance(v, (list, tuple)) else v for v in output["embeddings"]]
                return output
        if cpu_preflight_only:
            return None
        reservation = self._claim_embedding_gpu() if texts and (cuda_candidate or active_gpu_route or planned_gpu_route) else None
        if reservation is False:
            candidates = get_candidate_specs()
            openvino_cfg = self.config.get("openvino") if isinstance(self.config, dict) else None
            cpu_fallback_enabled = not pinned and (
                (self.backend == "auto" and str(self.device).strip().lower() == "auto")
                or (self.backend == "openvino" and (
                    not isinstance(openvino_cfg, dict) or openvino_cfg.get("cpu_fallback", True)
                ))
            )
            cpu_fallback_index = (
                next((index for index, candidate in enumerate(candidates)
                      if not _uses_gpu_route(*candidate)), None)
                if cpu_fallback_enabled
                else None
            )
            if cpu_fallback_index is not None:
                def compute_cpu_fallback():
                    with self._encoder_lock, self._load_lock:
                        if (self._model is None
                                or _uses_gpu_route(self.active_backend, self.active_device)):
                            if not self._load_candidate(cpu_fallback_index):
                                return None
                        if (self._model is None
                                or _uses_gpu_route(self.active_backend, self.active_device)):
                            return None
                        return self._encode_uncached(texts, query=query, priority=priority)

                cpu_result, _coalesced = run_flight(
                    "cpu-fallback:" + self._encode_request_key(texts, query),
                    compute_cpu_fallback,
                )
                if isinstance(cpu_result, dict):
                    output = dict(cpu_result)
                    if isinstance(output.get("embeddings"), list):
                        output["embeddings"] = [
                            list(vector) if isinstance(vector, (list, tuple)) else vector
                            for vector in output["embeddings"]
                        ]
                    output.setdefault("embedding_backend", self.active_backend)
                    output.setdefault("embedding_device", self.active_device)
                    output.setdefault("fallback_reason", "GPU admission unavailable; used CPU fallback")
                    admission_reason = getattr(self._execution_local, "gpu_admission_reason", None)
                    if admission_reason:
                        output.setdefault("gpu_admission_reason", admission_reason)
                    return output
            return {
                "success": False,
                "error_code": "gpu_reserved",
                "error": "GPU admission is unavailable",
                "gpu_admission_reason": getattr(self._execution_local, "gpu_admission_reason", None)
                    or "reservation_denied",
                "operation_not_started": True,
                "request_not_sent": True,
                "retryable": True,
            }
        digest = reservation[0] if isinstance(reservation, tuple) else None
        self._execution_local.gpu_fence_digest = digest
        terminal_response = False
        physical_callback_started = False
        physical_model = None

        def compute_owned_embedding() -> dict[str, Any] | None:
            nonlocal physical_callback_started, physical_model
            physical_callback_started = True
            physical_model = getattr(self, "_model", None)
            return self._encode_uncached(texts, query=query, priority=priority)

        try:
            store = getattr(self, "_gpu_reservation_store", None)
            from .gpu_sharing import capacity_guard
            keepalive = (
                capacity_guard(store, reservation[0], reservation[1])
                if isinstance(reservation, tuple) and store is not None
                else nullcontext(None)
            )
            with keepalive as lease_lost:
                if lease_lost is not None and lease_lost.is_set():
                    output = {
                        "success": False,
                        "error_code": "gpu_reservation_lost",
                        "error": "GPU reservation was lost before inference started",
                        "operation_not_started": True,
                        "retryable": True,
                    }
                else:
                    request_key = self._encode_request_key(texts, query)
                    result, _coalesced = run_flight(
                        request_key,
                        compute_owned_embedding,
                    )
                    output = dict(result)
                    if isinstance(output.get("embeddings"), list):
                        output["embeddings"] = [list(vector) if isinstance(vector, (list, tuple)) else vector for vector in output["embeddings"]]
                    output.setdefault("embedding_backend", self.active_backend)
                    output.setdefault("embedding_device", self.active_device)
                    fallback_reason = getattr(self, "_fallback_reason", None)
                    if fallback_reason:
                        output.setdefault("fallback_reason", fallback_reason)
                if (lease_lost is not None and lease_lost.is_set()
                        and output.get("operation_not_started") is not True):
                    output.update({
                        "success": False,
                        "error_code": "gpu_reservation_lost",
                        "error": "GPU reservation was lost during inference; embeddings were discarded",
                        "retryable": False,
                        "outcome_unknown": True,
                    })
                    output.pop("embeddings", None)
                terminal_response = (
                    auxiliary_result_is_terminal(output) and not self._execution_local.ollama_gpu_fenced
                )
            return output
        except (AuxiliaryAdmissionError, BudgetExceededError) as error:
            output = error.result()
            terminal_response = (
                auxiliary_result_is_terminal(output) and not self._execution_local.ollama_gpu_fenced
            )
            return output
        finally:
            self._execution_local.gpu_fence_digest = None
            # A coalesced waiter owns its admission lease but never dispatches
            # this physical callback. Its timeout/uncertain shared result cannot
            # justify retaining an unused lease; the executing caller still
            # owns its separate physical fence until confirmed completion/drain.
            if isinstance(reservation, tuple) and (terminal_response or not physical_callback_started):
                self._release_embedding_gpu(reservation)
            elif isinstance(reservation, tuple):
                drained = (
                    self._execution_local.gpu_cleanup_event
                    if self._execution_local.gpu_cleanup_event_bound
                    else getattr(physical_model, "cleanup_event", None)
                    if physical_model is not None and self._model is physical_model
                    else None
                )
                self._retain_embedding_gpu_until_drained(reservation, drained)

    def _encode_uncached(self, texts: list[str], query: bool = False, priority: int = 3,
                         *, cache_only: bool = False) -> dict[str, Any] | None:
        if not texts:
            return {"success": True, "model": self.model_name, "backend": self.backend, "embeddings": []}
        from .nomic_candidate_execution import native_nomic_requested, native_nomic_candidate_required
        if native_nomic_requested(self.backend, self.model_name):
            return None if cache_only else native_nomic_candidate_required()

        ollama_digest = None
        if (
            self.backend == "ollama" or (self.backend == "auto" and "/" not in self.model_name)
        ):
            from .ollama import OllamaRuntime

            runtime = getattr(self, "_auxiliary_ollama_runtime", None)
            if runtime is None:
                runtime = self._auxiliary_ollama_runtime = OllamaRuntime(self.config)
            try:
                ollama_digest = runtime.model_digest(self._ollama_model_name, force_refresh=True)
            except Exception:
                ollama_digest = None
            normalized = ollama_digest.removeprefix("sha256:") if isinstance(ollama_digest, str) else ""
            if len(normalized) not in {40, 64} or any(c not in "0123456789abcdefABCDEF" for c in normalized):
                return {"success": False, "error_code": "auxiliary_identity_unavailable",
                        "error": "Ollama embedding model identity is unavailable"}
            # Bind cache lookup to the current artifact even when every item
            # is cached. Physical admission belongs to the actual inference.
            self._record_ollama_embedding_digest(ollama_digest)

        vectors: list[list[float] | None] = [None] * len(texts)
        missing_texts: list[str] = []
        missing_groups: list[list[int]] = []
        cached_items: list[tuple[int, str]] = []
        pending_by_key: dict[str, int] = {}
        cache_hits = 0
        cache_identity = self._active_cache_identity
        if cache_only and not (self.cache_enabled and self._identity_cacheable(cache_identity)):
            return None
        # Establish a verified identity before the first lookup. Previously this
        # was assigned only after computing a miss, making every fresh process
        # ignore its persistent cross-worktree embedding cache for its first batch.
        if cache_identity is None and self.cache_enabled and self.backend in {"sentence-transformers", "openvino"}:
            with self._encoder_lock:
                model_ready = self._ensure_model()
                if model_ready:
                    active = self.active_backend or "sentence-transformers"
                    device = self.active_device or self.device
                    self._active_cache_identity = f"{active}:{device}:{self._loaded_model_name}"
            if model_ready:
                cache_identity = self._active_cache_identity
        elif cache_identity is None and self.cache_enabled and (
            self.backend == "ollama" or (self.backend == "auto" and "/" not in self.model_name)
        ):
            self._active_cache_identity = f"ollama:{self._ollama_model_name}"
            cache_identity = self._active_cache_identity
        used_backend = cache_identity.split(":", 1)[0] if cache_identity else (self.active_backend or self.backend)
        backend_fallback = False
        cache_identity_usable = self.cache_enabled and self._identity_cacheable(cache_identity)
        # Local loaded models use a random per-load epoch in the cache key when
        # unpinned. That key is safe to reuse within this model instance only.
        # Mutable remote tags still require verified artifact provenance.
        cache_read_usable = bool(cache_identity_usable and cache_identity and (
            self._embedding_cache_provenance(cache_identity)[1] is None
            or cache_identity.startswith(("sentence-transformers:", "openvino:"))
        ))
        if cache_only and not cache_read_usable:
            return None
        cache_generation = self._embedding_load_generation(cache_identity) if cache_identity_usable else None

        batch_keys: list[str] = []
        read_space: tuple[str, int | None] | None = None

        def ordinary_read_scope() -> bool:
            # Qualified and pinned calls keep their existing per-item keys;
            # only the ordinary empty qualification namespace is frozen here.
            qualification = getattr(self._execution_local, "qualification_id", "")
            return (
                type(qualification) is str and qualification == ""
                and not getattr(self._execution_local, "qualified_pin_digest", None)
                and getattr(self, "_snapshot_pin", None) is None
            )

        def read_space_current() -> bool:
            if read_space is None:
                return True
            return (
                ordinary_read_scope()
                and self._embedding_load_generation(cache_identity) == cache_generation
                and self._embedding_cache_space(cache_identity) == read_space
                and self._embedding_load_generation(cache_identity) == cache_generation
                and ordinary_read_scope()
            )

        def changed_read_space() -> dict[str, Any]:
            return {"success": False, "error_code": "embedding_model_changed",
                    "error": "embedding model changed during cache lookup", "retryable": True}

        if cache_identity_usable:
            # One request-local space and dimension receipt is enough for all
            # read keys when the dimension is known. Recheck the full space and
            # load generation around lookup and before publishing its vectors.
            # Do not freeze any metadata across requests or change write keys.
            if cache_read_usable and len(texts) > 1 and ordinary_read_scope():
                observed_space = self._embedding_cache_space(cache_identity)
                if observed_space[1] is not None:
                    read_space = observed_space
            read_keys: dict[int, tuple[str, str]] = {}
            for text in texts:
                clean_text = str(text).replace("\r\n", "\n")
                if read_space is None:
                    batch_keys.append(self._embedding_cache_key(cache_identity, query, clean_text))
                elif type(text) is str:
                    # Equal normalized text in this verified read space has
                    # the same exact key. Retain the original string reference,
                    # not a second potentially large normalized copy. A hash
                    # collision cannot authorize reuse without full equality.
                    text_hash = hash(clean_text)
                    previous = read_keys.get(text_hash)
                    if previous is not None and (
                        previous[0] == text or previous[0].replace("\r\n", "\n") == clean_text
                    ):
                        key = previous[1]
                    else:
                        key = self._embedding_key_for_space(read_space[0], query, clean_text, qualification="")
                        if previous is None:
                            read_keys[text_hash] = (text, key)
                    batch_keys.append(key)
                else:
                    batch_keys.append(self._embedding_key_for_space(read_space[0], query, clean_text, qualification=""))
            read_keys.clear()
            if not read_space_current():
                return changed_read_space()
            get_many = getattr(self.cache, "get_many", None)
            if not cache_read_usable:
                cached_map = {}
            elif callable(get_many):
                cached_map = get_many(batch_keys)
            else:
                cached_map = {k: v for k in batch_keys if (v := self.cache.get(k)) is not None}
            if not read_space_current():
                return changed_read_space()
        else:
            cached_map = {}

        for i, text in enumerate(texts):
            # Ordinary strings already have their exact normalized read key.
            # Do not rescan or copy CRLF text merely to select that key.
            if type(text) is str and cache_identity_usable and i < len(batch_keys):
                key = batch_keys[i]
            else:
                clean_text = str(text).replace("\r\n", "\n")
                key = batch_keys[i] if cache_identity_usable and i < len(batch_keys) else (self._embedding_cache_key(cache_identity, query, clean_text) if cache_identity_usable else "")
            if cache_identity_usable and key:
                cached = cached_map.get(key)
            else:
                cached = None
            # Runtime dimension is shared mutable state. Concurrent requests may
            # finish on different backends, so use dimensions learned for this
            # exact cache identity rather than a process-wide last result.
            expected_dimension = (read_space[1] if read_space is not None
                                  else self._dimension_for_identity(cache_identity)) if cached is not None else None
            cached_vector = self._valid_cached_vector(cached, cache_identity, expected_dimension) if cache_identity else None
            if cached_vector is not None:
                vectors[i] = cached_vector
                if self._active_embedding_dimension is None:
                    self._active_embedding_dimension = len(cached_vector)
                if not cache_only:
                    self._memory_hits += 1
                cached_items.append((i, text))
                cache_hits += 1
                continue
            # The same content is common across worktrees and generated/copied
            # files. Cache keys are content-addressed, so collapse duplicate misses
            # before invoking a model and fan one vector back out to every position.
            pending_key = key or stable_hash({"query": query, "text": text})
            group_index = pending_by_key.get(pending_key)
            if group_index is None:
                pending_by_key[pending_key] = len(missing_texts)
                missing_texts.append(text)
                missing_groups.append([i])
            else:
                missing_groups[group_index].append(i)

        batch_deduplicated = sum(len(group) - 1 for group in missing_groups)
        recomputed_cached = 0
        response_cache_identity = cache_identity
        result_cache_enabled = cache_identity_usable
        pending_cache_writes: dict[str, dict[str, Any]] = {}

        if missing_texts:
            if cache_only:
                return None
            computed_vectors: list[list[float]] | None = None

            # 1a. Explicit local loopback llama.cpp / GGUF embedding server path.
            if self.backend in {"llama_cpp", "gguf"}:
                all_llama_vectors: list[list[float]] = []
                failed = False
                for start in range(0, len(missing_texts), self.batch_size):
                    stop = min(len(missing_texts), start + self.batch_size)
                    res = self._encode_llama_cpp(missing_texts[start:stop], query=query)
                    if res is not None:
                        all_llama_vectors.extend(res)
                    else:
                        failed = True
                        break
                if not failed and len(all_llama_vectors) == len(missing_texts):
                    computed_vectors = all_llama_vectors
                    used_backend = "llama_cpp"
                else:
                    return {"success": False, "error": self._load_error or "llama_cpp embedding failed", "model": self.model_name}

            # Auto uses Ollama for tag-style names; Hugging Face IDs use the
            # local accelerator candidates directly instead of being fenced by
            # a predictable Ollama "model not found" response.
            if computed_vectors is None and getattr(self, "_snapshot_pin", None) is None and (
                self.backend == "ollama" or (self.backend == "auto" and "/" not in self.model_name)
            ):
                all_ollama_vectors: list[list[float]] = []
                failed = False
                for start in range(0, len(missing_texts), self.batch_size):
                    stop = min(len(missing_texts), start + self.batch_size)
                    batch = missing_texts[start:stop]
                    res = self._encode_ollama(batch, query=query)
                    if res is not None:
                        all_ollama_vectors.extend(res)
                    else:
                        failed = True
                        break
                if not failed and len(all_ollama_vectors) == len(missing_texts):
                    computed_vectors = all_ollama_vectors
                    used_backend = "ollama"

            # 2. Local SentenceTransformers/OpenVINO path. OpenVINO uses NPU ->
            # Intel GPU -> CPU device fallback; Ollama failure falls back to torch CPU.
            if computed_vectors is None:
                # If NPU inference succeeds for one batch but rejects a later shape,
                # _encode_st_batch advances to GPU/CPU. Restart the whole logical
                # request on that new device so one embedding set never mixes
                # accelerator precision while being cached under a single identity.
                max_restarts = max(1, len(self._candidate_specs()) + 1)
                for _restart in range(max_restarts):
                    all_st_vectors: list[list[float]] = []
                    failed = False
                    execution_identity: tuple[str, str, str, str | None, str | None] | None = None
                    switched = False
                    for start in range(0, len(missing_texts), self.batch_size):
                        stop = min(len(missing_texts), start + self.batch_size)
                        batch_texts = missing_texts[start:stop]
                        encoded, active = self._encode_st_batch(batch_texts, query=query, priority=priority)
                        if encoded is None:
                            failed = True
                            break
                        snapshot = getattr(self._execution_local, "snapshot", None)
                        if isinstance(snapshot, dict):
                            current_identity = (
                                str(snapshot["backend"]),
                                str(snapshot["device"]),
                                str(snapshot["model"]),
                                snapshot.get("revision"),
                                snapshot.get("load_generation"),
                            )
                        else:
                            current_identity = (
                                active,
                                str(self.active_device or self.device),
                                self._loaded_model_name,
                                getattr(self, "_loaded_model_revision", None),
                                self._embedding_load_generation(f"{active}:{self.active_device or self.device}:{self._loaded_model_name}"),
                            )
                        if execution_identity is None:
                            execution_identity = current_identity
                        elif current_identity != execution_identity:
                            switched = True
                            break
                        all_st_vectors.extend(encoded)
                        used_backend = current_identity[0]
                    if switched:
                        continue
                    if failed or len(all_st_vectors) != len(missing_texts):
                        return {"success": False, "error": self._load_error or "embedding model disabled", "model": self.model_name}
                    computed_vectors = all_st_vectors
                    backend_fallback = self.backend in ("auto", "ollama")
                    break
                if computed_vectors is None:
                    return {"success": False, "error": self._load_error or "embedding accelerator repeatedly changed", "model": self.model_name}

            # 3. Store in vectors and persist to cache
            execution_snapshot = getattr(self._execution_local, "snapshot", None)
            model_identity = self._ollama_model_name if used_backend == "ollama" else self._loaded_model_name
            if used_backend == "ollama":
                result_cache_identity = f"ollama:{model_identity}"
                result_device = "ollama"
            else:
                if isinstance(execution_snapshot, dict) and execution_snapshot.get("backend") == used_backend:
                    result_cache_identity = str(execution_snapshot["identity"])
                    model_identity = str(execution_snapshot["model"])
                    result_device = str(execution_snapshot["device"])
                else:
                    result_device = str(self.active_device or self.device)
                    result_cache_identity = f"{used_backend}:{result_device}:{model_identity}"
            result_cache_enabled = self.cache_enabled and self._identity_cacheable(result_cache_identity)
            if len(computed_vectors) != len(missing_texts) or any(
                not isinstance(vector, list) for vector in computed_vectors
            ):
                return {"success": False, "error": "embedding backend returned incomplete vectors", "model": self.model_name}
            dimensions = {len(vector) for vector in computed_vectors}
            if len(dimensions) != 1 or 0 in dimensions:
                return {"success": False, "error": "embedding backend returned inconsistent vector dimensions", "model": self.model_name}
            try:
                computed_vectors = [[float(value) for value in vector] for vector in computed_vectors]
            except (OverflowError, TypeError, ValueError):
                return {"success": False, "error": "embedding backend returned an invalid vector", "model": self.model_name}
            if any(
                not vector
                or not all(math.isfinite(value) for value in vector)
                or not any(value != 0.0 for value in vector)
                for vector in computed_vectors
            ):
                return {"success": False, "error": "embedding backend returned an invalid vector", "model": self.model_name}
            result_dimension = dimensions.pop()
            configured = self._configured_embedding_dimension()
            if (
                configured is not None
                and result_dimension > configured
                and is_nomic_v2_moe_model(self.model_name)
            ):
                try:
                    computed_vectors = [
                        truncate_and_normalize_vector(vector, configured)
                        for vector in computed_vectors
                    ]
                    result_dimension = configured
                except ValueError as exc:
                    return {
                        "success": False,
                        "error_code": "embedding_dimension_mismatch",
                        "error": str(exc),
                        "expected_dimension": configured,
                        "actual_dimension": result_dimension,
                        "model": self.model_name,
                    }
            if configured is not None and result_dimension != configured:
                return {"success": False, "error_code": "embedding_dimension_mismatch",
                        "error": "embedding backend disagrees with configured dimension",
                        "expected_dimension": configured, "actual_dimension": result_dimension,
                        "model": self.model_name}

            if cached_items and self._embedding_load_generation(cache_identity) != cache_generation:
                return {"success": False, "error_code": "embedding_model_changed",
                        "error": "embedding model changed during cache lookup", "retryable": True}
            with self._encoder_lock:
                if (isinstance(execution_snapshot, dict)
                        and execution_snapshot.get("identity") == result_cache_identity
                        and execution_snapshot.get("load_generation") != self._embedding_load_generation(result_cache_identity)):
                    return {"success": False, "error_code": "embedding_model_changed",
                            "error": "embedding model changed during inference", "retryable": True}
                self._active_cache_identity = result_cache_identity
                self._active_embedding_dimension = result_dimension
                self._remember_dimension(result_cache_identity, result_dimension, persist=result_cache_enabled)

            if result_cache_identity != cache_identity and cached_items:
                cached_groups: dict[str, list[int]] = {}
                for index, text in cached_items:
                    clean_text = str(text).replace("\r\n", "\n")
                    cached_groups.setdefault(clean_text, []).append(index)
                cached_texts = list(cached_groups)
                cached_vectors: list[list[float]] = []
                for start in range(0, len(cached_texts), self.batch_size):
                    batch = cached_texts[start:start + self.batch_size]
                    encoded, active = self._encode_st_batch(batch, query=query, priority=priority)
                    snapshot = getattr(self._execution_local, "snapshot", None)
                    active_identity = (
                        str(snapshot["identity"])
                        if isinstance(snapshot, dict)
                        else f"{active}:{self.active_device or self.device}:{self._loaded_model_name}"
                    )
                    if (encoded is None or len(encoded) != len(batch) or active_identity != result_cache_identity
                            or (isinstance(execution_snapshot, dict) and isinstance(snapshot, dict)
                                and snapshot.get("load_generation") != execution_snapshot.get("load_generation"))):
                        return {"success": False, "error": "embedding backend changed while reconciling cached vectors", "model": self.model_name}
                    for vector in encoded:
                        try:
                            clean_vector = [float(value) for value in vector]
                        except (OverflowError, TypeError, ValueError):
                            return {"success": False, "error": "embedding backend returned an invalid cached replacement", "model": self.model_name}
                        if (
                            len(clean_vector) != result_dimension
                            or not clean_vector
                            or not all(math.isfinite(value) for value in clean_vector)
                            or not any(value != 0.0 for value in clean_vector)
                        ):
                            return {"success": False, "error": "embedding backend returned an invalid cached replacement", "model": self.model_name}
                        cached_vectors.append(clean_vector)
                for text, vector in zip(cached_texts, cached_vectors):
                    for index in cached_groups[text]:
                        vectors[index] = vector
                    if result_cache_enabled:
                        key = self._embedding_cache_key(result_cache_identity, query, text)
                        pending_cache_writes[key] = {
                            "identity": result_cache_identity,
                            "dimension": result_dimension,
                            "vector": vector,
                        }
                recomputed_cached = len(cached_texts)
                batch_deduplicated += sum(len(indices) - 1 for indices in cached_groups.values())
                cache_hits = 0
            response_cache_identity = result_cache_identity

            for indices, text, vector in zip(missing_groups, missing_texts, computed_vectors):
                for idx in indices:
                    vectors[idx] = vector
                if result_cache_enabled:
                    clean_text = str(text).replace("\r\n", "\n")
                    key = self._embedding_cache_key(result_cache_identity, query, clean_text)
                    pending_cache_writes[key] = {
                        "identity": result_cache_identity,
                        "dimension": result_dimension,
                        "vector": vector,
                    }
                self._computed += 1
            self._computed += recomputed_cached
            self._batch_deduplicated += batch_deduplicated

        if any(vector is None for vector in vectors):
            return {"success": False, "error": "embedding backend returned incomplete vectors", "model": self.model_name}
        vector_dimensions = {len(vector) for vector in vectors if vector is not None}
        if len(vector_dimensions) != 1:
            return {"success": False, "error": "embedding backend returned inconsistent vector dimensions", "model": self.model_name}
        result_dimension = vector_dimensions.pop()
        execution_snapshot = getattr(self._execution_local, "snapshot", None)
        expected_generation = (
            execution_snapshot.get("load_generation")
            if isinstance(execution_snapshot, dict) and execution_snapshot.get("identity") == response_cache_identity
            else cache_generation if cached_items and cache_identity == response_cache_identity else None
        )
        if expected_generation is not None and self._embedding_load_generation(response_cache_identity) != expected_generation:
            return {"success": False, "error_code": "embedding_model_changed",
                    "error": "embedding model changed before cache publication", "retryable": True}
        if ollama_digest is not None and missing_texts:
            try:
                current_digest = runtime.model_digest(self._ollama_model_name, force_refresh=True)
            except Exception:
                current_digest = None
            if current_digest != ollama_digest:
                return {"success": False, "error_code": "embedding_model_changed",
                        "error": "Ollama embedding identity changed during inference", "retryable": True}
        result_space_id = self.embedding_space_id(response_cache_identity, dimension=result_dimension)
        if expected_generation is not None and self._embedding_load_generation(response_cache_identity) != expected_generation:
            return {"success": False, "error_code": "embedding_model_changed",
                    "error": "embedding model changed while resolving output identity", "retryable": True}
        if cached_items and cache_identity == response_cache_identity and not read_space_current():
            return changed_read_space()
        if pending_cache_writes:
            batch_writer = getattr(self.cache, "set_many", None)
            if not callable(batch_writer):
                return {
                    "success": False,
                    "error": "embedding cache does not support batch writes",
                    "model": self.model_name,
                }
            batch_writer(pending_cache_writes)
        if expected_generation is not None and self._embedding_load_generation(response_cache_identity) != expected_generation:
            return {"success": False, "error_code": "embedding_model_changed",
                    "error": "embedding model changed during cache publication", "retryable": True}
        candidate_index: int | None = None
        cached_route_device: str | None = None
        if response_cache_identity:
            with self._encoder_lock:
                if expected_generation is not None and self._embedding_load_generation(response_cache_identity) != expected_generation:
                    return {"success": False, "error_code": "embedding_model_changed",
                            "error": "embedding model changed before dimension update", "retryable": True}
                self._remember_dimension(
                    response_cache_identity,
                    result_dimension,
                    persist=self.cache_enabled and self._identity_cacheable(response_cache_identity),
                    persist_if_new=True,
                )
                if (isinstance(execution_snapshot, dict)
                        and execution_snapshot.get("identity") == response_cache_identity):
                    selected = execution_snapshot.get("candidate_index")
                    if type(selected) is int and selected >= 0:
                        candidate_index = selected
                elif not missing_texts:
                    # All-hit path has no physical execution receipt. Use only a
                    # candidate still bound to the exact cache identity/generation.
                    cached_device = str(self.active_device or self.device)
                    if (response_cache_identity == self._active_cache_identity
                            == f"{used_backend}:{cached_device}:{self._loaded_model_name}"):
                        candidate_index = self._selected_st_candidate_index(
                            used_backend, cached_device, response_cache_identity, expected_generation,
                        )
                        if candidate_index is not None:
                            cached_route_device = cached_device

        if cached_items and self._embedding_load_generation(cache_identity) != cache_generation:
            return {"success": False, "error_code": "embedding_model_changed",
                    "error": "embedding model changed during cache lookup", "retryable": True}
        provenance = self._model_provenance(response_cache_identity)
        if used_backend == "ollama":
            model_digest = provenance.get("digest")
            model_revision = provenance.get("revision")
            result_device = "ollama"
        else:
            model_digest = (
                execution_snapshot.get("digest")
                if isinstance(execution_snapshot, dict)
                and execution_snapshot.get("identity") == response_cache_identity
                else provenance.get("digest")
            )
            model_revision = (
                execution_snapshot.get("revision")
                if isinstance(execution_snapshot, dict)
                and execution_snapshot.get("identity") == response_cache_identity
                else provenance.get("revision")
            )
            result_device = (
                str(execution_snapshot["device"])
                if isinstance(execution_snapshot, dict)
                and execution_snapshot.get("identity") == response_cache_identity
                else cached_route_device or str(self.active_device or self.device)
            )
        if self.backend == "ollama":
            backend_fallback = used_backend != "ollama"
        elif self.backend == "auto":
            if candidate_index is None:
                backend_fallback = str(result_device).lower() == "cpu"
            else:
                # A tag-style auto model falls back from Ollama even if the
                # local candidate itself is first in its own candidate list.
                backend_fallback = candidate_index > 0 or (ollama_digest is not None and used_backend != "ollama")
        elif self.backend == "openvino" and candidate_index is not None:
            requested = str(self.device).strip().upper()
            actual = str(result_device).strip().upper()
            device_matches = (requested in {"AUTO", "OPENVINO"} or requested == actual
                              or ("." not in requested and actual.split(".", 1)[0] == requested))
            backend_fallback = used_backend != "openvino" or not device_matches or candidate_index > 0
        else:
            backend_fallback = (
                used_backend != self.backend
                or str(result_device).lower() != str(self.device).lower()
            )
        result = {
            "success": True,
            "model": self.model_name,
            "backend": used_backend,
            "device": result_device,
            "embedding_space_id": result_space_id,
            "embedding_dimension": result_dimension,
            "normalized": self._embedding_normalized(response_cache_identity),
            "model_digest": model_digest,
            "model_revision": model_revision,
            **({"embedding_precision_contract": precision} if (precision := self._embedding_precision_protocol(response_cache_identity)) else {}),
            "degraded": backend_fallback,
            "fallback": used_backend if backend_fallback else None,
            "embeddings": vectors,
            "cache_hits": cache_hits,
            "computed": len(missing_texts) + recomputed_cached,
            "unique_computed": len(missing_texts) + recomputed_cached,
            "batch_deduplicated": batch_deduplicated,
        }
        if cached_items and cache_identity == response_cache_identity and not read_space_current():
            return changed_read_space()
        return result

    def status(self) -> dict[str, Any]:
        def nomic_ownership_state() -> str | None:
            # These process-local flags describe registration and uncertain
            # cleanup, not verified model residency. Read without waiting on
            # the encoder lock held for the whole native session.
            registered = (getattr(self, "_nomic_candidate_active", False) is True
                          or getattr(self, "_nomic_candidate_owner", None) is not None)
            if getattr(self, "_nomic_candidate_hold", False) is True:
                return "nomic_owner_cleanup_unconfirmed"
            return "nomic_owned_session_registered" if registered else None

        before = nomic_ownership_state()
        result = {
            "enabled": self.enabled,
            "model": self.model_name,
            "backend": self.backend,
            "active_backend": self.active_backend,
            "device": self.device,
            "active_device": self.active_device,
            "loaded": self._model is not None or self.backend == "ollama",
            "load_error": self._load_error,
            "fallback_reason": self._fallback_reason,
            "cache_enabled": self.cache_enabled,
            "cache": self.cache.stats(),
            "cache_hits_runtime": self._memory_hits,
            "computed_runtime": self._computed,
            "batch_deduplicated_runtime": self._batch_deduplicated,
            "batch_size": self.batch_size,
            "max_seq_length": self.max_seq_length,
            "effective_max_seq_length": getattr(self._model, "max_seq_length", None),
            "npu_static_sequence_length": shape.compiled_width if (shape := model_static_shape(self._model)) is not None else None,
            "npu_static_compile_pending": shape.compiled_width is None if shape is not None else None,
            "priority_gate": self._cpu_gate.status(),
        }
        after = nomic_ownership_state()
        reason = ("nomic_owner_cleanup_unconfirmed"
                  if "nomic_owner_cleanup_unconfirmed" in (before, after) else before or after)
        if reason is not None:
            result.update(loaded=None, active_backend=None, active_device=None,
                          status_available=False, reason=reason)
            if reason == "nomic_owner_cleanup_unconfirmed":
                result["outcome_unknown"] = True
        return result
