"""Fresh physical measurements for an owned Basalt runtime, never process control."""
from __future__ import annotations

from dataclasses import dataclass
import math
import os
import shutil
import time

import psutil

from .hardware import _run, _windows_commit_available_bytes

MIB = 1024**2
FULL_RESOURCE_SAMPLE_MAX_AGE_SECONDS = 3.0


class ResourceTelemetryError(RuntimeError):
    """A measurement is unavailable; an estimate must not replace it."""


class ResourceIdentityError(ResourceTelemetryError):
    """The process or GPU identity is no longer the expected resource."""


@dataclass(frozen=True)
class ResourceSample:
    gpu_index: int
    gpu_uuid: str
    vram_used_bytes: int
    vram_free_bytes: int
    vram_total_bytes: int
    owned_rss_bytes: int
    physical_available_bytes: int
    commit_available_bytes: int | None
    sampled_at: float  # Lower bound of GPU observation, for GPU-only leases.
    oldest_observation_at: float | None = None  # Whole resource acquisition lower bound.


def full_resource_sample_age(sample: ResourceSample, *, now: float | None = None) -> float | None:
    """Age of the oldest host/process/GPU observation, never inferred from GPU freshness."""
    def timestamp(value: object) -> float | None:
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return None
        try:
            number = float(value)
        except (OverflowError, ValueError):
            return None
        return number if math.isfinite(number) else None

    oldest = timestamp(getattr(sample, "oldest_observation_at", None))
    gpu = timestamp(getattr(sample, "sampled_at", None))
    current = timestamp(time.monotonic() if now is None else now)
    if oldest is None or gpu is None or current is None or not oldest <= gpu <= current:
        return None
    age = current - oldest
    return age if math.isfinite(age) else None


def _nvidia_memory(index: int) -> tuple[str, int, int, int]:
    """Read exact physical NVIDIA index and UUID, not the first cached device."""
    if type(index) is not int or index < 0:
        raise ResourceIdentityError("invalid GPU index")
    smi = shutil.which("nvidia-smi")
    if not smi and os.name == "nt" and os.path.isfile(r"C:\Windows\System32\nvidia-smi.exe"):
        smi = r"C:\Windows\System32\nvidia-smi.exe"
    if not smi:
        raise ResourceTelemetryError("NVIDIA memory telemetry unavailable")
    cp = _run([smi, "--query-gpu=index,uuid,memory.used,memory.free,memory.total",
               "--format=csv,noheader,nounits"], timeout=2.0)
    if cp is None or cp.returncode:
        raise ResourceTelemetryError("NVIDIA memory telemetry unavailable")
    rows = [line.split(",") for line in cp.stdout.splitlines() if line.strip()]
    matches = [list(map(str.strip, row)) for row in rows if row[0].strip() == str(index)]
    if len(matches) != 1 or len(matches[0]) != 5:
        raise ResourceIdentityError("NVIDIA physical GPU identity unavailable")
    _, uuid, used_s, free_s, total_s = matches[0]
    try:
        used, free, total = (int(value) * MIB for value in (used_s, free_s, total_s))
    except (TypeError, ValueError) as exc:
        raise ResourceTelemetryError("NVIDIA memory measurement unavailable") from exc
    if not uuid.startswith("GPU-") or total <= 0 or not (0 <= used <= total and 0 <= free <= total):
        raise ResourceTelemetryError("NVIDIA memory measurement invalid")
    # Windows driver-reserved bytes can be neither used nor free. Never infer one from the other.
    return uuid, used, free, total


def _owned_rss(owner: tuple[int, float] | None) -> int:
    if owner is None:
        return 0
    pid, created = owner
    try:
        root = psutil.Process(pid)
        if not root.is_running() or root.create_time() != created:
            raise ResourceIdentityError("Basalt owned process identity changed")
        children = root.children(recursive=True)
        total = 0
        seen: set[int] = set()
        for process in [root, *children]:
            if process.pid in seen:
                continue
            seen.add(process.pid)
            try:
                if process.is_running():
                    total += int(process.memory_info().rss)
            except psutil.NoSuchProcess:
                if process.pid == pid:
                    raise
                # A child which genuinely exited no longer contributes resident RAM.
        if not root.is_running() or root.create_time() != created:
            raise ResourceIdentityError("Basalt owned process identity changed")
        if total <= 0:
            raise ResourceTelemetryError("Basalt owned RSS unavailable")
        return total
    except ResourceTelemetryError:
        raise
    except psutil.NoSuchProcess as exc:
        raise ResourceIdentityError("Basalt owned process disappeared") from exc
    except (psutil.Error, OSError, ValueError) as exc:
        raise ResourceTelemetryError("Basalt owned RSS unavailable") from exc


def sample_resources(gpu_index: int, owner: tuple[int, float] | None = None) -> ResourceSample:
    """Measure resident bytes in this process tree and actual device/system reserves."""
    try:
        oldest = time.monotonic()
        rss = _owned_rss(owner)
        physical = int(psutil.virtual_memory().available)
        commit = _windows_commit_available_bytes()
        if physical < 0 or (os.name == "nt" and (type(commit) is not int or commit < 0)):
            raise ResourceTelemetryError("physical or commit memory measurement unavailable")
        gpu_started = time.monotonic()
        uuid, used, free, total = _nvidia_memory(gpu_index)
        return ResourceSample(gpu_index, uuid, used, free, total, rss, physical, commit,
                              gpu_started, oldest_observation_at=oldest)
    except ResourceTelemetryError:
        raise
    except (psutil.Error, OSError, ValueError, TypeError) as exc:
        raise ResourceTelemetryError("physical or commit memory measurement unavailable") from exc


class ResourceGuard:
    """Policy only. Lifecycle caller owns cancellation and teardown, never other processes."""

    def __init__(self, baseline: ResourceSample, *, ram_cap_bytes: int, vram_cap_bytes: int,
                 physical_ram_reserve_bytes: int, commit_reserve_bytes: int, vram_reserve_bytes: int,
                 failure_grace_seconds: float = 5.0):
        if min(ram_cap_bytes, vram_cap_bytes, physical_ram_reserve_bytes, commit_reserve_bytes,
               vram_reserve_bytes) <= 0 or failure_grace_seconds < 0:
            raise ValueError("invalid Basalt resource limits")
        self.baseline = baseline
        self.last_sample = baseline
        self.last_error: str | None = None
        self.ram_cap_bytes = ram_cap_bytes
        self.vram_cap_bytes = vram_cap_bytes
        self.physical_ram_reserve_bytes = physical_ram_reserve_bytes
        self.commit_reserve_bytes = commit_reserve_bytes
        self.vram_reserve_bytes = vram_reserve_bytes
        self.failure_grace_seconds = failure_grace_seconds
        self._unavailable_since: float | None = None

    def violation(self, sample: ResourceSample) -> str | None:
        if (sample.gpu_index, sample.gpu_uuid, sample.vram_total_bytes) != (
                self.baseline.gpu_index, self.baseline.gpu_uuid, self.baseline.vram_total_bytes):
            return "gpu_identity_changed"
        if sample.owned_rss_bytes > self.ram_cap_bytes:
            return "owned_ram_cap_exceeded"
        if sample.physical_available_bytes < self.physical_ram_reserve_bytes:
            return "system_physical_ram_reserve_low"
        if sample.commit_available_bytes is not None and sample.commit_available_bytes < self.commit_reserve_bytes:
            return "system_commit_reserve_low"
        if sample.vram_free_bytes < self.vram_reserve_bytes:
            return "device_vram_reserve_low"
        # WDDM may not expose process VRAM. A device-wide increment is conservative capacity evidence,
        # not attribution of foreign allocations to Basalt or a license to terminate their owners.
        if sample.vram_used_bytes - self.baseline.vram_used_bytes > self.vram_cap_bytes:
            return "device_vram_increment_cap_exceeded"
        return None

    def check(self, owner: tuple[int, float] | None) -> str | None:
        try:
            sample = sample_resources(self.baseline.gpu_index, owner)
            reason = self.violation(sample)
            age = full_resource_sample_age(sample)
            # Never turn an observed hard limit or identity change into grace.
            # Only a measurement otherwise eligible for admission needs freshness.
            if reason is None and (age is None or age > FULL_RESOURCE_SAMPLE_MAX_AGE_SECONDS):
                raise ResourceTelemetryError("Basalt full resource measurement expired")
        except ResourceIdentityError as exc:
            self.last_error = str(exc)
            return "resource_identity_changed"
        except ResourceTelemetryError as exc:
            self.last_error = str(exc)
            now = time.monotonic()
            if self._unavailable_since is None:
                self._unavailable_since = now
            return "resource_telemetry_unavailable" if now - self._unavailable_since >= self.failure_grace_seconds else None
        self.last_sample = sample
        self._unavailable_since = None
        self.last_error = None
        return reason
