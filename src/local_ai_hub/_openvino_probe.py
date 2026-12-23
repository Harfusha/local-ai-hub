"""One-shot OpenVINO inventory. Run as a script without importing Hub startup code."""

import json


def inventory() -> dict:
    import openvino as ov

    core = ov.Core()
    devices = [str(device) for device in core.available_devices]
    names = {}
    types = {}
    for device in devices:
        try:
            names[device] = str(core.get_property(device, "FULL_DEVICE_NAME"))
        except Exception:
            names[device] = device
        if device.upper().startswith("GPU"):
            try:
                types[device] = str(core.get_property(device, "DEVICE_TYPE"))
            except Exception:
                pass
    return {
        "installed": True,
        "available": bool(devices),
        "version": str(getattr(ov, "__version__", "")),
        "devices": devices,
        "device_names": names,
        "device_types": types,
    }


if __name__ == "__main__":
    try:
        result = inventory()
    except Exception as exc:
        result = {"installed": True, "available": False, "devices": [],
                  "error": f"{type(exc).__name__}: {exc}"}
    print(json.dumps(result, separators=(",", ":")))
