"""Dedicated, opt-in Nomic direct llama.cpp owner.

Uses the existing managed process and artifact primitives, never a foreground
router or preprocessing instance. The caller must hold the existing exclusive
embedding GPU reservation/keepalive for the whole session, including teardown.
No configuration, index, runtime installation or fallback occurs here.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import base64
import binascii
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import struct
import subprocess
import socket
import threading
import time
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request

from .external_gpu_reservation import ExternalGpuReservationStore
from .llama_cpp import _cancel_response_on_stop, _open_interruptible_response, _read_response_body
from .llama_cpp_runtime import CUDA_WINDOWS_X64, LlamaCppManagedRuntime
from .model_file_identity import model_file_stat_identity
from .nomic_contract import NOMIC_V2_MOE_BASE_DIMENSION, NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM, nomic_input_protocol_id, truncate_and_normalize_vector
from .nomic_managed_preset import (
    NOMIC_Q5_FILENAME, NOMIC_Q5_SHA256, NOMIC_HTTP_BATCH_SIZE, NOMIC_CPU_HTTP_BATCH_SIZE,
    managed_nomic_preset, nomic_embedding_payload, nomic_token_count,
    nomic_tokenize_payload, validate_managed_nomic_space,
)
from .process_utils import (
    _release_process_job, find_listening_pid, hidden_run_kwargs, popen_managed,
    process_identity, terminate_job_object, wait_job_object_empty,
)

# Exact already tested Windows CUDA release. Other profile/engine identities
# require separate native qualification, not an automatic CPU/SYCL fallback.
NOMIC_CUDA_ENGINE_SHA256 = "1a67aa96bbe7d7bf1f3803f8bf754089b3a5bce6d4fa32f297febc4795e31eeb"
NOMIC_CUDA_BUILD = "30b3543c"
_GIB = 1024**3


NOMIC_OWNED_EXECUTION_PROTOCOL = "llama-cpp-managed-nomic-q5-direct-v1"


@dataclass(frozen=True, slots=True)
class NomicShadowTerminalReceipt:
    """Owner-issued control-plane receipt for one candidate shadow session.

    This proves owner cleanup only. It is not retrieval qualification or a
    production authorization receipt.
    """

    schema: str
    session_id: str
    startup_receipt_sha256: str
    runtime_fingerprint: str
    model_digest: str
    device: str
    native_process_identity: tuple[int, int]
    terminal_ns: int
    cleanup_confirmed: bool


def _receipt_sha256(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                     allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _shadow_startup_sha(receipt: dict[str, Any]) -> str:
    try:
        return _receipt_sha256(receipt)
    except (TypeError, ValueError, RecursionError, OverflowError) as exc:
        raise NomicOwnerError("Nomic shadow startup identity invalid") from exc


def _finite_number(value: Any) -> bool:
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


class NomicOwnerError(RuntimeError):
    """No unverified vector may leave the owner."""

    _FAILURE_CODES = frozenset({
        "gpu_identity_unavailable", "capacity_or_host_memory_unavailable",
        "prelaunch_sample_unavailable", "prelaunch_sample_inconsistent",
        "runtime_not_provisioned", "engine_identity_mismatch", "model_identity_mismatch",
        "admitted_session_unavailable", "launch_sample_missing",
    })

    def __init__(self, message: str, *, failure_code: str | None = None) -> None:
        self.failure_code = failure_code if type(failure_code) is str and failure_code in self._FAILURE_CODES else None
        super().__init__(message)


def _decode_nomic_base64_vector(value: Any) -> list[float]:
    """Strict canonical standard Base64 of 768 little-endian float32."""
    size = 4 * NOMIC_V2_MOE_BASE_DIMENSION
    if type(value) is not str or len(value) != 4 * ((size + 2) // 3):
        raise NomicOwnerError("Invalid Nomic Base64 vector")
    try:
        raw = base64.b64decode(value, validate=True)
        if len(raw) != size or base64.b64encode(raw).decode("ascii") != value:
            raise ValueError("wire format")
        values = list(struct.unpack(f"<{NOMIC_V2_MOE_BASE_DIMENSION}f", raw))
    except (ValueError, UnicodeError, binascii.Error, struct.error):
        raise NomicOwnerError("Invalid Nomic Base64 vector") from None
    if not all(_finite_number(v) for v in values):
        raise NomicOwnerError("Invalid Nomic Base64 vector")
    return values


def _ordinary(path: Path, *, directory: bool = False) -> os.stat_result:
    info = path.lstat()
    if (getattr(info, "st_file_attributes", 0) & 0x400 or path.is_symlink()
            or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))):
        raise NomicOwnerError("Nomic state or artifact is not an ordinary local path")
    return info


@dataclass(frozen=True)
class NomicExclusiveLease:
    store: ExternalGpuReservationStore
    token: str
    generation: str
    owner: str
    lost: threading.Event

    def current(self) -> bool:
        """Observe the actual exclusive store, never a caller's ready boolean."""
        try:
            if (self.lost.is_set() or not re.fullmatch(r"[0-9a-f]{64}", self.token)
                    or not re.fullmatch(r"[0-9a-f]{32}", self.generation)
                    or not re.fullmatch(r"embedding:" + str(os.getpid()) + r":[1-9][0-9]*", self.owner)):
                return False
            record = self.store.read()
            return (isinstance(record, dict) and record.get("token_digest") == self.token
                    and record.get("generation") == self.generation
                    and record.get("owner") == self.owner and record.get("state") == "active"
                    and type(record.get("expires_at")) in (int, float)
                    and math.isfinite(record["expires_at"]) and record["expires_at"] > time.time()
                    and not self.lost.is_set())
        except (OSError, ValueError, TypeError, RuntimeError, OverflowError):
            return False


@dataclass(frozen=True, slots=True)
class NomicCpuCapacityLease:
    """Scheduler-owned CPU capacity, released only after owner cleanup proof."""
    scheduler: Any
    lease_id: str
    owner: str
    required_memory_bytes: int
    cpu_threads: int
    generation: str
    lost: threading.Event

    @classmethod
    def acquire(cls, scheduler: Any, *, owner: str, required_memory_bytes: int,
                cpu_threads: int, allow_during_foreground: bool = True) -> "NomicCpuCapacityLease | None":
        acquire = getattr(scheduler, "acquire_background_cpu", None)
        if not callable(acquire):
            return None
        try:
            row = acquire(owner, required_memory_bytes, cpu_threads=cpu_threads,
                          allow_during_foreground=allow_during_foreground)
        except Exception:
            return None
        if (type(row) is not dict or row.get("state") != "accepted"
                or type(row.get("lease_id")) is not str
                or re.fullmatch(r"[a-f0-9]{32}", row["lease_id"]) is None):
            return None
        lease_id = row["lease_id"]
        current = getattr(scheduler, "background_cpu_lease_current", None)
        if not callable(current) or current(lease_id, owner, required_memory_bytes, cpu_threads) is not True:
            release = getattr(scheduler, "release_background_cpu", None)
            if callable(release):
                release(lease_id, owner)
            return None
        return cls(scheduler, lease_id, owner, required_memory_bytes, cpu_threads,
                   lease_id, threading.Event())

    def current(self) -> bool:
        current = getattr(self.scheduler, "background_cpu_lease_current", None)
        try:
            return (not self.lost.is_set() and callable(current)
                    and current(self.lease_id, self.owner, self.required_memory_bytes,
                                self.cpu_threads) is True)
        except Exception:
            return False

    def release(self, *, cleanup_confirmed: bool) -> bool:
        if cleanup_confirmed is not True or not self.current():
            return False
        release = getattr(self.scheduler, "release_background_cpu", None)
        try:
            released = callable(release) and release(self.lease_id, self.owner) is True
        except Exception:
            released = False
        if released:
            self.lost.set()
        return released


def observe_nomic_cpu_runtime(config: dict[str, Any]) -> dict[str, Any] | None:
    """Verify installed CPU runtime manifest and every listed file at use time."""
    try:
        from .nomic_retrieval_config import _digest, nomic_cpu_runtime_fingerprint
        server = config.get("server")
        section = config.get("nomic_cpu_retrieval")
        if (type(server) is not dict or type(server.get("state_dir")) is not str
                or type(section) is not dict or type(section.get("runtime_fingerprint")) is not str):
            return None
        from .model_capability_matrix import host_fingerprint
        current_host = host_fingerprint(config.get("_hardware", {}))
        if not current_host:
            return None
        root = Path(server["state_dir"]) / "runtime" / "llama.cpp-nomic-cpu"
        manifest_path = root / "runtime-manifest.json"
        _ordinary(root, directory=True)
        _ordinary(manifest_path)
        if manifest_path.stat().st_size > 256 * 1024:
            return None
        raw_bytes = manifest_path.read_bytes()
        manifest = json.loads(raw_bytes)
        expected = {"schema", "backend", "device", "build", "engine", "engine_sha256", "modules"}
        if (type(manifest) is not dict or set(manifest) != expected or manifest["schema"] != 1
                or manifest["backend"] != "llama_cpp" or manifest["device"] != "cpu"
                or type(manifest["build"]) is not str or re.fullmatch(r"[a-f0-9]{8,40}", manifest["build"]) is None
                or type(manifest["engine"]) is not str or Path(manifest["engine"]).name != manifest["engine"]
                or manifest["engine"] != "llama-server.exe"
                or type(manifest["engine_sha256"]) is not str
                or re.fullmatch(r"[a-f0-9]{64}", manifest["engine_sha256"]) is None
                or type(manifest["modules"]) is not list or not 1 <= len(manifest["modules"]) <= 128):
            return None
        rows, file_stats, previous = [], {}, ""
        for item in manifest["modules"]:
            if (type(item) is not dict or set(item) != {"filename", "sha256"}
                    or type(item["filename"]) is not str
                    or re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", item["filename"]) is None
                    or item["filename"].casefold() <= previous
                    or type(item["sha256"]) is not str
                    or re.fullmatch(r"[a-f0-9]{64}", item["sha256"]) is None):
                return None
            previous = item["filename"].casefold()
            path = root / item["filename"]
            _ordinary(path)
            file_stats[item["filename"]] = model_file_stat_identity(path)
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            if digest.hexdigest() != item["sha256"]:
                return None
            rows.append({"filename": item["filename"], "sha256": item["sha256"]})
        engine = next((row for row in rows if row["filename"] == manifest["engine"]), None)
        if engine is None or engine["sha256"] != manifest["engine_sha256"]:
            return None
        closure = _digest(rows)
        manifest_sha = hashlib.sha256(raw_bytes).hexdigest()
        from .nomic_candidate_measurements import (NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
                                                   observe_nomic_cpu_capabilities)
        # Portable profile identity is the pinned roster; raw manifest bytes stay
        # bound separately in runtime_fingerprint and the owner runtime receipt.
        cpu_capabilities, cpu_capabilities_sha256 = observe_nomic_cpu_capabilities(
            runtime_manifest_sha256=NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA)
        if cpu_capabilities_sha256 != section.get("cpu_capabilities_sha256"):
            return None
        fingerprint = nomic_cpu_runtime_fingerprint(manifest["engine_sha256"], manifest["build"],
                                                    closure, manifest_sha)
        if fingerprint != section["runtime_fingerprint"]:
            return None
        return {"root": root, "engine_path": root / manifest["engine"],
                "engine_sha256": manifest["engine_sha256"], "build": manifest["build"],
                "loaded_modules": rows, "runtime_closure_sha256": closure,
                "runtime_manifest_sha256": manifest_sha,
                "runtime_roster_sha256": cpu_capabilities["runtime_manifest_sha256"],
                "runtime_fingerprint": fingerprint,
                "host_fingerprint": current_host, "cpu_capabilities": cpu_capabilities,
                "cpu_capabilities_sha256": cpu_capabilities_sha256,
                "manifest_stat": model_file_stat_identity(manifest_path), "file_stats": file_stats}
    except (AttributeError, KeyError, OSError, TypeError, ValueError, RuntimeError, OverflowError):
        return None


def nomic_cpu_runtime_files_current(observation: dict[str, Any]) -> bool:
    """Cheap per-request stat fence after one complete CPU manifest hash pass."""
    try:
        root, expected = observation["root"], observation["file_stats"]
        manifest_path = root / "runtime-manifest.json"
        _ordinary(manifest_path)
        if model_file_stat_identity(manifest_path) != observation["manifest_stat"]:
            return False
        return (type(expected) is dict and bool(expected)
                and all(_ordinary(root / name) is not None
                        and model_file_stat_identity(root / name) == identity
                        for name, identity in expected.items()))
    except (AttributeError, KeyError, OSError, TypeError, ValueError, RuntimeError):
        return False


class NomicManagedOwner(LlamaCppManagedRuntime):
    """One dedicated CPU or CUDA listener with a separate native state namespace.

    Instantiate only for an explicitly prepared dedicated configuration. This
    is not a public provider registration or a route qualification. The owner
    does not acquire or release a caller's external GPU reservation.
    """

    def __init__(self, config: dict[str, Any], lease: NomicExclusiveLease | NomicCpuCapacityLease):
        self._supports_dedicated_cpu = isinstance(lease, NomicCpuCapacityLease)
        super().__init__(config)
        settings = self.llama_config
        rows = settings.get("models")
        logical = config.get("models", {}).get("embedding")
        entry = rows.get(logical) if isinstance(rows, dict) else None
        self.preset = managed_nomic_preset(logical, entry, settings)
        self.cpu_selected = self._supports_dedicated_cpu
        if self.preset is None or (self.cpu_selected and self.cuda_selected) or (not self.cpu_selected and not self.cuda_selected) or any(
                role is not None for role in (self._preprocessing_igpu, self._preprocessing_cuda, self._preprocessing_cpu)):
            raise NomicOwnerError("Nomic dedicated backend route unavailable")
        validate_managed_nomic_space(config, self.preset, cpu_owner=self.cpu_selected)
        if getattr(self, "cpu_selected", False):
            if (config["models"].get("embedding_device") != "cpu" or settings.get("backend") != "cpu"
                    or entry.get("gpu_layers") != 0 or entry.get("threads") != 4
                    or entry.get("threads_batch") != 4 or entry.get("flash_attention") is not None
                    or not isinstance(lease.scheduler, object) or not lease.current()):
                raise NomicOwnerError("Nomic CPU requires exact profile and live scheduler capacity")
            self.runtime_observation = observe_nomic_cpu_runtime(config)
            if self.runtime_observation is None:
                raise NomicOwnerError("Nomic CPU runtime manifest or closure unavailable")
        else:
            hardware = config.get("_hardware", {})
            devices = hardware.get("gpus") if isinstance(hardware, dict) else None
            nvidia = [row for row in devices if isinstance(row, dict)
                      and "nvidia" in str(row.get("vendor", "")).casefold()] if isinstance(devices, list) else []
            if len(nvidia) != 1 or nvidia[0].get("integrated") is True or nvidia[0].get("shared_memory") is True:
                raise NomicOwnerError("Nomic CUDA direct owner requires the one verified dedicated NVIDIA device")
            if (config["models"].get("embedding_device") != "cuda:0"
                    or entry.get("flash_attention") != "on"
                    or any(type(entry.get(key)) is not int or entry[key] != value for key, value in (
                        ("threads", 2), ("threads_batch", 2), ("gpu_layers", 99)))):
                raise NomicOwnerError("Nomic CUDA requires the exact measured kernel and thread settings")
            if (not isinstance(lease, NomicExclusiveLease) or not isinstance(lease.store, ExternalGpuReservationStore)
                    or not isinstance(lease.lost, threading.Event) or Path(lease.store.path) != self.state_dir / "external-gpu-reservation"):
                raise NomicOwnerError("Nomic requires the exact existing embedding reservation store")
        self.lease = lease
        self.entry = dict(entry)
        self.engine_dir = self.runtime_observation["root"] if self.cpu_selected else self.runtime_dir
        self.runtime_dir = self.runtime_dir.with_name(self.runtime_dir.name + "-embedding")
        self.pid_path = self.runtime_dir / "llama.cpp.embedding.pid"
        self.mode_path = self.runtime_dir / "llama.cpp.embedding-mode"
        self.log_path = self.runtime_dir / "llama.cpp-embedding.log"
        self.engine_path = (self.engine_dir / "llama-server.exe" if self.cpu_selected
                            else self.engine_dir / "bin" / "llama-server.exe")
        self.model_path = self._route_model_dir(entry) / NOMIC_Q5_FILENAME
        self.cleanup_event = threading.Event()
        self.cleanup_event.set()
        self._engine_stat: tuple[int, ...] | None = None
        self._model_stat: tuple[int, ...] | None = None
        self._preset_stat: tuple[int, ...] | None = None
        self._owner_identity: tuple[int, int] | None = None
        self._api_key: str | None = None
        self._gpu_identity: str | None = None
        self._started_once = False
        self._session_guard_active = False
        self._session_thread: int | None = None
        self._session_deadline: float | None = None
        self._session_should_stop: Any = None
        self._pid_written = False
        self._pid_marker_identity: tuple[int, ...] | None = None
        self._terminal_process: Any = None
        self._failed_launch_process: Any = None
        self._capacity_lease: dict[str, Any] | None = None
        self._capacity_bound = False
        self._owned_job: Any = None
        self._job_closed = False
        self._marker_cleaned = False
        self._receipt: dict[str, Any] | None = None
        self._candidate_measurement: Any = None
        self._cpu_cleanup_receipt_id: str | None = None
        self._cpu_runtime_receipt: dict[str, Any] | None = None

    def _active(self, deadline: float, should_stop: Any) -> None:
        if (type(deadline) not in (int, float) or not math.isfinite(deadline) or time.monotonic() >= deadline
                or (should_stop is not None and should_stop()) or not self.lease.current()
                or (should_stop is not None and should_stop()) or time.monotonic() >= deadline):
            raise NomicOwnerError("Nomic request deadline, cancellation or reservation lost")

    def _bound_operation(self, deadline: float, should_stop: Any):
        """Capture the narrower caller deadline and stop sources for HTTP workers."""
        from .async_jobs import capture_job_cancellation
        from .client import CURRENT_REQUEST_CANCEL_EVENT
        from .monotonic_deadline import current_deadline
        from .request_budget import current_execution_budget

        if type(deadline) not in (int, float) or not math.isfinite(deadline):
            raise NomicOwnerError("Invalid Nomic operation deadline")
        budget = current_execution_budget()
        inherited = current_deadline()
        cancel = CURRENT_REQUEST_CANCEL_EVENT.get()
        job_stop = capture_job_cancellation()
        session_stop = self._session_should_stop
        if budget is not None:
            budget.check("Nomic native operation")
        bounds = [deadline]
        if self._session_deadline is not None:
            bounds.append(self._session_deadline)
        deadlines = [value for value in (inherited, budget.deadline if budget is not None else None)
                     if value is not None]
        bounds.extend(value.deadline for value in deadlines)
        effective = min(bounds)
        def stop() -> bool:
            # These references are captured on the caller thread: the HTTP
            # cancellation worker does not inherit ContextVars.
            try:
                if (self.lease.lost.is_set() or time.monotonic() >= effective
                        or (cancel is not None and cancel.is_set())
                        or (job_stop is not None and job_stop())
                        or (session_stop is not None and session_stop())
                        or (should_stop is not None and should_stop is not session_stop and should_stop())):
                    return True
                if budget is not None:
                    budget.check("Nomic native operation")
                now = time.monotonic()
                return (self.lease.lost.is_set() or (cancel is not None and cancel.is_set())
                        or now >= effective or any(now >= item.deadline for item in deadlines))
            except Exception:
                return True
        return effective, stop, budget

    def _resource_check(self, *, loading: bool) -> dict[str, Any] | None:
        if getattr(self, "cpu_selected", False):
            if not isinstance(self.lease, NomicCpuCapacityLease) or not self.lease.current():
                raise NomicOwnerError("Nomic CPU scheduler capacity lease lost")
            from .background_gpu import _host_memory_admission
            needed = self.lease.required_memory_bytes if loading else 0
            if _host_memory_admission(needed) is not None:
                raise NomicOwnerError("Nomic CPU host memory admission unavailable")
            if not nomic_cpu_runtime_files_current(self.runtime_observation):
                raise NomicOwnerError("Nomic CPU runtime closure changed")
            return {"requested_bytes": self.lease.required_memory_bytes,
                    "cpu_threads": self.lease.cpu_threads,
                    "runtime_fingerprint": self.runtime_observation["runtime_fingerprint"]}
        # Reuse measured dedicated capacity and conservative auxiliary
        # estimates; never claim ordinary shared CUDA authority for Nomic.
        from .background_gpu import _host_memory_admission
        from .gpu_monitor import get_gpu_telemetry
        from .gpu_sharing import estimate_weight_budget, sharing_budget

        resource = get_gpu_telemetry()
        gpu = resource.get("capacity_gpu_identity")
        if (type(resource.get("capacity_gpu_index")) is not int or resource["capacity_gpu_index"] != 0
                or not isinstance(gpu, str) or re.fullmatch(r"[0-9a-f]{64}", gpu) is None
                or resource.get("available") is not True
                or resource.get("vendor") != "nvidia" or resource.get("backend") != "cuda"
                or resource.get("live_metrics") is False
                or resource.get("integrated") is True
                or resource.get("shared_memory") is True
                or (self._gpu_identity is not None and gpu != self._gpu_identity)):
            raise NomicOwnerError("Nomic dedicated GPU identity is unavailable", failure_code="gpu_identity_unavailable")
        budget = sharing_budget(resource, self.config)
        needed = estimate_weight_budget(self._model_stat[2]) if loading and self._model_stat else 0
        if (budget is None or type(needed) is not int or budget[1] <= 0 or budget[1] < needed
                or _host_memory_admission(5 * _GIB + (needed if loading else 0)) is not None):
            raise NomicOwnerError("Nomic capacity or host memory admission unavailable", failure_code="capacity_or_host_memory_unavailable")
        self._gpu_identity = gpu
        if not loading:
            return None
        timestamp = resource.get("timestamp")
        if (not _finite_number(timestamp) or not 0 <= time.time() - timestamp <= 5.0
                or type(needed) is not int or needed <= 0):
            raise NomicOwnerError("Nomic prelaunch capacity sample unavailable", failure_code="prelaunch_sample_unavailable")
        # Same exact sample and headroom calculation used for admission, not
        # a separate GPU reading or a second model-size estimate.
        total = int(resource["vram_total_mb"] * 1024**2)
        available = int(resource["vram_available_mb"] * 1024**2)
        protected = total - budget[0]
        if (not 0 <= protected <= total or available - protected != budget[1]
                or needed + protected > available):
            raise NomicOwnerError("Nomic prelaunch capacity sample inconsistent", failure_code="prelaunch_sample_inconsistent")
        return {"requested_bytes": needed, "total_bytes": total, "available_bytes": available,
                "free_sample_timestamp": timestamp, "capacity_gpu_identity": gpu,
                "protected_free_bytes": protected}

    def _prepare_assets(self, deadline: float, should_stop: Any) -> None:
        self._active(deadline, should_stop)
        for directory in (self.state_dir, self.engine_dir.parent, self.engine_dir, self.engine_path.parent):
            _ordinary(directory, directory=True)
        _ordinary(self.engine_path)
        if getattr(self, "cpu_selected", False):
            observed = observe_nomic_cpu_runtime(self.config)
            if observed is None or observed != self.runtime_observation:
                raise NomicOwnerError("Exact Nomic CPU runtime manifest is not provisioned")
        else:
            expected = ":".join(spec[1] for spec in CUDA_WINDOWS_X64)
            marker = self.engine_dir / ".runtime-sha256"
            if (_ordinary(marker).st_size > 1024 or marker.read_text(encoding="utf-8").strip() != expected):
                raise NomicOwnerError("Exact existing CUDA runtime is not provisioned", failure_code="runtime_not_provisioned")
        self._engine_stat = model_file_stat_identity(self.engine_path)
        expected_engine = self.runtime_observation["engine_sha256"] if getattr(self, "cpu_selected", False) else NOMIC_CUDA_ENGINE_SHA256
        if self._sha256(self.engine_path) != expected_engine or model_file_stat_identity(self.engine_path) != self._engine_stat:
            raise NomicOwnerError("Nomic engine identity mismatch", failure_code="engine_identity_mismatch")
        self._active(deadline, should_stop)
        _ordinary(self.model_path)
        self._model_stat = model_file_stat_identity(self.model_path)
        # Reuses the existing strong, stat-bound GGUF verification cache.
        if (not self._verify_model_asset_once(self.model_path, NOMIC_Q5_SHA256, model_dir=self.model_path.parent)
                or model_file_stat_identity(self.model_path) != self._model_stat):
            raise NomicOwnerError("Nomic GGUF identity mismatch", failure_code="model_identity_mismatch")
        self._active(deadline, should_stop)
        self._resource_check(loading=True)

    def _verify_runner_capabilities(self, deadline: float, should_stop: Any) -> None:
        self._active(deadline, should_stop)
        options = self._runner_options(self.engine_path)
        managed_nomic_preset(self.preset.logical, self.entry, self.llama_config,
                             supported_options=options, require_capabilities=True)
        required = {"--model", "--alias", "--host", "--port", "--threads",
                    "--threads-batch", "--api-key", "--no-ui", "--spec-type"}
        if getattr(self, "cpu_selected", False):
            required |= {"--ctx-size", "--parallel", "--batch-size", "--ubatch-size"}
        else:
            required |= {"--device", "--n-gpu-layers", "--flash-attn"}
        if not required.issubset(options):
            raise NomicOwnerError("Nomic direct runner capabilities unavailable")
        self._active(deadline, should_stop)

    @staticmethod
    def _verify_free_port(port: int) -> None:
        # A None inventory observation is not evidence that a port is free.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if os.name == "nt":
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind(("127.0.0.1", port))

    @staticmethod
    def _launch_environment(*, cpu: bool = False) -> dict[str, str]:
        # Do not let inherited optional model/backend settings change the
        # explicit direct experiment. Device selection is one known CUDA0.
        env = {key: value for key, value in os.environ.items()
               if not key.upper().startswith(("LLAMA_ARG_", "LLAMA_MOE_", "GGML_", "OMP_", "KMP_"))
               and key.upper() not in {"CUDA_VISIBLE_DEVICES", "CUDA_DEVICE_ORDER"}}
        if not cpu:
            env["CUDA_VISIBLE_DEVICES"] = "0"
        env["KMP_BLOCKTIME"] = "0"
        return env

    def _launch_args(self) -> list[str]:
        if not self._api_key:
            raise NomicOwnerError("Nomic owner key unavailable")
        args = [str(self.engine_path), "--model", str(self.model_path),
                "--alias", self.preset.alias, "--host", "127.0.0.1",
                "--port", self.preset.url.rsplit(":", 1)[-1]]
        if not getattr(self, "cpu_selected", False):
            args += ["--device", "CUDA0", "--n-gpu-layers", "99"]
        args += [
                "--ctx-size", "512", "--parallel", "1",
                "--batch-size", "512", "--ubatch-size", "512",
                "--embedding", "--pooling", "mean", "--embd-normalize", "2",
                "--cache-type-k", "f16", "--cache-type-v", "f16", "--cache-ram", "0",
                "--fit", "off"]
        if not getattr(self, "cpu_selected", False):
            args += ["--flash-attn", "on"]
        args += ["--threads", "4" if getattr(self, "cpu_selected", False) else "2",
                 "--threads-batch", "4" if getattr(self, "cpu_selected", False) else "2",
                 "--spec-type", "none", "--no-ui", "--api-key", self._api_key]
        return args

    def _write_launch_receipt(self, args: list[str]) -> None:
        # A separate exact direct launch declaration, not a foreground preset.
        self.runtime_dir.mkdir(exist_ok=True)
        _ordinary(self.runtime_dir, directory=True)
        path = self.runtime_dir / "direct-launch.json"
        if path.exists() or path.is_symlink():
            _ordinary(path)
        # Omit the in-memory owner key. No credentials enter the receipt.
        body = json.dumps({"schema": 1, "argv": args[:-2], "model_sha256": NOMIC_Q5_SHA256,
                           "engine_sha256": (self.runtime_observation["engine_sha256"] if getattr(self, "cpu_selected", False)
                                             else NOMIC_CUDA_ENGINE_SHA256),
                           "process_generation": self.lease.generation}, sort_keys=True)
        from .process_utils import atomic_write_file
        atomic_write_file(path, body)
        self._preset_stat = model_file_stat_identity(path)

    def _same_assets(self) -> bool:
        try:
            for path in (self.engine_path, self.model_path, self.runtime_dir / "direct-launch.json"):
                _ordinary(path)
            return (self._engine_stat is not None and self._model_stat is not None and self._preset_stat is not None
                    and model_file_stat_identity(self.engine_path) == self._engine_stat
                    and model_file_stat_identity(self.model_path) == self._model_stat
                    and model_file_stat_identity(self.runtime_dir / "direct-launch.json") == self._preset_stat
                    and (not getattr(self, "cpu_selected", False)
                         or nomic_cpu_runtime_files_current(self.runtime_observation)))
        except (OSError, ValueError, RuntimeError):
            return False

    def _current(self, deadline: float, should_stop: Any) -> None:
        self._active(deadline, should_stop)
        if (not self._capacity_bound or self._owner_identity is None or self.process_identity() != self._owner_identity
                or not self._same_assets() or self._managed_device != ("cpu" if getattr(self, "cpu_selected", False) else "CUDA0")):
            raise NomicOwnerError("Nomic native owner or artifact changed")
        self._resource_check(loading=False)
        self._active(deadline, should_stop)
        if self.process_identity() != self._owner_identity or not self._same_assets():
            raise NomicOwnerError("Nomic native owner changed during observation")
        self._active(deadline, should_stop)

    def cpu_heldout_memory_snapshot(self, deadline: float, should_stop: Any) -> dict[str, Any]:
        """Capture process and retained Job peaks while CPU owner handle stays live."""
        if not self.cpu_selected or not isinstance(self.lease, NomicCpuCapacityLease):
            raise NomicOwnerError("Nomic CPU measurement owner unavailable")
        self._current(deadline, should_stop)
        process = self._managed_process
        job = self._owned_job
        identity = self.process_identity()
        if (process is None or process.poll() is not None or identity is None
                or identity != self._owner_identity or job is None or not self.lease.current()):
            raise NomicOwnerError("Nomic CPU measurement owner changed")
        try:
            import psutil
            info = psutil.Process(identity[0]).memory_info()
            process_peak = getattr(info, "peak_wset", None)
            if type(process_peak) is not int or process_peak <= 0:
                raise NomicOwnerError("Nomic CPU process peak unavailable")
            from .nomic_candidate_observer import _peak_job_memory
            job_peak = _peak_job_memory(job)
        except (AttributeError, OSError, TypeError, ValueError, RuntimeError) as exc:
            if isinstance(exc, NomicOwnerError):
                raise
            raise NomicOwnerError("Nomic CPU retained memory evidence unavailable") from exc
        self._current(deadline, should_stop)
        if (process.poll() is not None or self.process_identity() != identity
                or self._owned_job is not job or not self.lease.current()):
            raise NomicOwnerError("Nomic CPU measurement owner changed")
        return {"process_identity": identity, "preclose_peak_rss_bytes": process_peak,
                "retained_job_peak_bytes": job_peak}

    @property
    def cpu_runtime_receipt(self) -> dict[str, Any] | None:
        value = self._cpu_runtime_receipt
        return dict(value) if isinstance(value, dict) and value.get("cleanup_confirmed") is True else None

    def _request(self, path: str, payload: dict[str, Any] | None, deadline: float, should_stop: Any) -> dict[str, Any]:
        if path not in {"/health", "/props", "/v1/models", "/tokenize", "/v1/embeddings"}:
            raise NomicOwnerError("Unsupported Nomic owner endpoint")
        deadline, should_stop, budget = self._bound_operation(deadline, should_stop)
        try:
            self._current(deadline, should_stop)
        except Exception:
            if budget is not None:
                budget.check("Nomic native operation")
            raise
        url = self.preset.url + path
        headers = {"Authorization": "Bearer " + str(self._api_key), "Content-Type": "application/json"}
        request = Request(url, data=None if payload is None else json.dumps(payload, allow_nan=False).encode("utf-8"),
                          headers=headers, method="GET" if payload is None else "POST")
        attempted = False
        def before_send(target: str, peer: Any) -> None:
            nonlocal attempted
            if (attempted or target != url or not isinstance(peer, tuple) or len(peer) < 2
                    or peer[0] != "127.0.0.1" or type(peer[1]) is not int
                    or peer[1] != int(self.preset.url.rsplit(":", 1)[-1])):
                raise NomicOwnerError("Nomic connected peer is foreign")
            self._current(deadline, should_stop)
            attempted = True
        try:
            with _open_interruptible_response(request, deadline, should_stop, before_send=before_send, allow_redirects=False) as response:
                with _cancel_response_on_stop(response, should_stop, deadline):
                    body = _read_response_body(response, deadline, should_stop, max_bytes=8 * 1024 * 1024)
            self._current(deadline, should_stop)
        except Exception:
            if budget is not None:
                budget.check("Nomic native operation")
            raise
        if budget is not None:
            budget.check("Nomic native operation")
        data = json.loads(body)
        if not attempted or not isinstance(data, dict):
            raise NomicOwnerError("Nomic native response is unavailable")
        if budget is not None:
            budget.check("Nomic native operation")
        self._active(deadline, should_stop)
        measurement = getattr(self, "_candidate_measurement", None)
        if path == "/v1/embeddings" and measurement is not None and measurement.wire_encoding is not None:
            measurement.observe_wire_response(payload["encoding_format"], len(body))
        return data

    def _verify_loaded(self, deadline: float, should_stop: Any) -> dict[str, Any]:
        from .nomic_retrieval_config import nomic_cuda_runtime_fingerprint

        props = self._request("/props", None, deadline, should_stop)
        models = self._request("/v1/models", None, deadline, should_stop)
        settings = props.get("default_generation_settings")
        rows = models.get("data")
        row = rows[0] if isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict) else {}
        meta = row.get("meta")
        if (props.get("model_alias") != self.preset.alias or props.get("is_sleeping") is not False
                or type(props.get("total_slots")) is not int or props["total_slots"] != 1
                or not isinstance(settings, dict) or type(settings.get("n_ctx")) is not int or settings["n_ctx"] != 512
                or not isinstance(props.get("model_path"), str) or Path(props["model_path"]).resolve(strict=True) != self.model_path
                or not isinstance(props.get("modalities"), dict)
                or set(props["modalities"]) != {"vision", "video", "audio"}
                or any(value is not False for value in props["modalities"].values())
                or not isinstance(props.get("build_info"), str)
                or (self.runtime_observation["build"] not in props["build_info"] if getattr(self, "cpu_selected", False)
                    else NOMIC_CUDA_BUILD not in props["build_info"])
                or type(props.get("model_ftype")) is not int or props["model_ftype"] != 17
                or models.get("object") != "list" or row.get("id") != self.preset.alias or row.get("object") != "model"
                or not isinstance(meta, dict) or type(meta.get("n_ctx")) is not int or meta["n_ctx"] != 512
                or type(meta.get("n_embd")) is not int or meta["n_embd"] != NOMIC_V2_MOE_BASE_DIMENSION
                or type(meta.get("ftype")) is not int or meta["ftype"] != 17):
            raise NomicOwnerError("Nomic native metadata does not match the direct preset")
        self._current(deadline, should_stop)
        runtime_fingerprint = (self.runtime_observation["runtime_fingerprint"]
                               if getattr(self, "cpu_selected", False)
                               else nomic_cuda_runtime_fingerprint())
        if type(runtime_fingerprint) is not str or re.fullmatch(r"[0-9a-f]{64}", runtime_fingerprint) is None:
            raise NomicOwnerError("Nomic loaded runtime fingerprint is unavailable")
        if getattr(self, "cpu_selected", False):
            self._cpu_runtime_receipt = {
                "schema": "hub-nomic-cpu-runtime-receipt/1",
                "receipt_id": secrets.token_hex(16), "model_digest": NOMIC_Q5_SHA256,
                "engine_sha256": self.runtime_observation["engine_sha256"],
                "build": self.runtime_observation["build"],
                "loaded_modules": self.runtime_observation["loaded_modules"],
                "runtime_closure_sha256": self.runtime_observation["runtime_closure_sha256"],
                "runtime_manifest_sha256": self.runtime_observation["runtime_manifest_sha256"],
                "runtime_roster_sha256": self.runtime_observation["runtime_roster_sha256"],
                "runtime_fingerprint": self.runtime_observation["runtime_fingerprint"],
                "host_fingerprint": self.runtime_observation["host_fingerprint"],
                "cpu_capabilities_sha256": self.runtime_observation["cpu_capabilities_sha256"],
                "owner_pid": self._owner_identity[0], "process_generation": self.lease.generation,
                "launch_receipt_id": self._capacity_lease["launch_id"],
                "capacity_lease_receipt_id": self.lease.lease_id,
                "cleanup_receipt_id": "pending", "backend": "llama_cpp", "device": "cpu",
                "profile": {"backend": "llama_cpp", "device": "cpu", "context": 512,
                            "parallel": 1, "batch": 512, "ubatch": 512,
                            "threads": 4, "threads_batch": 4, "http_batch": 8,
                            "pooling": "mean", "normalize": 2},
                "dimension": 256, "normalized": True,
                "input_protocol": nomic_input_protocol_id(NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM),
                "owner_started": True, "cleanup_confirmed": False,
            }
            return {"model_digest": NOMIC_Q5_SHA256, "engine_sha256": self.runtime_observation["engine_sha256"],
                    "build_info": props["build_info"], "model": self.preset.logical,
                    "alias": self.preset.alias, "device": "cpu",
                    "runtime_fingerprint": runtime_fingerprint,
                    "native_process_identity": self._owner_identity,
                    "reservation_generation": self.lease.generation,
                    "embedding_input_protocol": nomic_input_protocol_id(NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM),
                    "embedding_dimension": NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM,
                    "embedding_normalized": True,
                    "embedding_execution_protocol": NOMIC_OWNED_EXECUTION_PROTOCOL}
        return {"model_digest": NOMIC_Q5_SHA256, "engine_sha256": NOMIC_CUDA_ENGINE_SHA256,
                "build_info": props["build_info"], "model": self.preset.logical, "alias": self.preset.alias,
                "device": "CUDA0", "gpu_identity": self._gpu_identity,
                "runtime_fingerprint": runtime_fingerprint,
                "native_process_identity": self._owner_identity,
                "reservation_generation": self.lease.generation,
                "embedding_input_protocol": nomic_input_protocol_id(NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM),
                "embedding_dimension": NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM,
                "embedding_normalized": True,
                "embedding_execution_protocol": NOMIC_OWNED_EXECUTION_PROTOCOL}

    def _write_pid_marker(self, process: Any) -> None:
        # Bind the ordinary path to the exact exclusive file descriptor;
        # Windows path/fd ctime may differ, so use cross-source stable fields
        # and retain the strong path/ChangeTime observation for cleanup.
        with self.pid_path.open("x", encoding="ascii") as marker:
            self._pid_written = True
            marker.write(str(process.pid))
            marker.flush()
            info = os.fstat(marker.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_dev <= 0 or info.st_ino <= 0:
                raise NomicOwnerError("Nomic PID marker identity unavailable")
            stable = (info.st_dev, info.st_ino, info.st_size)
        _ordinary(self.pid_path)
        identity = model_file_stat_identity(self.pid_path)
        # Last-write time may settle on descriptor close (Windows). Bind
        # the physical descriptor identity first, then the final path bytes
        # and complete strong timestamps together for all later cleanup.
        if (identity[:3] != stable or self.pid_path.read_text(encoding="ascii") != str(process.pid)
                or model_file_stat_identity(self.pid_path) != identity):
            raise NomicOwnerError("Nomic PID marker changed during publication")
        self._pid_marker_identity = identity

    def _verify_durable_binding(self, row: dict[str, Any], process: Any) -> None:
        """One exact post-CAS ownership readback before any endpoint dispatch."""
        if getattr(self, "cpu_selected", False):
            if (not isinstance(self.lease, NomicCpuCapacityLease) or not self.lease.current()
                    or row.get("lease_id") != self.lease.lease_id
                    or row.get("generation") != self.lease.generation
                    or process.poll() is not None
                    or getattr(process, "_local_ai_job_handle", None) is not self._owned_job
                    or process_identity(process.pid) != self._managed_process_identity
                    or not self._same_assets()):
                raise NomicOwnerError("Nomic CPU launch binding unavailable")
            return
        from .nomic_terminal_evidence import _identity, parent_matches_nomic_intent, windows_host_identity
        parent, present, reason, rows, internal = self.lease.store.status_snapshot()
        host = windows_host_identity()
        if (parent is None or present is not True or reason is not None or internal is not None
                or type(rows) is not list or len(rows) != 1 or host is None):
            raise NomicOwnerError("Nomic committed launch binding unavailable")
        current = rows[0]
        if (not parent_matches_nomic_intent(parent, current)
                or current.get("nomic_launch_intent") != row.get("nomic_launch_intent")
                or current.get("lease_id") != row["lease_id"] or current.get("generation") != row["generation"]
                or "nomic_terminal_receipt" in current or "nomic_launch_binding" not in current
                or current["nomic_launch_intent"]["host_identity"] != host
                or current["nomic_launch_binding"]["native_identity"] != _identity(process_identity(process.pid))
                or process.poll() is not None or getattr(process, "_local_ai_job_handle", None) is not self._owned_job
                or not self.lease.current() or windows_host_identity() != host):
            raise NomicOwnerError("Nomic committed launch ownership changed")

    def start(self, deadline: float, should_stop: Any = None) -> None:
        with self._lock:
            if (self._started_once or self._capacity_lease is not None or self._capacity_bound
                    or self._managed_process is not None or not self._session_guard_active
                    or self._session_thread != threading.get_ident()):
                raise NomicOwnerError("Nomic start requires the one admitted namespace session", failure_code="admitted_session_unavailable")
            self._active(deadline, should_stop)
            self._prepare_assets(deadline, should_stop)
            port = int(self.preset.url.rsplit(":", 1)[-1])
            if self.runtime_dir.exists() or self.runtime_dir.is_symlink():
                _ordinary(self.runtime_dir, directory=True)
            if (self.pid_path.exists() or self.pid_path.is_symlink() or find_listening_pid(port) is not None):
                raise NomicOwnerError("Nomic dedicated namespace or listener is already in use")
            self._verify_free_port(port)
            self._api_key = secrets.token_hex(32)
            args = self._launch_args()
            self._write_launch_receipt(args)
            self._active(deadline, should_stop)
            sample = self._resource_check(loading=True)
            if (not self._same_assets() or find_listening_pid(port) is not None
                    or self.pid_path.exists() or self.pid_path.is_symlink()):
                raise NomicOwnerError("Nomic launch identity changed")
            self._verify_free_port(port)
            self._active(deadline, should_stop)
            self._started_once = True
            self.cleanup_event.clear()
            try:
                from .nomic_terminal_evidence import validate_nomic_capacity_row
                if not isinstance(sample, dict):
                    raise NomicOwnerError("Nomic prelaunch capacity sample missing", failure_code="launch_sample_missing")
                launch_id = secrets.token_hex(16)
                if getattr(self, "cpu_selected", False):
                    row = {"lease_id": self.lease.lease_id, "generation": self.lease.generation,
                           "owner": self.lease.owner, "launch_id": launch_id,
                           "runtime_fingerprint": self.runtime_observation["runtime_fingerprint"]}
                    self._capacity_lease = row
                else:
                    self._capacity_lease = self.lease.store.begin_nomic_capacity_lease(
                        self.lease.token, self.lease.generation, launch_id=launch_id,
                        engine=str(self.engine_path), **sample)
                    row = self._capacity_lease
                    if (not validate_nomic_capacity_row(row)
                            or row["reservation_generation"] != self.lease.generation
                            or row["nomic_launch_intent"]["parent_owner"] != self.lease.owner
                            or row["nomic_launch_intent"]["launch_id"] != launch_id
                            or row["requested_bytes"] != sample["requested_bytes"]
                            or row["capacity_gpu_identity"] != sample["capacity_gpu_identity"]
                            or "nomic_launch_binding" in row):
                        raise NomicOwnerError("Nomic durable prelaunch intent unconfirmed")
                # Even the bounded existing engine capability probe occurs
                # after durable intent. Recheck all physical admission inputs
                # after it; a slow probe or store write cannot authorize load.
                self._verify_runner_capabilities(deadline, should_stop)
                final_sample = self._resource_check(loading=True)
                if (not isinstance(final_sample, dict)
                        or any(final_sample.get(key) != sample[key] for key in
                               (("requested_bytes", "cpu_threads", "runtime_fingerprint") if getattr(self, "cpu_selected", False) else
                                ("requested_bytes", "total_bytes", "capacity_gpu_identity", "protected_free_bytes")))
                        or not self._same_assets() or find_listening_pid(port) is not None
                        or self.pid_path.exists() or self.pid_path.is_symlink()):
                    raise NomicOwnerError("Nomic final launch identity changed")
                self._verify_free_port(port)
                self._active(deadline, should_stop)
                if self.log_path.exists() or self.log_path.is_symlink():
                    _ordinary(self.log_path)
                with self.log_path.open("ab") as log:
                    self._active(deadline, should_stop)
                    launch_env = self._launch_environment(cpu=getattr(self, "cpu_selected", False))
                    launch_kwargs = hidden_run_kwargs(new_group=True)
                    if getattr(self, "cpu_selected", False):
                        if not self.lease.current():
                            raise NomicOwnerError("Nomic CPU capacity lease lost before launch")
                    elif self.lease.store.authorize_pending_nomic_launch(
                            self.lease.token, self.lease.generation, row, **final_sample) is not True:
                        raise NomicOwnerError("Nomic final pending launch ownership unconfirmed")
                    # Recheck local cancellation/deadline and the oldest
                    # physical sample after the bounded store observation.
                    if ((should_stop is not None and should_stop()) or self.lease.lost.is_set()
                            or time.monotonic() >= deadline
                            or (not getattr(self, "cpu_selected", False)
                                and not 0 <= time.time() - final_sample["free_sample_timestamp"] <= 5.0)
                            or not self.lease.current()):
                        raise NomicOwnerError("Nomic final launch admission expired or cancelled")
                    try:
                        self._managed_process = popen_managed(
                            args, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                            env=launch_env, **launch_kwargs)
                    except BaseException as launch_error:
                        # popen_managed retains an exact original Popen if
                        # its own suspended-start cleanup is unconfirmed.
                        # Its reaper remains the cleanup owner; don't compete
                        # with it or infer Job drain from a numeric PID.
                        failed_process = getattr(launch_error, "cleanup_process", None)
                        if (getattr(launch_error, "cleanup_unconfirmed", None) is True
                                and isinstance(failed_process, subprocess.Popen)):
                            self._failed_launch_process = failed_process
                        raise
                    # Retain the successful original Job before even the
                    # surrounding log context can close/fail.
                    self._owned_job = getattr(self._managed_process, "_local_ai_job_handle", None)
                if (not self._owned_job or self._managed_process.poll() is not None
                        or (not getattr(self, "cpu_selected", False) and self.lease.store.bind_nomic_capacity_launch(
                            self.lease.token, self.lease.generation, row["lease_id"], row["generation"],
                            self._managed_process) is not True)):
                    raise NomicOwnerError("Nomic durable launch binding unconfirmed")
                self._managed_process_identity = process_identity(self._managed_process.pid)
                if not isinstance(self._managed_process_identity, dict):
                    raise NomicOwnerError("Nomic owned process identity unavailable")
                self._verify_durable_binding(row, self._managed_process)
                self._capacity_bound = True
                self._active(deadline, should_stop)
                self._write_pid_marker(self._managed_process)
                while self._managed_process.poll() is None:
                    self._active(deadline, should_stop)
                    listener = find_listening_pid(port)
                    if listener not in (None, self._managed_process.pid):
                        raise NomicOwnerError("Nomic listener is foreign")
                    if listener == self._managed_process.pid:
                        identity = process_identity(listener)
                        if (isinstance(identity, dict) and type(identity.get("creation_identity")) is int
                                and Path(identity.get("executable", "")).resolve(strict=True) == self.engine_path):
                            self._managed_process_identity = identity
                            self._managed_device = "cpu" if getattr(self, "cpu_selected", False) else "CUDA0"
                            self._owner_identity = (listener, identity["creation_identity"])
                            # b13584 opens HTTP before loading the model. Only
                            # the exact owned /health loading 503 is retryable;
                            # no request to a model route before ready.
                            try:
                                health = self._request("/health", None, deadline, should_stop)
                            except HTTPError as exc:
                                self._current(deadline, should_stop)
                                if exc.code != 503:
                                    raise
                            else:
                                if health.get("status") != "ok":
                                    raise NomicOwnerError("Unexpected Nomic readiness response")
                                self._receipt = self._verify_loaded(deadline, should_stop)
                                return
                    time.sleep(0.05)
                raise NomicOwnerError("Nomic native process exited during startup")
            except BaseException as exc:
                from .request_budget import BudgetExceededError
                try:
                    confirmed = self.close()
                except BaseException:
                    confirmed = False
                if not isinstance(exc, Exception) or isinstance(exc, BudgetExceededError):
                    raise
                raise NomicOwnerError("Nomic direct startup failed" if confirmed else
                                      "Nomic direct startup cleanup unconfirmed") from None

    @contextmanager
    def admitted_session(self, deadline: float, should_stop: Any = None, *, _measure_candidate: bool = False,
                         _measurement_encoding_format: str | None = None):
        """One load across all caller tokenization/embedding batches.

        Enter only under the caller's existing reservation keepalive. The
        dedicated capacity intent persists independently of its heartbeat.
        A caller must not publish before the owned Job, marker, and store CAS
        have all completed; unknown outcomes keep the capacity fenced.
        """
        if _measurement_encoding_format is not None and (not _measure_candidate
                or type(_measurement_encoding_format) is not str
                or _measurement_encoding_format not in ("float", "base64")):
            raise NomicOwnerError("Invalid Nomic comparison wire format")
        from .file_locks import exclusive_file_update

        deadline, should_stop, _budget = self._bound_operation(deadline, should_stop)
        self._active(deadline, should_stop)
        _ordinary(self.state_dir, directory=True)
        with exclusive_file_update(self.state_dir / ".nomic-embedding-owner", timeout=0):
            if _measure_candidate and (getattr(self, "_candidate_measurement", None) is not None
                                       or self._started_once or self._session_guard_active):
                raise NomicOwnerError("Nomic measured candidate session already used")
            measurement = None
            self._session_guard_active = True
            self._session_thread = threading.get_ident()
            self._session_deadline = deadline
            self._session_should_stop = should_stop
            try:
                if _measure_candidate:
                    from .nomic_candidate_observer import RetainedCandidateMeasurement

                    measurement = RetainedCandidateMeasurement(self, wire_encoding=_measurement_encoding_format)
                    self._candidate_measurement = measurement
                self.start(deadline, should_stop)
                try:
                    if measurement is not None:
                        measurement.ready()
                    yield measurement if measurement is not None else self
                except BaseException:
                    if measurement is not None:
                        measurement.invalidate("candidate_measurement_session_failed")
                    try:
                        self.close()
                    except BaseException:
                        pass
                    raise
                else:
                    if not self.close():
                        raise NomicOwnerError("Nomic direct cleanup unconfirmed")
                    if measurement is not None:
                        measurement.finished()
            finally:
                if measurement is not None:
                    self._candidate_measurement = None
                    measurement.detach()
                self._session_guard_active = False
                self._session_thread = None
                self._session_deadline = None
                self._session_should_stop = None

    @contextmanager
    def candidate_shadow_session(self, deadline: float, should_stop: Any = None):
        """Run one private index build and issue cleanup-only owner evidence.

        The receipt is minted only after admitted_session completed its real
        close path and every owned process/job/marker/capacity reference is
        cleared. It never grants production retrieval qualification.
        """
        session_id = secrets.token_hex(16)
        self._shadow_terminal_receipt = None
        with self.admitted_session(deadline, should_stop):
            startup_receipt = self._receipt
            if type(startup_receipt) is not dict:
                raise NomicOwnerError("Nomic shadow startup receipt unavailable")
            startup_receipt = {**startup_receipt, "candidate_shadow_session_id": session_id}
            self._receipt = startup_receipt
            startup_sha = _shadow_startup_sha(startup_receipt)
            cpu = self.cpu_selected
            yield self
            if self._receipt is not startup_receipt or _shadow_startup_sha(startup_receipt) != startup_sha:
                raise NomicOwnerError("Nomic shadow startup identity changed")
        # Close clears self._receipt. Check the original object again in case
        # cleanup changed a nested field through a shared reference.
        if self.cpu_selected is not cpu or _shadow_startup_sha(startup_receipt) != startup_sha:
            raise NomicOwnerError("Nomic shadow startup identity changed during cleanup")
        if (type(session_id) is not str or len(session_id) != 32
                or not self.cleanup_event.is_set()
                or self._job_closed is not True or self._marker_cleaned is not True
                or self._capacity_lease is not None or self._managed_process is not None
                or self._owned_job is not None
                or getattr(getattr(self, "_process", None), "_local_ai_job_handle", None) is not None):
            raise NomicOwnerError("Nomic shadow owner cleanup receipt unavailable")
        identity = startup_receipt.get("native_process_identity")
        runtime = startup_receipt.get("runtime_fingerprint")
        digest = startup_receipt.get("model_digest")
        if (type(identity) not in (tuple, list) or len(identity) != 2
                or any(type(value) is not int or value <= 0 for value in identity)
                or type(runtime) is not str or not re.fullmatch(r"[0-9a-f]{64}", runtime)
                or type(digest) is not str or digest != NOMIC_Q5_SHA256):
            raise NomicOwnerError("Nomic shadow startup identity invalid")
        self._shadow_terminal_receipt = NomicShadowTerminalReceipt(
            schema="hub-nomic-shadow-terminal-owner-receipt/1",
            session_id=session_id,
            startup_receipt_sha256=startup_sha,
            runtime_fingerprint=runtime,
            model_digest=digest,
            device="cpu" if cpu else "cuda:0",
            native_process_identity=(identity[0], identity[1]),
            terminal_ns=time.perf_counter_ns(),
            cleanup_confirmed=True,
        )

    def candidate_shadow_terminal_receipt(self) -> NomicShadowTerminalReceipt | None:
        """Return owner-issued cleanup evidence from the completed shadow session."""
        receipt = getattr(self, "_shadow_terminal_receipt", None)
        if (not isinstance(receipt, NomicShadowTerminalReceipt)
                or receipt.cleanup_confirmed is not True
                or not self.cleanup_event.is_set() or self._job_closed is not True
                or self._marker_cleaned is not True or self._capacity_lease is not None
                or self._managed_process is not None or self._owned_job is not None):
            return None
        return receipt

    def measured_candidate_session(self, deadline: float, should_stop: Any = None, *,
                                   wire_encoding: str | None = None):
        """One explicitly measured candidate; never an ordinary retrieval route."""
        return self.admitted_session(deadline, should_stop, _measure_candidate=True,
                                     _measurement_encoding_format=wire_encoding)

    def document_token_count(self, text: str, *, route: dict[str, Any]) -> int:
        """RAG's exact document-token ABI; no cold load or fallback."""
        with self._lock:
            cpu = getattr(self, "cpu_selected", False)
            if (self._receipt is None or not self._session_guard_active or self._session_deadline is None
                    or not isinstance(route, dict) or route.get("operation") != "document"
                    or route.get("model") != self.preset.logical or route.get("backend") != "llama_cpp"
                    or route.get("device") != ("cpu" if cpu else "cuda:0")
                    or self._receipt.get("device") != ("cpu" if cpu else "CUDA0")
                    or route.get("model_digest") != NOMIC_Q5_SHA256
                    or route.get("model_revision") not in (None, "")):
                raise NomicOwnerError("Nomic loaded document tokenizer route unavailable")
            deadline, should_stop, budget = self._bound_operation(self._session_deadline, self._session_should_stop)
            if budget is not None:
                budget.check("Nomic document tokenization")
            try:
                result = nomic_token_count(self._request("/tokenize", nomic_tokenize_payload(
                    self.preset, text, query=False), deadline, should_stop))
            except (ValueError, OverflowError) as exc:
                raise NomicOwnerError("Invalid Nomic tokenizer receipt") from exc
            if budget is not None:
                budget.check("Nomic document tokenization")
            return result

    def embed(self, texts: list[str], *, query: bool, deadline: float, should_stop: Any = None) -> dict[str, Any]:
        with self._lock:
            measurement = getattr(self, "_candidate_measurement", None)
            if measurement is not None:
                measurement.require_measured_embed(texts, query)
            if (self._receipt is None or not self._session_guard_active or self._session_deadline is None
                    or type(query) is not bool or not isinstance(texts, list) or not texts
                    or type(deadline) not in (int, float) or not math.isfinite(deadline)):
                raise NomicOwnerError("Nomic loaded owner or input unavailable")
            deadline, should_stop, budget = self._bound_operation(deadline, should_stop)
            vectors = []
            wire = measurement.wire_encoding if measurement is not None else None
            raw_digest = hashlib.sha256() if wire is not None else None
            shadow = "candidate_shadow_session_id" in self._receipt
            if shadow and (budget is None or query or measurement is not None):
                raise NomicOwnerError("Nomic shadow requires a budgeted document session")
            batch_size = NOMIC_CPU_HTTP_BATCH_SIZE if shadow and self.cpu_selected else NOMIC_HTTP_BATCH_SIZE
            for start in range(0, len(texts), batch_size):
                batch = texts[start:start + batch_size]
                tokenized = []
                try:
                    for text in batch:
                        request = nomic_tokenize_payload(self.preset, text, query=query)
                        observation = self._request("/tokenize", request, deadline, should_stop)
                        if nomic_token_count(observation) > 512:
                            raise NomicOwnerError("Nomic input exceeds 512 tokens; do not truncate")
                        tokenized.append((request, observation))
                    payload = nomic_embedding_payload(self.preset, batch, query=query, tokenized=tokenized)
                    if wire is not None:
                        payload["encoding_format"] = wire
                except (ValueError, OverflowError) as exc:
                    raise NomicOwnerError("Invalid Nomic tokenizer receipt") from exc
                if shadow:
                    # Other routes admit their own batches in the runner. Shadow
                    # callbacks only know the fitted document rows here.
                    from .auxiliary_execution import admit_auxiliary, auxiliary_call, auxiliary_identity

                    upper_bound = 512 * len(batch)
                    execution = auxiliary_identity(
                        model_digest=self._receipt["model_digest"], provider="llama_cpp",
                        device="cpu" if self.cpu_selected else "cuda:0", payload=payload,
                        contract=NOMIC_OWNED_EXECUTION_PROTOCOL,
                        runtime_version=self._receipt["build_info"], quantization="Q5_K_M")
                    admit_auxiliary(self.config, kind="embedding", model=self.preset.alias,
                                    purpose="document", payload=payload, execution=execution,
                                    input_tokens=upper_bound, resource_counts={"items": len(batch)},
                                    language="und")
                    with auxiliary_call(model=self.preset.logical, kind="embedding", input_tokens=upper_bound):
                        data = self._request("/v1/embeddings", payload, deadline, should_stop)
                else:
                    data = self._request("/v1/embeddings", payload, deadline, should_stop)
                rows = data.get("data")
                if (data.get("model") != self.preset.alias or data.get("object") != "list"
                        or not isinstance(rows, list) or len(rows) != len(batch)):
                    raise NomicOwnerError("Nomic native response envelope mismatch")
                ordered = {}
                raw_ordered = {}
                for row in rows:
                    index = row.get("index") if isinstance(row, dict) else None
                    values = row.get("embedding") if isinstance(row, dict) else None
                    if (type(index) is not int or not 0 <= index < len(batch) or index in ordered
                            or row.get("object") != "embedding"):
                        raise NomicOwnerError("Invalid Nomic native vector row")
                    if wire == "base64":
                        values = _decode_nomic_base64_vector(values)
                    if (not isinstance(values, list) or len(values) != NOMIC_V2_MOE_BASE_DIMENSION
                            or any(not _finite_number(value) for value in values)):
                        raise NomicOwnerError("Invalid Nomic native vector row")
                    try:
                        ordered[index] = truncate_and_normalize_vector(values, NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM)
                        if raw_digest is not None:
                            raw_ordered[index] = struct.pack(f"<{NOMIC_V2_MOE_BASE_DIMENSION}f", *values)
                    except (ValueError, OverflowError, struct.error) as exc:
                        raise NomicOwnerError("Invalid Nomic native vector normalization") from exc
                vectors.extend(ordered[index] for index in range(len(batch)))
                if raw_digest is not None:
                    for index in range(len(batch)):
                        raw_digest.update(raw_ordered[index])
            self._current(deadline, should_stop)
            if budget is not None:
                budget.check("Nomic embedding result")
            if raw_digest is not None:
                normalized_digest = hashlib.sha256()
                for row in vectors:
                    normalized_digest.update(struct.pack(f"<{NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM}f", *row))
                measurement.capture_wire_vectors(len(vectors), raw_digest.hexdigest(), normalized_digest.hexdigest())
            return {"success": True, **self._receipt, "embeddings": vectors,
                    "embedding_backend": "llama_cpp",
                    "embedding_device": "cpu" if getattr(self, "cpu_selected", False) else "cuda:0"}

    def _drain_original_job(self, process: Any) -> bool:
        """Bounded cleanup on only the continuously retained original Job.

        A successful managed Popen was already assigned to this Job before
        resume. Never use a numeric PID, generic tree fallback or close-to-kill
        as positive evidence. Failed Popen's separate reaper stays its owner.
        """
        job = self._owned_job
        try:
            if (not job or self._managed_process is not process
                    or getattr(process, "_local_ai_job_handle", None) is not job):
                return False
            if wait_job_object_empty(job, timeout_ms=0) is not True:
                if (getattr(process, "_local_ai_job_handle", None) is not job
                        or terminate_job_object(job) is not True
                        or wait_job_object_empty(job, timeout_ms=2500) is not True):
                    return False
            if process.poll() is None:
                process.wait(timeout=0.5)
            return (type(process.poll()) is int and self._managed_process is process
                    and getattr(process, "_local_ai_job_handle", None) is job)
        except (OSError, RuntimeError, TypeError, ValueError, subprocess.SubprocessError):
            return False

    def close(self) -> bool:
        """Drain own original Job, persist terminal, remove own marker, then CAS."""
        with self._lock:
            process = self._managed_process
            if process is not None and (not self._session_guard_active or self._session_thread != threading.get_ident()):
                return False
            self._receipt = None
            self._api_key = None
            if self._failed_launch_process is not None:
                # The original reaper can confirm root exit and close a Job,
                # but it supplies no positive whole-Job terminal receipt.
                # Preserve the witness and keep release unconfirmed.
                return False
            if process is None:
                if getattr(self, "cpu_selected", False) and isinstance(self.lease, NomicCpuCapacityLease):
                    no_process = (self._failed_launch_process is None and not self._pid_written
                                  and self._owned_job is None
                                  and find_listening_pid(int(self.preset.url.rsplit(":", 1)[-1])) is None)
                    if no_process:
                        self.cleanup_event.set()
                    released = self.lease.release(cleanup_confirmed=no_process)
                    if released:
                        self._capacity_lease = None
                        self._cpu_cleanup_receipt_id = hashlib.sha256(
                            f"nomic-cpu-no-process:{self.lease.generation}".encode()).hexdigest()
                    return released
                return self.cleanup_event.is_set() and self._capacity_lease is None
            row = self._capacity_lease
            if row is None:
                return False
            try:
                if self._terminal_process is not process:
                    if not self._drain_original_job(process):
                        return False
                    # A returned Popen whose binding failed is still ours to
                    # drain, but its intent cannot become a terminal receipt.
                    if not self._capacity_bound:
                        return False
                    if not getattr(self, "cpu_selected", False) and self.lease.store.record_nomic_terminal(
                            self.lease.token, self.lease.generation, row["lease_id"], row["generation"]) is not True:
                        return False
                    self._terminal_process = process
                elif type(process.poll()) is not int:
                    return False
                # Only close a still-retained handle AFTER store-owned
                # positive Job/root evidence. The canonical helper detaches
                # its finalizer; neither a reused PID nor another Job is used.
                if not self._job_closed:
                    measurement = getattr(self, "_candidate_measurement", None)
                    if measurement is not None:
                        # Observation never authorizes or prevents original cleanup.
                        measurement.capture_peak(process)
                    if (getattr(process, "_local_ai_job_handle", None) is not self._owned_job
                            or not self._owned_job or _release_process_job(process) is not True
                            or getattr(process, "_local_ai_job_handle", None) is not None):
                        return False
                    self._job_closed = True
                if self._pid_written:
                    _ordinary(self.pid_path)
                    if (self._pid_marker_identity is None
                            or model_file_stat_identity(self.pid_path) != self._pid_marker_identity
                            or self.pid_path.read_text(encoding="ascii") != str(process.pid)
                            or model_file_stat_identity(self.pid_path) != self._pid_marker_identity):
                        return False
                    self.pid_path.unlink()
                    self._pid_written = False
                    self._pid_marker_identity = None
                    if self.pid_path.exists() or self.pid_path.is_symlink():
                        return False
                    self._marker_cleaned = True
                # An absent marker that we never positively removed is not
                # an ownership receipt. In particular failed startup before
                # marker publication cannot authorize this capacity release.
                if (not self._marker_cleaned or not self.lease.current()
                        or self.pid_path.exists() or self.pid_path.is_symlink()):
                    return False
                if getattr(self, "cpu_selected", False):
                    if not isinstance(self.lease, NomicCpuCapacityLease) or not self.lease.release(cleanup_confirmed=True):
                        return False
                    self._cpu_cleanup_receipt_id = hashlib.sha256(json.dumps(
                        {"schema": "nomic-cpu-cleanup-v1", "lease_id": self.lease.lease_id,
                         "generation": self.lease.generation, "pid": process.pid,
                         "identity": self._owner_identity, "marker_cleaned": self._marker_cleaned},
                        sort_keys=True, separators=(",", ":")).encode()).hexdigest()
                    if getattr(self, "_cpu_runtime_receipt", None) is not None:
                        self._cpu_runtime_receipt["cleanup_receipt_id"] = self._cpu_cleanup_receipt_id
                        self._cpu_runtime_receipt["cleanup_confirmed"] = True
                elif self.lease.store.release_nomic_terminal_capacity(
                        self.lease.token, self.lease.generation, row["lease_id"], row["generation"]) is not True:
                    return False
            except (OSError, ValueError, RuntimeError, TypeError, KeyError, subprocess.SubprocessError):
                return False
            self._capacity_lease = None
            self._capacity_bound = False
            self._managed_process = None
            self._managed_process_identity = None
            self._terminal_process = None
            self._owned_job = None
            self._owner_identity = None
            self._managed_device = None
            self.cleanup_event.set()
            return True

    # Inherited router lifecycle is not a second start/stop/provision path.
    def is_online(self) -> bool:
        return (self._receipt is not None and self.lease.current()
                and self._owner_identity is not None and self.process_identity() == self._owner_identity
                and self._same_assets())

    def _write_preset(self, **kwargs: Any) -> None:
        raise NomicOwnerError("Nomic direct owner does not write a router preset")

    def _router_start_args(self, *args: Any, **kwargs: Any) -> list[str]:
        raise NomicOwnerError("Nomic direct owner does not start a router")

    def ensure_running(self, **kwargs: Any) -> bool:
        raise NomicOwnerError("Use admitted direct Nomic owner start")

    def provision(self, **kwargs: Any) -> Path:
        raise NomicOwnerError("Nomic owner never provisions or downloads a runtime")

    def stop(self) -> bool:
        return self.close()
