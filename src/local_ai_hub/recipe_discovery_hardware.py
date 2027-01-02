"""Bounded host-hardware snapshot for Recipe Discovery."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from copy import deepcopy
import math
from pathlib import Path
import re
import shutil
import sys
from typing import Any

_BACKENDS = frozenset({"cpu", "cuda", "rocm", "metal", "openvino"})
_SENSITIVE_KEYS = frozenset({"uuid", "serial", "serial_number", "serialnumber"})


def _clean(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _clean(v) for k, v in value.items()
                if str(k).strip().lower() not in _SENSITIVE_KEYS}
    if isinstance(value, (list, tuple)):
        return [_clean(item) for item in value]
    return deepcopy(value)


def _number(value: Any) -> int | float | None:
    return value if type(value) in (int, float) and math.isfinite(value) and value >= 0 else None


def _reported_device_count(value: Any) -> int | None:
    """Count reported device rows; missing or malformed inventory is unknown."""
    if not isinstance(value, list) or any(not isinstance(row, Mapping) for row in value):
        return None
    return len(value)


def _reported_backends(inventory: Mapping[str, Any]) -> list[str]:
    found: set[str] = set()
    for key in ("gpus", "npus", "openvino_devices"):
        devices = inventory.get(key)
        if not isinstance(devices, list):
            continue
        for device in devices:
            if isinstance(device, Mapping):
                backend = device.get("backend")
                if isinstance(backend, str) and backend.strip().lower() in _BACKENDS:
                    found.add(backend.strip().lower())
    return sorted(found)


def _reported_strings(value: Any) -> list[str] | None:
    if not isinstance(value, list) or len(value) > 64:
        return None
    if any(not isinstance(item, str) or not item.strip() for item in value):
        return None
    return sorted(set(item.strip().casefold() for item in value))


def _public_accelerator_rows(value: Any, kind: str) -> list[dict[str, Any]] | None:
    """Keep device facts without names or identifiers; unknown stays unknown."""
    if not isinstance(value, list) or len(value) > 64 or any(not isinstance(row, Mapping) for row in value):
        return None
    rows = []
    for index, row in enumerate(value):
        integrated = row.get("integrated") if type(row.get("integrated")) is bool else None
        shared = row.get("shared_memory") if type(row.get("shared_memory")) is bool else None
        memory_mib = row.get("vram_mb")
        if type(memory_mib) is not int or memory_mib < 0:
            memory_mib = None
        backend = row.get("backend")
        backend = backend.strip().casefold() if isinstance(backend, str) and backend.strip() else None
        vendor = row.get("vendor")
        vendor = vendor.strip().casefold() if isinstance(vendor, str) and vendor.strip() else None
        family = row.get("family")
        architecture = family.strip().casefold() if isinstance(family, str) and family.strip() else None
        reported_family = None
        family_kind = None
        if vendor == "amd" and backend == "rocm" and architecture is not None:
            if re.fullmatch(r"gfx[0-9a-f]{3,}", architecture):
                reported_family, family_kind = architecture, "amd_gfx"
        elif vendor == "apple" and backend == "metal" and architecture is not None:
            if re.fullmatch(r"apple-m(?:[1-9]|[1-9][0-9])", architecture):
                reported_family, family_kind = architecture, "apple_m"
        compute_cap = row.get("compute_cap")
        if type(compute_cap) not in (int, float) or not math.isfinite(compute_cap) or compute_cap <= 0:
            compute_cap = None
        native_device_id = next((
            row.get(key) for key in ("native_device_id", "device_id", "uuid", "pci_bus_id")
            if isinstance(row.get(key), str) and row[key].strip()
        ), None)
        shared_memory_mib = row.get("shared_memory_mib", row.get("shared_memory_mb"))
        if type(shared_memory_mib) is not int or shared_memory_mib < 0:
            shared_memory_mib = None
        unified_memory_mib = row.get("unified_memory_mib", row.get("unified_memory_mb"))
        if type(unified_memory_mib) is not int or unified_memory_mib < 0:
            unified_memory_mib = None
        dedicated_available_mib = row.get("vram_free_mib", row.get("vram_free_mb"))
        if type(dedicated_available_mib) is not int or dedicated_available_mib < 0 or shared is not False:
            dedicated_available_mib = None
        shared_available_mib = row.get("shared_memory_available_mib", row.get("shared_memory_available_mb"))
        if type(shared_available_mib) is not int or shared_available_mib < 0 or shared is not True:
            shared_available_mib = None
        unified_available_mib = row.get("unified_memory_available_mib", row.get("unified_memory_available_mb"))
        if type(unified_available_mib) is not int or unified_available_mib < 0:
            unified_available_mib = None
        rows.append({
            "inventory_index": index,
            "native_device_id": native_device_id,
            "native_device_id_status": "reported" if native_device_id is not None else "unknown",
            "kind": ("igpu" if integrated is True else "dgpu" if integrated is False else "gpu")
                    if kind == "gpu" else "npu",
            "vendor": vendor,
            "backend": backend,
            "backend_identity_status": "reported" if backend is not None else "unknown",
            "architecture": architecture,
            "family": reported_family,
            "family_kind": family_kind,
            "compute_capability": compute_cap,
            "integrated": integrated,
            "shared_memory": shared,
            "reported_memory_mib": memory_mib,
            "dedicated_memory_mib": memory_mib if shared is False else None,
            "shared_memory_mib": shared_memory_mib if shared is True else None,
            "unified_memory_mib": unified_memory_mib if shared is True else None,
            "dedicated_available_mib": dedicated_available_mib,
            "shared_available_mib": shared_available_mib,
            "unified_available_mib": unified_available_mib if shared is True else None,
            "dedicated_memory_status": "reported" if shared is False and memory_mib is not None
                                       else "not_applicable" if shared is True else "unknown",
            "shared_memory_status": "reported" if shared is True and shared_memory_mib is not None
                                    else "not_applicable" if shared is False else "unknown",
            "unified_memory_status": "reported" if shared is True and unified_memory_mib is not None
                                     else "not_applicable" if shared is False else "unknown",
            "dedicated_available_status": "reported" if dedicated_available_mib is not None
                                          else "not_applicable" if shared is True else "unknown",
            "shared_available_status": "reported" if shared is True and shared_available_mib is not None
                                       else "not_applicable" if shared is False else "unknown",
            "unified_available_status": "reported" if shared is True and unified_available_mib is not None
                                        else "not_applicable" if shared is False else "unknown",
            "memory_kind": "shared" if shared is True else "dedicated" if shared is False else "unknown",
            "runtime_available": row.get("runtime_available") if type(row.get("runtime_available")) is bool else None,
            "supported_operations": _reported_strings(row.get("supported_operations")),
            "supported_precisions": _reported_strings(row.get("supported_precisions")),
            "runtime_binding_verified": False,
        })
    return rows


def _linux_cpu_isa(text: str) -> dict[str, bool]:
    """Use ISA flags common to every CPU record, safe for heterogeneous hosts."""
    records: list[set[str]] = []
    for block in text.split("\n\n"):
        features: set[str] = set()
        is_processor_record = False
        for line in block.splitlines():
            key, separator, value = line.partition(":")
            if separator and key.strip().lower() in {"processor", "processor id"}:
                is_processor_record = True
            if separator and key.strip().lower() in {"flags", "features"}:
                features.update(value.lower().split())
        if is_processor_record and not features:
            return {}
        if features:
            records.append(features)
    if not records:
        return {}
    common = set.intersection(*records)
    aliases = {
        "avx": "avx", "avx2": "avx2", "avx512f": "avx512f",
        "amx_tile": "amx_tile", "amx_int8": "amx_int8", "amx_bf16": "amx_bf16",
        "asimd": "arm_neon", "neon": "arm_neon", "asimddp": "arm_dotprod",
        "sve": "arm_sve", "sve2": "arm_sve2",
    }
    return {capability: True for flag, capability in aliases.items() if flag in common}


def _windows_cpu_isa(processor_feature_present: Callable[[int], Any] | None = None) -> dict[str, bool] | None:
    query = processor_feature_present
    if query is None:
        try:
            import ctypes

            query = ctypes.windll.kernel32.IsProcessorFeaturePresent
            query.argtypes = [ctypes.c_uint32]
            query.restype = ctypes.c_int
        except (AttributeError, OSError, ValueError):
            return None
    ids = {
        19: "arm_neon", 39: "avx", 40: "avx2", 41: "avx512f",
        43: "arm_dotprod", 46: "arm_sve", 47: "arm_sve2",
    }
    try:
        return {capability: True for feature_id, capability in ids.items() if query(feature_id)}
    except (OSError, ValueError):
        return None


def _darwin_sysctl_bool(name: str) -> bool | None:
    """Read one explicit Boolean hw.optional sysctl value on macOS."""
    try:
        import ctypes

        native = ctypes.CDLL(None, use_errno=True).sysctlbyname
        native.argtypes = [
            ctypes.c_char_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t),
            ctypes.c_void_p, ctypes.c_size_t,
        ]
        native.restype = ctypes.c_int
        value = ctypes.c_uint32()
        size = ctypes.c_size_t(ctypes.sizeof(value))
        if (native(name.encode("ascii"), ctypes.byref(value), ctypes.byref(size), None, 0) != 0
                or size.value != ctypes.sizeof(value) or value.value not in (0, 1)):
            return None
        return value.value == 1
    except (AttributeError, OSError, TypeError, ValueError):
        return None


def _darwin_cpu_isa(
    sysctl_reader: Callable[[str], Any] | None = None,
) -> dict[str, bool] | None:
    """Report only ISA features explicitly confirmed by macOS sysctls."""
    query = sysctl_reader or _darwin_sysctl_bool
    try:
        arm64 = query("hw.optional.arm64")
        if arm64 is True:
            advsimd = query("hw.optional.AdvSIMD")
            if type(advsimd) is not bool:
                return None
            return {"arm_neon": advsimd}
        if arm64 is not False:
            return None

        features = {
            "avx": query("hw.optional.avx1_0"),
            "avx2": query("hw.optional.avx2_0"),
            "avx512f": query("hw.optional.avx512f"),
        }
        observed = {name: value for name, value in features.items() if type(value) is bool}
        return observed or None
    except (OSError, TypeError, ValueError):
        return None


def _detect_cpu_isa() -> dict[str, bool] | None:
    if sys.platform == "win32":
        return _windows_cpu_isa()
    if sys.platform.startswith("linux"):
        try:
            cpuinfo = Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        return _linux_cpu_isa(cpuinfo) or None
    if sys.platform == "darwin":
        return _darwin_cpu_isa()
    return None


def detect_recipe_discovery_hardware(
    *,
    hardware_detector: Callable[..., Any] | None = None,
    memory_sampler: Callable[[], Any] | None = None,
    gpu_telemetry_sampler: Callable[[], Any] | None = None,
    cpu_isa_detector: Callable[[], Any] | None = None,
    installed_ram_sampler: Callable[[], Any] | None = None,
    disk_path: str | Path | None = None,
    disk_sampler: Callable[[Path], Any] | None = None,
    disk_media_detector: Callable[[Path], Any] | None = None,
    probe_openvino: bool = False,
) -> dict[str, Any]:
    """Return planner capabilities/resources, inventory, provenance, unknowns.

    Only existing Hub providers are called. OpenVINO enumeration is opt-in.
    No model activation or benchmark execution occurs here.
    """
    if hardware_detector is None:
        from .hardware import detect_hardware
        hardware_detector = detect_hardware
    if memory_sampler is None:
        from .hardware import available_memory_mb
        memory_sampler = available_memory_mb
    if gpu_telemetry_sampler is None:
        from .gpu_monitor import get_gpu_telemetry
        gpu_telemetry_sampler = get_gpu_telemetry
    if cpu_isa_detector is None:
        cpu_isa_detector = _detect_cpu_isa
    if disk_sampler is None:
        disk_sampler = shutil.disk_usage
    if disk_media_detector is None:
        from .recipe_discovery_storage import recipe_storage_media
        disk_media_detector = recipe_storage_media

    unknowns = [
        "device.supported_operations: not established by hardware inventory",
        "device.supported_precisions: not established by hardware inventory",
    ]
    if type(probe_openvino) is not bool:
        raise ValueError("probe_openvino must be boolean")
    try:
        detected = hardware_detector("auto", include_openvino=probe_openvino)
    except Exception as exc:
        detected, detection_error = None, type(exc).__name__
    else:
        detection_error = None
    inventory = detected if isinstance(detected, Mapping) else {}

    try:
        isa_sample = cpu_isa_detector()
    except Exception as exc:
        isa_sample, isa_error = None, type(exc).__name__
    else:
        isa_error = None
    isa_status = {
        key: enabled if type(enabled) is bool else None
        for key, enabled in isa_sample.items()
        if isinstance(key, str) and key
    } if isinstance(isa_sample, Mapping) else {}
    isa_flags = sorted(key for key, enabled in isa_status.items() if enabled)
    inventory = dict(inventory)
    cpu_inventory = inventory.get("cpu")
    if isinstance(cpu_inventory, Mapping) and isa_sample is not None:
        cpu_inventory = dict(cpu_inventory)
        cpu_inventory["isa_flags"] = isa_flags
        cpu_inventory["isa_status"] = dict(isa_status)
        inventory["cpu"] = cpu_inventory

    backends = _reported_backends(inventory)
    os_name = inventory.get("os") if isinstance(inventory.get("os"), str) else None
    platform_name = inventory.get("platform") if isinstance(inventory.get("platform"), str) else None
    architecture = inventory.get("arch") if isinstance(inventory.get("arch"), str) else None
    cpu_entry = inventory.get("cpu") if isinstance(inventory.get("cpu"), Mapping) else {}
    logical_threads = cpu_entry.get("logical_cores")
    if type(logical_threads) is not int or logical_threads <= 0:
        logical_threads = None
    ram_entry = inventory.get("ram") if isinstance(inventory.get("ram"), Mapping) else {}
    physical_gib = _number(ram_entry.get("total_gb"))
    physical_mib = int(physical_gib * 1024) if physical_gib is not None else None
    static_capabilities = {
        "os": os_name,
        "platform": platform_name,
        "architecture": architecture,
        "logical_cpu_threads": logical_threads,
        "physical_memory_mib": physical_mib,
        "cpu_isa_flags": isa_flags,
        "cpu_isa_status": dict(isa_status),
        "reported_accelerator_backends": backends,
    }
    for key in ("os", "platform", "architecture", "logical_cpu_threads", "physical_memory_mib"):
        if static_capabilities[key] is None:
            unknowns.append(f"static_capabilities.{key}: unavailable from host inventory")
    # Omit names, serials, driver strings, and other host/device identifiers.
    if installed_ram_sampler is None and sys.platform == "win32":
        from .nomic_candidate_measurements import _installed_physical_ram_bytes

        installed_ram_sampler = _installed_physical_ram_bytes
    try:
        installed_ram = installed_ram_sampler() if installed_ram_sampler is not None else None
    except Exception:
        installed_ram = None
    static_capabilities["installed_physical_ram_bytes"] = (
        installed_ram if type(installed_ram) is int and installed_ram > 0 else None
    )
    public_inventory = {
        "os": os_name,
        "platform": platform_name,
        "architecture": architecture,
        "cpu": {
            "logical_threads": logical_threads,
            "isa_flags": isa_flags,
            "isa_status": dict(isa_status),
        },
        "physical_memory_mib": physical_mib,
        "gpu_count": _reported_device_count(inventory.get("gpus")),
        "npu_count": _reported_device_count(inventory.get("npus")),
        "accelerators": {
            "gpus": _public_accelerator_rows(inventory.get("gpus"), "gpu"),
            "npus": _public_accelerator_rows(inventory.get("npus"), "npu"),
        },
        "reported_accelerator_backends": backends,
    }
    for key in ("gpu_count", "npu_count"):
        if public_inventory[key] is None:
            unknowns.append(f"static_inventory.{key}: device inventory unavailable or malformed")
    gpu_rows = public_inventory["accelerators"]["gpus"]
    if gpu_rows is not None:
        for device in gpu_rows:
            prefix = f"static_inventory.accelerators.gpus[{device['inventory_index']}]"
            for field in ("native_device_id_status", "backend_identity_status", "dedicated_memory_status",
                          "shared_memory_status", "unified_memory_status", "dedicated_available_status",
                          "shared_available_status", "unified_available_status"):
                if device[field] == "unknown":
                    unknowns.append(f"{prefix}.{field.removesuffix('_status')}: UNKNOWN")
    capabilities = {
        "cpu": isinstance(inventory.get("cpu"), Mapping),
        # Explicit provider reports only; not proof runtime is installed or usable.
        "reported_accelerator_backends": backends,
        **{backend: True for backend in backends if backend != "openvino"},
        # Physical Intel NPU inventory is only a backend hint. Runtime
        # enumeration must explicitly confirm an OpenVINO device.
        **({"openvino": None} if "openvino" in backends else {}),
        **isa_status,
    }
    ov_kinds = set()
    for key in ("openvino_devices", "npus", "gpus"):
        devices = inventory.get(key)
        for device in devices if isinstance(devices, list) else ():
            if (not isinstance(device, Mapping) or device.get("backend") != "openvino"
                    or device.get("runtime_available") is not True):
                continue
            kind = device.get("kind")
            if kind not in ("gpu", "npu"):
                name = device.get("device")
                kind = name.split(".", 1)[0].lower() if isinstance(name, str) else None
            if kind in ("gpu", "npu"):
                ov_kinds.add(kind)
    if ov_kinds:
        capabilities["openvino"] = True
        for kind in sorted(ov_kinds):
            capabilities[f"openvino_{kind}"] = True
    gpu_rows = inventory.get("gpus")
    if isinstance(gpu_rows, list) and all(isinstance(row, Mapping) for row in gpu_rows):
        integrated_flags = [row.get("integrated") for row in gpu_rows if type(row.get("integrated")) is bool]
        if any(value is True for value in integrated_flags):
            capabilities["igpu"] = True
        if any(value is False for value in integrated_flags):
            capabilities["dgpu"] = True
        for row in gpu_rows:
            cap = row.get("compute_cap")
            if (row.get("vendor") == "nvidia" and row.get("backend") == "cuda"
                    and type(cap) in (int, float) and math.isfinite(cap) and cap > 0):
                major = int(cap)
                minor = round((cap - major) * 10)
                if abs(cap - (major + minor / 10)) < 1e-6 and 0 <= minor <= 9:
                    capabilities[f"sm_{major}{minor}"] = True
    npu_rows = inventory.get("npus")
    if isinstance(npu_rows, list) and npu_rows and all(isinstance(row, Mapping) for row in npu_rows):
        capabilities["npu_device_present"] = True
    if not capabilities["cpu"]:
        unknowns.append("cpu.present: provider did not return CPU inventory")
    if isa_sample is None:
        unknowns.append(
            "cpu.isa: detector unavailable" if isa_error is None
            else f"cpu.isa: detector failed ({isa_error})"
        )
    else:
        unknowns.append("cpu.isa: flags not reported by the OS probe remain unknown")

    resources: dict[str, int] = {}
    try:
        ram_mb = _number(memory_sampler())
    except Exception as exc:
        ram_mb, ram_error = None, type(exc).__name__
    else:
        ram_error = None
    if ram_mb is None:
        unknowns.append("available_resources.ram_mib: current sample unavailable")
    else:
        resources["ram_mib"] = int(ram_mb)

    disk_error = None
    disk_free_mib = None
    disk_path_valid = False
    if disk_path is not None:
        try:
            resolved_disk_path = Path(disk_path)
            raw_path = str(disk_path)
            if not resolved_disk_path.is_absolute() or raw_path.startswith(("\\\\", "//")):
                raise ValueError("disk path must be absolute and local")
            disk_path_valid = True
            disk_result = disk_sampler(resolved_disk_path)
            free_bytes = disk_result.get("free") if isinstance(disk_result, Mapping) else getattr(disk_result, "free", None)
            free_bytes = _number(free_bytes)
            if free_bytes is not None:
                disk_free_mib = int(free_bytes // (1024 * 1024))
                resources["disk_free_mib"] = disk_free_mib
            else:
                unknowns.append("available_resources.disk_free_mib: disk provider returned no valid free-byte sample")
        except Exception as exc:
            disk_error = type(exc).__name__
            unknowns.append(f"available_resources.disk_free_mib: sample unavailable ({disk_error})")

    try:
        sampled = gpu_telemetry_sampler()
    except Exception as exc:
        sampled, telemetry_error = None, type(exc).__name__
    else:
        telemetry_error = None
    telemetry = sampled if isinstance(sampled, Mapping) else {}
    live = telemetry.get("live_metrics") is True
    integrated = telemetry.get("integrated") is True
    shared = telemetry.get("shared_memory") is True
    free_mb = _number(telemetry.get("vram_available_mb"))
    if live and telemetry.get("telemetry_stale") is not True and not integrated and not shared and free_mb is not None:
        # Telemetry identifies one selected GPU. Never sum device readings.
        resources["vram_mib"] = int(free_mb)
    else:
        unknowns.append("available_resources.vram_mib: no valid live dedicated-memory sample for selected GPU")

    # A same-card ROCm total-minus-used estimate helps discovery without
    # satisfying the measured-free-memory requirement or runtime admission.
    rocm_unallocated = None
    estimate = telemetry.get("rocm_unallocated_vram_mib")
    total = telemetry.get("vram_total_mb")
    if (live and telemetry.get("available") is True and telemetry.get("telemetry_stale") is not True
            and all(telemetry.get(key) is None or telemetry.get(key) is False for key in ("integrated", "shared_memory"))
            and telemetry.get("vendor") == "amd" and telemetry.get("backend") == "rocm"
            and type(estimate) is int and type(total) in (int, float)
            and 0 <= estimate <= total < 2**44
            and isinstance(gpu_rows, list) and len(gpu_rows) == 1 and isinstance(gpu_rows[0], Mapping)):
        from .hardware import _device_name_key
        from .accelerators import _gpu_kind
        card = gpu_rows[0]
        name = telemetry.get("gpu_name")
        if (card.get("vendor") == "amd" and card.get("backend") == "rocm"
                and all(card.get(key) is None or card.get(key) is False for key in ("integrated", "shared_memory"))
                and isinstance(name, str) and isinstance(card.get("name"), str)
                and _gpu_kind("amd", name, []) == "discrete"
                and _device_name_key(name) == _device_name_key(card["name"])):
            rocm_unallocated = estimate

    media_scope = "requested_path" if disk_path is not None else "working_directory"
    media = {"media_type": None, "status": "unknown", "source": "unavailable"}
    try:
        media_path = Path(disk_path) if disk_path is not None else Path.cwd()
        if media_path.is_absolute() and not str(media_path).startswith(("\\\\", "//")):
            sample = disk_media_detector(media_path)
            if (isinstance(sample, Mapping) and sample.get("status") == "os_reported"
                    and sample.get("media_type") in ("rotational", "non_rotational")):
                media = dict(sample)
    except (OSError, TypeError, ValueError):
        pass
    public_inventory["storage"] = {**media, "scope": media_scope}
    if media["media_type"] is None:
        unknowns.append("static_inventory.storage.media_type: OS media hint unavailable")

    if detection_error:
        unknowns.append(f"static_inventory: detector failed ({detection_error})")
    if ram_error:
        unknowns.append(f"available_resources.ram_mib: sampler failed ({ram_error})")
    return {
        "capabilities": capabilities,
        "static_capabilities": static_capabilities,
        "available_resources": resources,
        "static_inventory": public_inventory,
        "sample_provenance": {
            "static_inventory": {
                "source": "local_ai_hub.hardware.detect_hardware",
                "may_be_cached": True,
                "sample_timestamp": None,
                "error": detection_error,
            },
            "ram": {
                "source": "local_ai_hub.hardware.available_memory_mb",
                "short_lived_cached_sample": True,
                "sample_age_seconds": None,
                "error": ram_error,
            },
            "disk": {
                "source": "shutil.disk_usage",
                "path_supplied": disk_path is not None,
                "path_accepted": disk_path_valid,
                "sample_age_seconds": None,
                "sampled_during_request": disk_free_mib is not None,
                "error": disk_error,
            },
            "openvino": {
                "probe_requested": probe_openvino,
                "enumerated_device_kinds": sorted(ov_kinds),
                "device_placement_verified": False,
            },
            "cpu_isa": {
                "source": "windows.IsProcessorFeaturePresent or linux./proc/cpuinfo",
                "available": isa_sample is not None,
                "reported_flags": isa_flags,
                "error": isa_error,
            },
            "gpu_telemetry": {
                "source": "local_ai_hub.gpu_monitor.get_gpu_telemetry",
                "available": telemetry.get("available"),
                "live_metrics": live,
                "integrated": integrated,
                "shared_memory": shared,
                "telemetry_stale": telemetry.get("telemetry_stale"),
                "timestamp": telemetry.get("timestamp"),
                "error": telemetry.get("telemetry_error") or telemetry_error,
                "reason": telemetry.get("reason"),
                "selected_gpu_only": True,
                **({"rocm_unallocated_vram_mib": rocm_unallocated} if rocm_unallocated is not None else {}),
            },
        },
        "unknowns": unknowns,
    }
