"""Validate local-only hardware sampling options for discovery entry points."""

from pathlib import Path
from typing import Any


def local_sampling_options(request: dict[str, Any]) -> dict[str, Any]:
    probe = request.get("probe_openvino", False)
    if type(probe) is not bool or (probe and request.get("hardware") is not None):
        raise ValueError("probe_openvino requires a boolean and locally detected hardware")
    path = request.get("storage_path")
    if path is not None:
        if (request.get("hardware") is not None or type(path) is not str or not path.strip()
                or "\0" in path or path.startswith(("\\\\", "//")) or not Path(path).is_absolute()):
            raise ValueError("storage_path requires an absolute local path and locally detected hardware")
    return {**({"probe_openvino": True} if probe else {}),
            **({"disk_path": path} if path is not None else {})}
