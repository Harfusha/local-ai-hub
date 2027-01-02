"""Cross-process, generation-fenced metadata for external GPU reservations."""

from __future__ import annotations

import contextlib
import hmac
import json
import math
import os
import re
import stat
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Iterator, TypeGuard
import sys

from .file_locks import exclusive_file_update, replace_with_windows_retry


_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
_NOMIC_CAPACITY_FIELDS = frozenset({"nomic_launch_intent", "nomic_launch_binding", "nomic_terminal_receipt"})
GPU_CAPACITY_SNAPSHOT_REASONS = frozenset({
    "expired_internal_reservation", "internal_reservation_in_use",
    "expired_reservation_cleanup_unconfirmed", "internal_reservation_mismatch",
    "unowned_or_unreadable_reservation", "capacity_ledger_unreadable",
    "capacity_lease_generation_mismatch", "capacity_store_error",
})


def conservative_gpu_capacity_budget_bytes() -> int | None:
    """Return a telemetry-backed full-device owner cap, or fail closed."""
    try:
        from .gpu_monitor import get_gpu_telemetry

        telemetry = get_gpu_telemetry()
    except Exception:
        return None
    if not isinstance(telemetry, dict) or telemetry.get("available") is not True:
        return None
    if telemetry.get("telemetry_stale", False) is not False:
        return None
    timestamp = telemetry.get("timestamp")
    if (isinstance(timestamp, bool) or not isinstance(timestamp, (int, float))
            or not math.isfinite(timestamp) or not 0 <= time.time() - timestamp <= 5.0):
        return None
    total_mb = telemetry.get("vram_total_mb")
    if isinstance(total_mb, bool) or not isinstance(total_mb, (int, float)) or not math.isfinite(total_mb) or total_mb <= 0:
        total_mb = telemetry.get("unified_memory_mb")
    if isinstance(total_mb, bool) or not isinstance(total_mb, (int, float)) or not math.isfinite(total_mb) or total_mb <= 0:
        return None
    return int(total_mb * 1024 * 1024)


def _validate_capacity_bytes(value: Any, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


class ExternalGpuReservationStore:
    """Persist reservation lease metadata beside the scheduler digest fence.

    The digest file remains the scheduler's exclusive fence. Metadata updates
    are serialized with a persistent sidecar lock and compare the generation
    before changing either file. Unknown digest-only state fails closed.
    """

    def __init__(
        self,
        path: str | os.PathLike[str],
        *,
        ttl_seconds: float = 60,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if (isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, (int, float))
                or not math.isfinite(ttl_seconds) or ttl_seconds <= 0):
            raise ValueError("ttl_seconds must be positive")
        self.path = Path(path)
        self.metadata_path = self.path.with_name(self.path.name + ".lease.json")
        self.capacity_leases_path = self.path.with_name(self.path.name + ".capacity.json")
        self.lock_path = self.path.with_name(self.path.name + ".lock")
        self.audit_path = self.path.with_name(self.path.name + ".audit.jsonl")
        self.operator_release_path = self.path.with_name(self.path.name + ".operator-release.json")
        self.ttl_seconds = float(ttl_seconds)
        self._clock = clock
        self._operation_local = threading.local()
        self._nomic_witnesses: dict[tuple[str, str], Any] = {}
        self._nomic_terminal_observations: dict[tuple[str, str], dict[str, Any]] = {}

    def operator_release_marker(self) -> str | None:
        """Return the latest durable consented-release marker for scheduler reconciliation."""
        with self._locked():
            return self._operator_release_marker_unlocked()

    def read(self) -> dict[str, Any] | None:
        with self._locked():
            return self._read_unlocked()

    def status_snapshot(
        self,
    ) -> tuple[dict[str, Any] | None, bool, str | None, list[dict[str, Any]] | None, str | None]:
        """Observe reservation identity and capacity leases under one lock."""
        with self._locked():
            record = self._read_unlocked()
            present = (record is not None or self.path.exists() or self.path.is_symlink()
                       or self.metadata_path.exists() or self.metadata_path.is_symlink())
            internal_digest = self._read_internal_digest_unlocked()
            capacity = self._read_capacity_leases_unlocked()
            leases = [dict(lease) for lease in capacity["leases"]] if capacity is not None else None
            reason_code = None
            if record is None and present:
                if self.path.is_symlink():
                    reason_code = "reservation_fence_symlink"
                elif self.metadata_path.is_symlink():
                    reason_code = "reservation_metadata_symlink"
                elif not self.path.exists():
                    reason_code = "reservation_metadata_without_fence"
                elif self.metadata_path.exists():
                    reason_code = "reservation_metadata_invalid_or_mismatched"
                elif self._read_internal_digest_unlocked() is not None:
                    reason_code = "reservation_fence_without_owner_metadata"
                else:
                    reason_code = "reservation_fence_unreadable"
            return record, present, reason_code, leases, internal_digest

    def scheduler_snapshot(self) -> tuple[bool, dict[str, Any] | None, str | None]:
        """Reap expired owned state and read scheduler metadata under one file lock."""
        with self._locked():
            record = self._read_unlocked()
            # A dead Hub PID does not prove that its provider stopped an
            # in-flight request. Keep active internal fences until the owner
            # can release them or an operator explicitly resolves the orphan.
            active_internal = self._is_internal_record(record)
            if (record is not None and not active_internal
                  and (record["expires_at"] <= self._clock() or
                       self._reservation_owner_process_is_gone(record.get("owner")))
                  and not self._has_capacity_lease_for_record_unlocked(record)):
                reaped = self._remove_unlocked(record["generation"])
                record = None if reaped else self._read_unlocked()
            else:
                reaped = False
            if record is None and not reaped:
                reaped = self._reap_abandoned_preparation_unlocked()
            return reaped, record, self._operator_release_marker_unlocked()

    def _operator_release_marker_unlocked(self) -> str | None:
        if self.operator_release_path.is_symlink():
            return None
        try:
            if self.operator_release_path.stat().st_size > 1024:
                return None
            payload = json.loads(self.operator_release_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        marker = payload.get("release_id") if isinstance(payload, dict) else None
        return marker if isinstance(marker, str) and re.fullmatch(r"[0-9a-f]{32}", marker) else None

    def owns_internal_fence(self, digest: str) -> bool:
        """Observe a stable owned record without waiting on the mutation lock.

        Admission and release still validate under the store lock. This
        read-only check never creates a lock file or authorizes a digest alone.
        """
        _validate_digest(digest)
        if self.path.is_symlink() or self.metadata_path.is_symlink():
            return False
        record = self._read_unlocked()
        if (record is None or record.get("owner") != self._internal_owner()
                or record.get("state") != "active"
                or not hmac.compare_digest(record["token_digest"], digest)):
            return False
        current = self._read_metadata_unlocked()
        return (current is not None and current.get("generation") == record["generation"]
                and current.get("owner") == record["owner"] and current.get("state") == "active"
                and hmac.compare_digest(current["token_digest"], digest))

    def reap_expired(self) -> bool:
        with self._locked():
            record = self._read_unlocked()
            if record is None:
                return False
            if not self._expired_record_is_reapable(record):
                return False
            return self._remove_unlocked(record["generation"])

    def claim_internal(self, digest: str) -> bool:
        _validate_digest(digest)
        with self._locked():
            self._recover_internal_release_unlocked()
            record = self._read_unlocked()
            if record is not None and self._expired_record_is_reapable(record):
                self._remove_unlocked(record["generation"])
            if (self.path.exists() or self.metadata_path.exists()
                    or self.capacity_leases_path.exists() or self.capacity_leases_path.is_symlink()):
                return False
            now = self._clock()
            record = {
                "schema_version": 1,
                "generation": uuid.uuid4().hex,
                "token_digest": digest,
                "owner": self._internal_owner(),
                "state": "preparing",
                "created_at": now,
                "updated_at": now,
                "expires_at": now + self.ttl_seconds,
            }
            if not self._write_metadata(record):
                return False
            digest_stat = None
            try:
                digest_stat = self._write_digest_exclusive(digest)
                record["state"] = "active"
                record["updated_at"] = self._clock()
                record["expires_at"] = self._clock() + self.ttl_seconds
                if self._write_metadata(record):
                    return True
            except OSError:
                pass
            if digest_stat is not None:
                self._remove_uncommitted_digest_unlocked(digest, expected_stat=digest_stat)
            try:
                self.path.lstat()
            except FileNotFoundError:
                self._remove_preparing_metadata_unlocked(record["generation"], digest)
            except OSError:
                # Keep the owner record when fence state cannot be inspected.
                pass
            return False

    def _record_internal_fence_failure(
        self, action: str, reason: str, *, attempt: int | None = None, error: OSError | None = None,
    ) -> None:
        event: dict[str, Any] = {"action": action, "reason": reason, "failed_at": self._clock()}
        if attempt is not None:
            event["attempt"] = attempt + 1
        if error is not None:
            event["winerror"] = getattr(error, "winerror", None)
            event["errno"] = error.errno
        with contextlib.suppress(OSError):
            self._append_audit(event)

    def renew_internal(self, digest: str) -> bool:
        """Refresh a live internal fence without changing its generation."""
        _validate_digest(digest)
        with self._locked():
            def failed(reason: str, *, attempt: int | None = None, error: OSError | None = None) -> bool:
                self._record_internal_fence_failure("internal_renew_failed", reason, attempt=attempt, error=error)
                return False

            for attempt in range(6):
                record = self._read_unlocked()
                if record is not None:
                    if (record.get("owner") != self._internal_owner()
                            or record.get("state") != "active"
                            or not hmac.compare_digest(record["token_digest"], digest)):
                        return failed("reservation_metadata_present", attempt=attempt)
                    now = self._clock()
                    record["updated_at"] = now
                    record["expires_at"] = now + self.ttl_seconds
                    if self._write_metadata(record):
                        return True
                    return failed("reservation_metadata_renew_os_error", attempt=attempt)
                return failed("reservation_fence_without_owner_metadata", attempt=attempt)
            return False

    def release_expired_internal(self, digest: str, generation: str) -> bool:
        """Recover only this scheduler's expired, unrenewed and unencumbered fence."""
        _validate_digest(digest)
        with self._locked():
            record = self._read_unlocked()
            if (not self._matches(record, digest, generation)
                    or record["owner"] != self._internal_owner() or record["state"] != "active"
                    or record["expires_at"] > self._clock()):
                return False
            return self._remove_unlocked(generation)

    def release_internal(self, digest: str) -> bool:
        _validate_digest(digest)
        with self._locked():
            def failed(reason: str, *, attempt: int | None = None, error: OSError | None = None) -> bool:
                self._record_internal_fence_failure("internal_release_failed", reason, attempt=attempt, error=error)
                return False

            for attempt in range(6):
                record = self._read_unlocked()
                if record is not None:
                    if (record.get("owner") != self._internal_owner()
                            or record.get("state") != "active"
                            or not hmac.compare_digest(record["token_digest"], digest)):
                        return failed("reservation_metadata_present", attempt=attempt)
                    return self._remove_unlocked(record["generation"])
                if self.metadata_path.exists() or self.metadata_path.is_symlink():
                    pending = self._read_metadata_unlocked()
                    if (pending is not None and pending.get("state") == "releasing"
                            and pending.get("owner") == self._internal_owner()
                            and hmac.compare_digest(pending["token_digest"], digest)):
                        return self._finish_releasing_unlocked(pending)
                    return failed("reservation_metadata_present", attempt=attempt)
                if not self.path.exists() and not self.path.is_symlink():
                    return True
                return failed("reservation_fence_without_owner_metadata", attempt=attempt)
            return False

    def reserve(
        self, token_digest: str, *, owner: str, owner_vram_budget_bytes: int,
    ) -> dict[str, Any] | None:
        _validate_digest(token_digest)
        if not isinstance(owner, str) or not owner.strip() or len(owner) > 256:
            raise ValueError("owner must be a non-empty bounded string")
        _validate_capacity_bytes(owner_vram_budget_bytes, "owner_vram_budget_bytes")
        with self._locked():
            capacity = self._read_capacity_leases_unlocked()
            if capacity is None or capacity["leases"]:
                return None
            self._recover_internal_release_unlocked()
            current = self._read_unlocked()
            if current is not None:
                if not self._expired_record_is_reapable(current):
                    return None
                if not self._remove_unlocked(current["generation"]):
                    return None
            elif self.path.exists() or self.metadata_path.exists():
                # Ownerless, malformed, symlinked, or partially committed state
                # remains fenced until an explicit audited operator release.
                return None
            record: dict[str, Any] = {
                "schema_version": 1,
                "generation": uuid.uuid4().hex,
                "token_digest": token_digest,
                "owner": owner.strip(),
                "state": "preparing",
                "created_at": self._clock(),
                "updated_at": self._clock(),
                "expires_at": self._clock() + self.ttl_seconds,
            }
            record["owner_vram_budget_bytes"] = owner_vram_budget_bytes
            digest_file_stat = None
            if not self._write_metadata(record):
                return None
            try:
                digest_file_stat = self._write_digest_exclusive(token_digest)
                record["state"] = "idle"
                record["updated_at"] = self._clock()
                record["expires_at"] = self._clock() + self.ttl_seconds
                if self._write_metadata(record):
                    return dict(record)
            except OSError:
                pass
            if digest_file_stat is not None:
                self._remove_uncommitted_digest_unlocked(token_digest, expected_stat=digest_file_stat)
            self._remove_preparing_metadata_unlocked(record["generation"], token_digest)
            return None

    def reap_dead_auxiliary_capacity_leases(self) -> None:
        """Run acquisition's orphan cleanup at startup, outside exclusive reservations."""
        with self._locked():
            if any(path.exists() or path.is_symlink() for path in (self.path, self.metadata_path)):
                return
            capacity = self._read_capacity_leases_unlocked()
            if capacity is not None and self._reap_dead_auxiliary_capacity_leases_unlocked(capacity) is None:
                raise RuntimeError("auxiliary capacity cleanup unconfirmed")

    def acquire_capacity_lease(
        self,
        *,
        owner: str,
        requested_bytes: int,
        total_bytes: int,
        available_bytes: int,
        expected_reservation_generation: str | None = None,
        expected_internal_digest: str | None = None,
        require_unreserved: bool = False,
        free_sample_timestamp: float | None = None,
        capacity_gpu_identity: str | None = None,
        protected_free_bytes: int = 0,
    ) -> dict[str, Any] | None:
        """Atomically reserve residency budget without unloading another model."""
        if not isinstance(owner, str) or not owner.strip() or len(owner) > 256:
            raise ValueError("owner must be a non-empty bounded string")
        if owner.strip().startswith("nomic-runtime:"):
            return None  # Only the dedicated store-owned intent producer.
        _validate_capacity_bytes(requested_bytes, "requested_bytes")
        _validate_capacity_bytes(total_bytes, "total_bytes")
        if (isinstance(available_bytes, bool) or not isinstance(available_bytes, int)
                or available_bytes < 0 or available_bytes > total_bytes):
            raise ValueError("available_bytes must be a non-negative integer no greater than total_bytes")
        if expected_reservation_generation is not None and (
                not isinstance(expected_reservation_generation, str) or not expected_reservation_generation):
            raise ValueError("expected_reservation_generation must be a non-empty string or None")
        if expected_internal_digest is not None:
            _validate_digest(expected_internal_digest)
        if capacity_gpu_identity is not None and (
                not isinstance(capacity_gpu_identity, str) or not _DIGEST_RE.fullmatch(capacity_gpu_identity)):
            raise ValueError("capacity_gpu_identity must be an opaque GPU identity")
        if type(require_unreserved) is not bool:
            raise ValueError("require_unreserved must be a boolean")
        if type(protected_free_bytes) is not int or not 0 <= protected_free_bytes <= total_bytes:
            raise ValueError("protected_free_bytes must be a non-negative device bound")

        with self._locked():
            record = self._read_unlocked()
            if (record is not None and self._expired_record_is_reapable(record)
                    and not self._has_capacity_lease_for_record_unlocked(record)):
                if not self._remove_unlocked(record["generation"]):
                    return None
                record = None
            # A preprocessing runtime must never become a dependent lease of
            # an ordinary unqualified auxiliary's exclusive request. Existing
            # legacy dependent leases keep their original release authority.
            if (record is not None and owner.startswith("preprocess-runtime:")
                    and re.fullmatch(r"embedding:[1-9][0-9]*:[1-9][0-9]*", record["owner"])):
                return None
            # An independently measured ordinary auxiliary claim may share
            # other capacity leases, never an exclusive owner generation.
            if require_unreserved and record is not None:
                return None
            internal_record = self._is_internal_record(record)
            reservation = None if internal_record else record
            if expected_internal_digest is not None:
                # _read_unlocked already validated the fence against this
                # metadata while the store lock is held.
                if (record is None or not internal_record or record.get("owner") != self._internal_owner()
                        or not hmac.compare_digest(record["token_digest"], expected_internal_digest)):
                    return None
                reservation_generation: str | None = f"internal:{expected_internal_digest}"
            else:
                if reservation is None and (
                        self.path.exists() or self.path.is_symlink()
                        or self.metadata_path.exists() or self.metadata_path.is_symlink()):
                    return None
                reservation_generation = reservation.get("generation") if reservation else None
            if expected_reservation_generation is not None and reservation_generation != expected_reservation_generation:
                return None

            capacity = self._read_capacity_leases_unlocked()
            if capacity is not None:
                capacity = self._reap_dead_auxiliary_capacity_leases_unlocked(capacity)
            if (capacity is None or capacity.get("schema_version") == 2
                    or available_bytes < requested_bytes + protected_free_bytes):
                return None
            if any(item["reservation_generation"] != reservation_generation
                   for item in capacity["leases"]):
                return None
            lease_total = sum(item["requested_bytes"] for item in capacity["leases"])
            if lease_total + requested_bytes + protected_free_bytes > total_bytes:
                return None
            if free_sample_timestamp is not None:
                # Full bounds compete for total physical capacity; only not-yet-
                # allocated bytes compete for the post-load measured free pool.
                if (type(free_sample_timestamp) not in (int, float)
                        or not math.isfinite(free_sample_timestamp)
                        or not 0 <= self._clock() - free_sample_timestamp <= 5.0):
                    return None
                credit = sum(item.get("resident_bytes", 0) for item in capacity["leases"]
                             if capacity_gpu_identity is not None
                             and item.get("capacity_gpu_identity") == capacity_gpu_identity
                             and item.get("resident_observed_at", math.inf) <= free_sample_timestamp)
                if credit > total_bytes - available_bytes:
                    credit = 0  # The device sample cannot account for this residency.
                if lease_total - credit + requested_bytes + protected_free_bytes > available_bytes:
                    return None
            lease = {
                "lease_id": uuid.uuid4().hex,
                "generation": uuid.uuid4().hex,
                "owner": owner.strip(),
                "requested_bytes": requested_bytes,
                "reservation_generation": reservation_generation,
                "created_at": self._clock(),
            }
            if capacity_gpu_identity is not None:
                lease["capacity_gpu_identity"] = capacity_gpu_identity
            if owner.strip().startswith("auxiliary-share:"):
                identity = self._current_process_identity()
                if identity is not None:
                    lease["owner_process_identity"] = identity
            if len(capacity["leases"]) >= 64:
                return None
            if not self._write_capacity_leases({
                "schema_version": 1,
                "leases": [*capacity["leases"], lease],
            }):
                return None
            return dict(lease)


    def _nomic_operation_record_unlocked(self, token: str, generation: str, *, terminal_only: bool = False):
        """Use only the original same-thread owned keepalive, never a busy-lock inference."""
        authority = getattr(self._operation_local, "authority", None)
        if (not isinstance(authority, tuple) or len(authority) != 4
                or authority[:3] != (token, generation, "active")
                or not isinstance(authority[3], threading.Event)
                or (authority[3].is_set() and not terminal_only)):
            return None
        record = self._read_unlocked()
        owner = self._current_process_identity()
        if (not self._matches(record, token, generation) or owner is None
                or not re.fullmatch(r"embedding:" + str(os.getpid()) + r":[1-9][0-9]*", record["owner"])
                or record["state"] != "active"
                or (not terminal_only and (record["expires_at"] <= self._clock() or authority[3].is_set()))):
            return None
        return record, owner

    def begin_nomic_capacity_lease(
        self, token_digest: str, parent_generation: str, *, launch_id: str, engine: str,
        requested_bytes: int, total_bytes: int, available_bytes: int,
        free_sample_timestamp: float, capacity_gpu_identity: str, protected_free_bytes: int,
    ) -> dict[str, Any] | None:
        """Persist the sole dedicated intent BEFORE caller is permitted to launch."""
        from .nomic_terminal_evidence import build_launch_intent, validate_nomic_capacity_row, windows_host_identity
        if (os.name != "nt" or not isinstance(token_digest, str) or not _DIGEST_RE.fullmatch(token_digest)
                or not isinstance(parent_generation, str) or not re.fullmatch(r"[0-9a-f]{32}", parent_generation)
                or not isinstance(launch_id, str) or not re.fullmatch(r"[0-9a-f]{32}", launch_id)
                or not isinstance(capacity_gpu_identity, str) or not _DIGEST_RE.fullmatch(capacity_gpu_identity)
                or type(requested_bytes) is not int or requested_bytes <= 0
                or type(total_bytes) is not int or total_bytes <= 0
                or type(available_bytes) is not int or not 0 <= available_bytes <= total_bytes
                or type(protected_free_bytes) is not int or not 0 <= protected_free_bytes <= total_bytes
                or available_bytes < requested_bytes + protected_free_bytes
                or type(free_sample_timestamp) not in (int, float)):
            return None
        try:
            if not math.isfinite(free_sample_timestamp):
                return None
            with self._locked():
                active = self._nomic_operation_record_unlocked(token_digest, parent_generation)
                capacity = self._read_capacity_leases_unlocked()
                if (active is None or capacity is None or capacity["leases"]
                        or not 0 <= self._clock() - free_sample_timestamp <= 5.0):
                    return None
                parent, owner = active
                row = {"lease_id": uuid.uuid4().hex, "generation": uuid.uuid4().hex,
                       "owner": f"nomic-runtime:{os.getpid()}:{launch_id}", "requested_bytes": requested_bytes,
                       "reservation_generation": parent_generation, "created_at": self._clock(),
                       "capacity_gpu_identity": capacity_gpu_identity}
                host = windows_host_identity()
                if host is None:
                    return None
                intent = build_launch_intent(parent, row, owner, engine, launch_id, host)
                if intent is None:
                    return None
                row["nomic_launch_intent"] = intent
                current = self._nomic_operation_record_unlocked(token_digest, parent_generation)
                if (not validate_nomic_capacity_row(row) or current != active
                        or windows_host_identity() != host
                        or not 0 <= self._clock() - free_sample_timestamp <= 5.0):
                    return None
                ledger = {"schema_version": 2, "leases": [row]}
                if not self._write_capacity_leases(ledger) or self._read_capacity_leases_unlocked() != ledger:
                    return None
                # A lost heartbeat after publication never grants launch; the
                # now-persisted intent stays fenced for explicit reconciliation.
                return dict(row) if (self._nomic_operation_record_unlocked(token_digest, parent_generation) == active
                                     and windows_host_identity() == host
                                     and 0 <= self._clock() - free_sample_timestamp <= 5.0) else None
        except (OSError, RuntimeError, TypeError, ValueError, OverflowError, KeyError):
            return None

    def _nomic_row_unlocked(self, active: Any, lease_id: str, lease_generation: str):
        from .nomic_terminal_evidence import parent_matches_nomic_intent, windows_host_identity
        ledger = self._read_capacity_leases_unlocked()
        if (os.name != "nt" or active is None or ledger is None or ledger.get("schema_version") != 2 or len(ledger["leases"]) != 1):
            return None
        row = ledger["leases"][0]
        if (row["lease_id"] != lease_id or row["generation"] != lease_generation
                or not parent_matches_nomic_intent(active[0], row)
                or row["nomic_launch_intent"]["owner_identity"] != active[1]
                or row["nomic_launch_intent"]["host_identity"] != windows_host_identity()):
            return None
        return row

    def authorize_pending_nomic_launch(
        self, token_digest: str, parent_generation: str, expected_row: dict[str, Any], *,
        requested_bytes: int, total_bytes: int, available_bytes: int,
        free_sample_timestamp: float, capacity_gpu_identity: str, protected_free_bytes: int,
    ) -> bool:
        """Read-only final admission for the original pending intent, under its keepalive.

        This does not create, bind, release or recover capacity. A refusal
        leaves the durable Nomic fence exactly as observed.
        """
        from .nomic_terminal_evidence import validate_nomic_capacity_row, windows_host_identity
        try:
            if (not validate_nomic_capacity_row(expected_row)
                    or "nomic_launch_binding" in expected_row or "nomic_terminal_receipt" in expected_row
                    or type(requested_bytes) is not int or requested_bytes <= 0
                    or requested_bytes != expected_row["requested_bytes"]
                    or capacity_gpu_identity != expected_row["capacity_gpu_identity"]
                    or type(total_bytes) is not int or total_bytes <= 0
                    or type(available_bytes) is not int or not 0 <= available_bytes <= total_bytes
                    or type(protected_free_bytes) is not int or not 0 <= protected_free_bytes <= total_bytes
                    or available_bytes < requested_bytes + protected_free_bytes
                    or type(free_sample_timestamp) not in (int, float)
                    or not math.isfinite(free_sample_timestamp)
                    or not 0 <= self._clock() - free_sample_timestamp <= 5.0):
                return False
            lease_id, generation = expected_row["lease_id"], expected_row["generation"]
            key = (lease_id, generation)
            with self._locked():
                active = self._nomic_operation_record_unlocked(token_digest, parent_generation)
                row = self._nomic_row_unlocked(active, lease_id, generation)
                if (row is None or row != expected_row or key in self._nomic_witnesses
                        or key in self._nomic_terminal_observations):
                    return False
                # Both the exact parent/owner and pending ledger must remain
                # coherent across the bounded identity/readback observation.
                latest = self._nomic_operation_record_unlocked(token_digest, parent_generation)
                if (latest != active or self._nomic_row_unlocked(latest, lease_id, generation) != expected_row
                        or windows_host_identity() != expected_row["nomic_launch_intent"]["host_identity"]):
                    return False
                # Last operation heartbeat/expiry and fresh sample checks
                # happen after potentially slow host/ledger observations.
                return (self._nomic_operation_record_unlocked(token_digest, parent_generation) == latest
                        and 0 <= self._clock() - free_sample_timestamp <= 5.0)
        except (OSError, RuntimeError, TypeError, ValueError, OverflowError, KeyError):
            return False

    def bind_nomic_capacity_launch(self, token_digest: str, parent_generation: str, lease_id: str,
                                   lease_generation: str, process: Any) -> bool:
        """Persist binding from the actual original live Popen/Job; no caller receipt."""
        from .nomic_terminal_evidence import NomicTerminalWitness, validate_nomic_capacity_row
        try:
            with self._locked():
                active = self._nomic_operation_record_unlocked(token_digest, parent_generation)
                row = self._nomic_row_unlocked(active, lease_id, lease_generation)
                key = (lease_id, lease_generation)
                if row is None or "nomic_launch_binding" in row or key in self._nomic_witnesses:
                    return False
                intent = row["nomic_launch_intent"]
                witness = NomicTerminalWitness(process, parent=active[0], capacity=row,
                            gpu=intent["gpu_identity"], launch_id=intent["launch_id"], engine=intent["engine_path"])
                updated = {**row, "nomic_launch_binding": witness.launch_binding()}
                latest = self._nomic_operation_record_unlocked(token_digest, parent_generation)
                if (not validate_nomic_capacity_row(updated) or latest != active
                        or self._nomic_row_unlocked(latest, lease_id, lease_generation) != row):
                    return False
                ledger = {"schema_version": 2, "leases": [updated]}
                if not self._write_capacity_leases(ledger) or self._read_capacity_leases_unlocked() != ledger:
                    return False
                self._nomic_witnesses[key] = witness
                latest = self._nomic_operation_record_unlocked(token_digest, parent_generation)
                # Retain this actual witness even on HOLD. A successful bind
                # return must still identify the exact durable row and host.
                return latest == active and self._nomic_row_unlocked(latest, lease_id, lease_generation) == updated
        except (OSError, RuntimeError, TypeError, ValueError, OverflowError, KeyError):
            return False

    def record_nomic_terminal(self, token_digest: str, parent_generation: str,
                              lease_id: str, lease_generation: str) -> bool:
        """Persist positive root exit AND empty still-retained Job before handle close.

        A lost heartbeat never authorizes release. It may still persist positive
        terminal evidence under the identical owned operation and store record.
        """
        from .nomic_terminal_evidence import validate_nomic_capacity_row
        try:
            with self._locked():
                active = self._nomic_operation_record_unlocked(token_digest, parent_generation, terminal_only=True)
                row = self._nomic_row_unlocked(active, lease_id, lease_generation)
                key = (lease_id, lease_generation)
                witness = self._nomic_witnesses.get(key)
                if (row is None or witness is None or "nomic_launch_binding" not in row
                        or witness.launch_binding() != row["nomic_launch_binding"]):
                    return False
                if "nomic_terminal_receipt" in row:
                    # An earlier actual observation from this exact store
                    # instance is required, not just receipt-shaped bytes.
                    return self._nomic_terminal_observations.get(key) == row["nomic_terminal_receipt"]
                receipt = witness.terminal_receipt()
                if receipt is None:
                    return False
                updated = {**row, "nomic_terminal_receipt": receipt}
                latest = self._nomic_operation_record_unlocked(token_digest, parent_generation, terminal_only=True)
                if (not validate_nomic_capacity_row(updated) or latest != active
                        or self._nomic_row_unlocked(latest, lease_id, lease_generation) != row):
                    return False
                self._nomic_terminal_observations[key] = dict(receipt)
                ledger = {"schema_version": 2, "leases": [updated]}
                return self._write_capacity_leases(ledger) and self._read_capacity_leases_unlocked() == ledger
        except (OSError, RuntimeError, TypeError, ValueError, OverflowError, KeyError):
            return False

    def release_nomic_terminal_capacity(self, token_digest: str, parent_generation: str,
                                        lease_id: str, lease_generation: str) -> bool:
        """Same live owner only, after the exact store-owned terminal receipt CAS."""
        from .nomic_terminal_evidence import terminal_row_matches_parent
        try:
            with self._locked():
                active = self._nomic_operation_record_unlocked(token_digest, parent_generation)
                row = self._nomic_row_unlocked(active, lease_id, lease_generation)
                key = (lease_id, lease_generation)
                witness = self._nomic_witnesses.get(key)
                if (row is None or witness is None or not terminal_row_matches_parent(active[0], row)
                        or row["nomic_launch_binding"] != witness.launch_binding()
                        or self._nomic_terminal_observations.get(key) != row["nomic_terminal_receipt"]):
                    return False
                self._append_audit({"action": "nomic_terminal_capacity_release_authorized",
                                    "lease_id": lease_id, "generation": lease_generation,
                                    "reservation_generation": parent_generation, "released_at": self._clock()})
                latest = self._nomic_operation_record_unlocked(token_digest, parent_generation)
                if latest != active or self._nomic_row_unlocked(latest, lease_id, lease_generation) != row:
                    return False
                if (not self._write_capacity_leases({"schema_version": 1, "leases": []})
                        or self._read_capacity_leases_unlocked() != {"schema_version": 1, "leases": []}):
                    return False
                self._nomic_witnesses.pop(key, None)
                self._nomic_terminal_observations.pop(key, None)
                return True  # Parent release remains its original caller's responsibility.
        except (OSError, RuntimeError, TypeError, ValueError, OverflowError, KeyError):
            return False

    def recover_nomic_terminal_capacity(self, lease_id: str, lease_generation: str, *,
                                        consent: bool, audit_reason: str) -> bool:
        """Explicit orphan recovery after a positively persisted terminal receipt only."""
        from .nomic_terminal_evidence import terminal_recovery_row_locked
        if (type(consent) is not bool or not consent or not isinstance(audit_reason, str)
                or not audit_reason.strip() or len(audit_reason) > 1000):
            return False
        try:
            # Operation mutex is nonblocking; no reverse-order wait on the
            # normal operation -> metadata order. Keep both until removal.
            with self._locked(), self._operation_guard():
                row = terminal_recovery_row_locked(self, lease_id, lease_generation)
                if row is None:
                    return False
                self._append_audit({"action": "consented_nomic_terminal_capacity_recovery_authorized",
                                    "lease_id": lease_id, "generation": lease_generation,
                                    "reservation_generation": row["reservation_generation"],
                                    "reason": audit_reason.strip(), "released_at": self._clock()})
                if terminal_recovery_row_locked(self, lease_id, lease_generation) != row:
                    return False
                return (self._write_capacity_leases({"schema_version": 1, "leases": []})
                        and self._read_capacity_leases_unlocked() == {"schema_version": 1, "leases": []})
        except (OSError, RuntimeError, TypeError, ValueError, OverflowError, KeyError):
            return False

    @staticmethod
    def _current_process_identity() -> dict[str, Any] | None:
        try:
            from .process_utils import process_identity

            identity = process_identity(os.getpid())
        except Exception:
            return None
        if not isinstance(identity, dict):
            return None
        pid = identity.get("pid")
        executable = identity.get("executable")
        creation_identity = identity.get("creation_identity")
        identity_type = identity.get("creation_identity_type")
        if (type(pid) is not int or pid != os.getpid() or not isinstance(executable, str) or not executable
                or type(creation_identity) is not int or creation_identity <= 0
                or not isinstance(identity_type, str) or not identity_type):
            return None
        return {
            "pid": pid,
            "executable": executable,
            "creation_identity": creation_identity,
            "creation_identity_type": identity_type,
        }

    def _reap_dead_auxiliary_capacity_leases_unlocked(self, capacity: dict[str, Any]) -> dict[str, Any] | None:
        """Reap only new auxiliary leases whose owning Hub process is proven gone."""
        from .process_utils import process_identity, process_is_alive

        stale: list[dict[str, Any]] = []
        for lease in capacity["leases"]:
            if (not lease["owner"].startswith("auxiliary-share:")
                    or lease["reservation_generation"] is not None):
                continue
            expected = lease.get("owner_process_identity")
            if not isinstance(expected, dict):
                continue  # Legacy or unknown ownership remains fenced.
            current = process_identity(expected["pid"])
            if current is None:
                if process_is_alive(expected["pid"]) is False:
                    stale.append(lease)
                continue
            if (current.get("pid") != expected["pid"]
                    or current.get("creation_identity_type") != expected["creation_identity_type"]
                    or current.get("creation_identity") != expected["creation_identity"]
                    or current.get("executable") != expected["executable"]):
                stale.append(lease)  # PID now belongs to a different process.
        if not stale:
            return capacity
        remaining_ids = {id(item) for item in stale}
        remaining = [item for item in capacity["leases"] if id(item) not in remaining_ids]
        updated = {"schema_version": 1, "leases": remaining}
        if not self._write_capacity_leases(updated):
            return None
        try:
            self._append_audit({
                "action": "reaped_dead_auxiliary_capacity_leases",
                "lease_ids": [item["lease_id"] for item in stale],
                "released_at": self._clock(),
            })
        except OSError:
            self._write_capacity_leases(capacity)
            return None
        return updated

    def bind_scheduler_native_capacity_lease(
        self, lease: dict[str, Any], required_bytes: int, *, total_bytes: int,
        available_bytes: int, free_sample_timestamp: float, capacity_gpu_identity: str | None = None,
        expected_internal_digest: str | None = None,
    ) -> dict[str, Any] | None:
        """Shrink an exact scheduler planning bound under its original owner fence."""
        if expected_internal_digest is not None:
            _validate_digest(expected_internal_digest)
        expected_generation = f"internal:{expected_internal_digest}" if expected_internal_digest is not None else None
        if (not isinstance(lease, dict) or not str(lease.get("owner", "")).startswith("scheduler-job:")
                or lease.get("reservation_generation") != expected_generation
                or type(required_bytes) is not int or required_bytes <= 0
                or type(lease.get("requested_bytes")) is not int or required_bytes > lease["requested_bytes"]
                or type(total_bytes) is not int or total_bytes <= 0
                or type(available_bytes) is not int or not 0 <= available_bytes <= total_bytes
                or type(free_sample_timestamp) not in (int, float) or not math.isfinite(free_sample_timestamp)):
            return None
        with self._locked():
            if not 0 <= self._clock() - free_sample_timestamp <= 5.0:
                return None
            record = self._read_unlocked()
            if expected_internal_digest is not None:
                if (not self._is_internal_record(record) or record["owner"] != self._internal_owner()
                        or not hmac.compare_digest(record["token_digest"], expected_internal_digest)):
                    return None
            elif (record is not None or self.path.exists() or self.path.is_symlink()
                    or self.metadata_path.exists() or self.metadata_path.is_symlink()):
                return None
            capacity = self._read_capacity_leases_unlocked()
            if capacity is None:
                return None
            rows = capacity["leases"]
            matches = [item for item in rows if item == lease]
            if (len(matches) != 1 or any(item["reservation_generation"] != expected_generation for item in rows)
                    or (expected_internal_digest is not None and len(rows) != 1)):
                return None
            previous = matches[0]
            if capacity_gpu_identity is not None and (
                    not isinstance(capacity_gpu_identity, str) or not _DIGEST_RE.fullmatch(capacity_gpu_identity)
                    or previous.get("capacity_gpu_identity") != capacity_gpu_identity):
                return None
            others = [item for item in rows if item is not previous]
            leased = sum(item["requested_bytes"] for item in others)
            credit = sum(item.get("resident_bytes", 0) for item in others
                         if capacity_gpu_identity is not None
                         and item.get("capacity_gpu_identity") == capacity_gpu_identity
                         and item.get("resident_observed_at", math.inf) <= free_sample_timestamp)
            if credit > total_bytes - available_bytes:
                credit = 0
            if leased + required_bytes > total_bytes or leased - credit + required_bytes > available_bytes:
                return None
            updated = {**previous, "requested_bytes": required_bytes}
            rows = [updated if item is previous else item for item in rows]
            return dict(updated) if self._write_capacity_leases({"schema_version": 1, "leases": rows}) else None

    def reconcile_preprocessing_capacity_lease(
        self, lease: dict[str, Any], resident_bytes: int, observed_at: float, *,
        capacity_gpu_identity: str | None = None,
    ) -> dict[str, Any] | None:
        """Publish the owned fixed CUDA allocation once after explicit native load.

        Only the scheduler's exact preprocessing generation can reduce its cold
        bound; the existing CUDA safety margin remains unallocated budget.
        """
        margin = 1024**3
        if (not isinstance(lease, dict) or not str(lease.get("owner", "")).startswith("preprocess-runtime:")
                or type(resident_bytes) is not int or resident_bytes <= 0
                or type(observed_at) not in (int, float) or not math.isfinite(observed_at)
                or type(lease.get("requested_bytes")) is not int
                or resident_bytes + margin > lease["requested_bytes"]):
            return None
        with self._locked():
            capacity = self._read_capacity_leases_unlocked()
            if capacity is None:
                return None
            matches = [item for item in capacity["leases"] if all(
                item.get(key) == lease.get(key) for key in ("lease_id", "owner", "generation",
                    "requested_bytes", "reservation_generation", "created_at"))]
            if (len(matches) != 1 or "resident_bytes" in matches[0]
                    or not matches[0]["created_at"] <= observed_at <= self._clock()):
                return None
            previous = matches[0]
            if capacity_gpu_identity is not None and (
                    not isinstance(capacity_gpu_identity, str) or not _DIGEST_RE.fullmatch(capacity_gpu_identity)
                    or previous.get("capacity_gpu_identity") != capacity_gpu_identity):
                return None
            updated = {**previous, "requested_bytes": resident_bytes + margin,
                       "resident_bytes": resident_bytes, "resident_observed_at": observed_at}
            # A CUDA ordinal alone does not establish a physical GPU identity.
            if capacity_gpu_identity is None:
                updated.pop("capacity_gpu_identity", None)
            rows = [updated if item is previous else item for item in capacity["leases"]]
            return dict(updated) if self._write_capacity_leases({"schema_version": 1, "leases": rows}) else None


    def record_scheduler_preparation_terminal(
        self, lease: dict[str, Any], *, scheduler_started_at: float, model: str, stage: str | None, reason: str | None,
        operation_not_started: bool | None, outcome_unknown: bool,
        native_cleanup_confirmed: bool | None = None,
    ) -> bool:
        """Persist a diagnostic against the exact still-held scheduler lease; never authorize release."""
        if (not isinstance(lease, dict) or not isinstance(lease.get("owner"), str)
                or re.fullmatch(r"scheduler-job:(0|[1-9][0-9]{0,18})", lease["owner"]) is None
                or not isinstance(model, str) or not model or len(model) > 256
                or any(ord(char) < 32 for char in model)
                or type(scheduler_started_at) not in (int, float) or not math.isfinite(scheduler_started_at)
                or scheduler_started_at <= 0 or type(outcome_unknown) is not bool
                or (operation_not_started is not None and type(operation_not_started) is not bool)
                or (native_cleanup_confirmed is not None and type(native_cleanup_confirmed) is not bool)):
            return False
        def category(value: str | None) -> str | None:
            return value if isinstance(value, str) and re.fullmatch(r"[a-z0-9_]{1,80}", value) else None

        with self._locked():
            capacity = self._read_capacity_leases_unlocked()
            if (capacity is None or sum(row == lease for row in capacity["leases"]) != 1
                    or scheduler_started_at > lease["created_at"]):
                return False
            event = {
                "action": "scheduler_preparation_terminal_observed",
                "diagnostic_only": True, "lease_id": lease["lease_id"],
                "owner": lease["owner"], "generation": lease["generation"],
                "job_id": int(lease["owner"].split(":")[1]), "model": model,
                "scheduler_pid": os.getpid(), "scheduler_started_at": scheduler_started_at,
                "requested_bytes": lease["requested_bytes"], "created_at": lease["created_at"],
                "reservation_generation": lease["reservation_generation"],
                "stage": category(stage), "reason": category(reason),
                "generation_dispatched": False, "operation_not_started": operation_not_started,
                "outcome_unknown": outcome_unknown,
                "native_cleanup_confirmed": native_cleanup_confirmed, "observed_at": self._clock(),
            }
            # Bound additional diagnostic growth without rotating, truncating,
            # or making operator release audits depend on this optional record.
            encoded_size = len(json.dumps(event, separators=(",", ":"), sort_keys=True).encode("utf-8")) + 1
            try:
                existing_size = self.audit_path.stat().st_size if self.audit_path.exists() else 0
                if existing_size + encoded_size > 1024 * 1024:
                    return False
                self._append_audit(event)
            except OSError:
                return False
            return True

    def release_capacity_lease(self, lease_id: str, owner: str, generation: str) -> bool:
        if not isinstance(lease_id, str) or not lease_id:
            return False
        if not isinstance(owner, str) or not owner.strip():
            return False
        if not isinstance(generation, str) or not generation:
            return False
        with self._locked():
            capacity = self._read_capacity_leases_unlocked()
            if capacity is None:
                return False
            leases = capacity["leases"]
            matched = [item for item in leases if (
                item["lease_id"] == lease_id
                and item["owner"] == owner
                and item["generation"] == generation
            )]
            if len(matched) != 1 or matched[0]["owner"].startswith("nomic-runtime:"):
                return False
            remaining = [item for item in leases if item not in matched]
            if not self._write_capacity_leases({"schema_version": 1, "leases": remaining}):
                return False
            reservation = self._read_unlocked()
            reservation_generation = matched[0]["reservation_generation"]
            if (
                reservation is not None
                and reservation["generation"] == reservation_generation
                and reservation["owner"].startswith("embedding:")
                and reservation["state"] == "idle"
                and not any(item["reservation_generation"] == reservation_generation for item in remaining)
            ):
                return self._remove_unlocked(reservation_generation)
            return True

    def release_orphaned_laya_capacity_lease(
        self, lease_id: str, owner: str, generation: str, *, consent: bool, audit_reason: str,
    ) -> bool:
        if (type(consent) is not bool or not consent
                or not isinstance(lease_id, str) or not lease_id
                or not isinstance(owner, str) or not owner.strip() or len(owner) > 256
                or not isinstance(generation, str) or not generation
                or not isinstance(audit_reason, str) or not audit_reason.strip() or len(audit_reason) > 1000
                or not self._laya_owner_process_is_gone(owner)):
            return False
        with self._locked():
            capacity = self._read_capacity_leases_unlocked()
            if (capacity is None or not self._laya_owner_process_is_gone(owner)
                    or self.path.is_symlink() or self.metadata_path.is_symlink()):
                return False
            reservation = self._read_unlocked()
            if reservation is not None:
                active_generation = reservation["generation"]
            else:
                internal_digest = self._read_internal_digest_unlocked()
                if internal_digest is not None:
                    active_generation = f"internal:{internal_digest}"
                elif (self.path.exists() or self.path.is_symlink()
                        or self.metadata_path.exists() or self.metadata_path.is_symlink()):
                    return False
                else:
                    active_generation = None
            matched = [item for item in capacity["leases"] if (
                item["lease_id"] == lease_id
                and item["owner"] == owner
                and item["generation"] == generation
            )]
            if (len(matched) != 1
                    or (matched[0]["reservation_generation"] is not None
                        and matched[0]["reservation_generation"] == active_generation)):
                return False
            lease = matched[0]
            if not self._laya_owner_process_is_gone(owner):
                return False
            remaining = [item for item in capacity["leases"] if item is not lease]
            if not self._write_capacity_leases({"schema_version": 1, "leases": remaining}):
                return False
            try:
                self._append_audit({
                    "action": "consented_capacity_lease_release_dead_laya_owner",
                    "lease_id": lease_id,
                    "owner": owner,
                    "generation": generation,
                    "reservation_generation": lease["reservation_generation"],
                    "active_reservation_generation": active_generation,
                    "requested_bytes": lease["requested_bytes"],
                    "reason": audit_reason.strip(),
                    "released_at": self._clock(),
                })
            except OSError:
                self._write_capacity_leases(capacity)
                return False
            return True

    def release_orphaned_scheduler_capacity_lease(
        self, lease_id: str, owner: str, generation: str, *, created_before: float,
        consent: bool, audit_reason: str,
    ) -> bool:
        parts = owner.split(":") if isinstance(owner, str) else []
        if (type(consent) is not bool or not consent
                or not isinstance(lease_id, str) or not lease_id
                or not isinstance(owner, str) or len(owner) > 256
                or len(parts) != 2 or parts[0] != "scheduler-job"
                or not parts[1].isdigit() or (len(parts[1]) > 1 and parts[1].startswith("0"))
                or not isinstance(generation, str) or not generation
                or isinstance(created_before, bool) or not isinstance(created_before, (int, float))
                or not math.isfinite(created_before)
                or not isinstance(audit_reason, str) or not audit_reason.strip() or len(audit_reason) > 1000):
            return False
        with self._locked():
            capacity = self._read_capacity_leases_unlocked()
            if (capacity is None or self.path.is_symlink() or self.metadata_path.is_symlink()):
                return False
            reservation = self._read_unlocked()
            if reservation is not None:
                active_generation = reservation["generation"]
            else:
                internal_digest = self._read_internal_digest_unlocked()
                if internal_digest is not None:
                    active_generation = f"internal:{internal_digest}"
                elif (self.path.exists() or self.path.is_symlink()
                        or self.metadata_path.exists() or self.metadata_path.is_symlink()):
                    return False
                else:
                    active_generation = None
            matched = [item for item in capacity["leases"] if (
                item["lease_id"] == lease_id
                and item["owner"] == owner
                and item["generation"] == generation
            )]
            if len(matched) != 1:
                return False
            lease = matched[0]
            created_at = lease.get("created_at")
            reservation_stale = reservation is not None and (
                reservation["expires_at"] <= self._clock()
                or self._owner_process_is_gone(reservation.get("owner"))
                or self._external_owner_process_is_gone(reservation.get("owner"))
            )
            if (isinstance(created_at, bool) or not isinstance(created_at, (int, float))
                    or not math.isfinite(created_at) or created_at >= created_before
                    or (lease["reservation_generation"] is not None
                        and lease["reservation_generation"] == active_generation
                        and not reservation_stale)):
                return False
            remaining = [item for item in capacity["leases"] if item is not lease]
            if not self._write_capacity_leases({"schema_version": 1, "leases": remaining}):
                return False
            try:
                self._append_audit({
                    "action": "consented_scheduler_capacity_lease_release_no_runner",
                    "lease_id": lease_id,
                    "owner": owner,
                    "generation": generation,
                    "reservation_generation": lease["reservation_generation"],
                    "active_reservation_generation": active_generation,
                    "requested_bytes": lease["requested_bytes"],
                    "created_at": created_at,
                    "created_before": created_before,
                    "reservation_stale": reservation_stale,
                    "reason": audit_reason.strip(),
                    "released_at": self._clock(),
                })
            except OSError:
                self._write_capacity_leases(capacity)
                return False
            return True

    @staticmethod
    def _laya_owner_process_is_gone(owner: Any) -> bool:
        if not isinstance(owner, str):
            return False
        parts = owner.split(":")
        if len(parts) != 3 or parts[0] != "laya-runtime" or not parts[2]:
            return False
        try:
            pid = int(parts[1])
        except (TypeError, ValueError):
            return False
        if pid <= 0:
            return False
        try:
            from .process_utils import process_is_alive

            return process_is_alive(pid) is False
        except Exception:
            return False

    def has_capacity_lease(self) -> bool:
        """Fail closed for malformed ledgers and report active residency claims."""
        with self._locked():
            capacity = self._read_capacity_leases_unlocked()
            if capacity is None:
                return self.capacity_leases_path.exists() or self.capacity_leases_path.is_symlink()
            return bool(capacity["leases"])

    def capacity_snapshot(self, *, expected_internal_digest: str | None = None) -> dict[str, Any] | None:
        """Return validated reservation and lease accounting under the file lock."""
        snapshot, _ = self.capacity_snapshot_with_reason(expected_internal_digest=expected_internal_digest)
        return snapshot

    def capacity_snapshot_with_reason(
        self, *, expected_internal_digest: str | None = None,
    ) -> tuple[dict[str, Any] | None, str | None]:
        """Return accounting or a bounded reason without disclosing reservation identities."""
        if expected_internal_digest is not None:
            _validate_digest(expected_internal_digest)
        with self._locked():
            record = self._read_unlocked()
            if (record is not None and self._expired_record_is_reapable(record)
                    and not self._has_capacity_lease_for_record_unlocked(record)):
                if not self._remove_unlocked(record["generation"]):
                    return None, "expired_reservation_cleanup_unconfirmed"
                record = None
            internal_record = self._is_internal_record(record)
            reservation = None if internal_record else record
            internal_fence_digest = None
            if expected_internal_digest is not None:
                # _read_unlocked already validated the fence against this
                # metadata while the store lock is held.
                if (record is None or not internal_record or record.get("owner") != self._internal_owner()
                        or not hmac.compare_digest(record["token_digest"], expected_internal_digest)):
                    return None, "internal_reservation_mismatch"
                internal_fence_digest = expected_internal_digest
            elif internal_record and record is not None:
                # Another scheduler may still own provider work after expiry.
                # Report the distinction without exposing its identity or
                # removing its fence. Recovery needs explicit generation consent.
                if record["expires_at"] <= self._clock():
                    return None, "expired_internal_reservation"
                return None, "internal_reservation_in_use"
            elif reservation is None and (
                    self.path.exists() or self.path.is_symlink()
                    or self.metadata_path.exists() or self.metadata_path.is_symlink()):
                return None, "unowned_or_unreadable_reservation"
            leases = self._read_capacity_leases_unlocked()
            if leases is None:
                return None, "capacity_ledger_unreadable"
            reservation_generation = (
                reservation.get("generation") if reservation is not None
                else f"internal:{internal_fence_digest}" if internal_fence_digest is not None
                else None
            )
            if any(item["reservation_generation"] != reservation_generation for item in leases["leases"]):
                return None, "capacity_lease_generation_mismatch"
            snapshot: dict[str, Any] = {
                "reservation": dict(reservation) if reservation is not None else None,
                "leases": [dict(item) for item in leases["leases"]],
            }
            if internal_fence_digest is not None:
                snapshot["internal_fence_digest"] = internal_fence_digest
            return snapshot, None

    def _read_internal_digest_unlocked(self) -> str | None:
        if self.path.is_symlink() or self.metadata_path.is_symlink():
            return None
        record = self._read_unlocked()
        if record is not None:
            if self._is_internal_record(record):
                digest = record.get("token_digest")
                return digest if isinstance(digest, str) else None
            return None
        if self.metadata_path.exists():
            return None
        try:
            with self.path.open("rb") as stream:
                before = os.fstat(stream.fileno())
                if not stat.S_ISREG(before.st_mode) or before.st_size != 64:
                    return None
                raw_digest = stream.read(65)
                after = os.fstat(stream.fileno())
            current = self.path.stat(follow_symlinks=False)
            if (not os.path.samestat(before, after) or not os.path.samestat(after, current)
                    or len(raw_digest) != 64):
                return None
            digest = raw_digest.decode("ascii")
            _validate_digest(digest)
            return digest
        except (OSError, UnicodeDecodeError, ValueError):
            return None

    def renew(self, token_digest: str, generation: str, *, state: str = "idle") -> bool:
        _validate_digest(token_digest)
        if not isinstance(generation, str) or not generation:
            return False
        if not isinstance(state, str) or state not in {"idle", "active"}:
            return False
        with self._locked():
            record = self._read_unlocked()
            if not self._matches(record, token_digest, generation):
                return False
            now = self._clock()
            updated = {**record, "state": state, "updated_at": now, "expires_at": now + self.ttl_seconds}
            return self._write_metadata(updated)

    @contextlib.contextmanager
    def keepalive(self, token_digest: str, generation: str, *, state: str = "active") -> Iterator[threading.Event]:
        """Renew an owned reservation until the protected operation finishes.

        The returned event is set if ownership is lost or any renewal fails.
        The daemon worker stops with its owning process, so ordinary TTL
        recovery still applies after process exit.
        """
        _validate_digest(token_digest)
        if not isinstance(generation, str) or not generation:
            raise ValueError("generation must be a non-empty string")
        if not isinstance(state, str) or state not in {"idle", "active"}:
            raise ValueError("state must be idle or active")

        # A paused heartbeat (e.g. suspend/resume) must not let another
        # process reap a live operation. The OS drops this lock on process exit.
        with contextlib.ExitStack() as stack:
            try:
                stack.enter_context(self._operation_guard())
            except OSError:
                lost = threading.Event()
                lost.set()
                yield lost
                return
            with self._heartbeat(token_digest, generation, state) as lost:
                # Same instance + caller thread + exact live mutex scope.
                # A merely occupied mutex is not proof of Nomic ownership.
                previous = getattr(self._operation_local, "authority", None)
                self._operation_local.authority = (token_digest, generation, state, lost)
                try:
                    yield lost
                finally:
                    self._operation_local.authority = previous

    def _operation_guard(self) -> contextlib.AbstractContextManager[None]:
        return exclusive_file_update(self.path.with_name(self.path.name + ".operation"), timeout=0)

    @contextlib.contextmanager
    def _heartbeat(self, token_digest: str, generation: str, state: str) -> Iterator[threading.Event]:
        stopped = threading.Event()
        lost = threading.Event()
        interval = self.ttl_seconds / 3.0

        def renew_owned_reservation() -> bool:
            for attempt in range(3):
                try:
                    if self.renew(token_digest, generation, state=state):
                        return True
                    current = self.read()
                except Exception:
                    current = None
                if (not self._matches(current, token_digest, generation)
                        or current["expires_at"] <= self._clock()):
                    return False
                if attempt < 2:
                    stopped.wait(min(0.1 * (attempt + 1), max(0.01, interval / 4.0)))
                    if stopped.is_set():
                        return False
            return False

        def renew_until_stopped() -> None:
            while not stopped.wait(interval):
                if not renew_owned_reservation():
                    lost.set()
                    return

        if not renew_owned_reservation():
            lost.set()
        else:
            worker = threading.Thread(
                target=renew_until_stopped,
                name="gpu-reservation-keepalive",
                daemon=True,
            )
            worker.start()
        try:
            yield lost
        finally:
            stopped.set()
            if "worker" in locals():
                worker.join(timeout=min(2.0, max(interval, 0.05)))

    def release(self, token_digest: str, generation: str) -> bool:
        _validate_digest(token_digest)
        with self._locked():
            record = self._read_unlocked()
            if not self._matches(record, token_digest, generation) or record["state"] != "idle":
                return False
            return self._remove_unlocked(generation)

    def _operation_in_progress(self) -> bool:
        # Called under the metadata lock. A new operation cannot start its
        # first renewal until this transaction has finished.
        try:
            with self._operation_guard():
                return False
        except OSError:
            return True

    def release_with_consent(self, generation: str, *, consent: bool, audit_reason: str) -> bool:
        if type(consent) is not bool or not consent:
            return False
        if not isinstance(generation, str) or not generation:
            return False
        if not isinstance(audit_reason, str) or not audit_reason.strip() or len(audit_reason) > 1000:
            return False
        with self._locked():
            record = self._read_unlocked()
            metadata_orphan = False
            if record is None:
                # A previous consented cleanup may have removed the digest
                # fence before failing to remove its metadata. Recover only
                # that exact metadata-only state, with explicit generation
                # consent and the same expiry check as a normal release.
                if (self.path.exists() or self.path.is_symlink()
                        or not self.metadata_path.exists() or self.metadata_path.is_symlink()):
                    return False
                record = self._read_metadata_unlocked()
                metadata_orphan = record is not None
            if record is None or record["generation"] != generation:
                return False
            if self._has_capacity_lease_for_record_unlocked(record) or self._operation_in_progress():
                return False
            expired = record["expires_at"] <= self._clock()
            dead_owner_release = (
                not expired
                and (self._owner_process_is_gone(record.get("owner"))
                     or (self._is_internal_record(record)
                         and self._internal_owner_process_is_gone(record.get("owner"))))
            )
            if not expired and not dead_owner_release:
                return False
            event = {
                "action": (
                    "consented_release_recovery" if metadata_orphan else
                    "consented_release_dead_owner" if dead_owner_release else
                    "consented_release"
                ),
                "generation": generation,
                "owner": record["owner"],
                "reason": audit_reason.strip(),
                "released_at": self._clock(),
            }
            try:
                self._append_audit(event)
            except OSError:
                return False
            if metadata_orphan:
                try:
                    self.metadata_path.unlink()
                except OSError:
                    return False
                return True
            return self._remove_unlocked(generation)

    def release_current_with_consent(self, *, consent: bool, audit_reason: str) -> bool:
        if type(consent) is not bool or not consent:
            return False
        if not isinstance(audit_reason, str) or not audit_reason.strip() or len(audit_reason) > 1000:
            return False
        with self._locked():
            capacity = self._read_capacity_leases_unlocked()
            if capacity is None or capacity.get("schema_version") == 2:
                return False  # Dedicated Nomic rows require their positive terminal CAS.
            if self.metadata_path.is_symlink() or self.path.is_symlink():
                return False

            record = self._read_unlocked()
            if record is not None:
                if self._operation_in_progress():
                    return False
                capacity_generation = (
                    f"internal:{record['token_digest']}" if self._is_internal_record(record)
                    else record["generation"]
                )
                matching = [
                    item for item in capacity["leases"]
                    if item["reservation_generation"] == capacity_generation
                ]
                remaining = [item for item in capacity["leases"] if item not in matching]
                event = {
                    "action": "consented_release_current_reservation",
                    "generation": record["generation"],
                    "owner": record["owner"],
                    "released_capacity_leases": len(matching),
                    "reason": audit_reason.strip(),
                    "released_at": self._clock(),
                }
                try:
                    self._append_audit(event)
                except OSError:
                    return False
                if not self._write_operator_release_marker():
                    return False
                if matching and not self._write_capacity_leases({
                    "schema_version": 1,
                    "leases": remaining,
                }):
                    return False
                return self._remove_unlocked(record["generation"])

            if not self.path.exists() and self.metadata_path.exists():
                orphan = self._read_metadata_unlocked()
                if orphan is None:
                    return False
                capacity_generation = (
                    f"internal:{orphan['token_digest']}" if self._is_internal_record(orphan)
                    else orphan["generation"]
                )
                matching = [
                    item for item in capacity["leases"]
                    if item["reservation_generation"] == capacity_generation
                ]
                remaining = [item for item in capacity["leases"] if item not in matching]
                event = {
                    "action": "consented_release_orphaned_metadata",
                    "generation": orphan["generation"],
                    "owner": orphan["owner"],
                    "released_capacity_leases": len(matching),
                    "reason": audit_reason.strip(),
                    "released_at": self._clock(),
                }
                try:
                    self._append_audit(event)
                    if not self._write_operator_release_marker():
                        return False
                    if matching and not self._write_capacity_leases({
                        "schema_version": 1,
                        "leases": remaining,
                    }):
                        return False
                    self.metadata_path.unlink()
                except OSError:
                    return False
                return True

            if self.metadata_path.exists():
                return False
            if not self.path.exists():
                if capacity["leases"]:
                    return False
                try:
                    self._append_audit({
                        "action": "consented_release_no_current_reservation",
                        "owner": "unknown",
                        "reason": audit_reason.strip(),
                        "released_at": self._clock(),
                    })
                except OSError:
                    return False
                return self._write_operator_release_marker()
            if capacity["leases"]:
                return False
            try:
                with self.path.open("rb") as stream:
                    before = os.fstat(stream.fileno())
                    if not stat.S_ISREG(before.st_mode) or before.st_size != 64:
                        return False
                    raw_digest = stream.read(65)
                    after = os.fstat(stream.fileno())
                current = self.path.stat(follow_symlinks=False)
                if (
                    not os.path.samestat(before, after)
                    or not os.path.samestat(after, current)
                    or len(raw_digest) != 64
                ):
                    return False
                _validate_digest(raw_digest.decode("ascii"))
            except (OSError, UnicodeDecodeError, ValueError):
                return False

            event = {
                "action": "consented_release_current_legacy_fence",
                "owner": "unknown",
                "reason": audit_reason.strip(),
                "released_at": self._clock(),
            }
            try:
                self._append_audit(event)
                if not self._write_operator_release_marker():
                    return False
                self.path.unlink()
            except OSError:
                return False
            return True

    @staticmethod
    def _owner_process_is_gone(owner: Any) -> bool:
        if not isinstance(owner, str):
            return False
        parts = owner.split(":")
        if len(parts) != 3 or parts[0] != "embedding":
            return False
        try:
            pid = int(parts[1])
            thread_id = int(parts[2])
        except (TypeError, ValueError):
            return False
        if pid <= 0 or thread_id <= 0:
            return False
        try:
            from .process_utils import process_is_alive

            return process_is_alive(pid) is False
        except Exception:
            return False

    @staticmethod
    def _internal_owner_process_is_gone(owner: Any) -> bool:
        if not isinstance(owner, str):
            return False
        parts = owner.split(":")
        if len(parts) != 2 or parts[0] != "hub-scheduler":
            return False
        try:
            pid = int(parts[1])
        except (TypeError, ValueError):
            return False
        if pid <= 0:
            return False
        try:
            from .process_utils import process_is_alive

            return process_is_alive(pid) is False
        except Exception:
            return False

    @classmethod
    def _reservation_owner_process_is_gone(cls, owner: Any) -> bool:
        return (cls._external_owner_process_is_gone(owner)
                or cls._owner_process_is_gone(owner)
                or cls._internal_owner_process_is_gone(owner))

    def _internal_owner(self) -> str:
        return f"hub-scheduler:{os.getpid()}"

    def _is_internal_record(self, record: dict[str, Any] | None) -> TypeGuard[dict[str, Any]]:
        if record is None or record.get("state") != "active":
            return False
        owner = record.get("owner")
        if not isinstance(owner, str):
            return False
        parts = owner.split(":")
        return (len(parts) == 2 and parts[0] == "hub-scheduler"
                and parts[1].isdigit() and int(parts[1]) > 0)

    def _has_capacity_lease_for_record_unlocked(self, record: dict[str, Any]) -> bool:
        generation = (f"internal:{record['token_digest']}" if self._is_internal_record(record)
                      else record["generation"])
        return self._has_capacity_lease_for_generation_unlocked(generation)

    def _expired_record_is_reapable(self, record: dict[str, Any]) -> bool:
        """An expired active Hub fence may still cover provider work after a crash."""
        return (record["expires_at"] <= self._clock()
                and not self._is_internal_record(record))

    @staticmethod
    def _external_owner_process_is_gone(owner: Any) -> bool:
        """Reap only explicit OpenCode PID owners whose process is confirmed dead."""
        if not isinstance(owner, str):
            return False
        parts = owner.split(":", 2)
        if len(parts) != 3 or parts[0] != "opencode" or not parts[2]:
            return False
        try:
            pid = int(parts[1])
        except (TypeError, ValueError):
            return False
        if pid <= 0:
            return False
        try:
            from .process_utils import process_is_alive

            return process_is_alive(pid) is False
        except Exception:
            return False

    def _read_unlocked(self) -> dict[str, Any] | None:
        if self.path.is_symlink():
            return None
        record = self._read_metadata_unlocked()
        if record is None or record.get("state") == "releasing":
            return None
        try:
            with self.path.open("rb") as stream:
                digest_bytes = stream.read(65)
            if len(digest_bytes) > 64:
                return None
            digest = digest_bytes.decode("ascii")
        except (OSError, UnicodeError):
            return None
        stored_digest = record["token_digest"]
        if not hmac.compare_digest(digest, stored_digest) or not _DIGEST_RE.fullmatch(digest):
            return None
        return record

    def _read_metadata_unlocked(self) -> dict[str, Any] | None:
        if self.metadata_path.is_symlink():
            return None
        try:
            with self.metadata_path.open("rb") as stream:
                raw_bytes = stream.read(16_385)
            if len(raw_bytes) > 16_384:
                return None
            raw = raw_bytes.decode("utf-8")
            record = json.loads(raw)
        except (OSError, UnicodeError, json.JSONDecodeError):
            return None
        if not isinstance(record, dict) or record.get("schema_version") != 1:
            return None
        stored_digest = record.get("token_digest")
        if not isinstance(stored_digest, str) or not _DIGEST_RE.fullmatch(stored_digest):
            return None
        if (not isinstance(record.get("generation"), str) or not record["generation"]
                or not isinstance(record.get("owner"), str)
                or record.get("state") not in {"idle", "active", "preparing", "releasing"}
                or ("owner_vram_budget_bytes" in record
                    and (isinstance(record.get("owner_vram_budget_bytes"), bool)
                         or not isinstance(record.get("owner_vram_budget_bytes"), int)
                         or record["owner_vram_budget_bytes"] <= 0))
                or any(isinstance(record.get(key), bool) or not isinstance(record.get(key), (int, float))
                       or not math.isfinite(record[key])
                       for key in ("created_at", "updated_at", "expires_at"))):
            return None
        return record

    def _read_capacity_leases_unlocked(self) -> dict[str, Any] | None:
        if self.capacity_leases_path.is_symlink():
            return None
        try:
            with self.capacity_leases_path.open("rb") as stream:
                raw_bytes = stream.read(32_769)
            if len(raw_bytes) > 32_768:
                return None
            # Reject an ambiguous top-level version/lease list before
            # choosing its schema. V2 additionally rejects every nested
            # duplicate. Keep the prior nested schema-1 decoding behavior.
            duplicates = []
            def observe_pairs(pairs):
                result = {}
                repeated = False
                for key, value in pairs:
                    if key in result:
                        repeated = True
                    result[key] = value
                if repeated:
                    duplicates.append(result)
                return result
            payload = json.loads(raw_bytes.decode("utf-8"), object_pairs_hook=observe_pairs)
            if any(payload is item for item in duplicates):
                return None
            if isinstance(payload, dict) and payload.get("schema_version") == 2 and duplicates:
                return None
        except FileNotFoundError:
            return {"schema_version": 1, "leases": []}
        except (OSError, UnicodeError, ValueError):
            return None
        if (not isinstance(payload, dict) or payload.get("schema_version") not in (1, 2)
                or not isinstance(payload.get("leases"), list) or len(payload["leases"]) > 64):
            return None
        # A v2 ledger is deliberately unreadable by old runtimes. Only the
        # Nomic lane uses it, and only while its sole durable row is present.
        if payload.get("schema_version") == 2:
            from .nomic_terminal_evidence import validate_nomic_capacity_row
            if (type(payload["schema_version"]) is not int or set(payload) != {"schema_version", "leases"}
                    or len(payload["leases"]) != 1 or not validate_nomic_capacity_row(payload["leases"][0])):
                return None
        elif any(isinstance(item, dict) and (
            (isinstance(item.get("owner"), str) and item["owner"].strip().startswith("nomic-runtime:"))
            or _NOMIC_CAPACITY_FIELDS.intersection(item)
        ) for item in payload["leases"]):
            return None
        lease_ids: set[str] = set()
        generations: set[str] = set()
        for lease in payload["leases"]:
            if (not isinstance(lease, dict)
                    or not isinstance(lease.get("lease_id"), str) or not lease["lease_id"]
                    or not isinstance(lease.get("generation"), str) or not lease["generation"]
                    or not isinstance(lease.get("owner"), str) or not lease["owner"].strip()
                    or isinstance(lease.get("requested_bytes"), bool)
                    or not isinstance(lease.get("requested_bytes"), int) or lease["requested_bytes"] <= 0
                    or (lease.get("reservation_generation") is not None
                        and (not isinstance(lease.get("reservation_generation"), str)
                             or not lease["reservation_generation"]))
                    or isinstance(lease.get("created_at"), bool)
                    or not isinstance(lease.get("created_at"), (int, float))
                    or not math.isfinite(lease["created_at"])):
                return None
            if "capacity_gpu_identity" in lease and (
                    not isinstance(lease["capacity_gpu_identity"], str)
                    or not _DIGEST_RE.fullmatch(lease["capacity_gpu_identity"])):
                return None
            if "resident_bytes" in lease or "resident_observed_at" in lease:
                resident, observed = lease.get("resident_bytes"), lease.get("resident_observed_at")
                if (not lease["owner"].startswith("preprocess-runtime:") or type(resident) is not int
                        or resident <= 0 or lease["requested_bytes"] != resident + 1024**3
                        or not isinstance(observed, (int, float)) or isinstance(observed, bool) or not math.isfinite(observed)
                        or observed < lease["created_at"]):
                    return None
            if "owner_process_identity" in lease:
                identity = lease["owner_process_identity"]
                if (not lease["owner"].startswith("auxiliary-share:")
                        or lease["reservation_generation"] is not None
                        or not isinstance(identity, dict)
                        or type(identity.get("pid")) is not int or identity["pid"] <= 0
                        or not isinstance(identity.get("executable"), str) or not identity["executable"]
                        or type(identity.get("creation_identity")) is not int
                        or identity["creation_identity"] <= 0
                        or not isinstance(identity.get("creation_identity_type"), str)
                        or not identity["creation_identity_type"]):
                    return None
            if lease["lease_id"] in lease_ids or lease["generation"] in generations:
                return None
            lease_ids.add(lease["lease_id"])
            generations.add(lease["generation"])
        return payload

    def _write_capacity_leases(self, payload: dict[str, Any]) -> bool:
        if self.capacity_leases_path.is_symlink():
            return False
        dedicated = [row for row in payload["leases"] if isinstance(row, dict)
                     and isinstance(row.get("owner"), str) and row["owner"].strip().startswith("nomic-runtime:")]
        if dedicated:
            from .nomic_terminal_evidence import validate_nomic_capacity_row
            if (payload.get("schema_version") != 2 or len(payload["leases"]) != 1
                    or not validate_nomic_capacity_row(dedicated[0])):
                return False
        elif (payload.get("schema_version") == 2
                or any(isinstance(row, dict) and _NOMIC_CAPACITY_FIELDS.intersection(row)
                       for row in payload["leases"])):
            return False
        if not payload["leases"]:
            try:
                self.capacity_leases_path.unlink(missing_ok=True)
                return True
            except OSError:
                return False
        fd, temp_name = tempfile.mkstemp(
            prefix=self.capacity_leases_path.name + ".", suffix=".tmp", dir=self.capacity_leases_path.parent,
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                json.dump(payload, stream, separators=(",", ":"), sort_keys=True)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_name, self.capacity_leases_path)
            return True
        except OSError:
            with contextlib.suppress(OSError):
                os.unlink(temp_name)
            return False

    def _has_capacity_lease_for_generation_unlocked(self, generation: str) -> bool:
        capacity = self._read_capacity_leases_unlocked()
        if capacity is None:
            return self.capacity_leases_path.exists() or self.capacity_leases_path.is_symlink()
        return any(item.get("reservation_generation") == generation for item in capacity["leases"])

    def _matches(self, record: dict[str, Any] | None, token_digest: str, generation: str) -> TypeGuard[dict[str, Any]]:
        return bool(
            record is not None
            and record.get("generation") == generation
            and isinstance(record.get("token_digest"), str)
            and hmac.compare_digest(record["token_digest"], token_digest)
        )

    def _remove_unlocked(self, generation: str) -> bool:
        record = self._read_unlocked()
        if (record is None or record.get("generation") != generation
                or self._has_capacity_lease_for_record_unlocked(record)):
            return False
        if not self._is_internal_record(record):
            if self._operation_in_progress():
                return False
            return self._remove_noninternal_unlocked(generation)
        # Persist release intent before removing either file. A crash after
        # unlinking the fence must not strand an otherwise completed release.
        releasing = {**record, "state": "releasing", "updated_at": self._clock()}
        if not self._write_metadata(releasing):
            return False
        return self._finish_releasing_unlocked(releasing)

    def _remove_noninternal_unlocked(self, generation: str) -> bool:
        record = self._read_unlocked()
        if (record is None or record.get("generation") != generation
                or self._has_capacity_lease_for_generation_unlocked(generation)):
            return False
        for attempt in range(6):
            try:
                self.path.unlink()
                break
            except OSError as exc:
                if getattr(exc, "winerror", None) != 32 or attempt == 5:
                    return False
                time.sleep(0.01)
                current = self._read_unlocked()
                if current is None or current.get("generation") != generation:
                    return False
        for attempt in range(6):
            try:
                if self.metadata_path.is_symlink():
                    return False
                self.metadata_path.unlink()
                return True
            except OSError as exc:
                if getattr(exc, "winerror", None) != 32 or attempt == 5:
                    # Missing metadata with a stale digest is fail-closed; never mask it.
                    return False
                time.sleep(0.01)
                current = self._read_metadata_unlocked()
                if (current is None
                        or current.get("generation") != generation
                        or not hmac.compare_digest(current["token_digest"], record["token_digest"])):
                    return False
        return False

    def _recover_internal_release_unlocked(self) -> bool:
        record = self._read_metadata_unlocked()
        if (record is None or record.get("state") != "releasing"
                or not self._is_internal_record({**record, "state": "active"})):
            return False
        return self._finish_releasing_unlocked(record)

    def _finish_releasing_unlocked(self, record: dict[str, Any]) -> bool:
        """Finish a previously authorized release; never infer one from a fence."""
        current = self._read_metadata_unlocked()
        if (current is None or current.get("state") != "releasing"
                or current.get("generation") != record.get("generation")
                or not hmac.compare_digest(current["token_digest"], record["token_digest"])
                or self.path.is_symlink() or self.metadata_path.is_symlink()):
            return False
        capacity = self._read_capacity_leases_unlocked()
        if capacity is None or any(
            lease["reservation_generation"] == f"internal:{record['token_digest']}"
            for lease in capacity["leases"]
        ):
            return False
        for attempt in range(6):
            try:
                if self.path.is_symlink():
                    return False
                try:
                    with self.path.open("rb") as stream:
                        before = os.fstat(stream.fileno())
                        raw = stream.read(65)
                        after = os.fstat(stream.fileno())
                    present = self.path.stat(follow_symlinks=False)
                except FileNotFoundError:
                    break
                if (not stat.S_ISREG(before.st_mode) or before.st_size != 64
                        or not os.path.samestat(before, after)
                        or not os.path.samestat(after, present)
                        or not hmac.compare_digest(raw, record["token_digest"].encode("ascii"))):
                    return False
                self.path.unlink()
                break
            except OSError as exc:
                if getattr(exc, "winerror", None) != 32 or attempt == 5:
                    return False
                time.sleep(0.01)
        for attempt in range(6):
            try:
                current = self._read_metadata_unlocked()
                if (self.path.exists() or self.path.is_symlink() or current is None
                        or current.get("state") != "releasing"
                        or current.get("generation") != record["generation"]
                        or not hmac.compare_digest(current["token_digest"], record["token_digest"])):
                    return False
                self.metadata_path.unlink()
                return True
            except OSError as exc:
                if getattr(exc, "winerror", None) != 32 or attempt == 5:
                    return False
                time.sleep(0.01)
        return False

    def _remove_uncommitted_digest_unlocked(
        self, digest: str, *, expected_stat: os.stat_result, allow_prefix: bool = False,
    ) -> bool:
        """Remove only the digest file created by this failed reservation transaction."""
        preparing = self._read_metadata_unlocked()
        if (self.path.is_symlink() or self.metadata_path.is_symlink()
                or (self.metadata_path.exists() and not (
                    preparing is not None and preparing.get("state") == "preparing"
                    and hmac.compare_digest(preparing.get("token_digest", ""), digest)
                ))):
            return False
        expected = digest.encode("ascii")
        try:
            with self.path.open("rb") as stream:
                before = os.fstat(stream.fileno())
                raw = stream.read(65)
                after = os.fstat(stream.fileno())
                current = self.path.stat(follow_symlinks=False)
            if (not stat.S_ISREG(before.st_mode) or before.st_size > 64
                    or not os.path.samestat(expected_stat, before)
                    or not os.path.samestat(before, after)
                    or not os.path.samestat(after, current)
                    or len(raw) > 64):
                return False
            matches = (expected.startswith(raw) if allow_prefix else raw == expected)
            if not matches or self.path.is_symlink():
                return False
            current = self.path.stat(follow_symlinks=False)
            if not os.path.samestat(after, current):
                return False
            self.path.unlink()
            return True
        except FileNotFoundError:
            return True
        except OSError:
            return False

    def _remove_preparing_metadata_unlocked(self, generation: str, digest: str) -> bool:
        if self.metadata_path.is_symlink():
            return False
        record = self._read_metadata_unlocked()
        if (record is None or record.get("state") != "preparing"
                or record.get("generation") != generation
                or not hmac.compare_digest(record.get("token_digest", ""), digest)):
            return False
        try:
            self.metadata_path.unlink()
            return True
        except FileNotFoundError:
            return True
        except OSError:
            return False

    def _reap_abandoned_preparation_unlocked(self) -> bool:
        if self.metadata_path.is_symlink():
            return False
        record = self._read_metadata_unlocked()
        if record is not None and record.get("state") == "releasing":
            return self._recover_internal_release_unlocked()
        if (record is None or record.get("state") != "preparing"
                or (record["expires_at"] > self._clock()
                    and not self._reservation_owner_process_is_gone(record.get("owner")))):
            return False
        capacity = self._read_capacity_leases_unlocked()
        if capacity is None or capacity["leases"]:
            return False
        if self.path.exists() or self.path.is_symlink():
            if self.path.is_symlink():
                return False
            expected = record["token_digest"].encode("ascii")
            try:
                with self.path.open("rb") as stream:
                    before = os.fstat(stream.fileno())
                    raw = stream.read(65)
                    after = os.fstat(stream.fileno())
                    current = self.path.stat(follow_symlinks=False)
                if (not stat.S_ISREG(before.st_mode) or before.st_size > 64
                        or not os.path.samestat(before, after)
                        or not os.path.samestat(after, current)
                        or len(raw) > 64 or not expected.startswith(raw)):
                    return False
                self.path.unlink()
            except OSError:
                return False
        return self._remove_preparing_metadata_unlocked(record["generation"], record["token_digest"])

    def _write_digest_exclusive(self, digest: str) -> os.stat_result:
        created_stat = None
        try:
            with self.path.open("xb") as stream:
                created_stat = os.fstat(stream.fileno())
                stream.write(digest.encode("ascii"))
                stream.flush()
                os.fsync(stream.fileno())
                return os.fstat(stream.fileno())
        except OSError:
            if created_stat is not None:
                self._remove_uncommitted_digest_unlocked(
                    digest, expected_stat=created_stat, allow_prefix=True,
                )
            raise

    def _write_metadata(self, record: dict[str, Any]) -> bool:
        if self.metadata_path.is_symlink():
            return False
        fd, temp_name = tempfile.mkstemp(prefix=self.metadata_path.name + ".", suffix=".tmp", dir=self.metadata_path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                json.dump(record, stream, separators=(",", ":"), sort_keys=True)
                stream.flush()
                os.fsync(stream.fileno())
            replace_with_windows_retry(Path(temp_name), self.metadata_path)
            return True
        except OSError:
            with contextlib.suppress(OSError):
                os.unlink(temp_name)
            return False

    def _append_audit(self, event: dict[str, Any]) -> None:
        if self.audit_path.is_symlink():
            raise OSError("audit path cannot be a symlink")
        with self.audit_path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(event, separators=(",", ":"), sort_keys=True) + "\n")
            stream.flush()
            os.fsync(stream.fileno())

    def _write_operator_release_marker(self) -> bool:
        if self.operator_release_path.is_symlink():
            return False
        fd, temp_name = tempfile.mkstemp(
            prefix=self.operator_release_path.name + ".", suffix=".tmp", dir=self.operator_release_path.parent,
        )
        payload = {"schema_version": 1, "release_id": uuid.uuid4().hex, "released_at": self._clock()}
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                json.dump(payload, stream, separators=(",", ":"), sort_keys=True)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp_name, self.operator_release_path)
            return True
        except OSError:
            with contextlib.suppress(OSError):
                os.unlink(temp_name)
            return False

    @contextlib.contextmanager
    def _locked(self) -> Iterator[None]:
        if (self.path.is_symlink() or self.metadata_path.is_symlink() or self.capacity_leases_path.is_symlink()
                or self.lock_path.is_symlink()
                or self.operator_release_path.is_symlink()):
            raise OSError("reservation paths cannot be symlinks")
        key = str(self.lock_path.resolve())
        with _LOCKS_GUARD:
            thread_lock = _LOCKS.setdefault(key, threading.RLock())
        with thread_lock:
            with self.lock_path.open("a+b") as stream:
                _lock_file(stream)
                try:
                    yield
                finally:
                    _unlock_file(stream)


def _validate_digest(value: str) -> None:
    if not isinstance(value, str) or not _DIGEST_RE.fullmatch(value):
        raise ValueError("token_digest must be a lowercase SHA-256 digest")


def _lock_file(stream: Any) -> None:
    deadline = time.monotonic() + 5.0
    if sys.platform == "win32":
        import msvcrt

        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        while True:
            try:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                return
            except OSError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.01)
    else:
        import fcntl

        while True:
            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.01)


def _unlock_file(stream: Any) -> None:
    if sys.platform == "win32":
        import msvcrt

        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
