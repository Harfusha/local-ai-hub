"""Temporary operator hold for new background work, independent of project state."""
from __future__ import annotations

import secrets
import threading
import time
from typing import Any


class BackgroundAdmissionHold:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hold_id: str | None = None
        self._expires = 0.0

    def _active_locked(self) -> bool:
        if self._hold_id is not None and time.monotonic() >= self._expires:
            self._hold_id = None
        return self._hold_id is not None

    def active(self) -> bool:
        with self._lock:
            return self._active_locked()

    def status(self) -> dict[str, Any]:
        with self._lock:
            held = self._active_locked()
            return {"success": True, "held": held,
                    "remaining_seconds": max(0.0, self._expires - time.monotonic()) if held else 0.0}

    def owned_status(self, hold_id: Any) -> dict[str, Any] | None:
        """Check a previously issued receipt without exposing another owner's ID."""
        with self._lock:
            if (not self._active_locked() or self._hold_id is None or type(hold_id) is not str
                    or not secrets.compare_digest(hold_id.encode("utf-8"), self._hold_id.encode("ascii"))):
                return None
            return {"held": True, "remaining_seconds": max(0.0, self._expires - time.monotonic())}

    def acquire(self, ttl_seconds: Any) -> dict[str, Any]:
        if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 3600:
            return {"success": False, "error_code": "invalid_background_hold_ttl", "status_code": 400}
        with self._lock:
            if self._active_locked():
                return {"success": False, "error_code": "background_hold_owned", "status_code": 409}
            self._hold_id = secrets.token_urlsafe(24)
            self._expires = time.monotonic() + ttl_seconds
            return {"success": True, "held": True, "hold_id": self._hold_id, "remaining_seconds": ttl_seconds}

    def release(self, hold_id: Any) -> dict[str, Any]:
        with self._lock:
            if not self._active_locked() or self._hold_id is None:
                return {"success": True, "held": False}
            if type(hold_id) is not str or not secrets.compare_digest(hold_id.encode("utf-8"), self._hold_id.encode("ascii")):
                return {"success": False, "error_code": "background_hold_owner_mismatch", "status_code": 409}
            self._hold_id = None
            self._expires = 0.0
            return {"success": True, "held": False}


def background_hold_deferred() -> dict[str, Any]:
    return {"success": False, "preempted": True, "idle_wait": True,
            "operation_not_started": True, "retryable": True,
            "error_code": "background_admissions_held",
            "error": "New background inference is temporarily held by the operator."}
