"""Scheduler admission for a bounded, already staged native GPU smoke."""
from __future__ import annotations

import threading
from typing import Any, Callable
from uuid import uuid4


class GpuStockSmokeAdmission:
    """Construct only from the host's resolved device and current resource authority."""

    def __init__(self, *, scheduler: Any, profile_id: str, manifest_sha256: str,
                 gpu_identity: str, requested_bytes: int, authority_current: Callable[[], bool]):
        if (type(profile_id) is not str or not profile_id or type(manifest_sha256) is not str
                or len(manifest_sha256) != 64 or any(c not in "0123456789abcdef" for c in manifest_sha256)
                or type(gpu_identity) is not str or len(gpu_identity) != 64
                or any(c not in "0123456789abcdef" for c in gpu_identity)
                or type(requested_bytes) is not int or requested_bytes <= 0 or not callable(authority_current)):
            raise ValueError("gpu_smoke_admission_invalid")
        self.scheduler, self.profile_id, self.manifest_sha256 = scheduler, profile_id, manifest_sha256
        self.gpu_identity, self.requested_bytes = gpu_identity, requested_bytes
        self.authority_current = authority_current
        self.unconfirmed_lease = None
        self._lock = threading.Lock()

    def run(self, runner: Any, stage: Any, timeout_seconds: int) -> dict:
        from .managed_stock_smoke import NativeStockPackSmoke

        if (not isinstance(runner, NativeStockPackSmoke) or getattr(stage, "profile_id", None) != self.profile_id
                or getattr(stage, "manifest_sha256", None) != self.manifest_sha256):
            raise ValueError("gpu_smoke_stage_mismatch")
        if not self._lock.acquire(blocking=False):
            raise ValueError("gpu_smoke_admission_busy")
        try:
            if self.unconfirmed_lease is not None or self.authority_current() is not True:
                raise ValueError("gpu_smoke_authority_unavailable")
            owner = "preprocess-runtime:stock-smoke-" + uuid4().hex
            lease = self.scheduler.acquire_preprocessing_gpu_capacity(owner, self.requested_bytes)
            if not isinstance(lease, dict) or lease.get("state") != "admitted":
                raise ValueError("gpu_smoke_capacity_unavailable")
            self.unconfirmed_lease = lease
            # Never release a lease whose owner cannot be tied to this acquisition.
            if lease.get("owner") != owner:
                raise ValueError("gpu_smoke_device_unverified")

            def current() -> bool:
                return (self.authority_current() is True
                        and getattr(self.scheduler, "_shared_preprocessing_gpu_lease", None) == lease)

            # No runner has started yet. Release only this exact acquired lease,
            # including when the authority probe raises. Preserve uncertainty if
            # the scheduler cannot confirm release.
            try:
                if lease.get("capacity_gpu_identity") != self.gpu_identity:
                    raise ValueError("gpu_smoke_device_unverified")
                if not current():
                    raise ValueError("gpu_smoke_authority_unavailable")
            except BaseException:
                try:
                    if self.scheduler.release_preprocessing_gpu_capacity(lease) is True:
                        self.unconfirmed_lease = None
                except BaseException:
                    pass
                raise
            # A failed runner may have an unconfirmed process tree. Keep its
            # lease until the operator can establish cleanup.
            previous = runner.authority_current
            runner.authority_current = current
            try:
                result = runner(stage, timeout_seconds)
            finally:
                runner.authority_current = previous
            if not isinstance(result, dict) or result.get("process_terminated") is not True:
                raise ValueError("gpu_smoke_cleanup_unconfirmed")
            if self.scheduler.release_preprocessing_gpu_capacity(lease) is not True:
                raise ValueError("gpu_smoke_release_unconfirmed")
            self.unconfirmed_lease = None
            if self.authority_current() is not True:
                raise ValueError("gpu_smoke_authority_unavailable")
            return result
        finally:
            self._lock.release()
