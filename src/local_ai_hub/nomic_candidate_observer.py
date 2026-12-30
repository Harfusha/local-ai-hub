"""Opt-in candidate-only observations from one exact retained Nomic Owner Job.

No activation, native launch, provider receipt publication or parent lease
release is performed here. The ordinary owner path never constructs this object.
"""
from __future__ import annotations

import ctypes
from datetime import datetime, timezone
import os
import threading
import time
from typing import Any

from .nomic_candidate_measurements import (
    MeasurementHold, PEAK_BASIS, _ns, _plan, canonical_digest,
    observed_request_identity, owner_identity,
)
from .nomic_managed_preset import nomic_tokenize_payload


def _query_retained_peak_bytes(job: Any) -> int:
    """Read the kernel's aggregate Job memory high-water mark, not RSS/VRAM.

    QueryInformationJobObject(JobObjectExtendedLimitInformation=9).
    The caller must pass the original non-null retained Windows x64 Job.
    """
    if (os.name != "nt" or ctypes.sizeof(ctypes.c_void_p) != 8
            or type(job) is not int or not 0 < job < (1 << 64) - 1):
        raise MeasurementHold("retained_job_peak_unavailable")

    class Basic(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", ctypes.c_uint32),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", ctypes.c_uint32),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", ctypes.c_uint32),
            ("SchedulingClass", ctypes.c_uint32),
        ]

    class Io(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
        )]

    class Extended(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", Basic), ("IoInfo", Io),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    if ctypes.sizeof(Extended) != 144 or Extended.PeakJobMemoryUsed.offset != 136:
        raise MeasurementHold("retained_job_peak_layout")
    info, written = Extended(), ctypes.c_uint32()
    query = ctypes.WinDLL("kernel32", use_last_error=True).QueryInformationJobObject
    query.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p,
                      ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32)]
    query.restype = ctypes.c_int32
    if (not query(job, 9, ctypes.byref(info), ctypes.sizeof(info), ctypes.byref(written))
            or written.value != ctypes.sizeof(info) or info.PeakJobMemoryUsed <= 0):
        raise MeasurementHold("retained_job_peak_unavailable")
    return int(info.PeakJobMemoryUsed)


def candidate_input_digest(preset: Any, texts: list[str], *, query: bool) -> str:
    """Exact ordered, already-prefixed wire inputs; no text leaves the caller."""
    if (type(texts) is not list or not 1 <= len(texts) <= 64
            or type(query) is not bool or any(type(text) is not str for text in texts)):
        raise MeasurementHold("candidate_measurement_input_invalid")
    return canonical_digest([nomic_tokenize_payload(preset, text, query=query)["content"]
                             for text in texts])


class RetainedCandidateMeasurement:
    """One explicit measured owner session. Other owner sessions stay unchanged."""

    def __init__(self, owner: Any, *, wire_encoding: str | None = None):
        if wire_encoding is not None and (type(wire_encoding) is not str or wire_encoding not in ("float", "base64")):
            raise MeasurementHold("candidate_wire_format_invalid")
        self._wire_encoding = wire_encoding
        self._wire_pending = self._wire_body_bytes = None
        self._wire_rows: list[dict[str, Any]] = []
        self._owner = owner
        self._thread = threading.get_ident()
        self._cold = time.monotonic_ns()
        self._ready = self._terminal = self._peak_ns = self._peak = None
        self._failure = None
        self._require_terminal_row = False
        self._durable_terminal = None
        self._process = self._job = self._receipt = None
        self._measured_at = None
        self._rows: list[dict[str, Any]] = []
        self._request_ids: set[str] = set()
        self._armed = None
        self._in_call = False

    @property
    def wire_encoding(self) -> str | None:
        return self._wire_encoding

    def observe_wire_response(self, encoding: str, body_bytes: int) -> None:
        self._need(self._bound() and self._in_call and self._armed is None
                   and self._wire_encoding is not None and encoding == self._wire_encoding
                   and self._wire_body_bytes is None and type(body_bytes) is int
                   and 0 < body_bytes <= 8 * 1024 * 1024, "candidate_wire_response_unconfirmed")
        self._wire_body_bytes = body_bytes

    def capture_wire_vectors(self, item_count: int, raw_sha: str, normalized_sha: str) -> None:
        self._need(self._bound() and self._in_call and self._armed is None
                   and self._wire_encoding is not None and self._wire_pending is None
                   and type(self._wire_body_bytes) is int and type(item_count) is int
                   and 1 <= item_count <= 64
                   and all(type(value) is str and len(value) == 64
                           and all(c in "0123456789abcdef" for c in value) for value in (raw_sha, normalized_sha)),
                   "candidate_wire_vector_digest_unconfirmed")
        self._wire_pending = {"item_count": item_count, "response_body_bytes": self._wire_body_bytes,
                              "raw768_f32le_sha256": raw_sha, "normalized256_f32le_sha256": normalized_sha}

    def invalidate(self, reason: str) -> None:
        if self._failure is None:
            self._failure = reason

    def _need(self, condition: bool, reason: str) -> None:
        if self._failure is not None:
            raise MeasurementHold(self._failure)
        if not condition:
            self.invalidate(reason)
            raise MeasurementHold(reason)

    def _bound(self) -> bool:
        return (threading.get_ident() == self._thread
                and getattr(self._owner, "_candidate_measurement", None) is self)

    def ready(self) -> None:
        owner = self._owner
        process, job = owner._managed_process, owner._owned_job
        receipt = owner._receipt
        self._need(self._bound() and self._ready is None
                   and owner._session_guard_active and owner._session_thread == self._thread
                   and owner._capacity_bound and process is not None and job
                   and getattr(process, "_local_ai_job_handle", None) is job
                   and process.poll() is None, "candidate_measurement_owner_unready")
        owner_identity(receipt)
        self._process, self._job, self._receipt = process, job, dict(receipt)
        ready = time.monotonic_ns()
        self._need(_ns(self._cold) and _ns(ready) and self._cold < ready,
                   "candidate_measurement_clock")
        self._ready = ready

    def require_measured_embed(self, texts: list[str], query: bool) -> None:
        self._need(self._bound() and self._in_call and self._armed is not None
                   and self._armed[0] is texts and self._armed[1] is query,
                   "unmeasured_candidate_embedding")
        # Consume exactly one owner.embed call per independently planned request.
        self._armed = None

    def embed(self, texts: list[str], *, query: bool, language: str,
              plan: dict[str, Any], deadline: float, should_stop: Any = None) -> dict[str, Any]:
        """Actual independent warm owner request; cold startup is separate."""
        begin = time.monotonic_ns()
        try:
            self._need(self._bound() and self._ready is not None
                       and not self._in_call and len(self._rows) < 2048,
                       "candidate_measurement_request_state")
            self._need(_plan(plan), "candidate_measurement_plan_invalid")
            plan = dict(plan)
            self._need(type(query) is bool and query is (plan["role"] == "query")
                       and language == plan["language"] and plan["request_id"] not in self._request_ids
                       and type(texts) is list and len(texts) == plan["item_count"],
                       "candidate_measurement_request_binding")
            snapshot = list(texts)
            self._need(candidate_input_digest(self._owner.preset, snapshot, query=query) == plan["input_sha256"],
                       "candidate_measurement_input_digest")
            self._need(_ns(begin) and begin >= self._ready
                       and (not self._rows or begin >= self._rows[-1]["completed_ns"]),
                       "candidate_measurement_clock")
            self._wire_pending = self._wire_body_bytes = None
            self._in_call, self._armed = True, (snapshot, query)
            result = self._owner.embed(snapshot, query=query, deadline=deadline, should_stop=should_stop)
            self._need(self._armed is None, "candidate_measurement_dispatch_missing")
            result_sha = observed_request_identity(plan, result, self._receipt, query=query, language=language)
            end = time.monotonic_ns()
            self._need(_ns(end) and begin < end, "candidate_measurement_clock")
            if self._wire_encoding is not None:
                self._need(type(self._wire_pending) is dict
                           and self._wire_pending["item_count"] == plan["item_count"],
                           "candidate_wire_measurement_missing")
                self._wire_rows.append({"request_id": plan["request_id"], "input_sha256": plan["input_sha256"],
                                        **self._wire_pending})
            self._rows.append({**plan, "query": query, "load_state": "warm", "started_ns": begin,
                               "completed_ns": end, "owner_result_identity_sha256": result_sha,
                               "result_verified": True})
            self._request_ids.add(plan["request_id"])
            return result
        except BaseException:
            self.invalidate("candidate_measurement_request_failed")
            raise
        finally:
            self._armed, self._in_call = None, False
            self._wire_pending = self._wire_body_bytes = None

    def require_durable_terminal_row(self) -> None:
        """Explicit outer measurement producer needs the actual pre-release row."""
        self._need(self._bound() and self._ready is not None and not self._rows
                   and not self._in_call and not self._require_terminal_row,
                   "candidate_measurement_terminal_request_state")
        self._require_terminal_row = True

    def _capture_durable_terminal_row(self, process: Any) -> None:
        from .nomic_terminal_evidence import terminal_row_matches_parent, windows_host_identity

        owner = self._owner
        pending = owner._capacity_lease
        parent, present, reason, rows, internal = owner.lease.store.status_snapshot()
        self._need(type(pending) is dict and type(parent) is dict and present is True
                   and reason is None and internal is None and type(rows) is list and len(rows) == 1
                   and terminal_row_matches_parent(parent, rows[0]),
                   "candidate_measurement_terminal_row_missing")
        row = rows[0]
        binding, terminal = row["nomic_launch_binding"], row["nomic_terminal_receipt"]
        native, intent = binding["native_identity"], row["nomic_launch_intent"]
        self._need(row["lease_id"] == pending["lease_id"]
                   and row["generation"] == pending["generation"]
                   and intent == pending["nomic_launch_intent"]
                   and row["reservation_generation"] == owner.lease.generation
                   and row["capacity_gpu_identity"] == self._receipt["gpu_identity"]
                   and parent.get("generation") == owner.lease.generation
                   and parent.get("owner") == owner.lease.owner
                   and parent.get("token_digest") == owner.lease.token
                   and intent["host_identity"] == windows_host_identity()
                   and (native["pid"], native["creation_identity"]) == tuple(self._receipt["native_process_identity"])
                   and terminal["job_active_processes"] == 0
                   and terminal["root_exit_code"] == process.poll()
                   and getattr(process, "_local_ai_job_handle", None) is self._job,
                   "candidate_measurement_terminal_row_identity")
        self._durable_terminal = {
            "binding_sha256": canonical_digest(binding),
            "terminal_sha256": canonical_digest(terminal),
            "capacity_row_sha256": canonical_digest(row),
            "host_identity_sha256": intent["host_identity"],
            "requested_bytes": row["requested_bytes"],
            "gpu_identity": row["capacity_gpu_identity"],
            "root_exit_code": terminal["root_exit_code"], "job_active_processes": 0,
        }

    def capture_peak(self, process: Any) -> None:
        """Observe once after proven Job/root drain, BEFORE closing same handle.

        Missing/invalid measurement is sticky, but must never delay cleanup.
        """
        try:
            owner = self._owner
            self._need(self._bound() and self._ready is not None and not self._in_call
                       and self._terminal is None and self._peak is None and not owner._job_closed
                       and owner._capacity_bound and owner._terminal_process is process
                       and owner._managed_process is process and process is self._process
                       and type(process.poll()) is int and owner._owned_job is self._job
                       and getattr(process, "_local_ai_job_handle", None) is self._job,
                       "retained_job_peak_identity")
            if self._require_terminal_row:
                self._capture_durable_terminal_row(process)
            peak = _query_retained_peak_bytes(self._job)
            sampled = time.monotonic_ns()
            self._need(type(peak) is int and peak > 0 and _ns(sampled)
                       and sampled >= self._ready
                       and (not self._rows or sampled >= self._rows[-1]["completed_ns"])
                       and self._bound() and not owner._job_closed
                       and owner._terminal_process is process and owner._managed_process is process
                       and owner._owned_job is self._job
                       and getattr(process, "_local_ai_job_handle", None) is self._job,
                       "retained_job_peak_unavailable")
            self._peak, self._peak_ns = peak, sampled
        except BaseException:
            # Even an interrupted observation is not cleanup authority. Mark
            # this candidate HOLD and let the existing close path continue.
            self.invalidate("retained_job_peak_unavailable")

    def finished(self) -> None:
        owner = self._owner
        end = time.monotonic_ns()
        self._need(self._bound() and self._ready is not None and self._rows
                   and self._peak is not None and self._peak_ns is not None
                   and _ns(end) and self._ready < end and self._peak_ns <= end
                   and owner.cleanup_event.is_set() and owner._job_closed and owner._marker_cleaned
                   and owner._capacity_lease is None and owner._managed_process is None and owner._owned_job is None
                   and getattr(self._process, "_local_ai_job_handle", None) is None,
                   "candidate_measurement_terminal_missing")
        self._terminal = end
        self._measured_at = datetime.now(timezone.utc).isoformat()

    def detach(self) -> None:
        # The observer is not a second owner. Do not retain a closed Popen or
        # Job handle in a long-lived candidate report, including on failure.
        self._owner = self._process = self._job = self._armed = None
        self._in_call = False

    def durable_terminal_fields(self) -> dict[str, Any]:
        self._need(self._require_terminal_row and self._terminal is not None
                   and self._owner is None and type(self._durable_terminal) is dict,
                   "candidate_measurement_terminal_row_missing")
        return dict(self._durable_terminal)

    def wire_comparison_fields(self) -> dict[str, Any]:
        self._need(self._terminal is not None and self._owner is None and self._wire_encoding is not None
                   and len(self._wire_rows) == len(self._rows) and bool(self._rows),
                   "candidate_wire_measurement_missing")
        return {"encoding_format": self._wire_encoding,
                "requests": [dict(row) for row in self._wire_rows]}

    def observation_fields(self) -> dict[str, Any]:
        """Actual owner fragment for the existing measurement export adapter.

        The outer candidate runner must supply independent parent-release,
        runtime-closure/resource terminal and run/host/dataset bindings. This
        fragment alone is not a terminal proof or qualification receipt.
        """
        self._need(self._terminal is not None and self._measured_at is not None
                   and self._owner is None,
                   "candidate_measurement_terminal_missing")
        return {
            "owner_receipt": dict(self._receipt),
            "owner_observation_fields": {
                "owner_identity_sha256": canonical_digest(owner_identity(self._receipt)),
                "cold_started_ns": self._cold, "ready_ns": self._ready,
                "terminal_ns": self._terminal, "peak_memory_bytes": self._peak,
                "peak_memory_basis": PEAK_BASIS, "peak_observed_on_retained_job": True,
                "measured_at": self._measured_at,
                "requests": [dict(row) for row in self._rows],
            },
            "peak_observed_ns": self._peak_ns,
            "candidate_only": True,
            "qualification_receipt_issued": False,
            "activation_allowed": False,
        }
