from local_ai_hub.physical_memory import _linux_installed_memory, _macos_installed_memory, _smbios_memory_device_bytes


def test_macos_sysctl_requires_exact_size(monkeypatch):
    import ctypes
    from types import SimpleNamespace
    from local_ai_hub import physical_memory

    class Sysctl:
        def __init__(self, reported_size):
            self.reported_size = reported_size

        def __call__(self, name, value, size, _new, _length):
            assert name == b"hw.memsize"
            value._obj.value = 32 * 1024**3
            size._obj.value = self.reported_size
            return 0

    monkeypatch.setattr(physical_memory.ctypes, "CDLL", lambda *_a, **_kw: SimpleNamespace(sysctlbyname=Sysctl(ctypes.sizeof(ctypes.c_uint64))))
    assert _macos_installed_memory() == 32 * 1024**3
    monkeypatch.setattr(physical_memory.ctypes, "CDLL", lambda *_a, **_kw: SimpleNamespace(sysctlbyname=Sysctl(4)))
    assert _macos_installed_memory() is None


def test_cli_and_api_local_discovery_use_firmware_sampler(tmp_path, monkeypatch):
    import json
    from types import SimpleNamespace
    from local_ai_hub import physical_memory, recipe_discovery_hardware
    from local_ai_hub.http_routes_post import build_recipe_discovery_response
    from tools.recipe_discovery import _read_input

    monkeypatch.setattr(physical_memory, "sys", SimpleNamespace(platform="darwin"))
    calls = []

    def detector(**kwargs):
        calls.append(kwargs.get("installed_ram_sampler"))
        return {"capabilities": {}}

    monkeypatch.setattr(recipe_discovery_hardware, "detect_recipe_discovery_hardware", detector)
    source = tmp_path / "request.json"
    payload = {"role": "fast_code", "candidates": []}
    source.write_text(json.dumps(payload), encoding="utf-8")
    _read_input(str(source))
    build_recipe_discovery_response(payload, config={})
    assert calls == [physical_memory.posix_installed_memory_bytes] * 2


def test_stock_local_plan_uses_posix_firmware_sampler(tmp_path, monkeypatch):
    import pytest
    from types import SimpleNamespace
    from local_ai_hub import recipe_discovery_hardware, recipe_stock_installation
    from local_ai_hub.physical_memory import posix_installed_memory_bytes

    monkeypatch.setattr(recipe_stock_installation, "sys", SimpleNamespace(platform="linux"))

    def detector(**kwargs):
        assert kwargs["installed_ram_sampler"] is posix_installed_memory_bytes
        raise RuntimeError("captured")

    monkeypatch.setattr(recipe_discovery_hardware, "detect_recipe_discovery_hardware", detector)
    with pytest.raises(RuntimeError, match="captured"):
        recipe_stock_installation.plan_local_qualified_stock_installation(
            tmp_path, "preprocessing", inventory_detector=lambda: {},
        )


def _device(size, *, length=0x20, extended=0):
    raw = bytearray(length)
    raw[0:2] = bytes((17, length))
    raw[0x0C:0x0E] = size.to_bytes(2, "little")
    if length > 0x12:
        raw[0x12] = 0x1A
    if length >= 0x20:
        raw[0x1C:0x20] = extended.to_bytes(4, "little")
    return bytes(raw)


def test_smbios_size_units_and_unknown_values():
    assert _smbios_memory_device_bytes(_device(16384)) == 16 * 1024**3
    assert _smbios_memory_device_bytes(_device(0x8002)) == 2048
    assert _smbios_memory_device_bytes(_device(0x7FFF, extended=65536)) == 64 * 1024**3
    assert _smbios_memory_device_bytes(_device(0)) == 0
    persistent = bytearray(_device(16384, length=0x40))
    persistent[0x34] = 1
    unknown_type = bytearray(_device(16384))
    unknown_type[0x12] = 2
    for raw in (_device(0xFFFF), _device(0x7FFF, length=0x15), _device(0x8000),
                b"\x11", bytes(persistent), bytes(unknown_type)):
        assert _smbios_memory_device_bytes(raw) is None


def test_linux_requires_every_firmware_memory_device(tmp_path):
    for name, raw in (("17-0", _device(16384)), ("17-1", _device(16384)), ("17-2", _device(0))):
        entry = tmp_path / name
        entry.mkdir()
        (entry / "raw").write_bytes(raw)
    assert _linux_installed_memory(tmp_path) == 32 * 1024**3
    (tmp_path / "17-2" / "raw").write_bytes(_device(0xFFFF))
    assert _linux_installed_memory(tmp_path) is None
    (tmp_path / "17-2" / "raw").unlink()
    assert _linux_installed_memory(tmp_path) is None
