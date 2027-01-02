"""Owned, scheduler-started native Basalt v0.11 provider (one local pack)."""
from __future__ import annotations

from .monotonic_deadline import resident_relevance_stage

import json
import io
import math
import os
import re
import secrets
import socket
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.error import HTTPError, URLError
from urllib.request import Request

import psutil

from .llama_cpp import _cancel_response_on_stop, _open_interruptible_response
from .process_utils import popen_managed, terminate_tree, wait_job_object_empty
from .basalt_resource_guard import (FULL_RESOURCE_SAMPLE_MAX_AGE_SECONDS, ResourceGuard, ResourceIdentityError,
                                    ResourceSample, ResourceTelemetryError, full_resource_sample_age, sample_resources)
from .basalt_transport import native_chat_request_id
from .basalt_profiles import MINICPM_CONTEXTS, mini_native_reserve_mib, MINICPM_PROFILE, mini_native_ready, valid_prefill_chunk

MIB = 1024**2
GIB = 1024**3


@dataclass(frozen=True)
class BasaltConfig:
    executable: Path
    python: Path
    pack: Path
    alias: str
    gpu_index: int = 0
    context: int = 32768
    kv: str = "int8"
    spec: int = 0
    resident_budget_gib: int | None = 6
    ram_cap_bytes: int = 10_000_000_000
    vram_cap_bytes: int = 13 * GIB
    physical_ram_reserve_mib: int = 512
    # Legacy native option reserves Windows commit/host spill capacity, not physical RAM.
    ram_reserve_mib: int = 6144
    vram_reserve_mib: int = 2048
    cuda_dll_dir: Path | None = None
    vision: bool = False
    native_profile: str = "stable"
    prefill_chunk_tokens: int | None = None

    @property
    def commit_reserve_mib(self) -> int:
        """Explicit name for legacy RAM reserve, which gates commit/host spill capacity."""
        return self.ram_reserve_mib


@dataclass(frozen=True)
class BasaltReadiness:
    alias: str
    native_model: str
    architecture: str
    gpu_index: int
    context: int
    plan: dict[str, Any]
    health: dict[str, Any]
    model: dict[str, Any]
    load_seconds: float
    prefill_chunk_tokens: int | None = None


def native_image_metadata(health: Any, model: Any) -> bool:
    """Image input is admitted only by both actual native readiness surfaces."""
    if not isinstance(health, dict) or health.get("images") is not True or not isinstance(model, dict):
        return False
    architecture = model.get("architecture")
    modalities = architecture.get("input_modalities") if isinstance(architecture, dict) else None
    return isinstance(modalities, list) and "image" in modalities


def _nonnegative(obj: dict[str, Any], key: str) -> int:
    value = obj.get(key)
    if type(value) is not int or value < 0:
        raise RuntimeError(f"Invalid Basalt plan field: {key}")
    return value


def _inkling2_pinned_ram_bytes(memory: dict[str, Any]) -> int:
    """Inkling2's plan reports the actual page-locked expert spill, not a file-backed complement."""
    host = memory["host"]
    if not isinstance(host, dict):
        raise RuntimeError("Basalt Inkling2 host memory plan mismatch")
    ram = sum(_nonnegative(host, key) for key in ("expert_bytes", "pinned", "ple", "pageable"))
    if _nonnegative(host, "total") != ram:
        raise RuntimeError("Basalt Inkling2 host memory plan mismatch")
    return ram


def validate_plan(plan: dict[str, Any], cfg: BasaltConfig, physical_available: int, *,
                  verified_inkling2_pinned_spill: bool = False) -> None:
    """Reject native refusal, bad device identity and over-budget planned residency."""
    try:
        memory = plan['memory']; cards = memory['cards']; host = memory['host']; devices = plan['cards']
        if memory['verdict'] not in ('fits', 'ram'):
            raise RuntimeError('Basalt native feasibility verdict refused')
        if len(cards) != 1 or len(devices) != 1:
            raise RuntimeError('Basalt native device count invalid')
        card = cards[0]; device = devices[0]
        if (card['device'] != 0 or device['visible'] != 0 or device['smi'] != cfg.gpu_index
                or memory['context'] != cfg.context or memory['kv'] != cfg.kv):
            raise RuntimeError('Basalt plan device/context mismatch')
        if not isinstance(plan['model'], str) or not plan['model'] or not isinstance(plan['arch'], str) or not plan['arch']:
            raise RuntimeError('Basalt model identity missing')
        # The provider bound this specific architecture to the canonical
        # artifact receipt before starting the dry-run process. Never infer
        # a pinned-spill budget from an unverified architecture label alone.
        if (type(verified_inkling2_pinned_spill) is not bool
                or (plan['arch'] == 'inkling2') != verified_inkling2_pinned_spill
                or (verified_inkling2_pinned_spill and cfg.native_profile != 'stable')):
            raise RuntimeError('Basalt Inkling2 native plan identity unverified')
        advertised_kv = plan.get('kv')
        if cfg.kv == 'nvfp4':
            # v0.11 native plans publish the adapter's supported/default/
            # experimental formats. A matching selected memory.kv string alone
            # is not positive nonexperimental four-bit capability evidence.
            if not isinstance(advertised_kv, dict):
                raise RuntimeError('Basalt native KV mode unsupported')
            supported = advertised_kv.get('supported')
            experimental = advertised_kv.get('experimental')
            default = advertised_kv.get('default')
            if (not isinstance(supported, list) or not isinstance(experimental, list)
                    or not all(isinstance(mode, str) and mode for mode in supported + experimental)
                    or len(set(supported)) != len(supported) or len(set(experimental)) != len(experimental)
                    or not isinstance(default, str) or default not in supported
                    or not set(experimental).issubset(supported)
                    or cfg.kv not in supported or cfg.kv in experimental):
                raise RuntimeError('Basalt native KV mode unsupported')
        elif isinstance(advertised_kv, dict) and 'supported' in advertised_kv:
            supported = advertised_kv['supported']
            if not isinstance(supported, list) or cfg.kv not in supported:
                raise RuntimeError('Basalt native KV mode unsupported')
        used = _nonnegative(card, 'used'); free = _nonnegative(card, 'free')
        reserve = (mini_native_reserve_mib(cfg.context) if cfg.native_profile == MINICPM_PROFILE else cfg.vram_reserve_mib)
        if used > cfg.vram_cap_bytes or free - used < reserve * MIB:
            raise RuntimeError('Basalt VRAM budget/reserve exceeded')
        if verified_inkling2_pinned_spill:
            ram = _inkling2_pinned_ram_bytes(memory)
        else:
            # Legacy resident-budget mode caps the expert complement only.
            ram = _nonnegative(host, 'expert_bytes')
            if cfg.resident_budget_gib is not None:
                ram = min(ram, cfg.resident_budget_gib * GIB)
            ram += sum(_nonnegative(host, key) for key in ('pinned', 'ple', 'pageable'))
        available = min(physical_available, _nonnegative(host, 'available'))
        if ram > cfg.ram_cap_bytes:
            raise RuntimeError('Basalt RAM cap exceeded')
        ram_reserve = cfg.ram_reserve_mib if cfg.native_profile == MINICPM_PROFILE else cfg.physical_ram_reserve_mib
        if available - ram < ram_reserve * MIB:
            raise RuntimeError('Basalt RAM reserve low')
    except (KeyError, TypeError, IndexError) as exc:
        raise RuntimeError('Invalid Basalt native plan') from exc


# Only locally defined failure descriptions may appear in a scheduler error.
# Native output, arbitrary OS error text and command/config paths never do.
_PREPARATION_REASONS = {
    "Basalt model pack missing": "model_pack_missing",
    "Basalt executable missing": "executable_missing",
    "Basalt Python executable missing": "python_executable_missing",
    "Basalt native plan failed": "native_plan_failed",
    "Basalt shared capacity identity mismatch": "native_shared_capacity_identity_mismatch",
    "Basalt shared capacity changed before launch": "native_shared_capacity_changed_before_launch",
    "Basalt shared elastic plan invalid": "native_shared_elastic_plan_invalid",
    "Basalt native memory plan absent": "native_plan_absent",
    "Invalid Basalt native plan": "native_plan_invalid",
    "Basalt native feasibility verdict refused": "native_plan_verdict_refused",
    "Basalt native device count invalid": "native_plan_device_count_invalid",
    "Basalt plan device/context mismatch": "native_plan_identity_mismatch",
    "Basalt model identity missing": "native_plan_identity_missing",
    "Basalt native KV mode unsupported": "native_kv_unsupported",
    "Basalt VRAM budget/reserve exceeded": "native_plan_vram_budget_exceeded",
    "Basalt RAM budget/reserve exceeded": "native_plan_ram_budget_exceeded",
    "Basalt RAM cap exceeded": "native_plan_ram_cap_exceeded",
    "Basalt RAM reserve low": "native_plan_ram_reserve_low",
    "Basalt Inkling2 native plan identity unverified": "native_plan_identity_mismatch",
    "Basalt Inkling2 host memory plan mismatch": "native_plan_invalid",
    "Basalt launcher exited before identity capture": "launcher_exited",
    "Basalt native readiness identity mismatch": "native_identity_mismatch",
    "Basalt native image capability unverified": "native_image_capability_unverified",
    "Basalt readiness HTTP rejected": "native_readiness_http_rejected",
    "Basalt owned server exited before readiness": "owned_server_exited",
    "Basalt native expert cache capacity refused": "native_expert_cache_capacity_refused",
    "Basalt native CUDA allocation failed": "native_cuda_allocation_failed",
    "Basalt native host allocation failed": "native_host_allocation_failed",
    "Basalt native launch option unsupported": "native_launch_option_unsupported",
    "Basalt native model load failed": "native_model_load_failed",
    "Basalt native listener bind failed": "native_listener_bind_failed",
    "Basalt native launcher dependency unavailable": "native_launcher_dependency_unavailable",
    "Basalt owned process could not be stopped": "owned_cleanup_unconfirmed",
}
_RESOURCE_REASONS = frozenset({
    "gpu_identity_changed", "owned_ram_cap_exceeded", "system_physical_ram_reserve_low",
    "system_commit_reserve_low", "device_vram_reserve_low", "device_vram_increment_cap_exceeded",
    "resource_identity_changed", "resource_telemetry_unavailable",
})


def _safe_preparation_error(stage: str, exc: Exception) -> Exception:
    # Preserve exception classes and expose only the existing safe fixed categories.
    def classified(kind: type[Exception], reason: str) -> Exception:
        error = kind(f"Basalt preparation stage={stage} reason={reason}")
        setattr(error, "preparation_stage", stage)
        setattr(error, "preparation_reason", reason)
        return error

    if isinstance(exc, InterruptedError):
        return classified(InterruptedError, "cancelled")
    if isinstance(exc, TimeoutError):
        return classified(TimeoutError, "deadline_expired")
    detail = str(exc)
    reason = _PREPARATION_REASONS.get(detail)
    if isinstance(exc, ResourceIdentityError):
        reason = "resource_identity_changed"
    elif isinstance(exc, ResourceTelemetryError):
        reason = "resource_telemetry_unavailable"
    elif detail in {f"Invalid Basalt plan field: {field}" for field in
                    ("used", "free", "expert_bytes", "pinned", "ple", "pageable", "available", "total")}:
        reason = "native_plan_invalid"
    if reason is None:
        for prefix in ("Basalt resource admission: ", "Basalt resource guard: "):
            if detail.startswith(prefix) and detail[len(prefix):] in _RESOURCE_REASONS:
                reason = detail[len(prefix):]
                break
    if reason is None:
        reason = "os_error" if isinstance(exc, OSError) else "invalid_configuration" if isinstance(exc, ValueError) else "unclassified_failure"
    return classified(RuntimeError, reason)


class _NativeStartupOutput:
    """Drain an owned server pipe. Keep only a fixed startup reason, no log text."""

    _SCAN_LIMIT = 256 * 1024
    _TAIL_LIMIT = 1024

    def __init__(self, stream: Any):
        self._stop_classifying = threading.Event()
        self._capture_lock = threading.Lock()
        self._tail = b""
        self._reason: str | None = None
        self._reader: threading.Thread | None = None
        if isinstance(stream, (io.BufferedIOBase, io.RawIOBase)):
            self._reader = threading.Thread(target=self._drain, args=(stream,),
                name="basalt-startup-output", daemon=True)
            self._reader.start()

    @staticmethod
    def _classify(line: bytes) -> str | None:
        line = line.lower()
        if ((b"expert-cache" in line or b"expert cache" in line) and
                (any(word in line for word in (b"does not fit", b"cannot fit", b"not enough vram", b"won't fit"))
                 or (b"requested" in line and b"only" in line and b"fit" in line and b"reserve" in line))):
            return "Basalt native expert cache capacity refused"
        if any(word in line for word in (b"cuda out of memory", b"cuda_error_out_of_memory",
                                         b"cudaerrormemoryallocation")):
            return "Basalt native CUDA allocation failed"
        if any(word in line for word in (b"unknown option", b"unrecognized option",
                                         b"unknown argument", b"unrecognized argument", b"invalid option")):
            return "Basalt native launch option unsupported"
        if any(word in line for word in (b"failed to load model", b"unable to load model",
                                         b"could not load model", b"failed to open model")):
            return "Basalt native model load failed"
        if any(word in line for word in (b"address already in use", b"failed to bind",
                                         b"cannot bind", b"listen failed")):
            return "Basalt native listener bind failed"
        if any(word in line for word in (b"std::bad_alloc", b"cannot allocate memory",
                                         b"failed to allocate memory", b"host allocation failed")):
            return "Basalt native host allocation failed"
        if b"no module named" in line or b"modulenotfounderror:" in line or b"dll load failed" in line:
            return "Basalt native launcher dependency unavailable"
        return None

    def _drain(self, stream: Any) -> None:
        remaining = self._SCAN_LIMIT
        read = getattr(stream, "read1", stream.read)
        try:
            while chunk := read(4096):
                if not self._stop_classifying.is_set():
                    with self._capture_lock:
                        if not self._stop_classifying.is_set() and remaining > 0 and self._reason is None:
                            bounded = chunk[:remaining]
                            remaining -= len(bounded)
                            lines = (self._tail + bounded).split(b"\n")
                            self._tail = lines.pop()[-self._TAIL_LIMIT:]
                            for line in lines:
                                if reason := self._classify(line[-self._TAIL_LIMIT:]):
                                    self._reason = reason
                                    self._tail = b""
                                    break
                            del bounded, lines
                            if 'line' in locals():
                                del line
                # No captured data survives a blocked next read after readiness.
                del chunk
            with self._capture_lock:
                if not self._stop_classifying.is_set() and self._reason is None:
                    self._reason = self._classify(self._tail)
                self._tail = b""
        except (OSError, ValueError):
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass

    def finish_startup(self) -> None:
        # Publish no raw startup or later request output, and clear even a
        # partial line before the server may receive user requests.
        with self._capture_lock:
            self._stop_classifying.set()
            self._tail = b""

    def failure_detail(self) -> str:
        if self._reader is not None:
            self._reader.join(timeout=.25)
        self.finish_startup()
        return self._reason or "Basalt owned server exited before readiness"


class BasaltRuntime:
    """Explicit start/close; never discovers or adopts foreign listeners/processes."""
    def __init__(self, config: BasaltConfig):
        self.config = config
        self._process: subprocess.Popen[Any] | None = None
        self._process_created_at: float | None = None
        self._temp: tempfile.TemporaryDirectory[str] | None = None
        self._key: str | None = None
        self._port: int | None = None
        self._ready: BasaltReadiness | None = None
        self._lock = threading.RLock()
        self._guard_state_lock = threading.Lock()
        self._guard_stop: threading.Event | None = None
        self._guard_failed = threading.Event()
        self._guard_reason: str | None = None
        self._resource_guard: ResourceGuard | None = None
        self._guard_failure_owner: tuple[Any, float | None, int | None] | None = None
        self._guard_failure_data: dict[str, Any] | None = None
        self._elastic_last_control_sample: tuple[int, int] | None = None

    @property
    def ready(self) -> BasaltReadiness | None:
        return self._ready if (not self._guard_failed.is_set() and self._process is not None
                               and self._process.poll() is None) else None

    @property
    def resource_guard_reason(self) -> str | None:
        return self._guard_reason

    def guard_failure_diagnostic(self, owner: tuple[Any, float | None, int | None]) -> dict[str, Any] | None:
        """Safe last failure of this exact stream generation, including after owned teardown."""
        with self._guard_state_lock:
            recorded = self._guard_failure_owner
            data = self._guard_failure_data
            if (not isinstance(owner, tuple) or len(owner) != 3 or recorded is None or data is None
                    or owner[0] is not recorded[0] or owner[1:] != recorded[1:]):
                return None
            return {**data, "sample": dict(data["sample"]) if data["sample"] is not None else None}

    def resident_capacity_diagnostic(self, context_tokens: int) -> dict[str, Any]:
        """Recent exact owned monitor measurement, never cold baseline or grace."""
        ready = self.ready
        guard, stop = self._resource_guard, self._guard_stop
        owner = self._stream_owner()
        if ready is None or ready.context < context_tokens:
            return {"reason": "native_context_unavailable"}
        if guard is None or stop is None or stop.is_set() or owner[1] is None:
            return {"reason": "native_guard_unavailable"}
        if guard.last_error is not None:
            return {"reason": "native_guard_telemetry_unavailable"}
        sample = guard.last_sample

        def observation_current() -> bool:
            return (self.ready is ready and self._resource_guard is guard
                    and self._guard_stop is stop and not stop.is_set()
                    and self._process is owner[0] and self._process_created_at == owner[1]
                    and self._port == owner[2] and guard.last_error is None
                    and guard.last_sample is sample)
        now = time.monotonic()
        age = full_resource_sample_age(sample, now=now)
        baseline_age = full_resource_sample_age(guard.baseline, now=now)
        data = {"native_vram_free_bytes": sample.vram_free_bytes,
                "native_ram_free_bytes": sample.physical_available_bytes,
                "native_commit_free_bytes": sample.commit_available_bytes,
                "native_owned_rss_bytes": sample.owned_rss_bytes,
                "native_vram_reserve_bytes": guard.vram_reserve_bytes,
                "native_ram_reserve_bytes": guard.physical_ram_reserve_bytes,
                "native_commit_reserve_bytes": guard.commit_reserve_bytes}
        if age is not None and math.isfinite(age * 1000):
            data["native_sample_age_ms"] = int(age * 1000)
        if (age is None or age > FULL_RESOURCE_SAMPLE_MAX_AGE_SECONDS or baseline_age is None
                or sample.oldest_observation_at is None or sample.oldest_observation_at <= guard.baseline.sampled_at):
            reason = "native_guard_sample_stale"
        elif os.name == "nt" and sample.commit_available_bytes is None:
            reason = "native_commit_unavailable"
        elif not observation_current():
            reason = "native_guard_changed"
        else:
            reason = guard.violation(sample) or "native_capacity_available"
            # The monitor may publish a newer immutable measurement, lose
            # telemetry, or retire the owner while we evaluate this sample.
            # Do not positively admit capacity from that superseded snapshot.
            if reason == "native_capacity_available" and not observation_current():
                reason = "native_guard_changed"
        return {"reason": reason, **data}

    def resident_capacity_available(self, context_tokens: int) -> bool:
        return bool(self.resident_capacity_diagnostic(context_tokens)["reason"] == "native_capacity_available")

    def _prepare_resource_guard(self) -> ResourceGuard:
        cfg = self.config
        with self._guard_state_lock:
            self._guard_failure_owner = None
            self._guard_failure_data = None
        baseline = sample_resources(cfg.gpu_index)
        age = full_resource_sample_age(baseline)
        if age is None or age > FULL_RESOURCE_SAMPLE_MAX_AGE_SECONDS:
            raise ResourceTelemetryError("Basalt full resource measurement expired")
        guard = ResourceGuard(baseline, ram_cap_bytes=cfg.ram_cap_bytes, vram_cap_bytes=cfg.vram_cap_bytes,
                              physical_ram_reserve_bytes=cfg.physical_ram_reserve_mib * MIB,
                              commit_reserve_bytes=cfg.commit_reserve_mib * MIB,
                              vram_reserve_bytes=cfg.vram_reserve_mib * MIB)
        reason = guard.violation(baseline)
        if reason:
            self._guard_reason = reason
            raise RuntimeError(f'Basalt resource admission: {reason}')
        with self._guard_state_lock:
            self._guard_failed.clear()
            self._guard_reason = None
            self._resource_guard = guard
        return guard

    def _start_resource_guard(self, guard: ResourceGuard) -> None:
        process = self._process
        created = self._process_created_at
        if process is None or created is None:
            raise RuntimeError('Basalt resource guard requires an owned process')
        stop = threading.Event()
        with self._guard_state_lock:
            self._guard_stop = stop
        owner = (process.pid, created)
        stream_owner = (process, created, self._port)

        def watch() -> None:
            while not stop.is_set() and process.poll() is None:
                reason = guard.check(owner)
                with self._guard_state_lock:
                    if stop.is_set() or self._guard_stop is not stop:
                        return
                    if reason:
                        self._guard_reason = reason
                        if reason in _RESOURCE_REASONS:
                            sample = guard.last_sample
                            measured = isinstance(sample, ResourceSample)
                            fields = ("owned_rss_bytes", "physical_available_bytes", "commit_available_bytes",
                                      "vram_used_bytes", "vram_free_bytes", "vram_total_bytes")
                            sample_data = {key: getattr(sample, key) for key in fields} if measured else None
                            if sample_data is not None:
                                age = full_resource_sample_age(sample)
                                if age is not None and math.isfinite(age * 1000):
                                    sample_data["age_ms_at_failure"] = int(age * 1000)
                            self._guard_failure_owner = stream_owner
                            self._guard_failure_data = {
                                "reason": reason, "owned_generation_verified": True, "cleanup_confirmed": False,
                                "sample_is_trigger": bool(measured and guard.last_error is None and guard.violation(sample) == reason),
                                "sample": sample_data,
                            }
                        self._guard_failed.set()
                if reason:
                    # Only stop this exact owned generation, even if a different
                    # model starts while this monitor is finishing.
                    with self._lock:
                        if self._guard_stop is stop and self._process is process:
                            try:
                                self.close()
                            except RuntimeError:
                                # Keep the owned handle fenced for later cleanup.
                                pass
                            else:
                                with self._guard_state_lock:
                                    if self._guard_failure_owner is stream_owner and self._guard_failure_data is not None:
                                        self._guard_failure_data["cleanup_confirmed"] = self._process is None
                    return
                stop.wait(1.0)

        threading.Thread(target=watch, name='lah-basalt-resource-guard', daemon=True).start()

    def _check_resource_guard(self) -> None:
        if self._guard_failed.is_set():
            raise RuntimeError(f'Basalt resource guard: {self._guard_reason or "unknown"}')

    @property
    def base_url(self) -> str:
        if self._port is None:
            raise RuntimeError('Basalt has not started')
        return f'http://127.0.0.1:{self._port}'

    def _validate_config(self) -> None:
        c = self.config
        for path, missing in ((c.executable, 'Basalt executable missing'),
                              (c.python, 'Basalt Python executable missing'),
                              (c.pack, 'Basalt model pack missing')):
            if not path.is_absolute():
                raise ValueError('Basalt requires explicit existing absolute local files')
            if not path.is_file():
                raise ValueError(missing)
        if c.pack.suffix.lower() != '.basalt' or not re.fullmatch(r'[A-Za-z0-9._:-]+', c.alias):
            raise ValueError('Invalid Basalt pack or alias')
        if c.cuda_dll_dir is not None and (not c.cuda_dll_dir.is_absolute() or not c.cuda_dll_dir.is_dir()):
            raise ValueError('Invalid Basalt CUDA directory')
        if not valid_prefill_chunk(c.prefill_chunk_tokens, c.context):
            raise ValueError('Invalid Basalt prefill chunk')
        if c.native_profile == MINICPM_PROFILE:
            if (c.prefill_chunk_tokens is not None or type(c.context) is not int or c.context not in MINICPM_CONTEXTS or c.kv != 'fp16' or c.spec != 8 or c.vision
                    or c.resident_budget_gib is not None or c.gpu_index != 0
                    or c.ram_cap_bytes > 10_000_000_000 or c.vram_cap_bytes > 12 * GIB
                    or c.ram_reserve_mib < 6144 or c.vram_reserve_mib != 2048
                    or c.cuda_dll_dir is None or not all((c.cuda_dll_dir / 'x64' / dll).is_file()
                        for dll in ('cublas64_13.dll', 'cublasLt64_13.dll', 'cudart64_13.dll'))):
                raise ValueError('Unqualified experimental MiniCPM native settings')
        elif c.native_profile != 'stable' or type(c.resident_budget_gib) is not int or c.resident_budget_gib <= 0:
            raise ValueError('Invalid Basalt native profile or resident budget')
        if (c.gpu_index < 0 or c.context <= 0 or c.spec < 0
                or min(c.ram_cap_bytes, c.vram_cap_bytes, c.physical_ram_reserve_mib,
                       c.commit_reserve_mib, c.vram_reserve_mib) <= 0):
            raise ValueError('Invalid Basalt resource settings')

    def _environment(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if not re.search(r'(TOKEN|API_KEY|HF_HOME|HUGGING_FACE_HUB_TOKEN)', k, re.I)}
        if self.config.cuda_dll_dir:
            env['PATH'] = str(self.config.cuda_dll_dir) + os.pathsep + env.get('PATH', '')
        if self.config.native_profile == MINICPM_PROFILE:
            # Exact portable CUDA bin/x64 layout; don't import a different
            # installed Basalt Python package or a stale cached bytecode file.
            root = self.config.executable.resolve().parent.parent
            cuda = self.config.cuda_dll_dir
            if cuda is None:
                raise ValueError("Basalt CUDA DLL directory required")
            env['PATH'] = str(cuda / 'x64') + os.pathsep + env['PATH']
            env['CUDA_PATH'] = str(cuda.parent)
            env['PYTHONPATH'] = str(root)
            env['PYTHONNOUSERSITE'] = '1'
            if self._temp is not None:
                env['PYTHONPYCACHEPREFIX'] = str(Path(self._temp.name) / 'pycache')
            env['PYTHONDONTWRITEBYTECODE'] = '1'
        env.update(CUDA_VISIBLE_DEVICES=str(self.config.gpu_index), HF_HUB_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1')
        return env

    def _entry(self, plan: dict[str, Any] | None = None, *, reserve_mib: int | None = None,
               elastic: bool = False, expert_cache: int | None = None) -> dict[str, Any]:
        c = self.config
        if c.native_profile == MINICPM_PROFILE:
            return {'model': str(c.pack), 'alias': c.alias, 'gpu': 0, 'kv': c.kv,
                    'max-context': c.context, 'ram-reserve-mib': c.ram_reserve_mib,
                    'vram-reserve-mib': mini_native_reserve_mib(c.context), 'prompt-cache': 0, 'spec': c.spec,
                    'stall-seconds': 120, 'suffix-draft': 0}
        # PLE is an architecture-specific n-gram/Engram setting. The initial
        # native plan uses its model's default (Qwen4 direct); only replay a
        # mode that the successful native plan actually reported.
        host = plan.get('memory', {}).get('host', {}) if isinstance(plan, dict) else {}
        ple_mode = host.get('ple_mode') if isinstance(host, dict) else None
        return {'model': str(c.pack), 'alias': c.alias, 'gpu': 0, 'kv': c.kv, 'max-context': c.context,
                'max-running': 1, **({'ple-io': ple_mode} if ple_mode in ('direct', 'ram') else {}),
                'resident-budget-gib': c.resident_budget_gib,
                'ram-reserve-mib': c.physical_ram_reserve_mib, 'vram-reserve-mib': c.vram_reserve_mib if reserve_mib is None else reserve_mib,
                'prompt-cache': 0, 'spec': c.spec, 'vision': 'dynamic' if c.vision else 'off',
                **({'vram-elastic': True} if elastic else {}),
                **({'expert-cache': expert_cache} if expert_cache is not None else {}),
                **({'prefill': c.prefill_chunk_tokens} if c.prefill_chunk_tokens is not None else {}),
                # Native tokenizer settles the answer cap against actual template + context slack.
                'fit-max-tokens': True, 'stall-seconds': 120}

    def _spawn(self, args: list[str], output: Any) -> subprocess.Popen[Any]:
        return popen_managed(args, cwd=str(self.config.executable.parent.parent), env=self._environment(),
                             stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT)

    @staticmethod
    def _check(deadline: float, cancelled: Callable[[], bool] | None) -> None:
        if cancelled is not None and cancelled():
            raise InterruptedError('Basalt operation cancelled')
        if time.monotonic() >= deadline:
            raise TimeoutError('Basalt operation deadline expired')

    def _plan(self, directory: Path, deadline: float, cancelled: Callable[[], bool] | None, *,
              reserve_mib: int | None = None, shared_model_budget: int | None = None,
              elastic: bool = False, verified_inkling2_pinned_spill: bool = False) -> dict[str, Any]:
        if type(verified_inkling2_pinned_spill) is not bool:
            raise RuntimeError("Basalt Inkling2 native plan identity unverified")
        e = self._entry(reserve_mib=reserve_mib, elastic=elastic)
        args = [str(self.config.executable), '--model', e['model'], '--serve', '--gpu', '0']
        flags = ('kv', 'max-context', 'max-running', 'resident-budget-gib', 'ram-reserve-mib',
                 'vram-reserve-mib', 'prompt-cache', 'spec', 'suffix-draft', 'prefill')
        for name in (name for name in flags if name in e):
            args += ['--' + name, str(e[name])]
        if elastic:
            args += ['--vram-elastic']
        args += ['--gpu-plan']
        if self.config.vision:
            args += ['--vision', e['vision']]
        log = directory / 'plan.txt'
        with log.open('wb') as output:
            self._process = self._spawn(args, output)
            while self._process.poll() is None:
                self._check(deadline, cancelled)
                time.sleep(.1)
            if self._process.returncode:
                raise RuntimeError('Basalt native plan failed')
        if (os.name == "nt" and (elastic or getattr(self._process, "_local_ai_job_handle", None))
                and not self._retire_exited_windows_job(self._process)):
            raise RuntimeError('Basalt owned process could not be stopped')
        self._process = None
        plan = None
        for line in log.read_text(encoding='utf-8', errors='replace').splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and isinstance(row.get('memory'), dict):
                plan = row
        if plan is None:
            raise RuntimeError('Basalt native memory plan absent')
        checked_cfg = (replace(self.config, vram_reserve_mib=reserve_mib,
            vram_cap_bytes=min(self.config.vram_cap_bytes, shared_model_budget))
            if reserve_mib is not None and shared_model_budget is not None else self.config)
        validate_plan(plan, checked_cfg, psutil.virtual_memory().available,
                      **({"verified_inkling2_pinned_spill": True} if verified_inkling2_pinned_spill else {}))
        if self.config.native_profile == MINICPM_PROFILE and (plan.get('arch') != 'minicpm5' or plan.get('spec') != 8):
            raise RuntimeError('Basalt native readiness identity mismatch')
        return plan

    def _verify_native_prefill(self) -> None:
        """Check explicit chunk reached the exact owned engine once, before readiness."""
        chunk = self.config.prefill_chunk_tokens
        if chunk is None:
            return
        if self._process is None or self._process_created_at is None or not self._owns_listener():
            raise RuntimeError('Basalt native prefill ownership unavailable')
        root = psutil.Process(self._process.pid)
        candidates = []
        for child in root.children(recursive=True):
            try:
                args = child.cmdline()
                if (child.is_running() and child.create_time() >= self._process_created_at
                        and self._same_path(child.exe(), self.config.executable)
                        and '--serve' in args and '--model' in args):
                    if (not self._same_path(self._flag_path(args, '--model'), self.config.pack)
                            or self._flag_path(args, '--prefill') != str(chunk)):
                        raise RuntimeError('Basalt native prefill or pack mismatch')
                    candidates.append(child.pid)
            except psutil.NoSuchProcess:
                continue
        if len(candidates) != 1 or not self._owns_listener():
            raise RuntimeError('Basalt native prefill identity unverified')

    def _capture_process_identity(self) -> None:
        if self._process is None or self._process.poll() is not None:
            raise RuntimeError('Basalt launcher exited before identity capture')
        owner = psutil.Process(self._process.pid)
        self._process_created_at = owner.create_time()

    @staticmethod
    def _same_path(actual: str, expected: Path) -> bool:
        return os.path.normcase(os.path.abspath(actual)) == os.path.normcase(os.path.abspath(expected))

    @staticmethod
    def _flag_path(args: list[str], flag: str) -> str:
        if args.count(flag) != 1:
            raise ValueError('Missing or ambiguous native launch argument')
        index = args.index(flag)
        if index + 1 >= len(args):
            raise ValueError('Missing native launch argument value')
        return args[index + 1]

    def _owned_listener_pid(self, pid: int) -> bool:
        """Basalt v0.11 starts its Python HTTP server as an owned descendant.

        Check an unbroken, creation-time-bounded ancestry to our retained process
        handle and the exact private server invocation, never a process name or
        live port by itself. A venv redirector can have a base-Python exe while
        argv[0] remains the configured venv executable.
        """
        if self._process is None or self._process_created_at is None or self._temp is None:
            return False
        root = psutil.Process(self._process.pid)
        if root.create_time() != self._process_created_at or not self._same_path(root.exe(), self.config.executable):
            return False
        target = psutil.Process(pid)
        created = target.create_time()
        if created < self._process_created_at or not target.is_running():
            return False
        args = target.cmdline()
        directory = Path(self._temp.name)
        if not (self._same_path(self._flag_path(args, '--config'), directory / 'config.json')
                and self._same_path(self._flag_path(args, '--api-key-file'), directory / 'api-key')):
            return False
        if pid == root.pid:
            return created == self._process_created_at and 'serve' in args
        if not args or not self._same_path(args[0], self.config.python):
            return False
        if '-m' not in args or args.index('-m') + 1 >= len(args) or args[args.index('-m') + 1] != 'serve.server':
            return False
        if not self._same_path(self._flag_path(args, '--engine-bin'), self.config.executable):
            return False
        seen = {pid}
        child = target
        for _ in range(32):
            parent = child.parent()
            if parent is None or parent.pid in seen or parent.create_time() > child.create_time():
                return False
            if parent.pid == root.pid:
                return (parent.create_time() == self._process_created_at
                        and target.is_running() and target.create_time() == created
                        and self._process.poll() is None)
            seen.add(parent.pid)
            child = parent
        return False

    @resident_relevance_stage("listener_identity")
    def _owns_listener(self) -> bool:
        process = self._process
        if process is None or process.poll() is not None:
            return False
        try:
            listeners = [c for c in psutil.net_connections(kind='tcp') if c.status == psutil.CONN_LISTEN
                         and c.laddr and c.laddr.port == self._port]
            if not listeners or any(not c.laddr or c.laddr[0] != '127.0.0.1' or type(c.pid) is not int for c in listeners):
                return False
            pids = {c.pid for c in listeners if c.pid is not None}
            return len(pids) == 1 and self._owned_listener_pid(next(iter(pids)))
        except (psutil.Error, OSError, ValueError, IndexError, TypeError):
            return False

    @contextmanager
    def _open(self, path: str, body: dict[str, Any] | None, deadline: float, should_stop: Any, on_dispatch: Any = None,
              owner_guard: Callable[[], bool] | None = None) -> Iterator[Any]:
        control = path == '/v1/answer_now' and owner_guard is not None and isinstance(body, dict) and set(body) == {'request_id'}
        elastic_control = (owner_guard is not None and getattr(self, '_elastic_capacity_requested', False) is True
            and ((path == '/v1/status' and body is None) or (path == '/v1/vram' and isinstance(body, dict)
                and set(body) == {'reserve_mib'} and type(body['reserve_mib']) is int
                and body['reserve_mib'] >= self.config.vram_reserve_mib)))
        if not control and not elastic_control and path not in ('/health', '/v1/models', '/v1/chat/completions', '/v1/completions'):
            raise ValueError('Unsupported Basalt endpoint')
        from .monotonic_deadline import current_resident_relevance_deadline
        relevance_deadline = current_resident_relevance_deadline()
        if relevance_deadline is not None:
            deadline = min(deadline, relevance_deadline.deadline)
        self._check_resource_guard()
        original_stop = should_stop
        should_stop = lambda: self._guard_failed.is_set() or bool(original_stop and original_stop())
        url = self.base_url + path
        key = self._key
        if key is None or (owner_guard is not None and not owner_guard()) or not self._owns_listener():
            raise RuntimeError('Basalt owned listener unavailable')
        sent = False

        def before_send(target: str, peer: Any) -> None:
            nonlocal sent
            self._check_resource_guard()
            if (sent or target != url or tuple(peer[:2]) != ('127.0.0.1', self._port)
                    or (owner_guard is not None and not owner_guard()) or not self._owns_listener()):
                raise RuntimeError('Basalt route identity changed')
            sent = True

        request = Request(url, data=None if body is None else json.dumps(body).encode(),
                          headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
        with _open_interruptible_response(request, deadline, should_stop, before_send=before_send, on_dispatch=on_dispatch) as response:
            with _cancel_response_on_stop(response, should_stop, deadline):
                yield response

    @contextmanager
    def open_stream(self, path: str, body: dict[str, Any], *, deadline: float, should_stop: Any = None,
                    on_dispatch: Any = None, expected_owner: tuple[Any, float | None, int | None] | None = None,
                    authority_guard: Callable[[], bool] | None = None) -> Iterator[Any]:
        if self.ready is None:
            raise RuntimeError('Basalt is not ready')
        if path not in ('/v1/chat/completions', '/v1/completions') or body.get('model') != self.config.alias:
            raise ValueError('Basalt stream requires exact configured model alias')
        owner = expected_owner if expected_owner is not None else self._stream_owner()
        def current() -> bool:
            return self._same_stream_owner(owner) and (authority_guard is None or authority_guard())
        if not current():
            raise RuntimeError("Basalt route identity changed")
        with self._open(path, body, deadline, should_stop, on_dispatch, owner_guard=current) as response:
            if path == '/v1/chat/completions':
                response._lah_basalt_stream_owner = owner
            try:
                yield response
            finally:
                if path == '/v1/chat/completions':
                    response._lah_basalt_stream_owner = None

    def _stream_owner(self) -> tuple[Any, float | None, int | None]:
        return self._process, self._process_created_at, self._port

    def _same_stream_owner(self, owner: tuple[Any, float | None, int | None] | None) -> bool:
        if owner is None:
            return False
        return (self.ready is not None and self._process is owner[0] and owner[1] is not None
                and self._process_created_at == owner[1] and self._port == owner[2])

    def answer_now_for(self, response: Any, request_id: str | None, *, deadline: float,
                       should_stop: Any = None) -> Callable[[], str] | None:
        """One control only for this owned chat response; never starts another generation."""
        owner = getattr(response, '_lah_basalt_stream_owner', None)
        if (not request_id or native_chat_request_id(response) != request_id or not isinstance(owner, tuple)
                or len(owner) != 3 or not self._same_stream_owner(owner)):
            return None
        attempted = False

        def exact_stream() -> bool:
            return (getattr(response, '_lah_basalt_stream_owner', None) is owner
                    and self._same_stream_owner(owner))

        def answer_now() -> str:
            nonlocal attempted
            if attempted:
                return 'not_sent'
            attempted = True
            if not exact_stream() or time.monotonic() >= deadline or (should_stop and should_stop()):
                return 'not_sent'
            try:
                with self._open('/v1/answer_now', {'request_id': request_id}, min(deadline, time.monotonic() + 1),
                                should_stop, owner_guard=exact_stream) as reply:
                    raw = reply.read(4097)
                    result = json.loads(raw) if len(raw) <= 4096 else None
                return ('acknowledged' if isinstance(result, dict) and result.get('object') == 'answer_now'
                        and result.get('request_id') == request_id and result.get('state') == 'thinking' else 'unconfirmed')
            except HTTPError as exc:
                status = exc.code
                try:
                    exc.close()
                except OSError:
                    pass
                return 'not_found' if status == 404 else 'refused' if status == 409 else 'unconfirmed'
            except Exception:
                return 'unconfirmed'  # original SSE remains the authority, never retry control

        return answer_now

    def request_elastic_vram_reserve(self, reserve_mib: int, *, observed_free_bytes: int,
                                     deadline: float, idle_guard: Callable[[], bool]) -> dict[str, Any] | None:
        """One owned, scheduler-idle shrink; an applied response is not a physical free-memory receipt."""
        with self._lock:
            ready = self.ready
            owner = self._stream_owner()
            minimum = max(self.config.vram_reserve_mib, getattr(self, '_elastic_start_reserve_mib', 0),
                          getattr(self, '_elastic_last_applied_reserve_mib', 0))
            if (ready is None or not getattr(self, '_elastic_capacity_requested', False)
                    or getattr(self, '_elastic_control_uncertain', False)
                    or self.config.native_profile != 'stable' or type(reserve_mib) is not int
                    or reserve_mib < minimum or type(observed_free_bytes) is not int or observed_free_bytes < 0
                    or time.monotonic() >= deadline):
                return None
            previous = getattr(self, '_elastic_last_control_sample', None)
            if previous is not None and previous[0] == reserve_mib and abs(previous[1] - observed_free_bytes) < MIB:
                return None  # Same target and physical observation, no repeated control.

            def exact_idle() -> bool:
                return self.ready is ready and self._same_stream_owner(owner) and idle_guard()

            if not exact_idle():
                return None
            sent = False
            def dispatched(_started: float) -> None:
                nonlocal sent
                sent = True
            def stopped() -> bool:
                return not exact_idle()
            try:
                with self._open('/v1/vram', {'reserve_mib': reserve_mib}, deadline, stopped,
                                on_dispatch=dispatched, owner_guard=exact_idle) as response:
                    sent = True
                    code = getattr(response, 'status', None)
                    data = response.read(16385)
                self._elastic_last_control_sample = (reserve_mib, observed_free_bytes)
                result = json.loads(data) if len(data) <= 16384 else None
                if code != 200 or not isinstance(result, dict) or result.get('status') != 'ok' or not exact_idle():
                    # 202 may queue a future effect; asleep/not-loaded do not prove reclamation.
                    self._elastic_control_uncertain = True
                    return None
                figures: dict[str, Any] = {key: result.get(key) for key in ('vram_free_mib', 'expert_cache_mib', 'expert_cache_full_mib', 'expert_slots')}
                if (any(type(value) not in (int, float) or not math.isfinite(value) or value < 0 for value in figures.values())
                        or type(figures['expert_slots']) is not int
                        or figures['expert_cache_mib'] > figures['expert_cache_full_mib']):
                    self._elastic_control_uncertain = True
                    return None
                with self._open('/v1/status', None, deadline, stopped, owner_guard=exact_idle) as response:
                    code = getattr(response, 'status', None)
                    data = response.read(65537)
                status = json.loads(data) if len(data) <= 65536 else None
                vram = status.get('vram') if isinstance(status, dict) else None
                applied = vram.get('applied') if isinstance(vram, dict) else None
                if (code != 200 or not isinstance(vram, dict) or not {'pending', 'error', 'applied'} <= vram.keys()
                        or vram['pending'] is not None or vram['error'] is not None or not isinstance(applied, dict)
                        or type(applied.get('reserve_mib')) is not int or applied['reserve_mib'] != reserve_mib
                        or not exact_idle()):
                    self._elastic_control_uncertain = True
                    return None
                self._elastic_last_applied_reserve_mib = reserve_mib
                return {'status': 'applied', 'reserve_mib': reserve_mib, **figures}
            except Exception:
                if sent:
                    self._elastic_control_uncertain = True
                return None

    def request_json(self, path: str, body: dict[str, Any] | None = None, timeout: float = 10,
                     should_stop: Any = None) -> dict[str, Any]:
        if body is not None and body.get('model') != self.config.alias:
            raise ValueError('Basalt request requires exact configured model alias')
        with self._open(path, body, time.monotonic() + timeout, should_stop) as response:
            result = json.load(response)
        if not isinstance(result, dict):
            raise RuntimeError('Invalid Basalt JSON response')
        return result

    def start(self, cancelled: Callable[[], bool] | None = None, timeout: float = 300, *,
              capacity_grant: Any | None = None, verified_inkling2_pinned_spill: bool = False) -> BasaltReadiness:
        if type(verified_inkling2_pinned_spill) is not bool:
            raise RuntimeError("Basalt Inkling2 native plan identity unverified")
        with self._lock:
            if self.ready is not None:
                return self.ready
            self.close()
            try:
                self._validate_config()
            except Exception as exc:
                # No native process or generation has been started at this point.
                error = _safe_preparation_error("configuration", exc)
                setattr(error, "operation_not_started", True)
                raise error from None
            started = time.monotonic(); deadline = started + timeout
            self._check(deadline, cancelled)
            self._temp = tempfile.TemporaryDirectory(prefix='lah-basalt-')
            directory = Path(self._temp.name)
            stage = "native_plan"
            startup_output = None
            try:
                plan_options: dict[str, Any] = (
                    {"verified_inkling2_pinned_spill": True} if verified_inkling2_pinned_spill else {}
                )
                before = None
                if capacity_grant is not None:
                    from .basalt_capacity import NativeCapacityGrant, NATIVE_ELASTIC_STARTUP_HEADROOM_BYTES
                    if (not isinstance(capacity_grant, NativeCapacityGrant) or self.config.native_profile != "stable"
                            or self.config.gpu_index != 0 or capacity_grant.context_tokens != self.config.context
                            or capacity_grant.kv != self.config.kv
                            or not 0 < capacity_grant.model_budget_bytes <= self.config.vram_cap_bytes
                            or capacity_grant.reserve_bytes != self.config.vram_reserve_mib * MIB):
                        raise RuntimeError('Basalt shared capacity identity mismatch')
                    # An explicit expert count is not clamped on actual serve.
                    # Plan one native elastic segment below the leased maximum,
                    # then allow that same segment as startup slack at launch.
                    # Merely rounding the exact plan's used bytes to a MiB reserve
                    # could otherwise leave one byte too little to honor its count.
                    before = sample_resources(self.config.gpu_index)
                    # Even when the base reserve dominates the lease cap, leave
                    # one entire startup segment beyond that physical reserve.
                    plan_budget = min(capacity_grant.model_budget_bytes,
                        before.vram_free_bytes - capacity_grant.reserve_bytes) - NATIVE_ELASTIC_STARTUP_HEADROOM_BYTES
                    if plan_budget <= 0:
                        raise RuntimeError('Basalt shared capacity changed before launch')
                    reserve = max(self.config.vram_reserve_mib,
                        (before.vram_free_bytes - plan_budget + MIB - 1) // MIB)
                    plan_options.update(reserve_mib=reserve, shared_model_budget=plan_budget, elastic=True)
                plan = self._plan(directory, min(deadline, started + 90), cancelled, **plan_options)
                self._check(deadline, cancelled)
                stage = "resource_admission"
                guard = self._prepare_resource_guard()
                admitted_baseline = guard.baseline
                # A pinned spill cannot use the page file. Recheck the same
                # full plan against the existing fresh pre-launch RAM sample.
                if (verified_inkling2_pinned_spill
                        and admitted_baseline.physical_available_bytes - _inkling2_pinned_ram_bytes(plan["memory"])
                        < self.config.ram_reserve_mib * MIB):
                    raise RuntimeError("Basalt RAM reserve low")
                entry_options: dict[str, Any] = {}
                if capacity_grant is not None:
                    current = admitted_baseline
                    card = plan['memory']['cards'][0]
                    required = _nonnegative(card, 'used')
                    try:
                        experts, kv = card['experts'], card['kv']
                        count, full = _nonnegative(experts, 'count'), _nonnegative(experts, 'full')
                        expert_bytes = _nonnegative(experts, 'bytes')
                        kv_bytes, full_kv = _nonnegative(kv, 'bytes'), _nonnegative(kv, 'full')
                        if (count > full or expert_bytes > required or (count > 0 and expert_bytes <= 0)
                                or kv_bytes <= 0 or kv_bytes != full_kv or kv_bytes > required):
                            raise RuntimeError('Basalt shared elastic plan invalid')
                    except (KeyError, TypeError, RuntimeError) as exc:
                        raise RuntimeError('Basalt shared elastic plan invalid') from exc
                    bound = required + NATIVE_ELASTIC_STARTUP_HEADROOM_BYTES
                    if (before is None or (before.gpu_index, before.gpu_uuid, before.vram_total_bytes) !=
                            (current.gpu_index, current.gpu_uuid, current.vram_total_bytes)
                            or required <= 0 or bound > capacity_grant.model_budget_bytes
                            or current.vram_free_bytes < bound + capacity_grant.reserve_bytes):
                        raise RuntimeError('Basalt shared capacity changed before launch')
                    # Round against the bound INCLUDING slack, not the packed plan.
                    # The ceiling keeps actual permitted model bytes <= the lease.
                    # A full segment minus at most one MiB remains for startup.
                    launch_reserve = max(self.config.vram_reserve_mib,
                        (current.vram_free_bytes - bound + MIB - 1) // MIB)
                    launch_budget = current.vram_free_bytes - launch_reserve * MIB
                    if (not required < launch_budget <= bound
                            or not capacity_grant.bind(required, current,
                                startup_headroom_bytes=NATIVE_ELASTIC_STARTUP_HEADROOM_BYTES)):
                        raise RuntimeError('Basalt shared capacity changed before launch')
                    entry_options.update(reserve_mib=launch_reserve, elastic=True, expert_cache=count)
                self._check(deadline, cancelled)
                stage = "native_launch"
                with socket.socket() as sock:
                    sock.bind(('127.0.0.1', 0)); self._port = sock.getsockname()[1]
                self._key = secrets.token_urlsafe(32)
                key_file = directory / 'api-key'; key_file.write_text(self._key, encoding='utf-8')
                config_file = directory / 'config.json'
                config_file.write_text(json.dumps({'version': 2, 'models': [self._entry(plan, **entry_options)], 'server': {
                    'host': '127.0.0.1', 'port': self._port, 'health-loading': 503}}), encoding='utf-8')
                # Config preparation can wait. At the physical serve boundary,
                # reuse the same admitted sample, not a new unbound observation.
                self._check(deadline, cancelled)
                now = time.monotonic()
                age = full_resource_sample_age(admitted_baseline, now=now)
                if (guard.baseline is not admitted_baseline or age is None
                        or age > FULL_RESOURCE_SAMPLE_MAX_AGE_SECONDS):
                    raise ResourceTelemetryError("Basalt full resource measurement expired")
                # The scheduler's existing shared native bind accepts GPU
                # observations for at most two seconds; retain that bound.
                if capacity_grant is not None and not 0 <= now - admitted_baseline.sampled_at <= 2.0:
                    raise ResourceTelemetryError("Basalt GPU resource measurement expired")
                stage = "native_launch"
                self._process = self._spawn([str(self.config.executable), 'serve', '--config', str(config_file),
                                             '--python', str(self.config.python), '--api-key-file', str(key_file)],
                                             subprocess.PIPE if capacity_grant is not None else subprocess.DEVNULL)
                stage = "native_readiness"
                if capacity_grant is not None:
                    startup_output = _NativeStartupOutput(getattr(self._process, 'stdout', None))
                try:
                    self._capture_process_identity()
                except RuntimeError:
                    if startup_output is not None and self._process.poll() is not None:
                        raise RuntimeError(startup_output.failure_detail()) from None
                    raise
                self._start_resource_guard(guard)
                while self._process.poll() is None:
                    self._check_resource_guard()
                    self._check(deadline, cancelled)
                    if self._owns_listener():
                        try:
                            health = self.request_json('/health', timeout=min(5, deadline-time.monotonic()), should_stop=cancelled)
                            if health.get('loaded') is True:
                                models = self.request_json('/v1/models', timeout=min(5, deadline-time.monotonic()), should_stop=cancelled)
                                data = models.get('data', [])
                                if (health.get('service') != 'basalt' or health.get('api_key') is not True
                                        or health.get('model') != self.config.alias or health.get('max_context') != self.config.context
                                        or len(data) != 1 or data[0].get('id') != self.config.alias
                                        or data[0].get('owned_by') != 'basalt' or data[0].get('status', {}).get('value') != 'loaded'
                                        or data[0].get('context_length') != self.config.context
                                        or data[0].get('basalt', {}).get('gpu_ids') != [0]
                                        or data[0].get('basalt', {}).get('kv') != self.config.kv):
                                    raise RuntimeError('Basalt native readiness identity mismatch')
                                if self.config.native_profile == MINICPM_PROFILE and not mini_native_ready(health, data[0]):
                                    raise RuntimeError('Basalt native readiness identity mismatch')
                                if self.config.vision and not native_image_metadata(health, data[0]):
                                    raise RuntimeError('Basalt native image capability unverified')
                                self._verify_native_prefill()
                                self._check_resource_guard()
                                if startup_output is not None:
                                    startup_output.finish_startup()
                                self._elastic_capacity_requested = capacity_grant is not None
                                self._elastic_start_reserve_mib = entry_options.get('reserve_mib', 0)
                                self._ready = BasaltReadiness(self.config.alias, plan['model'], plan['arch'], self.config.gpu_index,
                                                              self.config.context, plan, health, data[0], time.monotonic()-started,
                                                              self.config.prefill_chunk_tokens)
                                return self._ready
                        except HTTPError as exc:
                            if exc.code != 503:
                                raise RuntimeError('Basalt readiness HTTP rejected') from None
                        except (URLError, ConnectionError, OSError):
                            self._check(deadline, cancelled)
                    time.sleep(.2)
                # A guard-triggered exit is not an unexplained launcher crash.
                self._check_resource_guard()
                raise RuntimeError(startup_output.failure_detail() if startup_output is not None
                                   else 'Basalt owned server exited before readiness')
            except BaseException as exc:
                if startup_output is not None:
                    startup_output.finish_startup()
                try:
                    exited_job_confirmed = self.close()
                except Exception as cleanup:
                    raise _safe_preparation_error("cleanup", cleanup) from None
                if isinstance(exc, Exception):
                    error = _safe_preparation_error(stage, exc)
                    # These stages finish before serving. Later failures remain
                    # uncertain unless this exact retained Job was drained.
                    if getattr(error, "preparation_reason", None) == "owned_cleanup_unconfirmed":
                        error = _safe_preparation_error("cleanup", exc)
                    elif stage in {"configuration", "native_plan", "resource_admission"}:
                        setattr(error, "operation_not_started", True)
                    elif (stage == "native_readiness" and exited_job_confirmed is True
                            and getattr(error, "preparation_reason", None) == "owned_server_exited"
                            and capacity_grant is not None):
                        setattr(error, "native_cleanup_grant", capacity_grant)
                    raise error from None
                raise

    def _retire_exited_windows_job(self, process: subprocess.Popen[Any] | None) -> bool:
        """Verify and close only the retained Job, not a recycled leader PID."""
        if os.name != "nt" or process is None or self._process is not process:
            return False
        handle = getattr(process, "_local_ai_job_handle", None)
        try:
            return bool(handle and process.poll() is not None
                        and wait_job_object_empty(handle, timeout_ms=0)
                        and self._process is process
                        and getattr(process, "_local_ai_job_handle", None) is handle
                        and terminate_tree(process.pid, process_handle=process, grace_seconds=3))
        except (OSError, RuntimeError, TypeError, ValueError):
            return False

    def close(self) -> bool:
        with self._lock:
            with self._guard_state_lock:
                if self._guard_stop is not None:
                    self._guard_stop.set()
                self._guard_stop = None
            self._ready = None
            self._elastic_capacity_requested = False
            self._elastic_start_reserve_mib = self._elastic_last_applied_reserve_mib = 0
            self._elastic_last_control_sample = None
            self._elastic_control_uncertain = False
            process = self._process
            exited_job_confirmed = False
            if process is not None:
                if process.poll() is None:
                    if not terminate_tree(process.pid, process_handle=process, grace_seconds=3):
                        raise RuntimeError('Basalt owned process could not be stopped')
                elif os.name == "nt" and getattr(process, "_local_ai_job_handle", None):
                    exited_job_confirmed = self._retire_exited_windows_job(process)
                    if not exited_job_confirmed:
                        raise RuntimeError('Basalt owned process could not be stopped')
            self._process = None
            self._process_created_at = None
            self._key = None; self._port = None
            if self._temp is not None:
                self._temp.cleanup(); self._temp = None
            return exited_job_confirmed
