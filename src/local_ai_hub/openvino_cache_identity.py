"""Scope optional OpenVINO compile caches to the observed local runtime/device."""

import hashlib
import json
from pathlib import Path
import re
import sys
from typing import Any


def _property_text(value: Any) -> str:
    if type(value) not in (str, int):
        raise ValueError("openvino_cache_identity_unreported")
    text = str(value).strip()
    if not text or len(text) > 256 or any(ord(char) < 32 for char in text):
        raise ValueError("openvino_cache_identity_unreported")
    return text


def openvino_cache_identity(core: Any, runtime_version: str, device: str) -> dict:
    """Require a uniquely resolved device and its driver before using a cache."""
    if type(device) is not str or re.fullmatch(r"(?:GPU|NPU)(?:\.\d+)?", device.upper()) is None:
        raise ValueError("openvino_cache_device_invalid")
    requested = device.upper()
    available = core.available_devices
    if type(available) not in (list, tuple) or any(type(item) is not str for item in available):
        raise ValueError("openvino_cache_device_invalid")
    matches = [item for item in available if item == requested or
               ("." not in requested and item.startswith(requested + "."))]
    if len(matches) != 1:
        raise ValueError("openvino_cache_device_ambiguous")
    selector = matches[0]
    family = requested.split(".", 1)[0]
    driver = None
    for prop in (("NPU_DRIVER_VERSION",) if family == "NPU" else ("GPU_DRIVER_VERSION", "DRIVER_VERSION")):
        try:
            driver = _property_text(core.get_property(selector, prop))
            break
        except Exception:
            continue
    if driver is None:
        raise ValueError("openvino_cache_driver_unreported")
    identity = {
        "schema": "hub-openvino-cache-identity/1",
        "runtime_version": _property_text(runtime_version),
        "platform": sys.platform,
        "device": selector,
        "name": _property_text(core.get_property(selector, "FULL_DEVICE_NAME")),
        "architecture": _property_text(core.get_property(selector, "DEVICE_ARCHITECTURE")),
        "driver": driver,
    }
    if family == "NPU":
        identity["compiler"] = _property_text(core.get_property(selector, "NPU_COMPILER_VERSION"))
    return identity


def scoped_openvino_cache_dir(root: Path, device: str) -> Path | None:
    """Disable caching when local compatibility cannot be established."""
    try:
        import openvino as ov

        if not root.is_absolute() or root.is_symlink() or root.resolve() != root:
            return None
        version = ov.get_version() if callable(getattr(ov, "get_version", None)) else ov.__version__
        identity = openvino_cache_identity(ov.Core(), version, device)
        key = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        directory = root / key
        if directory.is_symlink() or directory.resolve() != directory:
            return None
        directory.mkdir(parents=True, exist_ok=True)
        return directory if not directory.is_symlink() and directory.resolve() == directory else None
    except Exception:
        # Cache is optional. Unknown identity must never reuse an unscoped cache.
        return None
