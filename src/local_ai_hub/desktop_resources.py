"""Bounded resource attribution for the native desktop tray."""

from __future__ import annotations

from dataclasses import dataclass
import os
import threading
import time
from urllib.parse import urlsplit

import psutil


@dataclass(frozen=True)
class ProcessReading:
    pid: int
    created_at: float
    cpu_seconds: float
    memory_bytes: int | None
    memory_basis: str


class ResourceSampler:
    """Aggregate only this Hub process and its descendants."""

    def __init__(self) -> None:
        self._previous: dict[tuple[int, float], tuple[float, float]] = {}
        self._lock = threading.Lock()

    def reset(self) -> None:
        """Discard the baseline when the process roster was not observed."""
        with self._lock:
            self._previous.clear()

    def summarize(
        self,
        readings: list[ProcessReading],
        *,
        sampled_at: float,
    ) -> dict[str, int | float | str | None]:
        unique: dict[int, ProcessReading] = {}
        for reading in readings:
            unique.setdefault(reading.pid, reading)
        current = {
            (reading.pid, reading.created_at): (reading.cpu_seconds, sampled_at)
            for reading in unique.values()
        }
        memory_bases = {
            reading.memory_basis for reading in unique.values() if reading.memory_bytes is not None
        }
        memory_available = (
            bool(unique)
            and all(reading.memory_bytes is not None for reading in unique.values())
            and len(memory_bases) == 1
        )
        memory_basis = next(iter(memory_bases)) if memory_available else "unavailable"
        with self._lock:
            cpu_delta = 0.0
            cpu_complete = bool(current) and current.keys() == self._previous.keys()
            for identity, (cpu_seconds, now) in current.items():
                previous = self._previous.get(identity)
                if previous is None:
                    cpu_complete = False
                    continue
                previous_cpu, previous_at = previous
                elapsed = now - previous_at
                delta = cpu_seconds - previous_cpu
                if elapsed <= 0 or delta < 0:
                    cpu_complete = False
                    continue
                cpu_delta += delta / elapsed
            self._previous = current

        return {
            "available": bool(unique),
            "process_count": len(unique),
            "memory_bytes": (
                sum(max(0, reading.memory_bytes or 0) for reading in unique.values())
                if memory_available else None
            ),
            "memory_basis": memory_basis,
            "cpu_percent": round(cpu_delta * 100.0, 1) if cpu_complete else None,
            "cpu_state": "current" if cpu_complete else "warming" if current else "unavailable",
        }


def collect_process_tree(root_pid: int) -> list[ProcessReading]:
    root = psutil.Process(root_pid)
    processes = [root, *root.children(recursive=True)]
    readings: dict[int, ProcessReading] = {}
    for process in processes:
        try:
            created_at = process.create_time()
            cpu_seconds = sum(process.cpu_times()[:2])
        except psutil.NoSuchProcess:
            continue
        try:
            memory = process.memory_full_info()
        except psutil.NoSuchProcess:
            continue
        except (psutil.Error, NotImplementedError):
            memory_bytes, memory_basis = None, "unavailable"
        else:
            # RSS would count shared pages once per process.
            memory_bytes = getattr(memory, "pss", None)
            memory_basis = "proportional"
            if memory_bytes is None:
                memory_bytes = getattr(memory, "uss", None)
                memory_basis = "unique"
            if not isinstance(memory_bytes, int) or memory_bytes < 0:
                memory_bytes, memory_basis = None, "unavailable"
        reading = ProcessReading(
            pid=process.pid,
            created_at=created_at,
            cpu_seconds=cpu_seconds,
            memory_bytes=memory_bytes,
            memory_basis=memory_basis,
        )
        readings.setdefault(reading.pid, reading)
    return list(readings.values())


_SAMPLER = ResourceSampler()
_SHARED_BACKEND_SAMPLER = ResourceSampler()


def _shared_backend_snapshot(
    base_url: str | None,
    managed_readings: list[ProcessReading],
) -> dict[str, object]:
    def unavailable(state: str = "unavailable") -> dict[str, object]:
        # A later separate sample must start a new CPU window: this interval
        # could have contained unobserved processes or overlapping ownership.
        _SHARED_BACKEND_SAMPLER.reset()
        return {
            "shared_backend_state": state,
            "shared_backend_cpu_percent": None,
            "shared_backend_memory_bytes": None,
            "shared_backend_memory_basis": "unavailable",
            "shared_backend_process_count": None,
        }
    if not isinstance(base_url, str):
        return unavailable()
    try:
        url = urlsplit(base_url)
        port = url.port or (80 if url.scheme == "http" else None)
    except ValueError:
        return unavailable()
    if (
        url.scheme != "http"
        or url.hostname not in {"localhost", "127.0.0.1", "::1"}
        or port is None
    ):
        return unavailable()

    try:
        owners = {
            connection.pid
            for connection in psutil.net_connections(kind="tcp")
            if connection.status == "LISTEN"
            and connection.pid is not None
            and connection.laddr
            and connection.laddr.port == port
            and connection.laddr.ip in {"localhost", "127.0.0.1", "::1", "0.0.0.0", "::"}
        }
        if len(owners) != 1:
            return unavailable()
        backend_pid = next(iter(owners))
        backend_created_at = psutil.Process(backend_pid).create_time()
    except (psutil.Error, OSError, MemoryError, ValueError):
        return unavailable()

    managed_identities = {(reading.pid, reading.created_at) for reading in managed_readings}
    if (backend_pid, backend_created_at) in managed_identities:
        return unavailable("included")
    try:
        backend_readings = collect_process_tree(backend_pid)
    except (psutil.Error, OSError, MemoryError):
        return unavailable()
    if not backend_readings or (backend_pid, backend_created_at) not in {
        (reading.pid, reading.created_at) for reading in backend_readings
    }:
        return unavailable()
    backend_identities = {(reading.pid, reading.created_at) for reading in backend_readings}
    if managed_identities.intersection(backend_identities):
        return unavailable()

    result = _SHARED_BACKEND_SAMPLER.summarize(backend_readings, sampled_at=time.monotonic())
    if not result["available"]:
        return unavailable()
    return {
        "shared_backend_state": "separate",
        "shared_backend_cpu_percent": result["cpu_percent"],
        "shared_backend_memory_bytes": result["memory_bytes"],
        "shared_backend_memory_basis": result["memory_basis"],
        "shared_backend_process_count": result["process_count"],
    }


def resource_snapshot(backend_url: str | None = None) -> dict[str, object]:
    sampled_at = time.time()
    try:
        readings = collect_process_tree(os.getpid())
    except (psutil.Error, OSError, MemoryError):
        _SAMPLER.reset()
        return {
            "success": True,
            "available": False,
            "sampled_at": sampled_at,
            "process_count": None,
            "cpu_percent": None,
            "memory_bytes": None,
            "memory_basis": "unavailable",
            "gpu_percent": None,
            "vram_bytes": None,
            **_shared_backend_snapshot(None, []),
            "shared_backend_included": None,
        }
    shared_backend = _shared_backend_snapshot(backend_url, readings)
    result = _SAMPLER.summarize(readings, sampled_at=time.monotonic())
    return {
        "success": True,
        **result,
        **shared_backend,
        "sampled_at": sampled_at,
        "gpu_percent": None,
        "vram_bytes": None,
        "shared_backend_included": {
            "included": True,
            "separate": False,
        }.get(shared_backend["shared_backend_state"]),
    }
