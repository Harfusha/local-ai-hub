"""Bounded resource attribution for the native desktop tray."""

from __future__ import annotations

from dataclasses import dataclass
import os
import threading
import time

import psutil


@dataclass(frozen=True)
class ProcessReading:
    pid: int
    created_at: float
    cpu_seconds: float
    memory_bytes: int


class ResourceSampler:
    """Aggregate only this Hub process and its descendants."""

    def __init__(self) -> None:
        self._previous: dict[tuple[int, float], tuple[float, float]] = {}
        self._lock = threading.Lock()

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
        with self._lock:
            cpu_delta = 0.0
            cpu_complete = bool(current)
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
            "memory_bytes": sum(max(0, reading.memory_bytes) for reading in unique.values()),
            "cpu_percent": round(cpu_delta * 100.0, 1) if cpu_complete else None,
            "cpu_state": "current" if cpu_complete else "warming" if current else "unavailable",
        }


def collect_process_tree(root_pid: int) -> list[ProcessReading]:
    root = psutil.Process(root_pid)
    processes = [root, *root.children(recursive=True)]
    readings: dict[int, ProcessReading] = {}
    for process in processes:
        try:
            reading = ProcessReading(
                pid=process.pid,
                created_at=process.create_time(),
                cpu_seconds=sum(process.cpu_times()[:2]),
                memory_bytes=process.memory_info().rss,
            )
        except psutil.NoSuchProcess:
            continue
        readings.setdefault(reading.pid, reading)
    return list(readings.values())


_SAMPLER = ResourceSampler()


def resource_snapshot() -> dict[str, object]:
    sampled_at = time.time()
    try:
        readings = collect_process_tree(os.getpid())
    except psutil.Error:
        return {
            "success": True,
            "available": False,
            "sampled_at": sampled_at,
            "process_count": None,
            "cpu_percent": None,
            "memory_bytes": None,
            "gpu_percent": None,
            "vram_bytes": None,
            "shared_backend_included": False,
        }
    result = _SAMPLER.summarize(readings, sampled_at=time.monotonic())
    return {
        "success": True,
        **result,
        "sampled_at": sampled_at,
        "gpu_percent": None,
        "vram_bytes": None,
        "shared_backend_included": False,
    }
