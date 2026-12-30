"""Explicit ADC-only Qwen DFlash2 exclusive qualification, never shared fit.

Drive the already reviewed, pinned four-request native screen under the real
registered idle worker's exclusive fence and a retained Windows Job. Nothing
here installs, configures, selects, or promotes an inference route.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import stat
import subprocess
import threading
import time
from pathlib import Path
from contextlib import ExitStack, contextmanager
from typing import Any

MODEL = "qwen3.5:4b-q4_K_M"
ROOT = Path(r"C:\AI\benchmarks")
PYTHON = Path(r"C:\Python313\python.exe")
SMI = Path(r"C:\Windows\System32\nvidia-smi.exe")
PYTHON_SHA = "7d96a4ed35d6e596cd9dd8933feafc66349cc21f75be3b15c89fd336e50140c1"
SMI_SHA = "c9a9f95220444f06a95eb650c28ad3365de75233ceae86bd6c445ffcf50089b3"
RUNNER_SHA = "33ace73e952688b48986836d5dbfd598f791a961274d54b609f477ccd23d7f69"
LAUNCHER_SHA = "d1e901531fdae3d6e5e504f5d57c9d3467d064e39f2dd5c69b38b7f464f988eb"
TARGET_SHA = "217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14"
DRAFT_SHA = "1f9d639423cf61dc38ced018e6ba37c9549859ef4832240304c506e2a4653636"
REVISION = "30b3543c9438d7a05f3e085a2e232e2b071ad974"
GPU_UUID = "GPU-f50eff5a-e9b3-cef6-c2da-32bf84bd6460"
PORT = 18785
JOB_LIMIT_MIB = 8192
START = (12288, 12288, 11264)
FLOORS = (3072, 3072, 3072)
MAX_SECONDS = 1260
_MAX_RESULT = 256 * 1024
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_RUN = re.compile(r"[a-z0-9-]{8,48}\Z")


class ExclusivePairHold(RuntimeError):
    """Fixed diagnostic only; paths, response payload and private data stay local."""


def _need(value: Any, reason: str) -> None:
    if not value:
        raise ExclusivePairHold(reason)


def _ordinary(path: Path, *, directory: bool = False) -> os.stat_result:
    for item in (path, *path.parents):
        info = item.lstat()
        kind = stat.S_ISDIR if item != path or directory else stat.S_ISREG
        _need(kind(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400,
              "paired_path_unverified")
    return path.lstat()


@contextmanager
def _read_pin(path: Path, digest: str | None, *, size: int | None = None):
    """Retain an ordinary exact read-only Windows handle denying write/delete."""
    import ctypes
    from ctypes import wintypes
    import msvcrt

    before = _ordinary(path)
    _need(size is None or before.st_size == size, "paired_file_identity")
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                             ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k.CreateFileW.restype = wintypes.HANDLE
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.CloseHandle.restype = wintypes.BOOL
    handle = k.CreateFileW(str(path), 0x80000000, 1, None, 3, 0x00200000, None)
    _need(handle not in (0, None, ctypes.c_void_p(-1).value), "paired_file_open")
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY | os.O_NOINHERIT)
    except BaseException:
        k.CloseHandle(handle)
        raise
    try:
        stream = os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise
    with stream:
        identity = lambda st: (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)
        _need(identity(before) == identity(os.fstat(stream.fileno()))
              and not os.get_inheritable(stream.fileno()), "paired_file_identity")
        if digest is not None:
            _need(hashlib.file_digest(stream, "sha256").hexdigest() == digest, "paired_file_digest")
            stream.seek(0)
        _need(identity(_ordinary(path)) == identity(before), "paired_file_identity")
        try:
            yield stream
        finally:
            _need(identity(_ordinary(path)) == identity(os.fstat(stream.fileno())) == identity(before),
                  "paired_file_drift")


@contextmanager
def _hold_dir(path: Path):
    # Deny rename/delete of exact ordinary ancestors, while permitting the
    # already-authorized fresh stage's own file creation.
    import ctypes
    from ctypes import wintypes
    before = _ordinary(path, directory=True)
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                             ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k.CreateFileW.restype = wintypes.HANDLE
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.CloseHandle.restype = wintypes.BOOL
    handle = k.CreateFileW(str(path), 0x80, 3, None, 3, 0x02200000, None)
    _need(handle not in (0, None, ctypes.c_void_p(-1).value), "paired_directory_open")
    try:
        # Directory attributes must describe the opened ordinary object, not
        # only a lexical pathname. FileIndex agrees with NTFS st_ino.
        class FileInfo(ctypes.Structure):
            _fields_ = [("attributes", wintypes.DWORD), ("creation", wintypes.FILETIME),
                        ("access", wintypes.FILETIME), ("write", wintypes.FILETIME),
                        ("vol", wintypes.DWORD), ("size_hi", wintypes.DWORD),
                        ("size_lo", wintypes.DWORD), ("links", wintypes.DWORD),
                        ("id_hi", wintypes.DWORD), ("id_lo", wintypes.DWORD)]
        k.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.POINTER(FileInfo)]
        k.GetFileInformationByHandle.restype = wintypes.BOOL
        info = FileInfo()
        _need(k.GetFileInformationByHandle(handle, ctypes.byref(info)) and info.attributes & 0x10
              and not info.attributes & 0x400
              and (info.id_hi << 32 | info.id_lo) == before.st_ino, "paired_directory_identity")
        after = _ordinary(path, directory=True)
        _need((after.st_dev, after.st_ino) == (before.st_dev, before.st_ino), "paired_directory_identity")
        yield
    finally:
        _need(k.CloseHandle(handle), "paired_directory_close")


def _stage(run_id: str) -> Path:
    _need(type(run_id) is str and _RUN.fullmatch(run_id) is not None, "paired_run_id")
    root = ROOT / ("qwen4b-dflash2-long-resource-" + run_id)
    _ordinary(root, directory=True)
    _need({row.name for row in root.iterdir()} == {"run.py", "launch-pinned-psutil.py"},
          "paired_stage_not_fresh")
    return root


def _query(args: list[str]) -> str:
    result = subprocess.run([str(SMI), *args], stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=5,
                            creationflags=subprocess.CREATE_NO_WINDOW,
                            env={"SystemRoot": r"C:\Windows", "PATH": r"C:\Windows\System32;C:\Windows"},
                            text=True, encoding="utf-8", errors="strict", check=True)
    _need(len(result.stdout) <= 8192 and not result.stderr.strip(), "paired_gpu_query")
    return result.stdout.strip()


def _capacity(job: Any, *, start: bool) -> tuple[int, int, int]:
    from .hardware import _windows_memory_status
    from .process_utils import process_identity, windows_job_contains_process

    row = _query(["--query-gpu=index,name,uuid,memory.total,memory.free,utilization.gpu,driver_version",
                  "--format=csv,noheader,nounits"])
    fields = [item.strip() for item in row.split(",")]
    _need(len(fields) == 7 and fields[:4] == ["0", "NVIDIA GeForce RTX 5070 Ti", GPU_UUID, "16303"]
          and fields[-1] == "621.47" and all(item.isascii() and item.isdigit() for item in fields[4:6]),
          "paired_gpu_identity")
    free, util = map(int, fields[4:6])
    mem = _windows_memory_status()
    _need(0 <= mem.ullAvailPhys <= mem.ullTotalPhys and mem.ullTotalPhys > 0
          and 0 <= mem.ullAvailPageFile <= mem.ullTotalPageFile and mem.ullTotalPageFile > 0
          and 0 <= free <= 16303 and 0 <= util <= 100, "paired_resource_shape")
    sample = (mem.ullAvailPhys // (1024**2), mem.ullAvailPageFile // (1024**2), free)
    _need(all(value >= floor for value, floor in zip(sample, START if start else FLOORS))
          and (not start or util <= 15), "paired_resource_floor")
    # The GPU query is not a GPU memory cap. Refuse all foreign/unknown compute
    # owners; only an exact live member of this Job is accepted after launch.
    apps = _query(["--query-compute-apps=pid,gpu_uuid", "--format=csv,noheader,nounits"])
    for line in apps.splitlines():
        bits = [item.strip() for item in line.split(",")]
        _need(len(bits) == 2 and bits[0].isascii() and bits[0].isdigit() and bits[1] == GPU_UUID,
              "paired_compute_roster_unknown")
        pid = int(bits[0])
        _need(job is not None and pid > 0, "paired_foreign_compute")
        owner = process_identity(pid)
        _need(owner is not None and windows_job_contains_process(job, pid, owner),
              "paired_foreign_compute")
    return sample


def _positive_number(value: Any) -> bool:
    return type(value) in (float, int) and math.isfinite(value) and value > 0


def _unique_pairs(pairs):
    out = {}
    for key, value in pairs:
        _need(key not in out, "paired_result_duplicate")
        out[key] = value
    return out


def _projection(raw: bytes) -> dict[str, Any]:
    """Accept only a completed pinned native screen; never publish raw rows."""
    _need(type(raw) is bytes and 0 < len(raw) <= _MAX_RESULT, "paired_result_size")
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
    _need(type(data) is dict and data.get("schema") == "qwen4b-dflash2-long-owned-resource-v1"
          and data.get("status") == "native_pair_screen_complete" and data.get("failure") is None
          and data.get("native_dispatch_attempts") == 4 and type(data.get("native_dispatch_attempts")) is int
          and data.get("row_attempts") == 4 and type(data.get("row_attempts")) is int
          and data.get("lock_released") is True and data.get("production_qualified") is False,
          "paired_result_terminal")
    qual = data["qualification"]
    _need(type(qual) is dict and set(qual) == {"complete", "native_pair_screen_pass", "native_draft_proven",
          "runtime_candidate", "production_qualified", "resource_upper_bound_verified"}
          and all(qual[key] is True for key in ("complete", "native_pair_screen_pass", "native_draft_proven"))
          and all(qual[key] is False for key in ("runtime_candidate", "production_qualified",
                                               "resource_upper_bound_verified")), "paired_result_terminal")
    pins = data["artifact_pins"]
    _need(type(pins) is dict and pins.get("model_sha256") == TARGET_SHA and pins.get("draft_sha256") == DRAFT_SHA
          and pins.get("runtime_revision") == REVISION and type(pins.get("runtime_files")) is int
          and pins["runtime_files"] == 27, "paired_result_identity")
    arms = data["arms"]
    _need(type(arms) is list and len(arms) == 1, "paired_result_arms")
    arm = arms[0]
    _need(type(arm) is dict and arm.get("arm") == "b512_draftq4" and arm.get("port") == PORT
          and arm.get("error") is None and all(arm.get(key) is True for key in
              ("launch", "launch_attempted", "stop_confirmed", "monitor_stopped", "listener_closed",
               "model_readback")), "paired_result_owner")
    ctx = arm["effective_contexts"]
    expected = {"n_seq_max": 1, "n_ctx": 65536, "n_ctx_seq": 65536, "n_batch": 512, "n_ubatch": 512}
    _need(ctx.get("source") == "owned_trace" and type(ctx.get("sha256")) is str
          and _SHA.fullmatch(ctx["sha256"]) is not None
          and all(type(ctx[key]) is dict and ctx[key] == expected
                  and all(type(v) is int for v in ctx[key].values()) for key in ("target", "draft")),
          "paired_result_context")
    for allocation in (ctx["allocation"], arm["final_allocation"]):
        _need(type(allocation) is dict and allocation.get("scope") == "owned_native_logged_buffer_events_not_peak_or_total"
              and allocation.get("resource_upper_bound_verified") is False
              and allocation.get("full_offload") == {"target": [33, 33], "draft": [7, 7]}
              and type(allocation.get("unclassified_buffer_event_count")) is int
              and allocation["unclassified_buffer_event_count"] == 0
              and type(allocation.get("events")) is list and bool(allocation["events"]),
              "paired_result_placement")
    rows = arm["rows"]
    _need(type(rows) is list and len(rows) == 4 and [r["label"] for r in rows] ==
          ["A_cold", "A_warm", "B_suffix", "B_cold"], "paired_result_rows")
    tokens = attempted = accepted = 0
    decode_ms = 0.0
    for row in rows:
        _need(all(row.get(k) is True for k in ("exact", "schema_valid", "completed"))
              and row.get("finish") == "stop", "paired_result_quality")
        n, a, c = row["draft_attempted"], row["draft_accepted"], row["usage"]["completion_tokens"]
        ms = row["timings"]["predicted_ms"]
        _need(all(type(v) is int for v in (n, a, c)) and 0 < a <= n and c > 0
              and _positive_number(ms), "paired_result_metrics")
        attempted += n; accepted += a; tokens += c; decode_ms += ms
    _need(type(arm.get("resource_samples")) is list and 0 < len(arm["resource_samples"]) <= 2000,
          "paired_result_samples")
    samples = arm["resource_samples"]
    keys = ("ram", "commit", "vram", "gpu_total", "owned_peak_working_set_bytes",
            "owned_current_private_bytes")
    _need(all(type(row) is dict and all(type(row.get(k)) is int and row[k] >= 0 for k in keys)
              and row["gpu_total"] == 16303 and row["vram"] <= row["gpu_total"]
              and row["ram"] >= FLOORS[0] and row["commit"] >= FLOORS[1]
              and row["vram"] >= FLOORS[2] for row in samples), "paired_result_samples")
    return {"state": "exclusive_native_pair_screen_pass", "profile": "long-q4",
            "target_sha256": TARGET_SHA, "draft_sha256": DRAFT_SHA,
            "result_sha256": hashlib.sha256(raw).hexdigest(),
            "completed": 4, "schema_valid": 4, "exact": 4, "completion_tokens": tokens,
            "draft_attempted": attempted, "draft_accepted": accepted,
            "decode_tokens_per_sec": tokens * 1000 / decode_ms,
            "native_resource_sample_count": len(samples),
            "native_observed_gpu_peak_total_mib": max(row["gpu_total"] - row["vram"] for row in samples),
            "native_observed_peak_working_set_bytes": max(row["owned_peak_working_set_bytes"] for row in samples),
            "native_observed_peak_private_sample_bytes": max(row["owned_current_private_bytes"] for row in samples),
            "admission": "exclusive_observed_screen_only", "resource_upper_bound_verified": False,
            "runnable": False, "production_qualified": False}


def _stop_job(process: Any) -> bool:
    from .process_utils import terminate_job_object, wait_job_object_empty, _release_process_job
    try:
        job = getattr(process, "_local_ai_job_handle", None)
        if not job:
            return False
        if process.poll() is None and not terminate_job_object(job):
            return False
        process.wait(timeout=15)
        if not wait_job_object_empty(job, timeout_ms=5000):
            if not terminate_job_object(job) or not wait_job_object_empty(job, timeout_ms=5000):
                return False
        return _release_process_job(process) is True
    except BaseException:
        return False


def _terminal_fence() -> bool:
    import psutil
    try:
        # Never delete a marker here. Missing is necessary; unknown is not absent.
        marker = ROOT / "qwen4b-dflash2-pmin-owner.lock"
        try:
            marker.lstat()
            return False
        except FileNotFoundError:
            _ordinary(ROOT, directory=True)
        # Unlike a best-effort PID lookup, an enumeration error is not absence.
        return not any(row.laddr and row.laddr.port == PORT and row.status == psutil.CONN_LISTEN
                       for row in psutil.net_connections(kind="tcp"))
    except (OSError, ValueError, RuntimeError, psutil.Error):
        return False


def run_owned_screen(worker: Any, *, run_id: str, confirmed: bool, cancel_event: threading.Event) -> dict[str, Any]:
    """Called only by the registered IdleGPUWorker; no external endpoint."""
    from .operational_mode import load_operational_mode, preprocessing_mode_ready
    from .process_utils import popen_managed, process_identity, windows_job_contains_process

    def denied(reason: str, *, cleanup: bool = True):
        return {"state": "hold", "reason": reason, "cleanup_verified": cleanup,
                "resource_upper_bound_verified": False, "runnable": False, "production_qualified": False}

    if os.name != "nt" or confirmed is not True or not isinstance(cancel_event, threading.Event):
        return denied("paired_confirmation_or_platform")
    try:
        # No model or stage read before explicit confirmation and real mode gate.
        state_dir = worker.config["server"]["state_dir"]
        snapshot = load_operational_mode(state_dir)
        scheduler = worker.scheduler
        if (worker.model != MODEL or worker.config is not scheduler.config
                or snapshot.degraded or snapshot.mode != "preprocessing"
                or not preprocessing_mode_ready(state_dir, snapshot)):
            return denied("paired_exclusive_mode_required")
        if not worker._setup_lock.acquire(blocking=False):
            return denied("paired_worker_busy")
    except (AttributeError, OSError, TypeError, ValueError, RuntimeError):
        return denied("paired_owner_unavailable")

    process = None
    lease = None
    claimed = False
    launch_called = False
    cleanup_unknown = False
    reason = "paired_owner_unavailable"
    projection = None
    initial = minimum = None
    outer_samples = 0
    stack = ExitStack()
    try:
        with worker._lock:
            _need(worker.enabled and not worker._closed and not worker._stop_unconfirmed
                  and not worker._active and not worker._lease and not worker._shared_capacity_lease
                  and not worker._cpu_lease, "paired_worker_busy")
        _need(not cancel_event.is_set() and not scheduler.foreground_busy()
              and not scheduler.foreground_pending(), "paired_foreground_pending")
        root = _stage(run_id)
        ancestors = dict.fromkeys(path for leaf in (root, PYTHON.parent, SMI.parent)
                                  for path in reversed((leaf, *leaf.parents)))
        for path in ancestors:
            stack.enter_context(_hold_dir(path))
        _need(root == _stage(run_id), "paired_stage_drift")
        for path, digest, length in ((PYTHON, PYTHON_SHA, None), (SMI, SMI_SHA, 1713896),
                                      (root/"run.py", RUNNER_SHA, 58598),
                                      (root/"launch-pinned-psutil.py", LAUNCHER_SHA, 2622)):
            stack.enter_context(_read_pin(path, digest, size=length))
        _need(_terminal_fence(), "paired_prior_owner_present")
        # Real exclusive acquisition unloads strictly verified known foreground
        # inventory and excludes capacity-sharing owners. Never borrow a lease.
        _need(scheduler.acquire_background_gpu(worker._idle_grace(), require_new=True),
              "paired_exclusive_lease_unavailable")
        claimed = True
        lease = scheduler.exclusive_background_gpu_generation()
        _need(type(lease) is str and _SHA.fullmatch(lease) is not None,
              "paired_durable_lease_unavailable")
        with worker._lock:
            worker._lease = True
            worker._cancel.clear()

        def current():
            now = load_operational_mode(state_dir)
            return (now == snapshot and not now.degraded and now.mode == "preprocessing"
                    and preprocessing_mode_ready(state_dir, now)
                    and not worker._closed and not worker._cancel.is_set()
                    and not cancel_event.is_set() and not scheduler.foreground_busy()
                    and not scheduler.foreground_pending()
                    and scheduler.exclusive_background_gpu_generation() == lease)

        _need(current(), "paired_owner_changed")
        initial = minimum = _capacity(None, start=True)
        outer_samples = 1
        _need(current() and _terminal_fence(),
              "paired_owner_changed")
        deadline = time.monotonic() + MAX_SECONDS
        launch_called = True
        try:
            process = popen_managed([str(PYTHON), "-I", "-B", str(root/"launch-pinned-psutil.py"),
                                     "--execute", "--owner-slot-confirmed"], cwd=str(root),
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, job_memory_limit_mb=JOB_LIMIT_MIB)
        except BaseException as exc:
            process = getattr(exc, "cleanup_process", None)
            cleanup_unknown = getattr(exc, "cleanup_unconfirmed", False) is True
            if process is None and not cleanup_unknown:
                launch_called = False
            raise ExclusivePairHold("paired_launch_failed") from None
        job = getattr(process, "_local_ai_job_handle", None)
        born = process_identity(process.pid)
        _need(job and born is not None and Path(born["executable"]) == PYTHON
              and windows_job_contains_process(job, process.pid, born),
              "paired_process_identity")
        # Outer continuous owner/physical watchdog; pinned child independently
        # fences native listener, artifacts, GPU floors, requests and deadline.
        while process.poll() is None:
            _need(time.monotonic() < deadline and current(), "paired_cancelled_or_expired")
            _need(process_identity(process.pid) == born
                  and windows_job_contains_process(job, process.pid, born), "paired_process_identity")
            sample = _capacity(job, start=False)
            minimum = tuple(min(a, b) for a, b in zip(minimum, sample))
            outer_samples += 1
            _need(current(), "paired_owner_changed")
            cancel_event.wait(1.0)
        _need(process.returncode == 0 and current(), "paired_child_hold")
        _need(_stop_job(process), "paired_job_cleanup_unconfirmed")
        process = None
        launch_called = False
        _need(_terminal_fence(), "paired_terminal_owner_unconfirmed")
        sample = _capacity(None, start=False)
        minimum = tuple(min(a, b) for a, b in zip(minimum, sample))
        outer_samples += 1
        result = root/"out"/"results.json"
        info = _ordinary(result)
        _need(0 < info.st_size <= _MAX_RESULT, "paired_result_size")
        stack.enter_context(_hold_dir(result.parent))
        with _read_pin(result, None, size=info.st_size) as stream:
            raw = stream.read(_MAX_RESULT + 1)
        _need(len(raw) == info.st_size, "paired_result_drift")
        projection = _projection(raw)
        _need(current(), "paired_owner_changed")
        reason = ""
    except ExclusivePairHold as exc:
        reason = str(exc)
    except BaseException:
        reason = "paired_owner_operation_failed"
    finally:
        try:
            if claimed:
                if process is not None:
                    cleanup_unknown = not _stop_job(process)
                    if not cleanup_unknown:
                        process = None
                elif launch_called:
                    cleanup_unknown = True
                if not cleanup_unknown:
                    cleanup_unknown = not _terminal_fence()
                # Keep the exact pins and retained Job if its child is still
                # uncertain. Later ordinary-runtime cleanup has no authority.
                if cleanup_unknown and process is not None:
                    worker._exclusive_pair_pin_stack = stack
                    stack = ExitStack()
                else:
                    try:
                        stack.close()
                    except BaseException:
                        reason = "paired_file_or_directory_drift"
                if not cleanup_unknown:
                    cleanup_unknown = (lease is None or
                        scheduler.release_background_gpu(expected_internal_digest=lease) is not True)
                with worker._lock:
                    worker._lease = cleanup_unknown
                    if cleanup_unknown:
                        worker._stop_unconfirmed = True
                        # Even a later ordinary-runtime stop must not release
                        # this direct qualification's unconfirmed lease.
                        worker._exclusive_pair_cleanup_hold = True
                        worker._exclusive_pair_process = process
        except BaseException:
            cleanup_unknown = True
            with worker._lock:
                worker._stop_unconfirmed = True
                worker._exclusive_pair_cleanup_hold = True
                worker._exclusive_pair_process = process
                if process is not None:
                    worker._exclusive_pair_pin_stack = stack
                    stack = ExitStack()
        finally:
            # Earlier preflight failures still release read-only pins; no lease
            # was issued. An uncertain child leaves scheduler fencing intact.
            try:
                stack.close()
            except BaseException:
                reason = "paired_file_or_directory_drift"
            worker._setup_lock.release()

    if cleanup_unknown:
        return denied("paired_terminal_owner_unconfirmed", cleanup=False)
    if reason or projection is None:
        return denied(reason or "paired_result_unavailable")
    return {**projection, "cleanup_verified": True, "host_job_commit_limit_mib": JOB_LIMIT_MIB,
            "outer_resource_sample_count": outer_samples, "outer_initial_mib": dict(zip(
                ("physical", "commit", "gpu_free"), initial)),
            "outer_minimum_mib": dict(zip(("physical", "commit", "gpu_free"), minimum))}
