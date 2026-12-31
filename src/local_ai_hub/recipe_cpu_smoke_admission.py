"""Scheduler admission for a bounded native CPU stock smoke."""
from __future__ import annotations

import threading
from typing import Any, Callable
from uuid import uuid4

from .nomic_managed_owner import NomicCpuCapacityLease


class CpuStockSmokeAdmission:
    def __init__(self, *, scheduler: Any, profile_id: str, manifest_sha256: str,
                 required_memory_bytes: int, cpu_threads: int, authority_current: Callable[[], bool]):
        if (type(profile_id) is not str or not profile_id or type(manifest_sha256) is not str
                or len(manifest_sha256) != 64 or any(c not in "0123456789abcdef" for c in manifest_sha256)
                or type(required_memory_bytes) is not int or required_memory_bytes <= 0
                or type(cpu_threads) is not int or cpu_threads <= 0 or not callable(authority_current)):
            raise ValueError("cpu_smoke_admission_invalid")
        self.scheduler, self.profile_id, self.manifest_sha256 = scheduler, profile_id, manifest_sha256
        self.required_memory_bytes, self.cpu_threads = required_memory_bytes, cpu_threads
        self.authority_current = authority_current
        self.unconfirmed_lease = None
        self._lock = threading.Lock()

    def run(self, runner: Any, stage: Any, timeout_seconds: int) -> dict:
        from .managed_stock_smoke import NativeStockPackSmoke

        if (not isinstance(runner, NativeStockPackSmoke) or getattr(stage, "profile_id", None) != self.profile_id
                or getattr(stage, "manifest_sha256", None) != self.manifest_sha256):
            raise ValueError("cpu_smoke_stage_mismatch")
        if not self._lock.acquire(blocking=False):
            raise ValueError("cpu_smoke_admission_busy")
        try:
            if self.unconfirmed_lease is not None or self.authority_current() is not True:
                raise ValueError("cpu_smoke_authority_unavailable")
            lease = NomicCpuCapacityLease.acquire(
                self.scheduler, owner="stock-smoke:" + uuid4().hex,
                required_memory_bytes=self.required_memory_bytes, cpu_threads=self.cpu_threads,
                allow_during_foreground=False,
            )
            if lease is None:
                raise ValueError("cpu_smoke_capacity_unavailable")
            self.unconfirmed_lease = lease

            def current() -> bool:
                return self.authority_current() is True and lease.current()

            # Acquisition may outlive authority. Until the runner is called,
            # no process tree can exist, so only this pre-start path may
            # attempt capacity release without a terminal runner receipt.
            try:
                if not current():
                    raise ValueError("cpu_smoke_authority_unavailable")
            except BaseException:
                try:
                    if lease.release(cleanup_confirmed=True) is True:
                        self.unconfirmed_lease = None
                except BaseException:
                    pass
                raise

            previous = runner.authority_current
            runner.authority_current = current
            try:
                result = runner(stage, timeout_seconds)
            finally:
                runner.authority_current = previous
            if not isinstance(result, dict) or result.get("process_terminated") is not True:
                raise ValueError("cpu_smoke_cleanup_unconfirmed")
            if not lease.release(cleanup_confirmed=True):
                raise ValueError("cpu_smoke_release_unconfirmed")
            self.unconfirmed_lease = None
            if self.authority_current() is not True:
                raise ValueError("cpu_smoke_authority_unavailable")
            return result
        finally:
            self._lock.release()
