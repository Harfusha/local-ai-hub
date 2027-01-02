from __future__ import annotations

import ctypes
import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

from .process_utils import hidden_run_kwargs


def _run(cmd: list[str], timeout: float = 2.5) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout, check=False,
            encoding="utf-8", errors="replace", **hidden_run_kwargs(),
        )
    except Exception:
        return None


class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def _windows_memory_status() -> _MemoryStatusEx:
    if sys.platform != "win32":
        raise OSError("Windows memory status unavailable")
    stat = _MemoryStatusEx()
    stat.dwLength = ctypes.sizeof(stat)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
        raise OSError("Windows memory status unavailable")
    return stat


def _windows_commit_available_bytes() -> int | None:
    """Available page-file commit, bounded by the system or process commit limit."""
    if os.name != "nt":
        return None
    status = _windows_memory_status()
    if not 0 <= status.ullAvailPageFile <= status.ullTotalPageFile or status.ullTotalPageFile == 0:
        raise ValueError("invalid Windows commit telemetry")
    return int(status.ullAvailPageFile)


def linux_cgroup_headroom_bytes(*, cgroup_file: Path = Path('/proc/self/cgroup'),
                                mount: Path = Path('/sys/fs/cgroup')) -> tuple[bool, int | None]:
    """Return whether cgroup v2 was read and its tightest finite headroom."""
    try:
        entries = cgroup_file.read_text(encoding='ascii').splitlines()
        paths = [line[3:] for line in entries if line.startswith('0::')]
        if len(paths) != 1 or not paths[0].startswith('/'):
            return False, None
        relative = Path(paths[0].lstrip('/'))
        if '..' in relative.parts:
            return False, None
        current = mount / relative
        limits = []
        while True:
            try:
                limit = (current / 'memory.max').read_text(encoding='ascii').strip()
            except FileNotFoundError:
                if current != mount or not (mount / 'cgroup.controllers').is_file():
                    raise
                # A mounted subtree also exposes cgroup.controllers. Only the
                # real root lacks cgroup.events. Treat only ENOENT as absence.
                for name in ('cgroup.events', 'memory.current'):
                    try:
                        (mount / name).stat()
                    except FileNotFoundError:
                        continue
                    return False, None
                break
            if limit != 'max':
                used = (current / 'memory.current').read_text(encoding='ascii').strip()
                if not limit.isdecimal() or not used.isdecimal():
                    return False, None
                limits.append(max(0, int(limit) - int(used)))
            if current == mount:
                break
            current = current.parent
        # An unlimited hierarchy imposes no additional constraint.
        return True, min(limits) if limits else None
    except (OSError, UnicodeError, ValueError):
        return False, None


def _memory_bytes() -> tuple[int, int]:
    """Return total/available physical memory without mandatory dependencies."""
    if os.name == "nt":
        try:
            stat = _windows_memory_status()
            return int(stat.ullTotalPhys), int(stat.ullAvailPhys)
        except Exception:
            pass
    if sys_platform() == "darwin":
        cp = _run(["sysctl", "-n", "hw.memsize"])
        total = int(cp.stdout.strip()) if cp and cp.returncode == 0 and cp.stdout.strip().isdigit() else 0
        # vm_stat pages are normally 4096/16384 bytes. Parse the declared page size.
        vm = _run(["vm_stat"])
        if vm and vm.returncode == 0:
            try:
                lines = vm.stdout.splitlines()
                page_size = int(lines[0].split("page size of", 1)[1].split("bytes", 1)[0].strip())
                values: dict[str, int] = {}
                for line in lines[1:]:
                    if ":" not in line:
                        continue
                    key, value = line.split(":", 1)
                    values[key.strip()] = int(value.strip().rstrip("."))
                avail_pages = values.get("Pages free", 0) + values.get("Pages inactive", 0) + values.get("Pages speculative", 0)
                return total, avail_pages * page_size
            except Exception:
                return total, 0
    if os.path.exists("/proc/meminfo"):
        try:
            meminfo: dict[str, int] = {}
            with open("/proc/meminfo", "r", encoding="utf-8") as fh:
                for line in fh:
                    key, raw = line.split(":", 1)
                    number = raw.strip().split()[0]
                    if number.isdigit():
                        meminfo[key] = int(number) * 1024
            return meminfo.get("MemTotal", 0), meminfo.get("MemAvailable", meminfo.get("MemFree", 0))
        except Exception:
            pass
    if sys.platform == "win32":
        return 0, 0
    try:
        page_size = os.sysconf("SC_PAGE_SIZE")
        total_pages = os.sysconf("SC_PHYS_PAGES")
        avail_pages = os.sysconf("SC_AVPHYS_PAGES")
        return int(page_size * total_pages), int(page_size * avail_pages)
    except Exception:
        return 0, 0


@lru_cache(maxsize=3)
def _memory_bytes_for_bucket(bucket: int) -> tuple[int, int]:
    """Share one inexpensive host-memory probe for each two-second window."""
    del bucket
    return _memory_bytes()


def _cached_memory_bytes() -> tuple[int, int]:
    return _memory_bytes_for_bucket(int(time.monotonic() // 2))


def available_memory_mb() -> int | None:
    """Return a short-lived cached physical-memory availability sample."""
    total, available = _cached_memory_bytes()
    if (type(total) is not int or type(available) is not int or total <= 0
            or not 0 <= available <= total):
        return None
    return available // (1024 * 1024)


def sys_platform() -> str:
    import sys
    return sys.platform


def _nvidia() -> list[dict[str, Any]]:
    smi = shutil.which("nvidia-smi")
    if not smi and os.name == "nt":
        candidate = r"C:\Windows\System32\nvidia-smi.exe"
        if os.path.exists(candidate):
            smi = candidate
    if not smi:
        return []
    cp = _run([
        smi, "--query-gpu=name,memory.total,memory.free,driver_version,compute_cap,uuid", "--format=csv,noheader,nounits"
    ])
    has_free_vram = True
    if not cp or cp.returncode != 0:
        cp = _run([
            smi, "--query-gpu=name,memory.total,driver_version,compute_cap,uuid", "--format=csv,noheader,nounits"
        ])
        has_free_vram = False
    if not cp or cp.returncode != 0:
        return []
    from .cuda_device_properties import cuda_integrated_by_uuid

    lines = [[x.strip() for x in line.split(",")] for line in cp.stdout.splitlines()]
    identities = [parts[-1] for parts in lines if parts and parts[-1].startswith("GPU-")]
    topology = cuda_integrated_by_uuid(identities)
    out: list[dict[str, Any]] = []
    for parts in lines:
        if len(parts) < 2:
            continue
        try:
            vram = int(float(parts[1]))
        except Exception:
            vram = 0
        free_index = 2 if has_free_vram else None
        driver_index = 3 if has_free_vram else 2
        cap_index = 4 if has_free_vram else 3
        try:
            vram_free = int(float(parts[free_index])) if free_index is not None and len(parts) > free_index else None
        except (TypeError, ValueError):
            vram_free = None
        compute_cap: float | None = None
        has_fp4: bool = False
        if len(parts) > cap_index:
            try:
                compute_cap = float(parts[cap_index])
                has_fp4 = compute_cap >= 10.0  # NVIDIA Blackwell (SM 10.0 / SM 12.0) native FP4 Tensor Cores
            except (TypeError, ValueError):
                compute_cap = None
        entry: dict[str, Any] = {
            "vendor": "nvidia",
            "name": parts[0],
            "vram_mb": vram,
            "vram_free_mb": vram_free,
            "driver": parts[driver_index] if len(parts) > driver_index else "",
            "backend": "cuda",
            "compute_cap": compute_cap,
            "has_fp4": has_fp4,
        }
        # CUDA's integrated attribute is bound by UUID, never by enumeration
        # order. A missing driver or mismatched UUID leaves topology unknown.
        integrated = topology.get(parts[-1]) if parts else None
        if type(integrated) is bool:
            entry.update(integrated=integrated, shared_memory=integrated)
        out.append(entry)
    return out


def _amd() -> list[dict[str, Any]]:
    rocm = shutil.which("rocm-smi")
    if rocm:
        cp = _run([rocm, "--showproductname", "--showmeminfo", "vram", "--json"], timeout=4.0)
        if cp and cp.returncode == 0:
            try:
                data = json.loads(cp.stdout)
                out: list[dict[str, Any]] = []
                for _, item in data.items():
                    if not isinstance(item, dict):
                        continue
                    # Card model can be a PCI ID. Prefer the product name regardless of JSON key order.
                    product = {k.casefold(): str(v).strip() for k, v in item.items() if v}
                    name = product.get("card series") or product.get("card model") or "AMD GPU"
                    raw = next((v for k, v in item.items() if "VRAM Total Memory" in k), 0)
                    digits = "".join(ch for ch in str(raw) if ch.isdigit())
                    total = int(digits or 0)
                    # rocm-smi can report bytes.
                    vram_mb = total // (1024 * 1024) if total > 10_000_000 else total
                    row = {"vendor": "amd", "name": name, "vram_mb": vram_mb, "backend": "rocm"}
                    # An APU's reported aperture is not independent VRAM. Leave the kind of
                    # unrecognized adapters unknown rather than asserting a discrete route.
                    if _is_integrated_gpu("amd", name, vram_mb):
                        row.update(integrated=True, shared_memory=True)
                    out.append(row)
                if out:
                    families = _rocm_agent_families(len(out))
                    for row, family in zip(out, families):
                        row["family"] = family
                    return out
            except Exception:
                pass
    return []


def _rocm_agent_families(device_count: int) -> list[str | None]:
    """Return families only when the ROCm agent inventory maps unambiguously."""
    if type(device_count) is not int or not 1 <= device_count <= 16:
        return [None] * device_count if type(device_count) is int and device_count > 0 else []
    executable = shutil.which("rocm_agent_enumerator")
    if not executable:
        return [None] * device_count
    result = _run([executable], timeout=4.0)
    if (result is None or result.returncode != 0 or type(result.stdout) is not str
            or len(result.stdout) > 16_384):
        return [None] * device_count
    agents = [item.casefold() for item in re.findall(r"(?im)^\s*(gfx[0-9a-f]{3,})\s*$", result.stdout)
              if item.casefold() != "gfx000"]
    if len(agents) != device_count or len(set(agents)) != 1:
        return [None] * device_count
    return agents


def _device_name_key(name: str) -> str:
    name = re.sub(r"\((?:r|tm)\)|[\u00ae\u2122]", "", str(name).casefold())
    return " ".join(re.findall(r"[a-z0-9]+", name))


def _intel_gpu_kind(key: str) -> str:
    # Core Ultra processor graphics include numbered Arc and Arc Pro SKUs.
    # In particular B370/B390 share system memory, unlike discrete B570/B580.
    if re.search(r"\barc (?:graphics )?(?:pro )?(?:1[34]0[vt]|b3[79]0)\b", key):
        return "integrated"
    if re.search(r"\barc (?:graphics )?(?:pro )?[ab]\d{2,4}m?\b", key) or "arc pro" in key:
        return "discrete"
    if any(part in key for part in ("arc graphics", "iris", "uhd", "integrated")):
        return "integrated"
    return "unknown"


def _is_integrated_gpu(vendor: str, name: str, vram_mb: int = 0) -> bool:
    low = str(name or "").lower()
    normalized = low.replace("(tm)", "")
    vendor = str(vendor or "").lower()
    if vendor == "intel":
        kind = _intel_gpu_kind(_device_name_key(name))
        # An unknown inventory name may only use the original memory heuristic;
        # it is not evidence for a specific OpenVINO/DirectML device.
        return kind == "integrated" if kind != "unknown" else int(vram_mb or 0) < 1024
    if vendor == "amd":
        # Windows may expose Ryzen APUs only as "AMD Radeon (TM) Graphics".
        # Match that complete generic name, never RX/Pro/R-series discrete GPUs.
        generic_apu = re.fullmatch(r"(?:amd\s+)?radeon\s+graphics", " ".join(normalized.split()))
        return bool(generic_apu or re.search(r"\bradeon\s+\d{3,4}m\b", normalized)) or "integrated" in low
    return False


def _openvino_devices() -> list[dict[str, Any]]:
    try:
        from .accelerators import openvino_runtime
        runtime = openvino_runtime()
    except Exception:
        return []
    names = runtime.get("device_names", {}) if isinstance(runtime, dict) else {}
    out: list[dict[str, Any]] = []
    for device in runtime.get("devices", []) if isinstance(runtime, dict) else []:
        name = str(names.get(device, device)) if isinstance(names, dict) else str(device)
        family = str(device).split(".", 1)[0].upper()
        if family in {"NPU", "GPU"}:
            out.append({"vendor": "intel", "device": str(device), "kind": family.lower(), "name": name, "backend": "openvino", "runtime_available": True})
    return out


def _windows_npus() -> list[dict[str, Any]]:
    if os.name != "nt" or not shutil.which("powershell"):
        return []
    script = (
        "Get-CimInstance Win32_PnPEntity | "
        "Where-Object { $_.Name -match '\\b(?:NPU|AI Boost|Neural Processing|Ryzen AI|IPU)\\b' } | "
        "Select-Object Name,Manufacturer,Status | ConvertTo-Json -Compress"
    )
    cp = _run(["powershell", "-NoProfile", "-Command", script], timeout=4.0)
    if not cp or cp.returncode != 0 or not cp.stdout.strip():
        return []
    try:
        data = json.loads(cp.stdout)
    except Exception:
        return []
    items = data if isinstance(data, list) else [data]
    out: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict) or not item.get("Name"):
            continue
        name = str(item.get("Name"))
        identity = (name + " " + str(item.get("Manufacturer", ""))).lower()
        vendor = "intel" if "intel" in identity else ("amd" if any(token in identity for token in ("amd", "ryzen")) else "unknown")
        backend = "openvino" if vendor == "intel" else "windows-ml"
        out.append({"vendor": vendor, "name": name, "backend": backend, "device": "NPU", "runtime_available": False, "status": str(item.get("Status", ""))})
    return out


def _intel() -> list[dict[str, Any]]:
    xpu = shutil.which("xpu-smi")
    if not xpu:
        return []
    cp = _run([xpu, "discovery", "-j"], timeout=4.0)
    if not cp or cp.returncode != 0:
        return []
    try:
        data = json.loads(cp.stdout)
    except Exception:
        return []
    devices = data.get("device_list", data if isinstance(data, list) else [])
    out: list[dict[str, Any]] = []
    if isinstance(devices, list):
        for item in devices:
            if isinstance(item, dict):
                name = str(item.get("device_name") or item.get("name") or "Intel GPU")
                vram_mb = int(item.get("memory_physical_size_byte", 0) or 0) // (1024 * 1024)
                out.append({"vendor": "intel", "name": name, "vram_mb": vram_mb, "backend": "oneapi", "integrated": _is_integrated_gpu("intel", name, vram_mb), "shared_memory": _is_integrated_gpu("intel", name, vram_mb)})
    return out


def _apple(total_ram_bytes: int) -> list[dict[str, Any]]:
    if sys_platform() != "darwin" or platform.machine().lower() not in {"arm64", "aarch64"}:
        return []
    cp = _run(["sysctl", "-n", "machdep.cpu.brand_string"])
    name = cp.stdout.strip() if cp and cp.returncode == 0 else "Apple Silicon"
    match = re.fullmatch(r"Apple\s+M([1-9][0-9]?)(?:\s+(?:Pro|Max|Ultra))?", name, re.I)
    family = f"apple-m{int(match[1])}" if match else None
    # Apple GPUs use unified memory. Keep total memory explicit rather than pretending it is dedicated VRAM.
    return [{"vendor": "apple", "name": name, "family": family, "vram_mb": 0,
             "unified_memory_mb": total_ram_bytes // (1024 * 1024), "backend": "metal", "integrated": True}]


def _generic_windows() -> list[dict[str, Any]]:
    if os.name != "nt" or not shutil.which("powershell"):
        return []
    script = "Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM,DriverVersion | ConvertTo-Json -Compress"
    cp = _run(["powershell", "-NoProfile", "-Command", script], timeout=4.0)
    if not cp or cp.returncode != 0 or not cp.stdout.strip():
        return []
    try:
        data = json.loads(cp.stdout)
    except Exception:
        return []
    items = data if isinstance(data, list) else [data]
    out = []
    for item in items:
        if not isinstance(item, dict) or not item.get("Name"):
            continue
        name = str(item["Name"])
        low = name.lower()
        vendor = "intel" if "intel" in low else "amd" if ("amd" in low or "radeon" in low) else "nvidia" if "nvidia" in low else "unknown"
        ram = int(item.get("AdapterRAM") or 0)
        vram_mb = ram // (1024 * 1024) if ram else 0
        integrated = _is_integrated_gpu(vendor, name, vram_mb)
        driver = item.get("DriverVersion")
        row = {"vendor": vendor, "name": name, "vram_mb": vram_mb, "backend": "windows", "integrated": integrated, "shared_memory": integrated}
        if isinstance(driver, str) and re.fullmatch(r"\d+(?:\.\d+){3}", driver):
            row["driver_version"] = driver
        out.append(row)
    return out


def _safe_vram(val: Any) -> int:
    if isinstance(val, bool) or val is None:
        return 0
    if isinstance(val, (int, float)):
        return max(0, int(val))
    if isinstance(val, str):
        digits = "".join(c for c in val if c.isdigit())
        return int(digits) if digits else 0
    return 0


def choose_profile(gpus: list[dict[str, Any]], ram_gb: float, requested: str = "auto") -> str:
    requested = str(requested or "auto").strip().lower()
    if requested in {"cpu", "integrated", "low", "balanced", "medium", "high", "max"}:
        return requested
    clean_gpus = [g for g in gpus if isinstance(g, dict)] if isinstance(gpus, list) else []
    try:
        ram = float(ram_gb)
        if not math.isfinite(ram):
            ram = 0.0
    except (TypeError, ValueError):
        ram = 0.0
    apple = next((g for g in clean_gpus if g.get("vendor") == "apple"), None)
    if apple:
        unified = float(_safe_vram(apple.get("unified_memory_mb", 0))) / 1024.0
        if unified >= 64:
            return "max"
        if unified >= 32:
            return "high"
        if unified >= 24:
            return "medium"
        if unified >= 16:
            return "balanced"
        return "low"
    integrated = [g for g in clean_gpus if bool(g.get("integrated"))]
    dedicated = max((_safe_vram(g.get("vram_mb", 0)) for g in clean_gpus if not bool(g.get("integrated"))), default=0)
    if dedicated >= 20 * 1024:
        return "max"
    if dedicated >= 15 * 1024:
        return "high"
    if dedicated >= 10 * 1024:
        return "medium"
    if dedicated >= 6 * 1024:
        return "balanced"
    if dedicated > 0:
        return "low"
    # Shared-memory iGPUs must not be sized from Windows AdapterRAM.  A 32 GB
    # Core Ultra notebook is useful, but running 7B models plus a second local
    # worker is too aggressive for an iGPU that competes with system memory.
    if integrated:
        return "integrated" if ram >= 16 else "cpu"
    # Without a GPU, RAM alone must not select a dedicated-GPU profile.
    return "cpu"


def _hardware_snapshot_cache_bucket() -> int:
    """Bound hardware and live-resource snapshots to the existing two-second memory window."""
    return int(time.monotonic() // 2)


@lru_cache(maxsize=4)
def _detect_hardware_snapshot(
    requested_profile: str, include_openvino: bool, freshness_bucket: int,
) -> dict[str, Any]:
    # The bucket is part of the cache key so RAM and free-device memory cannot
    # remain frozen for the lifetime of the Hub process.
    del freshness_bucket
    total, available = _memory_bytes()
    # Keep every vendor's adapters in the inventory so routing can rank an NPU,
    # discrete GPU, and iGPU together instead of losing devices after the first
    # successful vendor probe.
    gpus = _nvidia() + _amd() + _intel()
    generic_gpus = _generic_windows()
    for generic in generic_gpus:
        vendor = str(generic.get("vendor", "")).lower()
        name = " ".join(str(generic.get("name", "")).lower().split())
        if vendor == "intel" and generic.get("driver_version"):
            exact = [item for item in gpus if item.get("vendor") == vendor
                     and " ".join(str(item.get("name", "")).lower().split()) == name]
            if len(exact) == 1:
                exact[0]["driver_version"] = generic["driver_version"]
        if any(
            str(item.get("vendor", "")).lower() == vendor
            and (name == " ".join(str(item.get("name", "")).lower().split())
                 or name in " ".join(str(item.get("name", "")).lower().split())
                 or " ".join(str(item.get("name", "")).lower().split()) in name)
            for item in gpus
        ):
            continue
        gpus.append(generic)
    if not gpus:
        gpus = _apple(total)
    total_gb = round(total / (1024 ** 3), 1) if total else 0.0
    profile_name = choose_profile(gpus, total_gb, requested_profile)

    ov_devices = _openvino_devices() if include_openvino else []
    runtime_npus = [dict(item) for item in ov_devices if item.get("kind") == "npu"]
    physical_npus = _windows_npus()
    npus = runtime_npus + physical_npus
    if runtime_npus and physical_npus:
        for item in npus:
            item["hardware_detected"] = True
    openvino_gpu_devices = [dict(item) for item in ov_devices if item.get("kind") == "gpu"]

    # Some Windows builds expose incomplete VideoController memory/type metadata
    # while the Meteor/Arrow/Lunar Lake NPU is still discoverable.  An Intel NPU
    # plus no dedicated GPU is a strong signal for the shared-memory notebook
    # profile, but never overrides an explicit user-selected profile.
    requested_norm = str(requested_profile or "auto").strip().lower()
    dedicated_vram = max((int(g.get("vram_mb", 0) or 0) for g in gpus if not bool(g.get("integrated"))), default=0)
    intel_npu = any(str(item.get("vendor", "")).lower() == "intel" for item in npus if isinstance(item, dict))
    if requested_norm == "auto" and intel_npu and dedicated_vram <= 0 and total_gb >= 16:
        profile_name = "integrated"

    has_fp4 = any(bool(g.get("has_fp4")) for g in gpus if isinstance(g, dict))
    inventory = {
        "platform": sys_platform(),
        "os": platform.system().lower(),
        "os_version": platform.version(),
        "arch": platform.machine().lower(),
        "cpu": {"name": platform.processor() or platform.machine(), "logical_cores": os.cpu_count() or 1},
        "ram": {"total_gb": total_gb, "available_gb": round(available / (1024 ** 3), 1) if available else 0.0},
        "gpus": gpus,
        "has_fp4": has_fp4,
        "npus": npus,
        "openvino_devices": ov_devices,
        "openvino_gpu_devices": openvino_gpu_devices,
        "profile": profile_name,
    }
    from .basalt_hardware import basalt_hardware_candidate

    inventory["basalt"] = basalt_hardware_candidate(inventory, requested_profile=requested_profile)
    return inventory


def detect_hardware(requested_profile: str = "auto", *, include_openvino: bool = True) -> dict[str, Any]:
    """Return a short-lived snapshot; dynamic resource telemetry refreshes every two seconds."""
    return _detect_hardware_snapshot(
        requested_profile, include_openvino, _hardware_snapshot_cache_bucket(),
    )


# Keep the existing test and maintenance cache invalidation hook.
setattr(detect_hardware, "cache_clear", _detect_hardware_snapshot.cache_clear)


# Foreground text defaults are separate from the pinned retrieval, preprocessing
# and Laya checkpoints. Empty text roles are intentionally unconfigured.
_QWEN_2 = "qwen3.5:2b-q4_K_M"
_QWEN_4 = "qwen3.5:4b-q4_K_M"
_QWEN_9 = "qwen3.5:9b-q4_K_M"
_GEMMA_E2B_PREPROCESS = "gemma4:e2b-it-qat-q4_0"
# Exact pinned Qwen4B Q4_K_M full-weight + conservative FP16 KV/8192 context
# estimate (1 slot), plus the native preprocessing guard's 1 GiB reserve.
_LOW_PREPROCESS_CUDA_MIN_MIB = (4_863_856_304 + 1024**3 + 1024**2 - 1) // 1024**2
_GEMMA_12 = "gemma4:12b-it-q4_K_M"
_QWEN_27 = "qwen3.8:27b-q4_K_M"
_MINI_Q4 = "minicpm5:15b-a2.5b-q4-k-m"
_MINI_IQ3 = "minicpm5:15b-a2.5b-iq3-m"
_QWEN_27_IQ3 = "qwen3.8:27b-iq3-s"
_QWEN_27_NATIVE_Q4 = "qwen3.8:27b-ud-q4-k-m"


def _text_roles(fast: str, review: str = "", reasoning: str = "", *,
                draft: str = "", vision: str = "", opencode: str = "") -> dict[str, str]:
    return {
        "background_code": fast, "fast_code": fast, "general": fast,
        "heavy_code": review, "reasoning": reasoning, "draft_code": draft,
        "vision": vision, "opencode": opencode,
        "compression_fallback": "", "context_relevance_model": fast,
    }


def _advisory_profiles(fast: str, review: str = "", reasoning: str = "") -> dict[str, Any]:
    return {
        "enabled": bool(review or reasoning),
        "profiles": {
            "qwen-explorer": {"model": fast if review else ""},
            "qwen-drafter": {"model": review if reasoning else ""},
            "qwen-critic": {"model": reasoning or review},
        },
    }


PROFILE_OVERRIDES: dict[str, dict[str, Any]] = {
    "cpu": {
        "models": _text_roles(""),
        "features": {"vision": False},
        "scheduler": {"max_parallel": 1, "max_loaded_models": 1},
        "ollama": {
            "num_parallel": 1,
            "kv_cache_type": "q4_0",
            "keep_alive": "5m",
            "flash_attention": True,
            "num_threads": max(1, (os.cpu_count() or 4) - 2),
        },
        "background_gpu": {"enabled": False, "parallel": 2, "cpu_fallback_enabled": True},
        "cpu_retrieval": {"embedding_batch_size": 4, "embedding_trust_remote_code": False},
        "deterministic": {"context_raw_evidence": 3, "context_max_chars": 3600},
        "search": {"context_top_k": 8, "max_snippets_per_file": 2},
        "rag": {"hybrid_candidates": 24},
        "model_execution": {
            "background": {"parallel": 1, "context_tokens": 8192, "max_context_tokens": 16384, "max_prompt_tokens": 7000},
            "fast": {"parallel": 1, "context_tokens": 16384, "max_context_tokens": 24576, "max_prompt_tokens": 14000},
            "smart": {"parallel": 1, "context_tokens": 16384, "max_context_tokens": 24576, "max_prompt_tokens": 14000},
        },
        "preprocessing": {
            "model": _GEMMA_E2B_PREPROCESS,
            "draft_model": "",
            "refiner_model": "",
            "cascade_enabled": False,
            "cpu_workers": 2,
            "cpu_worker_sleep_seconds": 0.20,
            "idle_grace_seconds": 30.0,
        },
        "local_pipeline": {
            "same_model_worker_passes": 1,
        },
        "ollama_subagents": _advisory_profiles(""),
    },
    "integrated": {
        "models": _text_roles(""),
        "scheduler": {"max_parallel": 1, "max_loaded_models": 1, "max_queue": 32},
        # Shared-memory text inference needs an explicitly supported GPU
        # provider (such as the optional llama.cpp SYCL server). Do not enable
        # Vulkan: it produced unreliable output on this setup.
        "ollama": {
            "num_parallel": 1,
            "allow_integrated_gpu": False,
            "enable_vulkan": False,
            "gpu_overhead_bytes": 1073741824,
            "kv_cache_type": "q4_0",
            "keep_alive": "5m",
            "flash_attention": True,
            "num_threads": max(1, (os.cpu_count() or 4) - 2),
        },
        # E2B CPU is the measured portable default; SYCL requires an explicit qualified opt-in.
        "background_gpu": {"enabled": False, "cpu_fallback_enabled": True, "parallel": 2,
                           "file_batch_size": 1, "module_batch_size": 1},
        "cpu_retrieval": {"embedding_batch_size": 4, "embedding_trust_remote_code": False},
        "deterministic": {"context_raw_evidence": 3, "context_max_chars": 3600},
        "search": {"context_top_k": 8, "max_snippets_per_file": 2},
        "rag": {"hybrid_candidates": 24},
        "local_pipeline": {
            "same_model_worker_passes": 1,
        },
        "model_execution": {
            "background": {"parallel": 1, "context_tokens": 4096, "max_context_tokens": 8192, "max_prompt_tokens": 3500},
            "fast": {"parallel": 1, "context_tokens": 8192, "max_context_tokens": 12288, "max_prompt_tokens": 7000},
            "smart": {"parallel": 1, "context_tokens": 8192, "max_context_tokens": 12288, "max_prompt_tokens": 7000},
            "generic": {"parallel": 1, "context_tokens": 8192, "max_context_tokens": 12288, "max_prompt_tokens": 7000},
        },
        "ollama_subagents": _advisory_profiles(""),
        "features": {"vision": False},
        "preprocessing": {
            "model": _GEMMA_E2B_PREPROCESS,
            "draft_model": "",
            "refiner_model": "",
            "cascade_enabled": False,
            "idle_grace_seconds": 30.0,
            "max_preprocessing_projects": 2,
            "cpu_workers": 2,
            "rag_files_per_step": 6,
            "cpu_worker_sleep_seconds": 0.20,
        },
        "prewarm": {"enabled": False},
        "async_jobs": {"max_pending": 16},
        "code_intelligence": {"max_sessions_per_backend": 2},
        "headless": {"max_sessions_per_backend": 2},
        "telemetry": {"max_bytes": 134217728, "max_sessions": 300},
        "work_orchestrator": {
            "max_active_work_orders": 1, "max_steps": 32, "max_llm_steps": 16,
            "max_pending_work_orders": 8, "worker_idle_seconds": 30,
            "parallel_llm_steps": 1, "parallel_deterministic_steps": 2, "step_retry_limit": 2,
        },
    },
    "low": {
        "features": {"vision": False},
        "preprocessing": {"model": _GEMMA_E2B_PREPROCESS, "draft_model": "", "refiner_model": "", "cascade_enabled": False},
        "models": _text_roles(""),
        "scheduler": {"max_parallel": 1},
        "ollama": {"num_parallel": 1, "kv_cache_type": "q4_0"},
        "llama_cpp": {"cache_type_k": "q4_0", "cache_type_v": "q4_0"},
        "background_gpu": {"enabled": False, "cpu_fallback_enabled": True,
                           "parallel": 2, "file_batch_size": 1, "module_batch_size": 1},
        "cpu_retrieval": {"embedding_batch_size": 6},
        "model_execution": {
            "background": {"parallel": 1, "context_tokens": 16384, "max_context_tokens": 24576, "max_prompt_tokens": 14000},
            "fast": {"parallel": 1, "context_tokens": 24576, "max_context_tokens": 32768, "max_prompt_tokens": 22000},
            "smart": {"parallel": 1, "context_tokens": 24576, "max_context_tokens": 32768, "max_prompt_tokens": 22000},
        },
        "ollama_subagents": _advisory_profiles(""),
    },
    "balanced": {
        "features": {"vision": False},
        "preprocessing": {"model": _QWEN_4, "draft_model": "", "refiner_model": "", "cascade_enabled": False},
        "models": _text_roles(_QWEN_4, _QWEN_4),
        "scheduler": {"max_parallel": 2},
        "ollama": {"num_parallel": 2, "kv_cache_type": "q4_0"},
        "llama_cpp": {"cache_type_k": "q4_0", "cache_type_v": "q4_0"},
        "background_gpu": {"parallel": 4, "file_batch_size": 2, "module_batch_size": 2},
        "cpu_retrieval": {"embedding_batch_size": 16},
        "ollama_subagents": _advisory_profiles(_QWEN_4, _QWEN_4, _QWEN_4),
    },
    "medium": {
        "models": _text_roles(_QWEN_9, _QWEN_9, _QWEN_9, draft=_QWEN_9, vision=_QWEN_9),
        "features": {
            "vision": True,
        },
        "preprocessing": {"model": _QWEN_4, "draft_model": "", "refiner_model": "", "cascade_enabled": False},
        "scheduler": {"max_parallel": 2},
        "ollama": {"num_parallel": 2, "kv_cache_type": "q4_0"},
        "llama_cpp": {"cache_type_k": "q4_0", "cache_type_v": "q4_0"},
        "background_gpu": {"parallel": 8, "file_batch_size": 8, "module_batch_size": 6},
        "cpu_retrieval": {"embedding_batch_size": 20},
        "routing": {
            "max_fast_context_chars": 120000,
            "reasoning_resident_fallback": False,
        },
        "token_saving": {
            "default_repo_context_tokens": 16000,
            "max_diff_tokens": 32000,
            "max_local_input_tokens": 64000,
            "max_inline_chars": 4000,
        },
        "local_tools": {
            "auto_register_project": True,
            "max_tool_result_chars": 12000,
            "preprocessed_context_chars": 8000,
        },
        "resilience": {
            "max_model_fallbacks": 2,
        },
        "ollama_subagents": _advisory_profiles(_QWEN_9, _QWEN_9, _QWEN_9),
        "model_execution": {
            "background": {"parallel": 1, "context_tokens": 16384, "max_context_tokens": 24576, "max_prompt_tokens": 14000},
            "fast": {"parallel": 2, "context_tokens": 32768, "max_context_tokens": 32768, "max_prompt_tokens": 28000},
            "smart": {"parallel": 1, "context_tokens": 65536, "large_context_tokens": 131072, "max_context_tokens": 131072, "max_prompt_tokens": 120000, "context_reserve_tokens": 4096},
            "opencode": {"parallel": 1, "context_tokens": 65536, "large_context_tokens": 131072, "max_context_tokens": 131072, "max_prompt_tokens": 120000, "context_reserve_tokens": 4096},
            "generic": {"parallel": 1, "context_tokens": 32768, "max_context_tokens": 32768, "max_prompt_tokens": 24000},
        },
    },
    "high": {
        "models": _text_roles(_GEMMA_12, _GEMMA_12, _GEMMA_12, draft=_GEMMA_12, vision=_QWEN_9, opencode=_GEMMA_12),
        "features": {
            "vision": True,
        },
        "preprocessing": {"model": _QWEN_4, "draft_model": "", "refiner_model": "", "cascade_enabled": False},
        "scheduler": {"max_parallel": 2},
        "ollama": {"num_parallel": 2, "kv_cache_type": "q4_0"},
        "llama_cpp": {"cache_type_k": "q4_0", "cache_type_v": "q4_0"},
        "background_gpu": {"parallel": 8, "file_batch_size": 8, "module_batch_size": 6},
        "cpu_retrieval": {"embedding_batch_size": 20},
        "routing": {
            "max_fast_context_chars": 120000,
            "reasoning_resident_fallback": False,
        },
        "token_saving": {
            "default_repo_context_tokens": 16000,
            "max_diff_tokens": 32000,
            "max_local_input_tokens": 64000,
            "max_inline_chars": 4000,
        },
        "local_tools": {
            "auto_register_project": True,
            "max_tool_result_chars": 12000,
            "preprocessed_context_chars": 8000,
        },
        "resilience": {
            "max_model_fallbacks": 2,
        },
        "ollama_subagents": _advisory_profiles(_GEMMA_12, _GEMMA_12, _GEMMA_12),
        "model_execution": {
            "background": {"parallel": 1, "context_tokens": 32768, "max_context_tokens": 32768, "max_prompt_tokens": 28000},
            "fast": {"parallel": 2, "context_tokens": 65536, "large_context_tokens": 65536, "max_context_tokens": 131072, "max_prompt_tokens": 120000},
            "smart": {"parallel": 1, "context_tokens": 65536, "large_context_tokens": 131072, "max_context_tokens": 131072, "max_prompt_tokens": 120000, "context_reserve_tokens": 4096},
            "opencode": {"parallel": 1, "context_tokens": 65536, "large_context_tokens": 131072, "max_context_tokens": 131072, "max_prompt_tokens": 120000, "context_reserve_tokens": 4096},
            "generic": {"parallel": 1, "context_tokens": 65536, "large_context_tokens": 65536, "max_context_tokens": 131072, "max_prompt_tokens": 120000},
        },
    },
    "max": {
        "models": _text_roles(_GEMMA_12, _GEMMA_12, _GEMMA_12, draft=_GEMMA_12, vision=_QWEN_9, opencode=_GEMMA_12),
        "features": {
            "vision": True,
        },
        "preprocessing": {"model": _QWEN_4, "draft_model": "", "refiner_model": "", "cascade_enabled": False},
        "scheduler": {"max_parallel": 2},
        "ollama": {"num_parallel": 2, "kv_cache_type": "q4_0"},
        "llama_cpp": {"cache_type_k": "q4_0", "cache_type_v": "q4_0"},
        "background_gpu": {"parallel": 12, "file_batch_size": 12, "module_batch_size": 8},
        "cpu_retrieval": {"embedding_batch_size": 32},
        "ollama_subagents": _advisory_profiles(_GEMMA_12, _GEMMA_12, _GEMMA_12),
        "model_execution": {
            "background": {"parallel": 1, "context_tokens": 16384, "max_context_tokens": 24576, "max_prompt_tokens": 14000},
            "fast": {"parallel": 2, "context_tokens": 65536, "large_context_tokens": 65536, "max_context_tokens": 131072, "max_prompt_tokens": 120000},
            "smart": {"parallel": 1, "context_tokens": 65536, "large_context_tokens": 65536, "max_context_tokens": 65536, "max_prompt_tokens": 52000},
            "generic": {"parallel": 1, "context_tokens": 65536, "large_context_tokens": 65536, "max_context_tokens": 131072, "max_prompt_tokens": 120000},
        },
    },
}


EXCLUSIVE_PREPROCESSING_LIMITS: dict[str, dict[str, int]] = {
    "cpu": {"max_projects": 4, "cpu_workers": 4, "model_parallel": 2},
    "integrated": {"max_projects": 4, "cpu_workers": 8, "model_parallel": 2},
    "low": {"max_projects": 4, "cpu_workers": 8, "model_parallel": 4},
    "balanced": {"max_projects": 6, "cpu_workers": 16, "model_parallel": 8},
    "medium": {"max_projects": 8, "cpu_workers": 24, "model_parallel": 8},
    "high": {"max_projects": 12, "cpu_workers": 32, "model_parallel": 12},
    "max": {"max_projects": 16, "cpu_workers": 48, "model_parallel": 16},
}


def measured_meteor_lake_igpu(detected: dict[str, Any]) -> bool:
    """Match the measured Windows Meteor Lake / integrated Arc E2B topology."""
    cpu_info = detected.get("cpu", {})
    cpu_name = str(cpu_info.get("name", "")) if isinstance(cpu_info, dict) else ""
    ram = detected.get("ram", {})
    try:
        ram_gb = float(ram.get("total_gb", 0))
    except (AttributeError, TypeError, ValueError):
        return False
    gpus = detected.get("gpus", [])
    intel = [gpu for gpu in gpus if isinstance(gpu, dict) and gpu.get("vendor") == "intel"] if isinstance(gpus, list) else []
    return (
        detected.get("platform") == "win32"
        and str(detected.get("arch", "")).casefold() == "amd64"
        and re.search(r"\bFamily 6 Model 170\b", cpu_name, flags=re.I) is not None
        and math.isfinite(ram_gb) and ram_gb >= 16 and len(intel) == 1
        and intel[0].get("integrated") is True
        and _device_name_key(intel[0].get("name", "")) == "intel arc graphics"
    )


def profile_overrides(profile_name: str, detected: dict[str, Any] | None = None) -> dict[str, Any]:
    import copy
    profile_name = profile_name if profile_name in PROFILE_OVERRIDES else "balanced"
    result = copy.deepcopy(PROFILE_OVERRIDES[profile_name])
    result.setdefault("preprocessing", {})["warm_basalt_model"] = ""
    result.setdefault("preprocessing", {})["exclusive"] = dict(
        EXCLUSIVE_PREPROCESSING_LIMITS.get(profile_name, EXCLUSIVE_PREPROCESSING_LIMITS["balanced"])
    )
    detected = detected if isinstance(detected, dict) else {}
    ram_dict = detected.get("ram")
    ram_dict = ram_dict if isinstance(ram_dict, dict) else {}
    try:
        raw_ram = ram_dict.get("total_gb", 0)
        ram_gb = float(raw_ram) if (raw_ram is not None and not isinstance(raw_ram, bool)) else 0.0
        if not math.isfinite(ram_gb):
            ram_gb = 0.0
    except (TypeError, ValueError):
        ram_gb = 0.0
    gpus_list = detected.get("gpus")
    gpus = [g for g in gpus_list if isinstance(g, dict)] if isinstance(gpus_list, list) else []
    # Hardware inventory and provider selection are separate. The portable
    # fallback uses real Ollama model tags; exact pinned MiniCPM/Qwen GGUF routes
    # are planned only by native_cuda_text_routes on a compatible CUDA host.
    dedicated_mb = max((_safe_vram(gpu.get("vram_mb", 0)) for gpu in gpus
                        if not gpu.get("integrated")), default=0)
    unified_mb = max((_safe_vram(gpu.get("unified_memory_mb", 0)) for gpu in gpus
                      if gpu.get("vendor") == "apple"), default=0)
    # The pinned preprocessing GGUF uses the isolated native CUDA launcher,
    # not a generic GPU provider. Its supported topology is Windows AMD64 and
    # exactly one named NVIDIA adapter; iGPU remains an explicit opt-in.
    nvidia = [gpu for gpu in gpus if gpu.get("vendor") == "nvidia"]
    cuda_preprocessing = (
        detected.get("platform") == "win32"
        and str(detected.get("arch", "")).casefold() == "amd64"
        and ram_gb >= 12 and len(nvidia) == 1
        and not nvidia[0].get("integrated")
        and isinstance(nvidia[0].get("name"), str) and bool(nvidia[0]["name"].strip())
        and type(nvidia[0].get("vram_mb")) is int
        and nvidia[0]["vram_mb"] >= _LOW_PREPROCESS_CUDA_MIN_MIB
    )
    observed = ram_gb > 0
    # A forced profile label or provider opt-in cannot create a capable text
    # accelerator. Missing inventory is not proof of an auxiliary-only host;
    # preserve actual discrete and supported Apple unified configurations.
    auxiliary_only_topology = (
        isinstance(gpus_list, list) and unified_mb == 0
        and all(isinstance(gpu, dict) and gpu.get("integrated") is True for gpu in gpus_list)
    )
    # A forced foreground tier must not inflate the default exclusive CPU
    # workload on a proven shared-memory-only notebook. Leave explicit later
    # configuration overrides and the independent model slot policy untouched.
    if auxiliary_only_topology and gpus and ram_gb >= 16:
        exclusive = result["preprocessing"]["exclusive"]
        for key in ("max_projects", "cpu_workers"):
            exclusive[key] = min(exclusive[key], EXCLUSIVE_PREPROCESSING_LIMITS["integrated"][key])
    models = result["models"]
    if observed:
        affordable = _QWEN_2 if ram_gb >= 8 else ""
        if profile_name in {"cpu", "integrated"} or auxiliary_only_topology:
            # Explicit per-role settings are still merged after these defaults.
            models = _text_roles("")
        elif profile_name == "low":
            model = ""
            if dedicated_mb >= 4 * 1024 and ram_gb >= 8:
                model = _QWEN_4 if dedicated_mb >= 5 * 1024 and ram_gb >= 12 else affordable
            models = _text_roles(model)
            # Select the measured GPU candidate only when this one adapter can
            # fit the complete model/context even before current usage. Actual
            # free VRAM and host memory are still checked at admission.
            if cuda_preprocessing:
                result["preprocessing"]["model"] = _QWEN_4
                result["background_gpu"]["enabled"] = True
        elif profile_name == "balanced":
            model = (_QWEN_9 if dedicated_mb >= 9 * 1024 and ram_gb >= 16
                     else _QWEN_4 if (dedicated_mb >= 6 * 1024 or unified_mb >= 16 * 1024) and ram_gb >= 12
                     else affordable)
            # If the operator forced a profile with no capable GPU, do not
            # invent a complex role or pull the default workstation model.
            models = _text_roles(model, model if model in {_QWEN_4, _QWEN_9} else "")
        else:
            if (dedicated_mb >= 10 * 1024 or unified_mb >= 24 * 1024) and ram_gb >= 12:
                fast = (_GEMMA_12 if dedicated_mb >= 12 * 1024 or unified_mb >= 24 * 1024
                        else _QWEN_9)
                models = _text_roles(fast, fast, fast, draft=fast, vision=_QWEN_9, opencode=fast)
            else:
                models = _text_roles(affordable)
    # A forced workstation tier does not create physical GPU capacity. Keep
    # the independently available CPU preprocessing lane when the measured
    # Qwen artifact cannot fit even its small context. User/runtime overrides
    # are merged after this default (including an explicitly qualified iGPU).
    if observed and profile_name in {"balanced", "medium", "high", "max"} and not cuda_preprocessing:
        result["preprocessing"]["model"] = _GEMMA_E2B_PREPROCESS
        result["background_gpu"].update(enabled=False, cpu_fallback_enabled=True)
    # Hardware selects a candidate identity, while the request selects its
    # strategy. Explicit user/runtime role overrides are merged afterward.
    primary = models.get("fast_code", "")
    if primary:
        for role in ("general", "heavy_code", "reasoning", "draft_code", "opencode", "background_code"):
            models[role] = primary
    result["models"] = models
    from .nomic_contract import NOMIC_V2_MOE_MODEL, nomic_input_protocol_id
    from .nomic_managed_preset import NOMIC_Q5_SHA256
    nvidia_embedding = (
        profile_name in {"high", "max"}
        and detected.get("platform") == "win32"
        and str(detected.get("arch", "")).casefold() == "amd64"
        and len(nvidia) == 1
        and isinstance(nvidia[0].get("name"), str)
        and bool(nvidia[0]["name"].strip())
    )
    models.update({
        "embedding": NOMIC_V2_MOE_MODEL,
        "embedding_revision": "",
        "embedding_sha256": NOMIC_Q5_SHA256,
        "embedding_digest": NOMIC_Q5_SHA256,
        "embedding_backend": "llama_cpp",
        "embedding_device": "cuda:0" if nvidia_embedding else "cpu",
        "embedding_dimension": 256,
        "embedding_normalized": True,
        "embedding_input_protocol": nomic_input_protocol_id(256),
        "allow_hf_downloads": False,
    })
    result["models"] = models
    result["features"]["vision"] = bool(models["vision"])
    # Do not keep named legacy subagent models in the provisioning list.
    result["ollama_subagents"] = _deep_merge_dict(
        result.get("ollama_subagents", {}),
        _advisory_profiles(models["fast_code"], models["heavy_code"], models["reasoning"]),
    )
    # One resident model at a time; the profile capability ceiling is NOT a
    # promise that it is possible to hold all role artifacts concurrently.
    estimates = {
        _QWEN_2: 2.5, _QWEN_4: 4.0, _QWEN_9: 6.5,
        _GEMMA_12: 8.5, _QWEN_27: 20.0,
    }
    selected = set(models.values()) & estimates.keys()
    result["scheduler"] = _deep_merge_dict(result.get("scheduler", {}), {
        "max_parallel": 1, "max_loaded_models": 1,
        "model_vram_estimates_bytes": {model: int(estimates[model] * 1024**3) for model in selected},
    })
    result["ollama"]["num_parallel"] = 1
    # Vulkan is not a supported Hub-managed model backend.
    result["ollama"]["enable_vulkan"] = False
    if profile_name == "integrated":
        result["ollama"]["allow_integrated_gpu"] = False
    if profile_name in {"cpu", "integrated", "low", "balanced"}:
        if profile_name == "integrated":
            context = 32768 if ram_gb >= 24 else 16384 if ram_gb >= 16 else 8192
            max_context = context if ram_gb >= 24 else 24576 if ram_gb >= 16 else 12288
            max_prompt = 24000 if ram_gb >= 24 else 14000 if ram_gb >= 16 else 7000
        else:
            context = 16384 if models["fast_code"] == _QWEN_9 else 8192
            max_context = context * 2
            max_prompt = max_context - 4096
        execution = {"parallel": 1, "context_tokens": context,
                     "large_context_tokens": max_context, "max_context_tokens": max_context,
                     "max_prompt_tokens": max_prompt}
        result["model_execution"] = _deep_merge_dict(result.get("model_execution", {}),
            {role: execution for role in ("background", "fast", "smart", "generic", "opencode")})
    else:
        # Portable providers also need realistic context limits; a profile
        # minimum does not imply the workstation's 128k cache is affordable.
        if models["fast_code"] in {_QWEN_2, ""}:
            context, max_context = 8192, 8192
        elif models["fast_code"] == _QWEN_9:
            context, max_context = 16384, 32768
        elif observed and dedicated_mb < 15 * 1024 and unified_mb < 64 * 1024:
            context, max_context = 32768, 32768
        else:
            context, max_context = 65536, 65536
        execution = {"parallel": 1, "context_tokens": context, "large_context_tokens": max_context,
                     "max_context_tokens": max_context, "max_prompt_tokens": max_context - 4096}
        result["model_execution"] = _deep_merge_dict(result.get("model_execution", {}),
            {role: execution for role in ("background", "fast", "smart", "generic", "opencode")})
    # Exact measured Meteor Lake (Core Ultra 7 155H) / integrated Arc route:
    # the isolated b13584 SYCL E2B preset is faster when resident with child
    # VMM disabled. Keep CPU as fallback elsewhere; user overrides merge
    # later. Physical power, model and memory eligibility are runtime checks.
    if (profile_name != "cpu" and (profile_name == "integrated" or auxiliary_only_topology)
            and measured_meteor_lake_igpu(detected)):
        # A forced foreground tier cannot make an auxiliary-only iGPU host
        # faster by disabling its measured preprocessing lane. Keep the same
        # qualified batch/parallel defaults and respect explicit later overrides.
        result["background_gpu"].update(PROFILE_OVERRIDES["integrated"]["background_gpu"])
        result["background_gpu"].update(enabled=True, idle_seconds=0.0, idle_release_seconds=600)
        # Production cards reserve 3072 output + 2048 context tokens before
        # their source and schema, unlike the small 4k standalone benchmark.
        # Give the resident iGPU a useful, memory-admitted context; larger
        # requests can use the separate CPU fallback without truncation.
        result["model_execution"]["background"].update(
            context_tokens=16384, large_context_tokens=16384, max_context_tokens=16384,
            background_context_tokens=16384, max_prompt_tokens=12000,
        )
    has_integrated = any(bool(gpu.get("integrated")) for gpu in gpus)
    has_npu = bool(detected.get("npus"))
    # Auxiliary role device policies must not replace the pinned trained model
    # artifacts. Nomic has explicit CPU/CUDA profiles and never inherits an
    # automatic NPU/iGPU route; explicit overrides are validated at admission.
    if has_npu or has_integrated:
        result = _deep_merge_dict(result, {
            "openvino": {"enabled": True},
        })
    fp4_routes = detected.get("fp4_model_routes")
    if isinstance(fp4_routes, dict) and fp4_routes:
        def apply_variant(value: Any) -> Any:
            if isinstance(value, dict):
                return {key: apply_variant(item) for key, item in value.items()}
            if isinstance(value, list):
                return [apply_variant(item) for item in value]
            if isinstance(value, str):
                # The low-memory picks have Q4-specific capacity estimates.
                if profile_name in {"cpu", "integrated", "low", "balanced"} and value in result["models"].values():
                    return value
                variant = fp4_routes.get(value)
                return variant if isinstance(variant, str) and variant else value
            return value

        result = apply_variant(result)
    return result


def native_cuda_text_routes(detected: dict[str, Any]) -> dict[str, Any]:
    """Plan native CUDA text routes from observed device and memory capacity.

    The returned routes are candidates. Runtime identity, installed assets and
    current memory admission remain separate checks.
    """
    if detected.get("platform") != "win32" or str(detected.get("arch", "")).lower() not in {"amd64", "x86_64"}:
        return {}
    vram = max((_safe_vram(gpu.get("vram_mb", 0)) for gpu in detected.get("gpus", [])
                if isinstance(gpu, dict) and gpu.get("vendor") == "nvidia" and not gpu.get("integrated")), default=0)
    ram = detected.get("ram", {}).get("total_gb", 0)
    if vram < 10 * 1024 or type(ram) not in (int, float) or not math.isfinite(ram) or ram < 12:
        return {}
    compact = vram < 12 * 1024 or ram < 16
    full = vram >= 15 * 1024 and ram >= 24
    max_q4 = full and vram >= 24 * 1024
    mini = _MINI_IQ3 if compact else _MINI_Q4
    smart = _QWEN_27_NATIVE_Q4 if max_q4 else _QWEN_27_IQ3 if full else mini
    mini_ctx = 131072 if full else 16384 if compact else 32768
    mini_file = "MiniCPM5-15B-A2.5B.i1-IQ3_M.gguf" if compact else "MiniCPM5-15B-A2.5B-Q4_K_M.gguf"
    def route(filename: str, alias: str, context: int) -> dict[str, Any]:
        return {"url": "http://127.0.0.1:12438", "served_model": alias, "model_filename": filename,
                "context_length": context, "gpu_layers": 99, "threads": 4, "threads_batch": 4,
                "parallel": 1, "flash_attention": "on", "cache_type_k": "q4_0", "cache_type_v": "q4_0",
                "batch_size": 128, "ubatch_size": 32, "load_mode": "dio", "no_host": True, "fit": "off"}
    routes = {mini: route(mini_file, "hub-minicpm5-15b", mini_ctx)}
    if full:
        filename = "Qwen3.8-27B-UD-Q4_K_M.gguf" if max_q4 else "Qwen3.8-27B-UD-IQ3_S.gguf"
        routes[smart] = route(filename, "hub-qwen38-27b", 65536)
    # One foreground identity serves task strategies by default. Keep the
    # alternate route available for explicit model selection on supported hosts.
    variants = detected.get("fp4_model_routes", {})
    vision = variants.get(_QWEN_9, _QWEN_9) if isinstance(variants, dict) else _QWEN_9
    text = _text_roles(mini, mini, mini, draft=mini, vision=vision, opencode=mini)
    estimate = {mini: int((11 if full else 8 if compact else 10) * 1024**3),
                vision: int(6.5 * 1024**3)}
    if smart != mini:
        estimate[smart] = int((20 if max_q4 else 12.5 if full else 8.5) * 1024**3)
    ctx = 65536 if full else 16384
    # Individual routes still own their actual context limits.
    model_execution = {name: {"parallel": 1, "context_tokens": ctx, "large_context_tokens": ctx,
                              "max_context_tokens": mini_ctx if name in {"background", "fast", "generic"} else ctx,
                              "max_prompt_tokens": (mini_ctx if name in {"background", "fast", "generic"} else ctx) - 4096}
                       for name in ("background", "fast", "smart", "generic", "opencode")}
    return {"models": text,
            "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                          "managed_model_logicals": list(routes), "models": routes, "fallback_to_ollama": False,
                          "model_load_timeout_seconds": 600},
            "scheduler": {"max_parallel": 1, "max_loaded_models": 1, "model_vram_estimates_bytes": estimate},
            "ollama": {"num_parallel": 1}, "model_execution": model_execution,
            "token_saving": {"caveman_by_model": {"minicpm*": True, "hub-minicpm*": True,
                **({smart: True, routes[smart]["served_model"]: True} if full else {})}},
            "ollama_subagents": _advisory_profiles(mini, mini, mini)}


def native_only_cuda_text_plan(detected: dict[str, Any]) -> dict[str, Any]:
    """Plan pinned Windows CUDA candidates from observed capacity, without activation.

    This is a capacity candidate, not an installed-model/readiness receipt. The
    installer must provision these exact assets and validate provider/resource
    fit before adopting the returned configuration. CPU and shared-memory
    devices are planned by their own qualified routes.
    """
    if detected.get("platform") != "win32" or str(detected.get("arch", "")).lower() not in {"amd64", "x86_64"}:
        return {}
    vram = max((_safe_vram(gpu.get("vram_mb", 0)) for gpu in detected.get("gpus", [])
                if isinstance(gpu, dict) and gpu.get("vendor") == "nvidia" and not gpu.get("integrated")), default=0)
    ram = detected.get("ram", {}).get("total_gb", 0)
    if type(ram) not in (int, float) or not math.isfinite(ram) or ram < 12 or vram < 6 * 1024:
        return {}
    from .llama_cpp_runtime import MANAGED_MODEL_ASSETS

    full = vram >= 15 * 1024 and ram >= 24
    if vram < 10 * 1024:
        fast = _QWEN_4
        context = 8192 if vram < 8 * 1024 else 16384
    elif vram < 12 * 1024 or ram < 16:
        fast = _MINI_IQ3
        context = 16384
    else:
        fast = _MINI_Q4
        context = 32768 if full else 16384
    named_roles = _text_roles(fast, fast, fast, draft=fast, opencode=fast)
    logicals = [fast]
    assets = {}
    routes = {}
    estimates = {_QWEN_4: 4.0, _MINI_IQ3: 8.0, _MINI_Q4: 10.0}
    for index, logical in enumerate(logicals):
        asset = MANAGED_MODEL_ASSETS.get(logical)
        if asset is None:
            return {}
        repo, revision, filename, size, digest = asset
        # This is only a minimum fit screen. KV cache, runtime buffers and
        # current free memory still require actual provider admission.
        if size + 2 * 1024**3 >= vram * 1024**2:
            return {}
        assets[logical] = {"repo": repo, "revision": revision, "filename": filename, "size_bytes": size, "sha256": digest}
        routes[logical] = {"url": "http://127.0.0.1:12438", "served_model": f"hub-native-{index+1}",
                           "model_filename": filename, "model_sha256": digest, "context_length": context,
                           "gpu_layers": 99, "parallel": 1, "flash_attention": "on",
                           "cache_type_k": "q4_0", "cache_type_v": "q4_0",
                           "batch_size": 128, "ubatch_size": 32, "load_mode": "dio", "no_host": True, "fit": "off"}
    execution = {"parallel": 1, "context_tokens": context, "max_context_tokens": context,
                 "large_context_tokens": context, "max_prompt_tokens": context - 4096}
    vision_artifact_bytes = 8_462_014_912 + 921_705_024
    vision_fits_estimate = vram * 1024**2 > vision_artifact_bytes + 2 * 1024**3
    return {"candidate_only": True, "physically_qualified": False,
            "feature_candidates": {"vision": {
                "eligibility_basis": "exact_model_projector_runtime_memory_and_qualification",
                "model": "qwen3.5:9b-nvfp4-vision",
                "artifact_bytes": vision_artifact_bytes,
                "status": "candidate_requires_qualification" if vision_fits_estimate else "unavailable_estimated_vram",
                "qualification_status": "candidate_partial_quality_gap",
                "dispatch_eligible": False,
                "reason": "exact stock vision candidate remains partially qualified; estimated bytes omit KV and runtime buffers",
            }},
            "assets": assets, "policy": {"provision_without_start": True, "lazy_load_models": True,
                                          "allow_cpu_fallback": False, "minimum_vram_reserve_bytes": 2 * 1024**3},
            "configuration": {"models": named_roles, "features": {"vision": False},
                "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": False,
                    "managed_model_logicals": logicals, "models": routes, "fallback_to_ollama": False,
                    "lazy_load_models": True, "allow_cpu_fallback": False, "model_load_timeout_seconds": 600},
                "scheduler": {"max_parallel": 1, "max_loaded_models": 1,
                    "model_vram_estimates_bytes": {name: int(estimates[name] * 1024**3) for name in logicals}},
                "model_execution": {role: dict(execution) for role in ("background", "fast", "smart", "generic", "opencode")},
                "ollama_subagents": _advisory_profiles(fast, fast, fast)}}


# Compatibility import for older setup extensions. This is the same resource-only
# planner; it does not read or select a hardware profile.
native_only_text_profile = native_only_cuda_text_plan


# Compatibility names for older setup extensions. Both delegate to the
# resource-only planners and do not read or select a hardware profile.
native_text_profile = native_cuda_text_routes
native_only_text_profile = native_only_cuda_text_plan


def _deep_merge_dict(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    import copy
    if not isinstance(override, dict):
        return copy.deepcopy(override)
    result = copy.deepcopy(base) if isinstance(base, dict) else {}
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge_dict(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result
