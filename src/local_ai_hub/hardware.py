from __future__ import annotations

import ctypes
import json
import math
import os
import platform
import re
import shutil
import subprocess
import time
from functools import lru_cache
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
            values: dict[str, int] = {}
            with open("/proc/meminfo", "r", encoding="utf-8") as fh:
                for line in fh:
                    key, raw = line.split(":", 1)
                    number = raw.strip().split()[0]
                    if number.isdigit():
                        values[key] = int(number) * 1024
            return values.get("MemTotal", 0), values.get("MemAvailable", values.get("MemFree", 0))
        except Exception:
            pass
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
        smi, "--query-gpu=name,memory.total,memory.free,driver_version,compute_cap", "--format=csv,noheader,nounits"
    ])
    has_free_vram = True
    if not cp or cp.returncode != 0:
        cp = _run([
            smi, "--query-gpu=name,memory.total,driver_version,compute_cap", "--format=csv,noheader,nounits"
        ])
        has_free_vram = False
    if not cp or cp.returncode != 0:
        return []
    out: list[dict[str, Any]] = []
    for line in cp.stdout.splitlines():
        parts = [x.strip() for x in line.split(",")]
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
                    name = next((str(v) for k, v in item.items() if "Card series" in k or "Card model" in k), "AMD GPU")
                    raw = next((v for k, v in item.items() if "VRAM Total Memory" in k), 0)
                    digits = "".join(ch for ch in str(raw) if ch.isdigit())
                    total = int(digits or 0)
                    # rocm-smi can report bytes.
                    vram_mb = total // (1024 * 1024) if total > 10_000_000 else total
                    out.append({"vendor": "amd", "name": name, "vram_mb": vram_mb, "backend": "rocm"})
                if out:
                    return out
            except Exception:
                pass
    return []


def _is_integrated_gpu(vendor: str, name: str, vram_mb: int = 0) -> bool:
    low = str(name or "").lower()
    normalized = low.replace("(tm)", "")
    vendor = str(vendor or "").lower()
    if vendor == "intel":
        # Intel Arc A/B-series names are discrete; plain "Arc Graphics", Iris and
        # UHD branding are integrated/shared-memory adapters. Tiny AdapterRAM
        # values reported by Windows are not usable as dedicated-VRAM capacity.
        if re.search(r"\barc(?:\(tm\))?\s+(?:pro\s+)?[ab]\d{2,4}m?\b", low) or "arc pro" in low:
            return False
        return any(token in normalized for token in ("arc graphics", "iris", "uhd", "integrated")) or int(vram_mb or 0) < 1024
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
    # Apple GPUs use unified memory. Keep total memory explicit rather than pretending it is dedicated VRAM.
    return [{"vendor": "apple", "name": name, "vram_mb": 0, "unified_memory_mb": total_ram_bytes // (1024 * 1024), "backend": "metal", "integrated": True}]


def _generic_windows() -> list[dict[str, Any]]:
    if os.name != "nt" or not shutil.which("powershell"):
        return []
    script = "Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM | ConvertTo-Json -Compress"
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
        out.append({"vendor": vendor, "name": name, "vram_mb": vram_mb, "backend": "windows", "integrated": integrated, "shared_memory": integrated})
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


@lru_cache(maxsize=4)
def detect_hardware(requested_profile: str = "auto", *, include_openvino: bool = True) -> dict[str, Any]:
    total, available = _memory_bytes()
    # Keep every vendor's adapters in the inventory so routing can rank an NPU,
    # discrete GPU, and iGPU together instead of losing devices after the first
    # successful vendor probe.
    gpus = _nvidia() + _amd() + _intel()
    generic_gpus = _generic_windows()
    for generic in generic_gpus:
        vendor = str(generic.get("vendor", "")).lower()
        name = " ".join(str(generic.get("name", "")).lower().split())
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
    return {
        "platform": sys_platform(),
        "os": platform.system().lower(),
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


PROFILE_OVERRIDES: dict[str, dict[str, Any]] = {
    "cpu": {
        "models": {
            "background_code": "qwen2.5-coder:3b",
            "draft_code": "qwen2.5-coder:0.5b",
            "fast_code": "qwen2.5-coder:3b",
            "heavy_code": "qwen2.5-coder:7b",
            "reasoning": "mimo-v2.6:9b-q4_K_M",
            "general": "qwen2.5-coder:7b",
            "vision": "qwen3-vl:4b",
        },
        "features": {"reranker": True, "vision": True},
        "scheduler": {"max_parallel": 1, "max_loaded_models": 1},
        "ollama": {
            "num_parallel": 1,
            "kv_cache_type": "q4_0",
            "keep_alive": "5m",
            "flash_attention": True,
            "num_threads": max(1, (os.cpu_count() or 4) - 2),
        },
        "background_gpu": {"parallel": 2, "cpu_fallback_enabled": True},
        "cpu_retrieval": {"embedding_batch_size": 4, "reranker_batch_size": 2, "reranker_max_length": 512, "embedding_trust_remote_code": False},
        "deterministic": {"context_raw_evidence": 3, "context_max_chars": 3600},
        "search": {"context_top_k": 8, "max_snippets_per_file": 2},
        "rag": {"rerank_candidates": 8},
        "model_execution": {
            "background": {"parallel": 1, "context_tokens": 8192, "max_context_tokens": 16384, "max_prompt_tokens": 7000},
            "fast": {"parallel": 1, "context_tokens": 16384, "max_context_tokens": 24576, "max_prompt_tokens": 14000},
            "smart": {"parallel": 1, "context_tokens": 16384, "max_context_tokens": 24576, "max_prompt_tokens": 14000},
        },
        "preprocessing": {
            "model": "qwen2.5-coder-prep-v3:1.5b",
            "draft_model": "",
            "refiner_model": "",
            "cascade_enabled": True,
            "cpu_workers": 2,
            "cpu_worker_sleep_seconds": 0.20,
            "idle_grace_seconds": 30.0,
        },
        "local_pipeline": {
            "same_model_worker_passes": 1,
        },
        "ollama_subagents": {"profiles": {
            "qwen-explorer": {"model": "qwen2.5-coder:3b"},
            "qwen-drafter": {"model": "qwen2.5-coder:3b"},
            "qwen-critic": {"model": "qwen2.5-coder:7b"},
        }},
    },
    "integrated": {
        "models": {
            "background_code": "qwen2.5-coder:3b",
            "draft_code": "qwen2.5-coder:0.5b",
            "fast_code": "qwen2.5-coder:3b",
            "heavy_code": "qwen2.5-coder:7b",
            "reasoning": "mimo-v2.6:9b-q4_K_M",
            "general": "qwen2.5-coder:7b",
            "vision": "qwen3-vl:4b",
        },
        "scheduler": {"max_parallel": 1, "max_loaded_models": 1, "max_queue": 32},
        # Keep shared-memory systems serial. Intel inference is routed to the
        # optional llama.cpp SYCL server; no Ollama fallback is implied. AMD
        # integrated GPUs retain the existing Vulkan path when explicitly used.
        "ollama": {
            "num_parallel": 1,
            "allow_integrated_gpu": True,
            "enable_vulkan": True,
            "gpu_overhead_bytes": 1073741824,
            "kv_cache_type": "q4_0",
            "keep_alive": "5m",
            "flash_attention": True,
            "num_threads": max(1, (os.cpu_count() or 4) - 2),
        },
        "background_gpu": {"enabled": False, "parallel": 2, "file_batch_size": 1, "module_batch_size": 1},
        "cpu_retrieval": {"embedding_batch_size": 4, "reranker_batch_size": 2, "reranker_max_length": 512, "embedding_trust_remote_code": False},
        "deterministic": {"context_raw_evidence": 3, "context_max_chars": 3600},
        "search": {"context_top_k": 8, "max_snippets_per_file": 2},
        "rag": {"rerank_candidates": 8},
        "local_pipeline": {
            "same_model_worker_passes": 1,
        },
        "model_execution": {
            "background": {"parallel": 1, "context_tokens": 4096, "max_context_tokens": 8192, "max_prompt_tokens": 3500},
            "fast": {"parallel": 1, "context_tokens": 8192, "max_context_tokens": 12288, "max_prompt_tokens": 7000},
            "smart": {"parallel": 1, "context_tokens": 8192, "max_context_tokens": 12288, "max_prompt_tokens": 7000},
            "generic": {"parallel": 1, "context_tokens": 8192, "max_context_tokens": 12288, "max_prompt_tokens": 7000},
        },
        "ollama_subagents": {
            "profiles": {
                "qwen-explorer": {"model": "qwen2.5-coder:3b"},
                "qwen-drafter": {"model": "qwen2.5-coder:3b"},
                "qwen-critic": {"model": "qwen2.5-coder:7b"},
            }
        },
        "features": {"reranker": True, "vision": True},
        "preprocessing": {
            "model": "qwen2.5-coder-prep-v3:1.5b",
            "draft_model": "",
            "refiner_model": "",
            "cascade_enabled": True,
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
        "features": {"reranker": True, "vision": True},
        "preprocessing": {"model": "qwen2.5-coder-prep-v4:3b", "draft_model": "", "refiner_model": "qwen2.5-coder-prep-v3:1.5b", "cascade_enabled": True},
        "models": {
            "background_code": "qwen2.5-coder:3b",
            "draft_code": "qwen2.5-coder:0.5b",
            "fast_code": "qwen2.5-coder:3b",
            "heavy_code": "qwen2.5-coder:7b",
            "reasoning": "mimo-v2.6:9b-q4_K_M",
            "general": "qwen2.5-coder:7b",
            "vision": "qwen3-vl:4b",
        },
        "scheduler": {"max_parallel": 1},
        "ollama": {"num_parallel": 1, "kv_cache_type": "q4_0"},
        "llama_cpp": {"cache_type_k": "q4_0", "cache_type_v": "q4_0"},
        "background_gpu": {"parallel": 2, "file_batch_size": 1, "module_batch_size": 1},
        "cpu_retrieval": {"embedding_batch_size": 6, "reranker_batch_size": 2},
        "model_execution": {
            "background": {"parallel": 1, "context_tokens": 16384, "max_context_tokens": 24576, "max_prompt_tokens": 14000},
            "fast": {"parallel": 1, "context_tokens": 24576, "max_context_tokens": 32768, "max_prompt_tokens": 22000},
            "smart": {"parallel": 1, "context_tokens": 24576, "max_context_tokens": 32768, "max_prompt_tokens": 22000},
        },
        "ollama_subagents": {"profiles": {
            "qwen-explorer": {"model": "qwen2.5-coder:3b"},
            "qwen-drafter": {"model": "qwen2.5-coder:3b"},
            "qwen-critic": {"model": "qwen2.5-coder:7b"},
        }},
    },
    "balanced": {
        "features": {"reranker": True, "vision": True},
        "preprocessing": {"model": "qwen2.5-coder-prep-v4:3b", "draft_model": "", "refiner_model": "qwen2.5-coder-prep-v3:1.5b", "cascade_enabled": True},
        "models": {
            "background_code": "qwen2.5-coder:3b",
            "draft_code": "qwen2.5-coder:0.5b",
            "fast_code": "qwen2.5-coder:3b",
            "heavy_code": "qwen2.5-coder:7b",
            "reasoning": "mimo-v2.6:9b-q4_K_M",
            "general": "qwen2.5-coder:7b",
            "vision": "mimo-v2.6:9b-q4_K_M",
        },
        "scheduler": {"max_parallel": 2},
        "ollama": {"num_parallel": 2, "kv_cache_type": "q4_0"},
        "llama_cpp": {"cache_type_k": "q4_0", "cache_type_v": "q4_0"},
        "background_gpu": {"parallel": 4, "file_batch_size": 2, "module_batch_size": 2},
        "cpu_retrieval": {"embedding_batch_size": 12, "reranker_batch_size": 4},
        "ollama_subagents": {"profiles": {
            "qwen-explorer": {"model": "qwen2.5-coder:3b"},
            "qwen-drafter": {"model": "qwen2.5-coder:3b"},
            "qwen-critic": {"model": "qwen2.5-coder:7b"},
        }},
    },
    "medium": {
        "models": {
            "background_code": "qwen2.5-coder:3b",
            "draft_code": "qwen2.5-coder:0.5b",
            "fast_code": "qwen2.5-coder:7b",
            "heavy_code": "qwen2.5-coder:7b",
            "reasoning": "mimo-v2.6:9b-q4_K_M",
            "general": "mimo-v2.6:9b-q4_K_M",
            "vision": "mimo-v2.6:9b-q4_K_M",
        },
        "features": {
            "reranker": True,
            "vision": True,
        },
        "preprocessing": {"model": "qwen2.5-coder-prep-v4:3b", "draft_model": "", "refiner_model": "qwen2.5-coder-prep-v3:1.5b", "cascade_enabled": True},
        "scheduler": {"max_parallel": 2},
        "ollama": {"num_parallel": 2, "kv_cache_type": "q4_0"},
        "llama_cpp": {"cache_type_k": "q4_0", "cache_type_v": "q4_0"},
        "background_gpu": {"parallel": 8, "file_batch_size": 8, "module_batch_size": 6},
        "cpu_retrieval": {"embedding_batch_size": 20, "reranker_batch_size": 6},
        "routing": {
            "max_fast_context_chars": 120000,
            "reasoning_resident_fallback": True,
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
        "ollama_subagents": {
            "profiles": {
                "qwen-explorer": {"model": "qwen2.5-coder:7b-instruct-q4_K_M", "timeout_seconds": 180},
                "qwen-drafter": {"model": "qwen2.5-coder:7b-instruct-q4_K_M", "timeout_seconds": 300},
                "qwen-critic": {"model": "mimo-v2.6:9b-q4_K_M", "timeout_seconds": 420},
            }
        },
        "model_execution": {
            "background": {"parallel": 1, "context_tokens": 16384, "max_context_tokens": 24576, "max_prompt_tokens": 14000},
            "fast": {"parallel": 2, "context_tokens": 32768, "max_context_tokens": 32768, "max_prompt_tokens": 28000},
            "smart": {"parallel": 1, "context_tokens": 65536, "large_context_tokens": 131072, "max_context_tokens": 131072, "max_prompt_tokens": 120000, "context_reserve_tokens": 4096},
            "opencode": {"parallel": 1, "context_tokens": 65536, "large_context_tokens": 131072, "max_context_tokens": 131072, "max_prompt_tokens": 120000, "context_reserve_tokens": 4096},
            "generic": {"parallel": 1, "context_tokens": 32768, "max_context_tokens": 32768, "max_prompt_tokens": 24000},
        },
    },
    "high": {
        "models": {
            "background_code": "qwen2.5-coder:3b-instruct-q4_K_M",
            "draft_code": "qwen2.5-coder:0.5b",
            "fast_code": "qwen2.5-coder:7b-instruct-q4_K_M",
            "heavy_code": "qwen2.5-coder:14b-instruct-q4_K_M",
            "reasoning": "mimo-v2.6:9b-q4_K_M",
            "general": "mimo-v2.6:9b-q4_K_M",
            "vision": "mimo-v2.6:9b-q4_K_M",
        },
        "features": {
            "reranker": True,
            "vision": True,
        },
        "preprocessing": {"model": "qwen2.5-coder-prep-v4:3b", "draft_model": "", "refiner_model": "qwen2.5-coder-prep-v3:1.5b", "cascade_enabled": True},
        "scheduler": {"max_parallel": 2},
        "ollama": {"num_parallel": 2, "kv_cache_type": "q4_0"},
        "llama_cpp": {"cache_type_k": "q4_0", "cache_type_v": "q4_0"},
        "background_gpu": {"parallel": 8, "file_batch_size": 8, "module_batch_size": 6},
        "cpu_retrieval": {"embedding_batch_size": 20, "reranker_batch_size": 6},
        "routing": {
            "max_fast_context_chars": 120000,
            "reasoning_resident_fallback": True,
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
        "ollama_subagents": {
            "profiles": {
                "qwen-explorer": {"model": "qwen2.5-coder:7b", "timeout_seconds": 180},
                "qwen-drafter": {"model": "qwen2.5-coder:14b", "timeout_seconds": 300},
                "qwen-critic": {"model": "qwen2.5-coder:14b", "timeout_seconds": 420},
            }
        },
        "model_execution": {
            "background": {"parallel": 1, "context_tokens": 32768, "max_context_tokens": 32768, "max_prompt_tokens": 28000},
            "fast": {"parallel": 2, "context_tokens": 65536, "large_context_tokens": 65536, "max_context_tokens": 131072, "max_prompt_tokens": 120000},
            "smart": {"parallel": 1, "context_tokens": 65536, "large_context_tokens": 131072, "max_context_tokens": 131072, "max_prompt_tokens": 120000, "context_reserve_tokens": 4096},
            "opencode": {"parallel": 1, "context_tokens": 65536, "large_context_tokens": 131072, "max_context_tokens": 131072, "max_prompt_tokens": 120000, "context_reserve_tokens": 4096},
            "generic": {"parallel": 1, "context_tokens": 65536, "large_context_tokens": 65536, "max_context_tokens": 131072, "max_prompt_tokens": 120000},
        },
    },
    "max": {
        "models": {
            "background_code": "qwen2.5-coder:7b-instruct-q4_K_M",
            "draft_code": "qwen2.5-coder:0.5b",
            "fast_code": "qwen2.5-coder:7b-instruct-q4_K_M",
            "heavy_code": "qwen2.5-coder:14b-instruct-q4_K_M",
            "reasoning": "mimo-v2.6:9b-q4_K_M",
            "general": "mimo-v2.6:9b-q4_K_M",
            "vision": "mimo-v2.6:9b-q4_K_M",
        },
        "features": {
            "reranker": True,
            "vision": True,
        },
        "preprocessing": {"model": "qwen2.5-coder-prep-v4:3b", "draft_model": "", "refiner_model": "qwen2.5-coder-prep-v3:1.5b", "cascade_enabled": True},
        "scheduler": {"max_parallel": 2},
        "ollama": {"num_parallel": 2, "kv_cache_type": "q4_0"},
        "llama_cpp": {"cache_type_k": "q4_0", "cache_type_v": "q4_0"},
        "background_gpu": {"parallel": 12, "file_batch_size": 12, "module_batch_size": 8},
        "cpu_retrieval": {"embedding_batch_size": 32, "reranker_batch_size": 8},
        "ollama_subagents": {
            "profiles": {
                "qwen-explorer": {"model": "qwen2.5-coder:7b-instruct-q4_K_M", "timeout_seconds": 180},
                "qwen-drafter": {"model": "qwen2.5-coder:14b-instruct-q4_K_M", "timeout_seconds": 300},
                "qwen-critic": {"model": "qwen2.5-coder:14b-instruct-q4_K_M", "timeout_seconds": 420},
            }
        },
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


def profile_overrides(profile_name: str, detected: dict[str, Any] | None = None) -> dict[str, Any]:
    import copy
    result = copy.deepcopy(PROFILE_OVERRIDES.get(profile_name, PROFILE_OVERRIDES["balanced"]))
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
    # Lower-end profiles use one affordable text model rather than loading
    # separate weak legacy coding models. These are conservative theoretical
    # selections, based on the dedicated-GPU comparison, not CPU benchmarks.
    dedicated_mb = max((_safe_vram(gpu.get("vram_mb", 0)) for gpu in gpus if not gpu.get("integrated")), default=0)
    if profile_name in {"cpu", "low", "balanced"} and ram_gb > 0:
        if profile_name == "cpu":
            model = "qwen3.5:4b-q4_K_M" if ram_gb >= 16 else "qwen3.5:2b-q4_K_M"
        elif any(gpu.get("vendor") == "apple" for gpu in gpus):
            model = "qwen3.5:4b-q4_K_M" if ram_gb >= 16 else "qwen3.5:2b-q4_K_M"
        else:
            model = ("qwen3.5:9b-q4_K_M" if dedicated_mb >= 8192 else
                     "qwen3.5:4b-q4_K_M" if dedicated_mb >= 5120 else "qwen3.5:2b-q4_K_M")
        roles = ("background_code", "draft_code", "fast_code", "heavy_code", "general", "reasoning", "opencode")
        # Leave space for the desktop and Q4 KV cache; reject oversized
        # requests rather than assuming the advertised model context fits.
        large = model == "qwen3.5:9b-q4_K_M"
        estimate_gib = 6.5 if large else 4.0 if "4b-" in model else 2.5
        context = 16384 if large else 8192
        execution = {"parallel": 1, "context_tokens": context,
                     "large_context_tokens": context * 2, "max_context_tokens": context * 2,
                     "max_prompt_tokens": context * 2 - 4096}
        result = _deep_merge_dict(result, {
            "models": dict.fromkeys(roles, model),
            "scheduler": {"max_parallel": 1, "max_loaded_models": 1,
                          "model_vram_estimates_bytes": {model: int(estimate_gib * 1024**3)}},
            "model_execution": {name: execution for name in ("background", "fast", "smart", "generic", "opencode")},
            "ollama": {"num_parallel": 1},
            "ollama_subagents": {"profiles": {name: {"model": model} for name in
                ("qwen-explorer", "qwen-drafter", "qwen-critic")}},
        })
    if profile_name == "max":
        max_dedicated_vram_mb = 0
        for gpu in gpus:
            raw_vram_mb = gpu.get("vram_mb", 0)
            if isinstance(raw_vram_mb, bool) or gpu.get("integrated"):
                continue
            try:
                max_dedicated_vram_mb = max(max_dedicated_vram_mb, int(raw_vram_mb))
            except (TypeError, ValueError, OverflowError):
                continue
        if max_dedicated_vram_mb >= 32 * 1024:
            result = _deep_merge_dict(result, {
                "models": {"heavy_code": "qwen2.5-coder:32b-instruct-q4_K_M"}
            })
    if profile_name == "integrated":
        has_intel_gpu = any(
            str(gpu.get("vendor", "")).lower() == "intel"
            or "intel" in str(gpu.get("name", "")).lower()
            for gpu in gpus
        )
        if has_intel_gpu:
            result = _deep_merge_dict(result, {"ollama": {"allow_integrated_gpu": False, "enable_vulkan": False}})
        if ram_gb >= 24:
            # 32 GB shared-memory laptops support all four configured model tiers.
            result = _deep_merge_dict(result, {
                "model_execution": {
                    "fast": {"context_tokens": 32768, "max_context_tokens": 32768, "max_prompt_tokens": 24000},
                    "smart": {"context_tokens": 32768, "max_context_tokens": 32768, "max_prompt_tokens": 24000},
                    "generic": {"context_tokens": 32768, "max_context_tokens": 32768, "max_prompt_tokens": 24000},
                }
            })
        elif ram_gb >= 16:
            # 16 GB shared memory laptops scale comfortably to 16k context
            result = _deep_merge_dict(result, {
                "model_execution": {
                    "fast": {"context_tokens": 16384, "max_context_tokens": 24576, "max_prompt_tokens": 14000},
                    "smart": {"context_tokens": 16384, "max_context_tokens": 24576, "max_prompt_tokens": 14000},
                    "generic": {"context_tokens": 16384, "max_context_tokens": 24576, "max_prompt_tokens": 14000},
                }
            })
    intel_integrated = any(
        str(gpu.get("vendor", "")).lower() == "intel" and bool(gpu.get("integrated"))
        for gpu in gpus
    )
    has_npu = bool(detected.get("npus"))
    # Quantized model selection is pinned per role above. Hardware FP4 support
    # alone does not qualify a model/backend variant for automatic selection.
    if has_npu:
        # Keep embeddings on auto so a missing/unsupported NPU can fall through
        # to the next available GPU tier. Reranker follows the same route order.
        result = _deep_merge_dict(result, {
            "models": {
                "embedding": "BAAI/bge-small-en-v1.5",
                "embedding_backend": "openvino", "embedding_device": "NPU",
                "reranker_backend": "openvino", "reranker_device": "NPU",
                "reranker": "cross-encoder/ms-marco-MiniLM-L6-v2",
            },
            "features": {"reranker": True},
            "openvino": {"enabled": True},
        })
    elif profile_name in ("integrated", "cpu") and intel_integrated:
        # Let embeddings and reranker rank all present devices; keep OpenVINO
        # available for Intel GPU/NPU candidates.
        result = _deep_merge_dict(result, {
            "models": {
                "embedding": "BAAI/bge-small-en-v1.5",
                "embedding_backend": "auto", "embedding_device": "auto",
                "reranker_backend": "auto", "reranker_device": "auto",
                "reranker": "cross-encoder/ms-marco-MiniLM-L6-v2",
            },
            "features": {"reranker": True},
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
                if profile_name in {"cpu", "low", "balanced"} and value == result["models"].get("general"):
                    return value
                variant = fp4_routes.get(value)
                return variant if isinstance(variant, str) and variant else value
            return value

        result = apply_variant(result)
    return result


def native_text_profile(detected: dict[str, Any]) -> dict[str, Any]:
    """Native CUDA recommendations for a Windows host that selected Ollama too.

    High is measured on the reference RTX 5070 Ti; Medium and Max are
    conservative capacity projections, not measured performance promises.
    """
    if detected.get("platform") != "win32" or str(detected.get("arch", "")).lower() not in {"amd64", "x86_64"}:
        return {}
    profile = detected.get("profile")
    if profile not in {"medium", "high", "max"}:
        return {}
    vram = max((_safe_vram(gpu.get("vram_mb", 0)) for gpu in detected.get("gpus", [])
                if isinstance(gpu, dict) and gpu.get("vendor") == "nvidia" and not gpu.get("integrated")), default=0)
    ram = detected.get("ram", {}).get("total_gb", 0)
    if vram < 10 * 1024 or type(ram) not in (int, float) or ram < 12:
        return {}
    compact = vram < 12 * 1024 or ram < 16
    full = vram >= 15 * 1024 and ram >= 24 and profile in {"high", "max"}
    mini = "minicpm5:15b-a2.5b-iq3-m" if compact else "minicpm5:15b-a2.5b-q4-k-m"
    smart = "qwen3.8:27b-iq3-s" if full else "gemma4:12b-it-q4_K_M"
    mini_ctx = 131072 if full else 16384 if compact else 32768
    mini_file = "MiniCPM5-15B-A2.5B.i1-IQ3_M.gguf" if compact else "MiniCPM5-15B-A2.5B-Q4_K_M.gguf"
    def route(filename: str, alias: str, context: int) -> dict[str, Any]:
        return {"url": "http://127.0.0.1:12438", "served_model": alias, "model_filename": filename,
                "context_length": context, "gpu_layers": 99, "threads": 4, "threads_batch": 4,
                "parallel": 1, "flash_attention": "on", "cache_type_k": "q4_0", "cache_type_v": "q4_0",
                "batch_size": 128, "ubatch_size": 32, "load_mode": "dio", "no_host": True, "fit": "off"}
    routes = {mini: route(mini_file, "hub-minicpm5-15b", mini_ctx)}
    if full:
        routes[smart] = route("Qwen3.8-27B-UD-IQ3_S.gguf", "hub-qwen38-27b", 65536)
    text = dict.fromkeys(("background_code", "draft_code", "fast_code", "heavy_code", "general"), mini)
    text.update({"reasoning": smart, "opencode": smart})
    estimate = {mini: int((11 if full else 8 if compact else 10) * 1024**3), smart: int((12.5 if full else 8.5) * 1024**3)}
    ctx = 65536 if full else 16384
    model_execution = {name: {"parallel": 1, "context_tokens": ctx, "large_context_tokens": ctx,
                              "max_context_tokens": mini_ctx if full else ctx, "max_prompt_tokens": (mini_ctx if full else ctx) - 4096}
                       for name in ("background", "fast", "smart", "generic", "opencode")}
    return {"models": text,
            "llama_cpp": {"mode": "on", "backend": "cuda", "managed_with_ollama": True,
                          "managed_model_logicals": list(routes), "models": routes, "fallback_to_ollama": False,
                          "model_load_timeout_seconds": 600},
            "scheduler": {"max_parallel": 1, "max_loaded_models": 1, "model_vram_estimates_bytes": estimate},
            "ollama": {"num_parallel": 1}, "model_execution": model_execution,
            "token_saving": {"caveman_by_model": {"minicpm*": True, "hub-minicpm*": True, "qwen3.8*": False, "hub-qwen38*": False}},
            "ollama_subagents": {"profiles": {"qwen-explorer": {"model": mini}, "qwen-drafter": {"model": mini}, "qwen-critic": {"model": smart}}}}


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
