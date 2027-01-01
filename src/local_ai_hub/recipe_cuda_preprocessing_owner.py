"""Contained CUDA owner for explicitly authorized, staged Qwen comparisons."""
from __future__ import annotations

import csv
import json
import os
import re
import shutil
import subprocess
import time

import psutil
from uuid import uuid4

from .gpu_monitor import gpu_capacity_identity
from .recipe_cpu_preprocessing_owner import CpuPreprocessingOwner


_SHA = re.compile(r"[0-9a-f]{64}\Z")
_PROFILES = frozenset({"qwen-cuda-short-q4-dflash2-n7", "qwen-cuda-long-q4-dflash2-n7"})


class _CudaLease:
    def __init__(self, scheduler, lease, owner, identity, authority):
        self.scheduler, self.lease, self.owner = scheduler, lease, owner
        self.identity, self.authority = identity, authority

    def current(self):
        return (self.authority() is True and not getattr(self.scheduler, "_shared_preprocessing_yield_requested", False)
                and self.lease.get("owner") == self.owner
                and self.lease.get("capacity_gpu_identity") == self.identity
                and getattr(self.scheduler, "_shared_preprocessing_gpu_lease", None) == self.lease)

    def release(self, *, cleanup_confirmed):
        if (cleanup_confirmed is not True or self.lease.get("owner") != self.owner
                or getattr(self.scheduler, "_shared_preprocessing_gpu_lease", None) != self.lease):
            return False
        return self.scheduler.release_preprocessing_gpu_capacity(self.lease) is True


def _windows_dedicated_bytes(pid: int) -> int:
    """Read the Windows per-process dedicated counter when WDDM hides NVML memory."""
    script = ("$ErrorActionPreference='Stop'; "
              "@(Get-CimInstance -Namespace root/cimv2 -ClassName "
              "Win32_PerfFormattedData_GPUPerformanceCounters_GPUProcessMemory | "
              "Select-Object Name,DedicatedUsage) | ConvertTo-Json -Compress")
    result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                            capture_output=True, text=True, timeout=3, check=True,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    rows = json.loads(result.stdout)
    if isinstance(rows, dict):
        rows = [rows]
    if not isinstance(rows, list):
        raise ValueError("invalid GPU process counters")
    matches = [row for row in rows if isinstance(row, dict) and isinstance(row.get("Name"), str)
               and re.match(rf"^pid_{pid}_luid_", row["Name"], re.IGNORECASE)]
    if len(matches) != 1:
        raise ValueError("ambiguous GPU process counter")
    value = matches[0].get("DedicatedUsage")
    if type(value) is str and value.isascii() and value.isdigit():
        value = int(value)
    if type(value) is not int or value <= 0:
        raise ValueError("invalid GPU process counter")
    return value


def _process_cuda_bytes(pid: int, identity: str) -> int:
    """Require a single observed CUDA device and a measurable process allocation."""
    if os.name != "nt" or type(pid) is not int or pid <= 0:
        raise RuntimeError("recipe_cuda_telemetry_unavailable")
    try:
        smi = shutil.which("nvidia-smi")
        if not smi and os.path.exists(r"C:\Windows\System32\nvidia-smi.exe"):
            smi = r"C:\Windows\System32\nvidia-smi.exe"
        if not smi:
            raise ValueError("nvidia-smi unavailable")
        result = subprocess.run(
            [smi, "--query-compute-apps=pid,gpu_uuid,used_gpu_memory",
             "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=3,
            check=True, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        matches = []
        for row in csv.reader(result.stdout.splitlines()):
            if len(row) != 3:
                raise ValueError("invalid row")
            process, device, memory = (part.strip() for part in row)
            if process == str(pid):
                if gpu_capacity_identity(device) != identity:
                    raise ValueError("unverified device allocation")
                if memory in ("N/A", "[N/A]"):
                    matches.append(_windows_dedicated_bytes(pid))
                elif memory.isascii() and memory.isdigit():
                    matches.append(int(memory) * 1024**2)
                else:
                    raise ValueError("unverified device allocation")
        if len(matches) != 1 or matches[0] <= 0:
            raise ValueError("missing or ambiguous allocation")
        return matches[0]
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise RuntimeError("recipe_cuda_telemetry_unavailable") from exc


class CudaPreprocessingOwner(CpuPreprocessingOwner):
    """Reuse the contained server lifecycle with a device-bound scheduler lease."""

    def __init__(self, *, gpu_identity: str, gpu_limit_bytes: int, **kwargs):
        if (type(gpu_identity) is not str or not _SHA.fullmatch(gpu_identity)
                or type(gpu_limit_bytes) is not int or gpu_limit_bytes <= 0):
            raise ValueError("recipe_cuda_limits_invalid")
        super().__init__(**kwargs)
        self.gpu_identity, self.gpu_limit_bytes = gpu_identity, gpu_limit_bytes
        self._gpu_sample = None

    def portable_device_matches(self, facts):
        """Bind portable inventory facts to the same live device used by the lease."""
        if os.name != "nt" or type(self.gpu_identity) is not str or not _SHA.fullmatch(self.gpu_identity):
            return False
        try:
            smi = shutil.which("nvidia-smi")
            if not smi and os.path.exists(r"C:\Windows\System32\nvidia-smi.exe"):
                smi = r"C:\Windows\System32\nvidia-smi.exe"
            if not smi:
                return False
            result = subprocess.run(
                [smi, "--query-gpu=gpu_uuid,compute_cap,memory.total",
                 "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=3,
                check=True, creationflags=subprocess.CREATE_NO_WINDOW,
            )
            matches = []
            for row in csv.reader(result.stdout.splitlines()):
                if len(row) != 3:
                    return False
                uuid, cap, memory = (part.strip() for part in row)
                if gpu_capacity_identity(uuid) == self.gpu_identity:
                    value = float(cap)
                    if not value.is_integer() and abs(value * 10 - round(value * 10)) > 1e-6:
                        return False
                    matches.append({"compute_capability": round(value * 10),
                                    "minimum_dedicated_vram_mib": int(memory)})
            return len(matches) == 1 and matches[0] == facts
        except (OSError, ValueError, OverflowError, subprocess.SubprocessError):
            return False

    def _profile_allowed(self, candidate, spec):
        return candidate.get("source_profile_id") in _PROFILES and spec.get("role") == "preprocessing"

    def _stage_allowed(self, profile):
        layers = profile["route_settings"].get("gpu_layers")
        return profile["runtime"].get("accelerator") == "cuda" and type(layers) is int and layers > 0

    def _acquire_lease(self, experiment_id, threads):
        if psutil.virtual_memory().available < self.memory_limit_mib * 1024**2:
            return None
        owner = "preprocess-runtime:recipe-cuda-" + uuid4().hex
        lease = self.scheduler.acquire_preprocessing_gpu_capacity(owner, self.gpu_limit_bytes)
        if not isinstance(lease, dict) or lease.get("state") != "admitted" or lease.get("owner") != owner:
            return None
        return _CudaLease(self.scheduler, lease, owner, self.gpu_identity, self.authority_current)

    def _sample(self):
        ram, _ = super()._sample()
        now = time.monotonic()
        if self._gpu_sample is None or now - self._gpu_sample[0] >= 0.25:
            used = _process_cuda_bytes(self._process.pid, self.gpu_identity)
            if used > self.gpu_limit_bytes or not self._live():
                raise RuntimeError("recipe_cuda_allocation_exceeded_or_lost")
            self._gpu_sample = (now, self._process.pid, used)
        if self._gpu_sample[1] != self._process.pid:
            raise RuntimeError("recipe_cuda_process_changed")
        return ram, self._gpu_sample[2]

    def admit(self, candidate, spec, experiment_id):
        with self._lock:
            self._gpu_sample = None
            if not super().admit(candidate, spec, experiment_id):
                return False
            try:
                self._sample()
                return True
            except BaseException:
                if not self.close():
                    raise RuntimeError("recipe_cuda_cleanup_unconfirmed") from None
                raise
