from __future__ import annotations

import ctypes
import hashlib
import secrets
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

_LOGGER = logging.getLogger(__name__)
from typing import Any, overload

from .hardware import _is_integrated_gpu, _memory_bytes, _windows_memory_status, detect_hardware
from .process_utils import hidden_run_kwargs

GPU_TELEMETRY_CACHE_SECONDS = 1.5

# Per-process opaque identity prevents publishing a raw physical hardware UUID.
_GPU_CAPACITY_IDENTITY_KEY = secrets.token_bytes(32)


def gpu_capacity_identity(uuid: str) -> str | None:
    if not isinstance(uuid, str) or not re.fullmatch(r"GPU-[0-9a-fA-F-]{8,64}", uuid):
        return None
    return hashlib.blake2s(uuid.casefold().encode("ascii"), key=_GPU_CAPACITY_IDENTITY_KEY).hexdigest()


_GPU_CACHE: dict[str, Any] = {}
_GPU_CACHE_TIME = 0.0
_GPU_LOCK = threading.Lock()
_GPU_LOCK_TIMEOUT_SECONDS = 2.0
_WINDOWS_CACHE: dict[str, Any] = {}
_WINDOWS_CACHE_TIME = 0.0
_WINDOWS_LOCK = threading.Lock()
_WINDOWS_REFRESHING = False
_CPU_COUNTER_LOCK = threading.Lock()
_CPU_COUNTER_BASELINES: dict[str, tuple[int, ...]] = {}


@overload
def _safe_float(value: Any, default: float = 0.0) -> float: ...


@overload
def _safe_float(value: Any, default: None) -> float | None: ...


def _safe_float(value: Any, default: float | None = 0.0) -> float | None:
    try:
        number = float(str(value).strip().replace("W", "").replace("%", "").replace("C", ""))
        return number if math.isfinite(number) else default
    except (TypeError, ValueError):
        return default


def _bounded_percent(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
        if not math.isfinite(number):
            return None
        return round(min(100.0, max(0.0, number)), 1)
    except (TypeError, ValueError):
        return None


def _linux_cpu_counters() -> tuple[int, ...] | None:
    """Return aggregate busy/total and source state counters from bounded proc read."""
    try:
        with open("/proc/stat", "rb") as source:
            line = source.readline(4096)
    except OSError:
        return None
    if not line or len(line) >= 4096:
        return None
    try:
        fields = line.decode("ascii").split()
        if not fields or fields[0] != "cpu" or len(fields) < 5:
            return None
        values = [int(value) for value in fields[1:9]]
        if len(values) < 4 or any(value < 0 for value in values):
            return None
        # user/nice/system/idle/iowait/irq/softirq/steal; guest fields are
        # excluded because Linux already includes them in user/nice.
        values.extend([0] * (8 - len(values)))
        total = sum(values)
        idle = values[3] + values[4]
        return (total - idle, total, *values) if total > 0 else None
    except (UnicodeDecodeError, ValueError):
        return None


def _macos_cpu_counters() -> tuple[int, ...] | None:
    """Read cumulative aggregate processor states through the bounded Mach API."""
    try:
        lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        natural = ctypes.c_uint32
        processor_count = natural()
        info = ctypes.POINTER(natural)()
        info_count = natural()
        lib.mach_host_self.restype = natural
        lib.host_processor_info.argtypes = [
            natural, ctypes.c_int, ctypes.POINTER(natural),
            ctypes.POINTER(ctypes.POINTER(natural)), ctypes.POINTER(natural),
        ]
        lib.host_processor_info.restype = ctypes.c_int
        result = lib.host_processor_info(
            lib.mach_host_self(), 2, ctypes.byref(processor_count),
            ctypes.byref(info), ctypes.byref(info_count),
        )
        if result != 0 or not info or not 0 < processor_count.value <= 4096:
            return None
        states_per_cpu = 4  # CPU_STATE_USER, SYSTEM, IDLE, NICE
        expected = processor_count.value * states_per_cpu
        if info_count.value != expected:
            return None
        states = [int(info[index]) for index in range(expected)]
        return _aggregate_macos_cpu_states(states, processor_count.value)
    except (AttributeError, OSError, TypeError, ValueError):
        return None
    finally:
        address = ctypes.cast(info, ctypes.c_void_p).value if "info" in locals() and info else None
        count = info_count.value if "info_count" in locals() else 0
        if address and count and "lib" in locals():
            _deallocate_macos_cpu_buffer(lib, address, count, natural)


def _macos_task_self_port(lib: Any) -> int:
    return ctypes.c_uint.in_dll(lib, "mach_task_self_").value


def _deallocate_macos_cpu_buffer(lib: Any, address: int, count: int, natural: Any) -> None:
    try:
        task = _macos_task_self_port(lib)
        lib.vm_deallocate.argtypes = [natural, ctypes.c_void_p, ctypes.c_uint64]
        result = lib.vm_deallocate(task, ctypes.c_void_p(address), count * ctypes.sizeof(natural))
        if result != 0:
            _LOGGER.debug("Mach CPU counter buffer release returned %s", result)
    except (AttributeError, OSError, TypeError):
        _LOGGER.debug("Mach CPU counter buffer release failed")


def _aggregate_macos_cpu_states(states: list[int], processor_count: int) -> tuple[int, ...] | None:
    states_per_cpu = 4
    if (not isinstance(processor_count, int) or isinstance(processor_count, bool)
            or not 0 < processor_count <= 4096 or len(states) != processor_count * states_per_cpu
            or any(not isinstance(value, int) or isinstance(value, bool) or value < 0 for value in states)):
        return None
    user = sum(states[0::states_per_cpu])
    system = sum(states[1::states_per_cpu])
    idle = sum(states[2::states_per_cpu])
    nice = sum(states[3::states_per_cpu])
    total = user + system + idle + nice
    return (user + system + nice, total, *states) if total > 0 else None


def _cpu_counters(platform: str) -> tuple[int, ...] | None:
    if platform.startswith("linux"):
        return _linux_cpu_counters()
    if platform == "darwin":
        return _macos_cpu_counters()
    return None


def _cpu_delta_percent(platform: str, counters: tuple[int, ...] | None) -> float | None:
    """Return utilization only for valid positive deltas; rebase after resets."""
    if (not isinstance(counters, tuple) or len(counters) < 2
            or any(not isinstance(value, int) or isinstance(value, bool) or value < 0 for value in counters)):
        return None
    busy, total = counters[:2]
    if busy > total or total <= 0:
        return None
    with _CPU_COUNTER_LOCK:
        previous = _CPU_COUNTER_BASELINES.get(platform)
        _CPU_COUNTER_BASELINES[platform] = counters
    if previous is None:
        return None
    if len(previous) != len(counters):
        return None
    previous_busy, previous_total = previous[:2]
    busy_delta, total_delta = busy - previous_busy, total - previous_total
    state_deltas = (current - old for current, old in zip(counters[2:], previous[2:]))
    if (busy_delta < 0 or total_delta <= 0 or busy_delta > total_delta
            or any(delta < 0 for delta in state_deltas)):
        return None
    return _bounded_percent(100.0 * busy_delta / total_delta)


def _refresh_windows_sample() -> None:
    global _WINDOWS_CACHE, _WINDOWS_CACHE_TIME, _WINDOWS_REFRESHING
    sample: dict[str, Any] = {}
    script = (
        "$ErrorActionPreference = 'SilentlyContinue'; "
        "$adapters = @(Get-CimInstance -ClassName Win32_VideoController | Where-Object { $_.Name -match 'Intel|AMD|Radeon|NVIDIA|Arc' } | Select-Object Name,AdapterRAM); "
        "$cpuValues = @(Get-CimInstance -ClassName Win32_Processor | ForEach-Object { $_.LoadPercentage } | Where-Object { $null -ne $_ }); "
        "$cpu = $null; if ($cpuValues.Count -gt 0) { $cpu = [math]::Round(($cpuValues | Measure-Object -Average).Average, 1) }; "
        "$engines = @(); try { $engines = @(Get-CimInstance -Namespace root/cimv2 -ClassName Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine -ErrorAction Stop | Select-Object Name,UtilizationPercentage) } catch {}; "
        "[pscustomobject]@{ adapters = $adapters; cpu_utilization_pct = $cpu; engines = $engines } | ConvertTo-Json -Compress -Depth 4"
    )
    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=6.0, check=False,
            encoding="utf-8", errors="replace", **hidden_run_kwargs(),
        )
        if completed.returncode == 0 and getattr(completed, "stdout", None) and completed.stdout.strip():
            parsed = json.loads(completed.stdout)
            if isinstance(parsed, dict):
                sample = parsed
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        _LOGGER.debug("Windows hardware sample unavailable (%s)", type(exc).__name__)
    finally:
        with _WINDOWS_LOCK:
            _WINDOWS_CACHE, _WINDOWS_CACHE_TIME = sample, time.time()
            _WINDOWS_REFRESHING = False


def _windows_sample() -> dict[str, Any]:
    """Return cached Windows counters and refresh them off the request thread."""
    global _WINDOWS_REFRESHING
    if os.name != "nt" or not shutil.which("powershell"):
        return {}
    now = time.time()
    if _WINDOWS_CACHE_TIME and now - _WINDOWS_CACHE_TIME < 1.5:
        return {**_WINDOWS_CACHE, "_sample_timestamp": _WINDOWS_CACHE_TIME}
    with _WINDOWS_LOCK:
        now = time.time()
        if _WINDOWS_CACHE_TIME and now - _WINDOWS_CACHE_TIME < 1.5:
            return {**_WINDOWS_CACHE, "_sample_timestamp": _WINDOWS_CACHE_TIME}
        if _WINDOWS_REFRESHING:
            return dict(_WINDOWS_CACHE)
        try:
            _WINDOWS_REFRESHING = True
            threading.Thread(target=_refresh_windows_sample, daemon=True, name="windows-hardware-telemetry").start()
        except RuntimeError as exc:
            _WINDOWS_REFRESHING = False
            _LOGGER.debug("Windows hardware sampler could not start (%s)", type(exc).__name__)
        except Exception:
            _WINDOWS_REFRESHING = False
            raise
    with _WINDOWS_LOCK:
        return {**_WINDOWS_CACHE, "_sample_timestamp": _WINDOWS_CACHE_TIME} if _WINDOWS_CACHE_TIME else dict(_WINDOWS_CACHE)


def _windows_engine_usage(engines: Any) -> dict[str, float | None]:
    """Return busiest GPU and neural engines from Windows per-process counters."""
    if isinstance(engines, dict):
        items = [engines]
    elif isinstance(engines, list):
        items = engines
    else:
        items = []
    totals: dict[tuple[str, str, str, str, str], float] = {}
    pattern = re.compile(r"_luid_(0x[0-9a-f]+)_(0x[0-9a-f]+)_phys_(\d+)_eng_(\d+)_engtype_(.*)$", re.IGNORECASE)
    for item in items:
        if not isinstance(item, dict):
            continue
        match = pattern.search(str(item.get("Name", "")))
        if not match:
            continue
        engine_type = match.group(5).strip().lower()
        if not engine_type:
            continue
        usage = _bounded_percent(item.get("UtilizationPercentage"))
        if usage is None:
            continue
        key = (match.group(1).lower(), match.group(2).lower(), match.group(3), match.group(4), engine_type)
        totals[key] = totals.get(key, 0.0) + usage
    gpu_engines = [min(100.0, value) for (*_, kind), value in totals.items() if "neural" not in kind and "npu" not in kind]
    npu_engines = [min(100.0, value) for (*_, kind), value in totals.items() if "neural" in kind or "npu" in kind]
    return {
        "gpu_utilization_pct": round(max(gpu_engines), 1) if gpu_engines else None,
        "npu_utilization_pct": round(max(npu_engines), 1) if npu_engines else None,
    }


def _nvidia_live() -> dict[str, Any] | None:
    smi = shutil.which("nvidia-smi")
    if not smi and os.name == "nt":
        candidate = r"C:\Windows\System32\nvidia-smi.exe"
        if os.path.exists(candidate):
            smi = candidate
    if not smi:
        return None
    try:
        completed = subprocess.run(
            [smi, "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw,memory.free,index,uuid", "--format=csv,noheader,nounits"],
            stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=2.0, check=False, encoding="utf-8", errors="replace", **hidden_run_kwargs(),
        )
        if completed.returncode != 0 or not completed.stdout.strip():
            return None
        rows = [[p.strip() for p in line.split(",")] for line in completed.stdout.splitlines() if line.strip()]
        parts = rows[0]
        identity: dict[str, Any] = {}
        # Preserve ordinary metric fallback, but no capacity identity when
        # any enumerated device/index is ambiguous or malformed.
        keys = [(int(row[7]), gpu_capacity_identity(row[8])) for row in rows
                if len(row) == 9 and row[7].isascii() and row[7].isdigit() and len(row[7]) <= 3]
        if (len(keys) == len(rows) and all(key[1] is not None for key in keys)
                and len({key[0] for key in keys}) == len(keys) and len({key[1] for key in keys}) == len(keys)):
            identity = {"capacity_gpu_index": keys[0][0], "capacity_gpu_identity": keys[0][1]}
        if len(parts) < 7:
            return None
        used_mb = _safe_float(parts[2], default=float("nan"))
        total_mb = _safe_float(parts[3], default=float("nan"))
        if not (math.isfinite(used_mb) and math.isfinite(total_mb)
                and total_mb > 0 and 0 <= used_mb <= total_mb):
            return None
        free_mb = _safe_float(parts[6], default=float("nan"))
        # Preserve an actual driver measurement, never synthesize free capacity
        # from usage, percentages or inventory. Unsupported data stays unknown.
        available_mb = free_mb if math.isfinite(free_mb) and 0 <= free_mb <= total_mb else None
        return {
            "available": True, "vendor": "nvidia", "backend": "cuda", "gpu_name": parts[0],
            "gpu_utilization_pct": _bounded_percent(parts[1]), "vram_used_mb": used_mb, "vram_total_mb": total_mb,
            "vram_available_mb": available_mb,
            "vram_used_pct": round(100.0 * used_mb / total_mb, 1),
            "temperature_c": _safe_float(parts[4], default=None),
            "power_draw_w": _safe_float(parts[5], default=None), "timestamp": time.time(), **identity,
        }
    except Exception:
        return None


def _rocm_live() -> dict[str, Any] | None:
    smi = shutil.which("rocm-smi")
    if not smi:
        return None
    try:
        import json
        completed = subprocess.run(
            [smi, "--showproductname", "--showuse", "--showmeminfo", "vram", "--json"],
            stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=2.0, check=False, encoding="utf-8", errors="replace", **hidden_run_kwargs(),
        )
        if completed.returncode == 0 and getattr(completed, "stdout", None) and completed.stdout.strip():
            data = json.loads(completed.stdout)
            if isinstance(data, dict):
                first_card = next(iter(data.values())) if data else {}
                used_bytes = _safe_float(first_card.get("VRAM Total Used Memory (B)", 0))
                total_bytes = _safe_float(first_card.get("VRAM Total Memory (B)", 0))
                used_mb = used_bytes / (1024 * 1024) if used_bytes else 0.0
                total_mb = total_bytes / (1024 * 1024) if total_bytes else 0.0
                use_pct = _safe_float(first_card.get("GPU use (%)", 0))
                result = {
                    "available": True, "vendor": "amd", "backend": "rocm", "gpu_name": "AMD Radeon GPU",
                    "gpu_utilization_pct": use_pct, "vram_used_mb": round(used_mb, 1), "vram_total_mb": round(total_mb, 1),
                    "vram_used_pct": round(100.0 * used_mb / max(1.0, total_mb), 1) if total_mb else 0.0,
                    "live_metrics": True, "timestamp": time.time(),
                }
                # ROCm reports total/used, not allocatable free memory. Only
                # publish an advisory unallocated estimate for one discrete card.
                if len(data) == 1 and re.fullmatch(r"card[0-9]+", next(iter(data))):
                    from .accelerators import _gpu_kind
                    product = {key.casefold(): str(value).strip() for key, value in first_card.items() if value}
                    name = product.get("card series") or product.get("card model") or ""
                    raw_memory = [str(first_card.get(key, "")).strip() for key in
                                  ("VRAM Total Used Memory (B)", "VRAM Total Memory (B)")]
                    if (_gpu_kind("amd", name, []) == "discrete"
                            and all(re.fullmatch(r"[0-9]{1,20}", value) for value in raw_memory)):
                        used, total = map(int, raw_memory)
                        if 0 <= used <= total <= 2**64 - 1 and total > 0:
                            result.update(gpu_name=name, rocm_unallocated_vram_mib=(total - used) // 1024**2)
                return result
    except Exception:
        pass
    return None


def _windows_shared_memory_metrics() -> dict[str, float] | None:
    """Read current system RAM capacity for integrated GPUs using shared memory."""
    if sys.platform != "win32":
        return None

    class _MemoryStatusEx(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = _MemoryStatusEx()
    status.dwLength = ctypes.sizeof(status)
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        read_status = kernel32.GlobalMemoryStatusEx
        read_status.argtypes = [ctypes.POINTER(_MemoryStatusEx)]
        read_status.restype = ctypes.c_int
        if not read_status(ctypes.byref(status)) or status.ullTotalPhys <= 0:
            return None
    except (AttributeError, OSError, TypeError, ValueError):
        return None

    mib = 1024 * 1024
    total_mb = status.ullTotalPhys / mib
    available_mb = min(total_mb, status.ullAvailPhys / mib)
    return {
        "unified_memory_mb": round(total_mb, 1),
        "unified_memory_used_mb": round(total_mb - available_mb, 1),
        "unified_memory_available_mb": round(available_mb, 1),
        "unified_memory_used_pct": round(100.0 * (total_mb - available_mb) / total_mb, 1),
    }


def _windows_live() -> dict[str, Any] | None:
    if os.name != "nt":
        return None
    try:
        sample = _windows_sample()
        adapters = sample.get("adapters") or []
        if isinstance(adapters, dict):
            adapters = [adapters]
        if not adapters:
            return None
        data = adapters[0]
        name = str(data.get("Name", "Windows GPU"))
        raw_ram = float(data.get("AdapterRAM", 0))
        total_mb = round(raw_ram / (1024 * 1024), 1)
        vendor = "amd" if "amd" in name.lower() or "radeon" in name.lower() else "intel" if "intel" in name.lower() else "nvidia" if "nvidia" in name.lower() else "generic"
        backend = "directml" if vendor in {"amd", "intel"} else "cuda" if vendor == "nvidia" else "directx"
        from .hardware import _is_integrated_gpu
        is_integrated = _is_integrated_gpu(vendor, name, int(total_mb))
        engine_usage = _windows_engine_usage(sample.get("engines"))
        utilization = engine_usage["gpu_utilization_pct"] if len(adapters) == 1 else None
        result = {
            "available": True, "vendor": vendor, "backend": backend, "gpu_name": name,
            "vram_used_mb": 0.0,
            "vram_total_mb": 0.0 if is_integrated else total_mb,
            "reported_adapter_memory_mb": total_mb if is_integrated else 0.0,
            "integrated": is_integrated, "shared_memory": is_integrated,
            "vram_used_pct": 0.0, "live_metrics": utilization is not None, "timestamp": time.time(),
        }
        if is_integrated:
            result.update(_windows_shared_memory_metrics() or {})
        if utilization is not None:
            result["gpu_utilization_pct"] = utilization
        return result
    except Exception:
        pass
    return None


def get_gpu_telemetry_for_hardware(hardware: dict[str, Any] | None, *, refresh: bool = False) -> dict[str, Any]:
    """Use configured and OpenVINO device inventories for Windows iGPU memory."""
    if os.name == "nt" and isinstance(hardware, dict):
        candidates: list[dict[str, Any]] = []
        for key in ("gpus", "openvino_gpu_devices"):
            devices = hardware.get(key)
            if isinstance(devices, list):
                candidates.extend(device for device in devices if isinstance(device, dict))
        devices = hardware.get("openvino_devices")
        if isinstance(devices, list):
            candidates.extend(
                device for device in devices
                if isinstance(device, dict)
                and (str(device.get("kind", "")).casefold() == "gpu"
                     or str(device.get("device", "")).casefold() == "gpu")
            )

        for integrated in candidates:
            vendor = str(integrated.get("vendor", "unknown"))
            name = str(integrated.get("name", integrated.get("gpu_name", "")))
            reported_memory_mb = _safe_float(
                integrated.get("vram_mb", integrated.get("reported_adapter_memory_mb", 0))
            )
            if integrated.get("integrated") is not True and not _is_integrated_gpu(
                vendor, name, int(max(0.0, reported_memory_mb))
            ):
                continue
            shared_memory = _windows_shared_memory_metrics()
            if shared_memory is not None:
                return {
                    "available": True,
                    "vendor": vendor,
                    "backend": integrated.get("backend", "windows"),
                    "gpu_name": name or "Integrated GPU",
                    "vram_total_mb": 0,
                    "vram_available_mb": None,
                    "reported_adapter_memory_mb": max(0, int(reported_memory_mb)),
                    "unified_memory_mb": shared_memory["unified_memory_mb"],
                    "unified_memory_used_mb": shared_memory["unified_memory_used_mb"],
                    "unified_memory_available_mb": shared_memory["unified_memory_available_mb"],
                    "unified_memory_used_pct": shared_memory["unified_memory_used_pct"],
                    "integrated": True,
                    "shared_memory": True,
                    "live_metrics": False,
                    "timestamp": time.time(),
                }
    return get_gpu_telemetry(refresh=True) if refresh else get_gpu_telemetry()


def get_gpu_telemetry(*, refresh: bool = False) -> dict[str, Any]:
    """Return vendor-neutral GPU information and live metrics where available."""
    global _GPU_CACHE, _GPU_CACHE_TIME
    now = time.monotonic()
    if not refresh and _GPU_CACHE and now - _GPU_CACHE_TIME < GPU_TELEMETRY_CACHE_SECONDS:
        return dict(_GPU_CACHE)
    if not _GPU_LOCK.acquire(timeout=_GPU_LOCK_TIMEOUT_SECONDS):
        return {
            "available": False,
            "reason": "GPU telemetry sampler lock timed out",
            "telemetry_error": "sampling_lock_timeout",
            "telemetry_stale": True,
            "timestamp": time.time(),
        }
    try:
        now = time.monotonic()
        if not refresh and _GPU_CACHE and now - _GPU_CACHE_TIME < GPU_TELEMETRY_CACHE_SECONDS:
            return dict(_GPU_CACHE)
        live = _nvidia_live()
        if (live is None and os.name == "nt" and _GPU_CACHE.get("vendor") == "nvidia"
                and _GPU_CACHE.get("capacity_gpu_identity")):
            # The previous device is a routing hint only. Inventory/other
            # adapters cannot verify its free VRAM and can hold the shared
            # probe lock past the foreground deadline. Cache the failure
            # without identity so the next refresh can rediscover hardware.
            live = {
                "available": False,
                "vendor": "nvidia",
                "telemetry_error": "nvidia_smi_unavailable",
                "reason": "NVIDIA live GPU sample unavailable",
            }
        if live is None:
            live = _rocm_live()
        if live is None:
            live = _windows_live()
        if live is not None:
            _GPU_CACHE, _GPU_CACHE_TIME = live, now
            return dict(live)
        # Static hardware inventory remains useful for device metadata, but
        # optional OpenVINO discovery can block in Core.available_devices.
        # Skip that unbounded probe in this telemetry sampling path.
        hw = detect_hardware(include_openvino=False)
        gpus = hw.get("gpus", []) if isinstance(hw, dict) else []
        if not gpus:
            result = {"available": False, "reason": "no supported GPU telemetry provider detected"}
        else:
            gpu = dict(gpus[0])
            integrated = bool(gpu.get("integrated", False))
            reported_vram = int(gpu.get("vram_mb", 0) or 0)
            reported_free = _safe_float(gpu.get("vram_free_mb"), default=float("nan"))
            available_mb = (
                reported_free
                if not integrated and math.isfinite(reported_free) and 0 <= reported_free <= reported_vram
                else None
            )
            result = {
                "available": True, "vendor": gpu.get("vendor", "unknown"), "backend": gpu.get("backend", "unknown"),
                "gpu_name": gpu.get("name", "GPU"),
                # Windows AdapterRAM on an iGPU is aperture metadata, not a safe
                # dedicated-memory budget. Keep it diagnostic-only.
                "vram_total_mb": 0 if integrated else reported_vram,
                "vram_available_mb": available_mb,
                "reported_adapter_memory_mb": reported_vram if integrated else 0,
                "unified_memory_mb": int(gpu.get("unified_memory_mb", 0) or 0),
                "integrated": integrated, "shared_memory": bool(gpu.get("shared_memory", integrated)),
                "live_metrics": False,
            }
            if integrated:
                shared_memory = _windows_shared_memory_metrics()
                if shared_memory is not None:
                    result.update(shared_memory)
                    result["timestamp"] = time.time()
        _GPU_CACHE, _GPU_CACHE_TIME = result, now
        return dict(result)
    finally:
        _GPU_LOCK.release()


def get_system_telemetry() -> dict[str, Any]:
    hw = detect_hardware() or {}
    cpu_info = hw.get("cpu") or {}
    ram_info = hw.get("ram") or {}
    total_gb = float(ram_info.get("total_gb", 0.0) or 0.0)
    available_gb = float(ram_info.get("available_gb", 0.0) or 0.0)
    used_gb = max(0.0, total_gb - available_gb)
    gpu = get_gpu_telemetry()
    windows_sample = _windows_sample()
    engine_usage = _windows_engine_usage(windows_sample.get("engines"))
    adapters = windows_sample.get("adapters") or []
    if isinstance(adapters, dict):
        adapters = [adapters]
    from .hardware import _is_integrated_gpu
    integrated_adapters = [
        adapter for adapter in adapters
        if isinstance(adapter, dict)
        and _is_integrated_gpu(
            "intel" if "intel" in str(adapter.get("Name", "")).lower() else
            "amd" if "amd" in str(adapter.get("Name", "")).lower() or "radeon" in str(adapter.get("Name", "")).lower() else "generic",
            str(adapter.get("Name", "")),
            int(float(adapter.get("AdapterRAM", 0) or 0) / (1024 * 1024)),
        )
    ]
    hardware_gpus = hw.get("gpus") or []
    igpu_detected = bool(integrated_adapters) or bool(gpu.get("integrated")) or any(
        isinstance(item, dict) and item.get("integrated") for item in hardware_gpus
    )
    igpu_utilization = None
    if len(adapters) == 1 and integrated_adapters:
        igpu_utilization = engine_usage["gpu_utilization_pct"]
    elif not adapters and gpu.get("integrated"):
        igpu_utilization = gpu.get("gpu_utilization_pct")
    cpu_utilization = _bounded_percent(windows_sample.get("cpu_utilization_pct"))
    npus = hw.get("npus") or []
    npu_utilization = engine_usage["npu_utilization_pct"]
    return {
        "cpu_count": int(cpu_info.get("logical_cores", os.cpu_count() or 1)),
        "cpu_utilization_pct": cpu_utilization,
        "cpu": cpu_info, "platform": hw.get("platform"), "arch": hw.get("arch"), "profile": hw.get("profile"),
        "ram": {"total_gb": total_gb, "available_gb": available_gb, "used_gb": round(used_gb, 1), "used_pct": round(100.0 * used_gb / max(0.1, total_gb), 1)},
        "gpu": gpu, "gpus": hardware_gpus,
        "igpu_available": igpu_detected, "igpu_utilization_pct": _bounded_percent(igpu_utilization),
        "npu_available": bool(npus) or engine_usage["npu_utilization_pct"] is not None,
        "npu_utilization_pct": _bounded_percent(npu_utilization),
        "npus": npus, "openvino_devices": hw.get("openvino_devices") or [],
    }


def get_host_resource_telemetry() -> dict[str, Any]:
    """Measure host RAM directly and return only a cached live CPU counter when available.

    Called by VRAMBalancer's background sampler, never from scheduler admission.
    The hardware inventory cache is intentionally not used for live RAM values.
    """
    result: dict[str, Any] = {}
    commit_available = None
    if os.name == "nt":
        # One MEMORYSTATUSEX reading provides both physical RAM and commit.
        # Combining two readings can overstate shared-pool headroom when
        # physical memory and commit availability change between them.
        try:
            status = _windows_memory_status()
        except Exception:
            total_bytes, available_bytes = 0, 0
        else:
            total_bytes, available_bytes = status.ullTotalPhys, status.ullAvailPhys
            commit_total, commit_free = status.ullTotalPageFile, status.ullAvailPageFile
            if (type(commit_total) is int and commit_total > 0
                    and type(commit_free) is int and 0 <= commit_free <= commit_total):
                commit_available = commit_free
    else:
        try:
            total_bytes, available_bytes = _memory_bytes()
        except Exception:
            total_bytes, available_bytes = 0, 0
    memory_timestamp = time.time()
    if (isinstance(total_bytes, int) and not isinstance(total_bytes, bool) and total_bytes > 0
            and isinstance(available_bytes, int) and not isinstance(available_bytes, bool)
            and 0 <= available_bytes <= total_bytes):
        result.update({
            "host_ram_total_bytes": total_bytes,
            "host_ram_available_bytes": available_bytes,
            "host_ram_sample_timestamp": memory_timestamp,
        })
    if os.name == "nt":
        if commit_available is not None:
            result.update({
                "host_commit_available_bytes": commit_available,
                "host_commit_sample_timestamp": memory_timestamp,
                "host_commit_sample_state": "available",
            })
        else:
            result["host_commit_sample_state"] = "unknown"
        sample = _windows_sample()
        cpu = _bounded_percent(sample.get("cpu_utilization_pct"))
        timestamp = sample.get("_sample_timestamp")
        if (cpu is not None and isinstance(timestamp, (int, float))
                and not isinstance(timestamp, bool) and math.isfinite(float(timestamp))):
            result.update({
                "host_cpu_utilization_pct": cpu,
                "host_cpu_sample_timestamp": float(timestamp),
            })
    elif sys.platform.startswith("linux") or sys.platform == "darwin":
        cpu = _cpu_delta_percent(sys.platform, _cpu_counters(sys.platform))
        if cpu is not None:
            result.update({
                "host_cpu_utilization_pct": cpu,
                "host_cpu_sample_timestamp": time.time(),
            })
    result.update(get_system_power_status())
    return result


def is_battery_saver_active(power: Any) -> bool:
    return (
        isinstance(power, dict)
        and power.get("on_battery") is True
        and type(power.get("battery_percent")) is int
        and 0 <= power["battery_percent"]
        and power["battery_percent"] < 80
    )


def get_system_power_status() -> dict[str, Any]:
    """Return AC/battery state on Windows, Linux, and macOS when known."""
    if sys.platform == "win32":
        class _PowerStatus(ctypes.Structure):
            _fields_ = [
                ("ac_line_status", ctypes.c_ubyte), ("battery_flag", ctypes.c_ubyte),
                ("battery_life_percent", ctypes.c_ubyte), ("reserved", ctypes.c_ubyte),
                ("battery_life_time", ctypes.c_ulong), ("battery_full_life_time", ctypes.c_ulong),
            ]

        status = _PowerStatus()
        try:
            if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
                return {}
        except Exception:
            # Power telemetry is advisory. A failed platform API call must not
            # make the runtime watchdog fail or infer a battery state.
            return {}
        result: dict[str, Any] = {}
        if status.ac_line_status in (0, 1):
            result["on_battery"] = status.ac_line_status == 0
        if status.battery_life_percent <= 100:
            result["battery_percent"] = int(status.battery_life_percent)
        return result

    if sys.platform.startswith("linux"):
        supplies = Path("/sys/class/power_supply")
        try:
            entries = tuple(supplies.iterdir())
        except Exception:
            return {}
        battery_percent = None
        external_online: list[bool] = []
        battery_status = ""
        for entry in entries:
            try:
                supply_type = (entry / "type").read_text(encoding="ascii").strip().lower()
                if supply_type == "battery":
                    if battery_percent is None:
                        raw = (entry / "capacity").read_text(encoding="ascii").strip()
                        if raw.isdecimal() and int(raw) <= 100:
                            battery_percent = int(raw)
                    battery_status = (entry / "status").read_text(encoding="ascii").strip().lower()
                elif (entry / "online").exists():
                    value = (entry / "online").read_text(encoding="ascii").strip()
                    if value in {"0", "1"}:
                        external_online.append(value == "1")
            except Exception:
                continue
        if external_online:
            on_battery = not any(external_online)
        elif battery_status == "discharging":
            on_battery = True
        elif battery_status == "charging":
            on_battery = False
        else:
            return {}
        return {"on_battery": on_battery, **(
            {"battery_percent": battery_percent} if battery_percent is not None else {}
        )}

    if sys.platform == "darwin":
        try:
            result = subprocess.run(
                ["/usr/bin/pmset", "-g", "batt"], capture_output=True, text=True,
                timeout=2.0, check=False,
            )
        except Exception:
            return {}
        if not isinstance(result.stdout, str):
            return {}
        if result.returncode != 0:
            return {}
        header, _, details = result.stdout.lstrip().partition("\n")
        source = re.fullmatch(r"Now drawing from '(AC Power|Battery Power)'", header.strip())
        if source is None:
            return {}
        percent = re.search(r"\b(\d{1,3})%", details)
        status = {"on_battery": source[1] == "Battery Power"}
        if percent and int(percent.group(1)) <= 100:
            status["battery_percent"] = int(percent.group(1))
        return status
    return {}
