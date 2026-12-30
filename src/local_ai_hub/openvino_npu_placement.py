"""Exact physical placement proof for the OpenVINO 2026.5.1 NPU worker.

The publisher's compiled property returns "NPU.0" for a non-null device.
Do not equate that literal with an arbitrary physical NPU. On the qualified
Meteor Lake path the plugin emits the sole architecture ID "3720"; the
numeric zero selector then resolves to this single physical instance.
This helper records device-level identity and checks the raw compiled reply.
It does not confer model or quality qualification.
"""
from __future__ import annotations

from typing import Any

_EXACT_VERSION = "2026.5.1-23908-ab249a03430-releases/2026/5.1"
_SCHEMA = "openvino-2026.5.1-npu3720-placement/1"


def is_openvino51(version: Any) -> bool:
    return type(version) is str and (version == "2026.5.1" or version.startswith("2026.5.1-"))


def exact_openvino51(version: Any) -> bool:
    return type(version) is str and version == _EXACT_VERSION


def _device_name(name: Any) -> bool:
    return type(name) is str and bool(name.strip()) and len(name) <= 160 and all(ord(c) >= 32 for c in name)


def observe_openvino51_npu(core: Any, version: str) -> dict[str, Any]:
    """Read the exact same Core's one physical NPU before/after compilation."""
    if not exact_openvino51(version):
        raise RuntimeError("Unqualified OpenVINO NPU runtime version")
    available = core.available_devices
    if (type(available) not in (list, tuple) or not all(type(v) is str for v in available)
            or len(available) != len(set(available))):
        raise RuntimeError("Invalid OpenVINO device inventory")
    npus = [v for v in available if v == "NPU" or v.startswith("NPU.")]
    if npus not in (["NPU"], ["NPU.0"]):
        raise RuntimeError("OpenVINO NPU is not a unique physical device")
    ids = core.get_property("NPU", "AVAILABLE_DEVICES")
    if type(ids) not in (list, tuple) or list(ids) != ["3720"]:
        raise RuntimeError("OpenVINO physical NPU ID is not the unique 3720")
    architectures = [core.get_property(v, "DEVICE_ARCHITECTURE") for v in ("NPU", "NPU.0")]
    names = [core.get_property(v, "FULL_DEVICE_NAME") for v in ("NPU", "NPU.0")]
    if architectures != ["3720", "3720"] or not _device_name(names[0]) or names[1] != names[0]:
        raise RuntimeError("OpenVINO NPU aliases do not resolve to the same 3720")
    return {"schema": _SCHEMA, "runtime_version": version, "requested_device": "NPU",
            "device_selector": npus[0], "plugin_device_ids": ["3720"],
            "architecture": "3720", "device_name": names[0]}


def npu_placement_matches(version: Any, execution_devices: Any, physical: Any) -> bool:
    """Validate the owned worker's raw placement and separately recorded Core identity."""
    if not is_openvino51(version):
        return execution_devices == ["NPU"] and physical is None
    if (not exact_openvino51(version) or execution_devices != ["NPU.0"]
            or type(physical) is not dict or set(physical) != {"schema", "runtime_version", "requested_device",
                 "device_selector", "plugin_device_ids", "architecture", "device_name"}):
        return False
    return (physical["schema"] == _SCHEMA and physical["runtime_version"] == version
            and physical["requested_device"] == "NPU" and physical["device_selector"] in ("NPU", "NPU.0")
            and physical["plugin_device_ids"] == ["3720"] and physical["architecture"] == "3720"
            and _device_name(physical["device_name"]))
