from __future__ import annotations

import importlib
import importlib.util
import json
import os
import re
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

from .hardware import _device_name_key, _intel_gpu_kind


def _normalise_device(value: str) -> str:
    return str(value or "").strip().upper()


@lru_cache(maxsize=1)
def openvino_runtime() -> dict[str, Any]:
    """Return a dependency-light snapshot of OpenVINO accelerator availability.

    The hub treats OpenVINO as an optional accelerator. Import/driver failures are
    diagnostic state, never startup failures, so CPU/Ollama paths stay available.
    """
    if importlib.util.find_spec("openvino") is None:
        return {"installed": False, "available": False, "devices": [], "error": "openvino is not installed"}
    # Native device enumeration can crash the interpreter before Python can
    # handle an exception. Keep that failure outside the broker and MCP host.
    failure = {"installed": True, "available": False, "devices": []}
    if getattr(sys, "frozen", False) or not sys.executable:
        return {**failure, "error": "OpenVINO probe requires a Python interpreter"}
    try:
        result = subprocess.run(
            [sys.executable, str(Path(__file__).with_name("_openvino_probe.py"))],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode:
            return {**failure, "error": f"OpenVINO probe exited with code {result.returncode}"}
        snapshot = json.loads(result.stdout)
        if isinstance(snapshot, dict) and isinstance(snapshot.get("devices"), list):
            return snapshot
        return {**failure, "error": "Invalid OpenVINO probe response"}
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return {**failure, "error": f"OpenVINO probe failed: {type(exc).__name__}"}


def openvino_device_candidates(config: dict[str, Any], requested: str = "auto") -> list[str]:
    """Resolve actual OpenVINO devices in preference order.

    NPU is intentionally explicit because OpenVINO AUTO does not include NPU in
    its default priority list. Local AI Hub therefore probes NPU first when the
    user/profile asks for automatic Intel acceleration, then Intel GPU, then CPU.
    """
    cfg_raw = config.get("openvino") if isinstance(config, dict) else None
    cfg = cfg_raw if isinstance(cfg_raw, dict) else {}
    if cfg.get("enabled", True) is False:
        return []
    runtime = openvino_runtime()
    available = [str(item) for item in runtime.get("devices", [])]
    if not available:
        return []

    requested_norm = _normalise_device(requested)
    if requested_norm and requested_norm not in {"AUTO", "OPENVINO"}:
        exact = [device for device in available if _normalise_device(device) == requested_norm]
        if exact:
            return exact
        if "." in requested_norm:
            return []
        family_matches = [device for device in available if _normalise_device(device).split(".", 1)[0] == requested_norm]
        if family_matches:
            return family_matches
        return []

    raw_priority = cfg.get("device_priority", ["NPU", "GPU", "CPU"])
    priorities = [str(item).upper() for item in raw_priority] if isinstance(raw_priority, list) else ["NPU", "GPU", "CPU"]
    result: list[str] = []
    for family in priorities:
        for device in available:
            upper = _normalise_device(device)
            if (upper == family or upper.startswith(family + ".")) and device not in result:
                result.append(device)
    for device in available:
        if device not in result:
            result.append(device)
    gpu_slots = [index for index, device in enumerate(result) if _normalise_device(device).startswith("GPU")]
    gpu_devices = sorted((result[index] for index in gpu_slots),
                         key=lambda item: {"integrated": 0, "discrete": 1, "unknown": 2}[
                             _openvino_gpu_kind(runtime, item, [])])
    for index, device in zip(gpu_slots, gpu_devices):
        result[index] = device
    return result


def _torch_gpu_route() -> tuple[str, str] | None:
    """Return a usable Torch GPU route without making Torch a required dependency."""
    try:
        import torch

        if bool(torch.cuda.is_available()):
            # PyTorch exposes supported AMD ROCm devices through its CUDA API too.
            # Keep the logical device as `cuda`; the installed Torch build owns the
            # actual vendor runtime selection.
            return "sentence-transformers", "cuda"
    except Exception:
        pass
    return None


def _torch_gpu_route_for_hardware(gpus: list[Any]) -> tuple[str, str] | None:
    """Avoid importing Torch unless inventory found a CUDA/ROCm-capable vendor."""
    if not isinstance(gpus, list) or not any(
        isinstance(item, dict) and str(item.get("vendor", "")).lower() in {"nvidia", "amd"}
        for item in gpus
    ):
        return None
    return _torch_gpu_route()


def _onnx_providers() -> set[str]:
    try:
        ort = importlib.import_module("onnxruntime")

        return {str(item) for item in ort.get_available_providers()}
    except Exception:
        return set()


def _gpu_kind(vendor: str, name: str, gpus: list[Any]) -> str:
    """Classify a *specific* adapter, not any other GPU found on the host."""
    key = _device_name_key(name)
    matches = {
        "integrated" if item["integrated"] else "discrete"
        for item in gpus if isinstance(item, dict)
        and str(item.get("vendor", "")).casefold() == vendor
        and _device_name_key(item.get("name", "")) == key
        and isinstance(item.get("integrated"), bool)
    }
    if len(matches) == 1 and key:
        return matches.pop()
    if len(matches) > 1:
        return "unknown"
    if not key or re.fullmatch(r"gpu(?: \d+)?", key):
        return "unknown"
    # Recognize unambiguous product branding; a missing name/VRAM observation
    # must not turn a generic OpenVINO GPU.0 into an integrated adapter.
    if vendor == "intel":
        return _intel_gpu_kind(key)
    elif vendor == "amd":
        from .hardware import _is_integrated_gpu
        if _is_integrated_gpu(vendor, name):
            return "integrated"
        if re.search(r"\bradeon (?:rx|pro)\b", key):
            return "discrete"
    elif vendor == "nvidia" and any(part in key for part in ("geforce", "quadro", "rtx", "tesla")):
        return "discrete"
    return "unknown"


@lru_cache(maxsize=1)
def _dxgi_adapters() -> list[dict[str, Any]]:
    """Read physical DXGI adapter indices; ORT DML's device_id uses this order."""
    if os.name != "nt":
        return []
    import ctypes
    from uuid import UUID

    class AdapterDesc(ctypes.Structure):
        _fields_ = [
            ("description", ctypes.c_wchar * 128), ("vendor_id", ctypes.c_uint),
            ("device_id", ctypes.c_uint), ("subsys_id", ctypes.c_uint),
            ("revision", ctypes.c_uint), ("dedicated_video_memory", ctypes.c_size_t),
            ("dedicated_system_memory", ctypes.c_size_t), ("shared_system_memory", ctypes.c_size_t),
            ("luid", ctypes.c_uint * 2),
        ]

    def method(pointer: Any, index: int, result: Any, *args: Any) -> Any:
        table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        return getattr(ctypes, "WINFUNCTYPE")(result, ctypes.c_void_p, *args)(table[index])

    factory = ctypes.c_void_p()
    try:
        # IDXGIFactory::EnumAdapters, IDXGIAdapter::GetDesc. Preserve indices,
        # including gaps for unsupported/software adapters. Never map WMI order.
        iid = (ctypes.c_ubyte * 16).from_buffer_copy(UUID("7b7166ec-21c7-44ae-b21a-c9ae321ae369").bytes_le)
        create = getattr(ctypes, "WinDLL")("dxgi").CreateDXGIFactory
        create.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        create.restype = ctypes.c_long
        if create(ctypes.byref(iid), ctypes.byref(factory)) < 0 or not factory.value:
            return []
        enum_adapter = method(factory, 7, ctypes.c_long, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p))
        adapters: list[dict[str, Any]] = []
        vendors = {0x8086: "intel", 0x1002: "amd", 0x10DE: "nvidia", 0x5143: "qualcomm"}
        for index in range(32):
            adapter = ctypes.c_void_p()
            result = enum_adapter(factory, index, ctypes.byref(adapter))
            if result & 0xFFFFFFFF == 0x887A0002:  # DXGI_ERROR_NOT_FOUND
                return adapters
            if result < 0 or not adapter.value:
                return []
            try:
                desc = AdapterDesc()
                get_desc = method(adapter, 8, ctypes.c_long, ctypes.POINTER(AdapterDesc))
                if get_desc(adapter, ctypes.byref(desc)) < 0:
                    return []
                vendor = vendors.get(desc.vendor_id)
                if vendor and desc.description:
                    adapters.append({"device_id": index, "vendor": vendor, "name": desc.description})
            finally:
                method(adapter, 2, ctypes.c_ulong)(adapter)
        return []  # Truncated enumeration is not a complete physical mapping.
    except (OSError, ValueError, TypeError):
        return []
    finally:
        if factory.value:
            method(factory, 2, ctypes.c_ulong)(factory)


def _openvino_gpu_kind(runtime: dict[str, Any], device: str, gpus: list[Any]) -> str:
    types = runtime.get("device_types", {})
    kind = str(types.get(device, "")).lower().split(".")[-1] if isinstance(types, dict) else ""
    if kind in {"integrated", "discrete"}:
        return kind
    names = runtime.get("device_names", {})
    name = names.get(device, "") if isinstance(names, dict) else ""
    return _gpu_kind("intel", name, gpus)


def onnx_model_kwargs(device: str) -> dict[str, Any]:
    """Pass the selected physical adapter index as ORT options, not a provider name."""
    match = re.fullmatch(r"DmlExecutionProvider:(\d+)", str(device), re.IGNORECASE)
    if not match:
        return {"provider": str(device)}
    ort = importlib.import_module("onnxruntime")

    session_options = ort.SessionOptions()
    session_options.enable_mem_pattern = False
    session_options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    return {
        "provider": "DmlExecutionProvider",
        "provider_options": {"device_id": match[1]},
        "session_options": session_options,
        "use_io_binding": False,
    }


def verify_pinned_onnx_device(transformer: Any, device: str) -> None:
    """Reject silent CPU or wrong-index fallback from a physically pinned DML route."""
    match = re.fullmatch(r"DmlExecutionProvider:(\d+)", str(device), re.IGNORECASE)
    if not match:
        return
    session = getattr(transformer, "session", None)
    if session is None:
        session = getattr(transformer, "model", None)
    get_providers = getattr(session, "get_providers", None)
    if not callable(get_providers) or not get_providers() or get_providers()[0] != "DmlExecutionProvider":
        raise RuntimeError("Pinned DirectML adapter could not be activated")
    get_options = getattr(session, "get_provider_options", None)
    options = get_options() if callable(get_options) else {}
    selected = options.get("DmlExecutionProvider", {}).get("device_id")
    if selected is not None and str(selected) != match[1]:
        raise RuntimeError("DirectML activated a different physical adapter")


def automatic_embedding_candidates(config: dict[str, Any]) -> list[tuple[str, str]]:
    """NPU, proven integrated GPU, dedicated GPU, unknown provider, then caller CPU."""
    hardware = config.get("_hardware") if isinstance(config, dict) else None
    if not isinstance(hardware, dict) or not hardware:
        try:
            from .hardware import detect_hardware
            hardware = detect_hardware("auto")
        except Exception:
            hardware = {}
    npus = hardware.get("npus", [])
    gpus = hardware.get("gpus", [])
    if not isinstance(npus, list):
        npus = []
    if not isinstance(gpus, list):
        gpus = []
    openvino_devices = openvino_device_candidates(config, "auto")
    providers = _onnx_providers()
    routes: dict[str, list[tuple[str, str]]] = {
        "npu": [], "integrated": [], "discrete": [], "unknown": [],
    }

    for device in openvino_devices:
        if str(device).upper().startswith("NPU"):
            routes["npu"].append(("openvino", device))
    if ("VitisAIExecutionProvider" in providers
            and any(isinstance(item, dict) and str(item.get("vendor", "")).lower() == "amd" for item in npus)):
        routes["npu"].append(("onnx-vitisai", "VitisAIExecutionProvider"))

    torch_route = _torch_gpu_route_for_hardware(gpus)
    if torch_route is not None:
        try:
            import torch
            vendor = "amd" if bool(getattr(getattr(torch, "version", None), "hip", None)) else "nvidia"
            count = max(1, int(torch.cuda.device_count()))
            for index in range(count):
                try:
                    kind = _gpu_kind(vendor, torch.cuda.get_device_name(index), gpus)
                except Exception:
                    kind = "unknown"
                routes[kind].append(torch_route if index == 0 else ("sentence-transformers", f"cuda:{index}"))
        except Exception:
            routes["unknown"].append(torch_route)

    runtime = openvino_runtime()
    for device in openvino_devices:
        if str(device).upper().startswith("GPU"):
            kind = _openvino_gpu_kind(runtime, device, gpus)
            routes[kind].append(("openvino", device))

    if "DmlExecutionProvider" in providers and gpus:
        adapters = _dxgi_adapters()
        if adapters:
            for adapter in adapters:
                kind = _gpu_kind(adapter["vendor"], adapter["name"], gpus)
                routes[kind].append(("onnx-directml", f"DmlExecutionProvider:{adapter['device_id']}"))
        else:
            # Unknown default adapter: never label it integrated based on mere
            # existence of an iGPU, or let it preempt a positively identified one.
            routes["unknown"].append(("onnx-directml", "DmlExecutionProvider"))

    return list(dict.fromkeys(candidate for group in routes.values() for candidate in group))


def openvino_cache_dir(config: dict[str, Any]) -> Path | None:
    cfg = config.get("openvino") if isinstance(config, dict) else None
    if not isinstance(cfg, dict):
        return None
    raw = str(cfg.get("cache_dir", "") or "").strip()
    if not raw or "\0" in raw:
        return None
    try:
        path = Path(os.path.expandvars(os.path.expanduser(raw)))
        path.mkdir(parents=True, exist_ok=True)
        return path
    except (ValueError, OSError):
        return None


def onnx_reranker_candidates(config: dict[str, Any], backend: str, device: str) -> list[tuple[str, str]]:
    onnx_providers = {
        "cpu": "CPUExecutionProvider",
        "cpuexecutionprovider": "CPUExecutionProvider",
        "directml": "DmlExecutionProvider",
        "dml": "DmlExecutionProvider",
        "dmlexecutionprovider": "DmlExecutionProvider",
        "vitisai": "VitisAIExecutionProvider",
        "vitisaiexecutionprovider": "VitisAIExecutionProvider",
        "cuda": "CUDAExecutionProvider",
        "cudaexecutionprovider": "CUDAExecutionProvider",
        "rocm": "ROCMExecutionProvider",
        "rocmexecutionprovider": "ROCMExecutionProvider",
        "openvino": "OpenVINOExecutionProvider",
        "openvinoexecutionprovider": "OpenVINOExecutionProvider",
    }
    requested = str(device).strip()
    pinned_directml = bool(re.fullmatch(r"DmlExecutionProvider:\d+", requested, re.IGNORECASE))
    requested_provider = "DmlExecutionProvider" if pinned_directml else onnx_providers.get(requested.casefold())
    if backend == "onnx":
        if requested.casefold() == "auto":
            candidates = [
                (backend, provider)
                for backend, provider in automatic_embedding_candidates(config)
                if backend.startswith("onnx-")
            ]
            candidates.append(("onnx-cpu", "CPUExecutionProvider"))
            return list(dict.fromkeys(candidates))
        if requested_provider is None:
            return []
        route = requested_provider.removesuffix("ExecutionProvider").casefold()
        if route == "dml":
            route = "directml"
        return [(f"onnx-{route}", requested if pinned_directml else requested_provider)]

    backend_provider = onnx_providers.get(backend.removeprefix("onnx-").casefold())
    if backend_provider is None:
        return []
    if requested.casefold() not in {"auto", ""} and requested_provider != backend_provider:
        return []
    return [(backend, requested if pinned_directml else backend_provider)]


def _configured_candidates(
    config: dict[str, Any], backend: str, device: str, *, cpu_backend: str,
) -> list[tuple[str, str]]:
    if cpu_backend == "torch" and (backend == "onnx" or backend.startswith("onnx-")):
        return onnx_reranker_candidates(config, backend, device)
    requested = str(device or "cpu").strip() or "cpu"
    if backend == "auto":
        if requested.lower() == "auto":
            candidates = [
                (cpu_backend if route == "sentence-transformers" and cpu_backend == "torch" else route, target)
                for route, target in automatic_embedding_candidates(config)
            ]
            return [*candidates, (cpu_backend, "cpu")]
        if requested.lower().startswith("cpu"):
            return [(cpu_backend, "cpu")]
        if requested.upper().startswith(("NPU", "GPU")):
            selected = [("openvino", item) for item in openvino_device_candidates(config, requested)]
            if requested.upper().startswith("NPU") and not selected:
                selected = [
                    ("onnx-vitisai", "VitisAIExecutionProvider")
                    for route, _target in automatic_embedding_candidates(config)
                    if route == "onnx-vitisai"
                ]
            return selected
        if requested.lower() in {"directml", "dml", "dmlexecutionprovider"}:
            return [("onnx-directml", "DmlExecutionProvider")]
        if re.fullmatch(r"DmlExecutionProvider:\d+", requested, re.IGNORECASE):
            return [("onnx-directml", requested)]
        if requested.lower() in {"vitisai", "vitisai-executionprovider"}:
            return [("onnx-vitisai", "VitisAIExecutionProvider")]
        return [(cpu_backend, requested)]
    if backend == "openvino":
        candidates = [("openvino", item) for item in openvino_device_candidates(config, requested)]
        openvino_cfg = config.get("openvino") if isinstance(config, dict) else None
        if isinstance(openvino_cfg, dict) and openvino_cfg.get("cpu_fallback") is True:
            candidates.append((cpu_backend, "cpu"))
        return candidates

    route = "torch" if cpu_backend == "torch" and backend == "sentence-transformers" else backend
    candidates = [(route, requested)]
    if cpu_backend == "torch" and route == "torch" and requested.lower().startswith("cuda"):
        candidates.append(("torch", "cpu"))
    return candidates


def accelerator_status(config: dict[str, Any]) -> dict[str, Any]:
    runtime = openvino_runtime()
    # Status is queried frequently. Reuse the hardware snapshot established
    # during configuration instead of spawning hardware probes on every read.
    hardware = config.get("_hardware") if isinstance(config, dict) else None
    if not isinstance(hardware, dict) or not hardware:
        try:
            from .hardware import detect_hardware

            hardware = detect_hardware("auto")
        except Exception:
            hardware = {}
    gpus = hardware.get("gpus", []) if isinstance(hardware, dict) else []
    models_raw = config.get("models") if isinstance(config, dict) else None
    models = models_raw if isinstance(models_raw, dict) else {}
    embedding_backend = str(models.get("embedding_backend", "auto") or "auto").strip().lower()
    embedding_device = str(models.get("embedding_device", "cpu") or "cpu").strip()
    reranker_backend = str(models.get("reranker_backend", "torch") or "torch").strip().lower()
    reranker_device = str(models.get("reranker_device", "cpu") or "cpu").strip()
    return {
        "openvino": runtime,
        "embedding": {
            "backend": embedding_backend,
            "requested_device": embedding_device,
            "candidates": _configured_candidates(
                config, embedding_backend, embedding_device, cpu_backend="sentence-transformers",
            ),
            "onnx_providers": sorted(_onnx_providers()),
            "torch_gpu_available": _torch_gpu_route_for_hardware(gpus) is not None,
        },
        "reranker": {
            "backend": reranker_backend,
            "requested_device": reranker_device,
            "candidates": _configured_candidates(
                config, reranker_backend, reranker_device, cpu_backend="torch",
            ),
        },
    }
