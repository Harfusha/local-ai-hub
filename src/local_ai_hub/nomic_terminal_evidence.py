"""Exact Nomic owned Job evidence and dedicated reservation receipt schema.

No process control or file writes occur in this module. Only the reservation
store may persist these receipts and perform a locked, scoped release.
"""
from __future__ import annotations

import hashlib
import json
import math
import ntpath
import os
import re
import subprocess
import time
import uuid
from typing import Any

from .process_utils import process_identity, process_is_alive, wait_job_object_empty, windows_job_contains_process

_SCHEMA = "nomic-owned-job-terminal-v1"
_BIRTH = "windows_creation_filetime_100ns"
_INTENT = "nomic-owned-job-intent-v1"
NOMIC_MODEL_SHA256 = "a6546bdf4e46288c93d79e6292bbdd8efa7ca87c242a8e60afa9cbacdc641471"
NOMIC_ENGINE_SHA256 = "1a67aa96bbe7d7bf1f3803f8bf754089b3a5bce6d4fa32f297febc4795e31eeb"


def _hex(value: Any, width: int) -> bool:
    return type(value) is str and re.fullmatch(r"[0-9a-f]{%d}" % width, value) is not None


def _identity(value: Any) -> dict[str, Any] | None:
    if (type(value) is not dict or type(value.get("pid")) is not int or value["pid"] <= 0
            or value.get("creation_identity_type") != _BIRTH
            or type(value.get("creation_identity")) is not int or not 0 < value["creation_identity"] < 2**64
            or type(value.get("executable")) is not str or not value["executable"]
            or len(value["executable"]) > 32767 or "\x00" in value["executable"]):
        return None
    return {key: value[key] for key in ("pid", "creation_identity_type", "creation_identity", "executable")}


def _token_hash(record: dict[str, Any]) -> str | None:
    token = record.get("token_digest")
    return hashlib.sha256(token.encode("ascii")).hexdigest() if _hex(token, 64) else None


def _digest(value: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                                     allow_nan=False).encode("ascii")).hexdigest()



def windows_host_identity() -> str | None:
    """Conservative local Windows installation identity; never persist raw ID."""
    if os.name != "nt":
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            value, kind = winreg.QueryValueEx(key, "MachineGuid")
        if kind != winreg.REG_SZ or type(value) is not str:
            return None
        parsed = uuid.UUID(value.strip())
        if parsed.int == 0:
            return None
        return hashlib.sha256(("windows-machine-guid-v1:" + str(parsed)).encode("ascii")).hexdigest()
    except (ImportError, OSError, TypeError, ValueError, AttributeError):
        return None


def is_nomic_capacity(row: Any) -> bool:
    return type(row) is dict and type(row.get("owner")) is str and row["owner"].strip().startswith("nomic-runtime:")


def _engine_path(value: Any) -> str | None:
    if (type(value) is not str or not value or len(value) > 32767 or "\x00" in value
            or re.fullmatch(r"[A-Za-z]:[\\/].+", value) is None
            or ntpath.basename(value).casefold() != "llama-server.exe"):
        return None
    # Match the exact Windows process_identity producer normalization.
    return ntpath.normcase(ntpath.normpath(value))


def build_launch_intent(parent: dict[str, Any], row: dict[str, Any],
                        owner: dict[str, Any], engine: str, launch_id: str, host: str) -> dict[str, Any] | None:
    owner = _identity(owner)
    path = _engine_path(engine)
    if owner is None or path is None or not _hex(host, 64) or type(parent) is not dict or type(row) is not dict:
        return None
    if (not _hex(launch_id, 32) or not _hex(parent.get("generation"), 32)
            or _token_hash(parent) is None or type(parent.get("owner")) is not str
            or not re.fullmatch(r"embedding:" + str(owner["pid"]) + r":[1-9][0-9]*", parent["owner"])
            or parent.get("state") not in ("active", "idle")
            or type(parent.get("owner_vram_budget_bytes")) is not int or parent["owner_vram_budget_bytes"] <= 0
            or row.get("owner") != "nomic-runtime:" + str(owner["pid"]) + ":" + launch_id
            or not _hex(row.get("lease_id"), 32) or not _hex(row.get("generation"), 32)
            or row.get("reservation_generation") != parent["generation"]
            or not _hex(row.get("capacity_gpu_identity"), 64)
            or type(row.get("requested_bytes")) is not int or not 0 < row["requested_bytes"] <= parent["owner_vram_budget_bytes"]
            or type(row.get("created_at")) not in (int, float) or not math.isfinite(row["created_at"])
            or not 0 < row["created_at"] < 10**11):
        return None
    return {"schema": _INTENT, "launch_id": launch_id, "parent_generation": parent["generation"],
            "parent_owner": parent["owner"], "parent_token_sha256": _token_hash(parent),
            "parent_budget_bytes": parent["owner_vram_budget_bytes"], "capacity_id": row["lease_id"], "capacity_generation": row["generation"],
            "requested_bytes": row["requested_bytes"], "gpu_identity": row["capacity_gpu_identity"],
            "created_at": row["created_at"], "owner_identity": owner, "engine_path": path, "host_identity": host,
            "model_sha256": NOMIC_MODEL_SHA256, "engine_sha256": NOMIC_ENGINE_SHA256}


def _intent_row_valid(row: dict[str, Any], intent: dict[str, Any]) -> bool:
    owner = _identity(intent.get("owner_identity"))
    launch_id = intent.get("launch_id")
    parent_owner = intent.get("parent_owner")
    if (owner is None or not _hex(launch_id, 32) or not _hex(intent.get("parent_token_sha256"), 64)
            or not _hex(intent.get("host_identity"), 64)
            or type(intent.get("parent_budget_bytes")) is not int or intent["parent_budget_bytes"] <= 0
            or not _hex(row.get("reservation_generation"), 32)
            or not _hex(row.get("lease_id"), 32) or not _hex(row.get("generation"), 32)
            or not _hex(row.get("capacity_gpu_identity"), 64)
            or type(row.get("requested_bytes")) is not int or not 0 < row["requested_bytes"] <= intent["parent_budget_bytes"]
            or row.get("owner") != "nomic-runtime:" + str(owner["pid"]) + ":" + launch_id
            or type(row.get("created_at")) not in (int, float) or not math.isfinite(row["created_at"])
            or not 0 < row["created_at"] < 10**11
            or type(parent_owner) is not str
            or not re.fullmatch(r"embedding:" + str(owner["pid"]) + r":[1-9][0-9]*", parent_owner)):
        return False
    engine = _engine_path(intent.get("engine_path"))
    if engine is None:
        return False
    expected = {"schema": _INTENT, "launch_id": launch_id, "parent_generation": row["reservation_generation"],
                "parent_owner": parent_owner, "parent_token_sha256": intent["parent_token_sha256"],
                "parent_budget_bytes": intent["parent_budget_bytes"], "capacity_id": row["lease_id"], "capacity_generation": row["generation"],
                "requested_bytes": row["requested_bytes"], "gpu_identity": row["capacity_gpu_identity"],
                "created_at": row["created_at"], "owner_identity": owner, "engine_path": engine,
                "host_identity": intent["host_identity"],
                "model_sha256": NOMIC_MODEL_SHA256, "engine_sha256": NOMIC_ENGINE_SHA256}
    return _digest(intent) == _digest(expected)


def _binding_from_intent(intent: dict[str, Any], native: Any) -> dict[str, Any] | None:
    native = _identity(native)
    if (native is None or native["pid"] == intent["owner_identity"]["pid"]
            or native["executable"] != intent["engine_path"]
            or native["creation_identity"] < 116444736000000000 + math.ceil(intent["created_at"] * 10_000_000)):
        return None
    shared = ("launch_id", "parent_generation", "parent_owner", "parent_token_sha256",
              "capacity_id", "capacity_generation", "requested_bytes", "gpu_identity", "owner_identity")
    return {"schema": _SCHEMA, **{key: intent[key] for key in shared},
            "intent_sha256": _digest(intent), "native_identity": native}


def validate_nomic_capacity_row(row: Any) -> bool:
    """Version-2 dedicated row: pending intent, binding, then terminal only."""
    try:
        if not is_nomic_capacity(row):
            return False
        intent = row.get("nomic_launch_intent")
        if type(intent) is not dict or not _intent_row_valid(row, intent):
            return False
        base = {"lease_id", "generation", "owner", "requested_bytes", "reservation_generation",
                "created_at", "capacity_gpu_identity", "nomic_launch_intent"}
        if type(row.get("created_at")) not in (int, float) or not math.isfinite(row["created_at"]):
            return False
        keys = set(row)
        if keys == base:
            return True
        bound = row.get("nomic_launch_binding")
        if type(bound) is not dict:
            return False
        expected = _binding_from_intent(intent, bound.get("native_identity"))
        if expected is None or _digest(bound) != _digest(expected):
            return False
        if keys == base | {"nomic_launch_binding"}:
            return True
        receipt = row.get("nomic_terminal_receipt")
        if keys != base | {"nomic_launch_binding", "nomic_terminal_receipt"} or type(receipt) is not dict:
            return False
        code = receipt.get("root_exit_code")
        return (type(code) is int and -(2**31) <= code < 2**32
                and _digest(receipt) == _digest({"schema": _SCHEMA, "binding_sha256": _digest(expected),
                                                "root_exit_code": code, "job_active_processes": 0}))
    except (OSError, RuntimeError, TypeError, ValueError, OverflowError, KeyError):
        return False


def parent_matches_nomic_intent(parent: Any, row: Any) -> bool:
    if type(parent) is not dict or not validate_nomic_capacity_row(row):
        return False
    intent = row["nomic_launch_intent"]
    actual = build_launch_intent(parent, row, intent["owner_identity"], intent["engine_path"], intent["launch_id"], intent["host_identity"])
    return actual is not None and _digest(actual) == _digest(intent)


def terminal_row_matches_parent(parent: Any, row: Any) -> bool:
    return parent_matches_nomic_intent(parent, row) and "nomic_terminal_receipt" in row

class NomicTerminalWitness:
    """Capture a continuously retained same-Popen, same-Job witness.

    Construct only in the actual launcher while its child and exact owner
    reservation are live. This helper neither terminates anything nor reads
    or writes the store. A future owned transaction must persist the resulting
    launch binding and terminal observation before releasing the Job/capacity.
    """
    def __init__(self, process: subprocess.Popen[Any], *, parent: dict[str, Any],
                 capacity: dict[str, Any], gpu: str, launch_id: str, engine: str):
        if os.name != "nt" or not isinstance(process, subprocess.Popen) or process.poll() is not None:
            raise ValueError("Nomic live original Popen unavailable")
        job = getattr(process, "_local_ai_job_handle", None)
        owner = _identity(process_identity(os.getpid()))
        native = _identity(process_identity(process.pid))
        if (not job or owner is None or native is None or native["pid"] != process.pid
                or owner["pid"] != os.getpid() or native["executable"] != engine
                or type(parent) is not dict or type(capacity) is not dict
                or parent.get("state") != "active"
                or type(parent.get("expires_at")) not in (int, float)
                or not math.isfinite(parent["expires_at"]) or parent["expires_at"] <= time.time()
                or not windows_job_contains_process(job, process.pid, native)
                or process.poll() is not None or getattr(process, "_local_ai_job_handle", None) is not job
                or _identity(process_identity(os.getpid())) != owner
                or _identity(process_identity(process.pid)) != native):
            raise ValueError("Nomic owner or Job membership unavailable")
        intent = capacity.get("nomic_launch_intent")
        if (not parent_matches_nomic_intent(parent, capacity) or intent["owner_identity"] != owner
                or intent["launch_id"] != launch_id or intent["gpu_identity"] != gpu
                or intent["engine_path"] != engine or windows_host_identity() != intent["host_identity"]):
            raise ValueError("Nomic parent/capacity binding unavailable")
        bound = _binding_from_intent(intent, native)
        if bound is None:
            raise ValueError("Nomic process predates or differs from launch intent")
        self._host = intent["host_identity"]
        self._process = process
        self._job = job
        self._binding_json = json.dumps(bound, sort_keys=True, separators=(",", ":"), ensure_ascii=True)

    def launch_binding(self) -> dict[str, Any]:
        return json.loads(self._binding_json)

    def terminal_receipt(self) -> dict[str, Any] | None:
        """Observe actual root terminal + zero active Job processes before close."""
        try:
            process, job = self._process, self._job
            bound = self.launch_binding()
            if (os.name != "nt" or windows_host_identity() != self._host or process.pid != bound["native_identity"]["pid"]
                    or getattr(process, "_local_ai_job_handle", None) is not job
                    or _identity(process_identity(os.getpid())) != bound["owner_identity"]):
                return None
            result = process.poll()
            if (type(result) is not int or not -(2**31) <= result < 2**32
                    or wait_job_object_empty(job, timeout_ms=0) is not True
                    or getattr(process, "_local_ai_job_handle", None) is not job
                    or _identity(process_identity(os.getpid())) != bound["owner_identity"]
                    or windows_host_identity() != self._host):
                return None
            final = process.poll()
            if type(final) is not int or final != result or getattr(process, "_local_ai_job_handle", None) is not job:
                return None
            return {"schema": _SCHEMA, "binding_sha256": _digest(bound),
                    "root_exit_code": result, "job_active_processes": 0}
        except (OSError, RuntimeError, TypeError, ValueError, OverflowError):
            return None


def _original_process_gone(expected: dict[str, Any]) -> bool:
    current = process_identity(expected["pid"])
    if current is None:
        return process_is_alive(expected["pid"]) is False
    current = _identity(current)
    # A canonically observed new birth is a different process, not authority to
    # terminate it. Same birth, unreadable or type disagreement remains unknown.
    return (current is not None and current["pid"] == expected["pid"]
            and current["creation_identity"] != expected["creation_identity"])


def terminal_recovery_row_locked(store: Any, lease_id: str, generation: str) -> dict[str, Any] | None:
    """Caller must hold store metadata AND the operation mutex until CAS."""
    if os.name != "nt" or not _hex(lease_id, 32) or not _hex(generation, 32):
        return None
    host = windows_host_identity()
    if host is None:
        return None
    parent = store._read_unlocked()
    capacity = store._read_capacity_leases_unlocked()
    if type(parent) is not dict or type(capacity) is not dict or capacity.get("schema_version") != 2:
        return None
    rows = capacity.get("leases")
    if type(rows) is not list or len(rows) != 1:
        return None
    row = rows[0]
    if (not terminal_row_matches_parent(parent, row)
            or row["lease_id"] != lease_id or row["generation"] != generation
            or row["nomic_launch_intent"]["host_identity"] != host):
        return None
    parent_digest, capacity_digest = _digest(parent), _digest(capacity)
    bound = row["nomic_launch_binding"]
    owner, native = bound["owner_identity"], bound["native_identity"]
    if (not _original_process_gone(owner) or not _original_process_gone(native)
            or not _original_process_gone(owner) or not _original_process_gone(native)
            or _digest(store._read_unlocked()) != parent_digest
            or _digest(store._read_capacity_leases_unlocked()) != capacity_digest
            or windows_host_identity() != host):
        return None
    return row


def inspect_terminal_recovery_evidence(store: Any, lease_id: str, generation: str) -> bool:
    """Read-only diagnostic; never a token authorizing later release."""
    try:
        with store._locked(), store._operation_guard():
            return terminal_recovery_row_locked(store, lease_id, generation) is not None
    except (OSError, RuntimeError, TypeError, ValueError, OverflowError, KeyError):
        return False
