import ctypes
from types import SimpleNamespace
from uuid import UUID

from local_ai_hub import cuda_device_properties as cuda
from local_ai_hub import hardware


class Function:
    def __init__(self, fn):
        self.fn = fn

    def __call__(self, *args):
        return self.fn(*args)


def driver(devices):
    def count(ptr):
        ctypes.cast(ptr, ctypes.POINTER(ctypes.c_int))[0] = len(devices)
        return 0

    def device(ptr, ordinal):
        ctypes.cast(ptr, ctypes.POINTER(ctypes.c_int))[0] = ordinal
        return 0

    def identity(ptr, ordinal):
        value = ctypes.cast(ptr, ctypes.POINTER(cuda._CudaUuid)).contents
        value.bytes[:] = UUID(devices[ordinal][0]).bytes
        return 0

    def attribute(ptr, attr, ordinal):
        assert attr == 18
        ctypes.cast(ptr, ctypes.POINTER(ctypes.c_int))[0] = devices[ordinal][1]
        return 0

    return SimpleNamespace(cuInit=Function(lambda _: 0), cuDeviceGetCount=Function(count),
        cuDeviceGet=Function(device), cuDeviceGetUuid_v2=Function(identity),
        cuDeviceGetAttribute=Function(attribute))


def test_uuid_bound_topology_does_not_depend_on_ordinal(monkeypatch):
    first = "11111111-1111-1111-1111-111111111111"
    second = "22222222-2222-2222-2222-222222222222"
    monkeypatch.setattr(cuda, "_cache", {})
    monkeypatch.setattr(cuda, "_load_driver", lambda: driver([(second, 1), (first, 0)]))
    assert cuda.cuda_integrated_by_uuid(["GPU-" + first, "GPU-" + second]) == {
        "GPU-" + first: False, "GPU-" + second: True}
    assert cuda.cuda_integrated_by_uuid(["GPU-33333333-3333-3333-3333-333333333333"]) == {}


def test_unavailable_or_ambiguous_driver_fails_closed(monkeypatch):
    identity = "11111111-1111-1111-1111-111111111111"
    assert cuda._query_integrated(None) == {}
    assert cuda._query_integrated(driver([(identity, 0), (identity, 1)])) == {}
    assert cuda._query_integrated(driver([(identity, 2)])) == {}
    monkeypatch.setattr(cuda, "_cache", {})
    def missing():
        raise OSError("driver unavailable")
    monkeypatch.setattr(cuda, "_load_driver", missing)
    assert cuda.cuda_integrated_by_uuid(["GPU-" + identity, "invalid"]) == {}


def test_nvidia_inventory_uses_uuid_not_display_order(monkeypatch):
    first = "GPU-11111111-1111-1111-1111-111111111111"
    second = "GPU-22222222-2222-2222-2222-222222222222"
    output = f"GPU A, 16384, 12000, 555.1, 12.0, {first}\nGPU B, 8192, 7000, 555.1, 8.6, {second}"
    monkeypatch.setattr(hardware.shutil, "which", lambda _: "nvidia-smi")
    monkeypatch.setattr(hardware, "_run", lambda _: SimpleNamespace(returncode=0, stdout=output))
    monkeypatch.setattr(cuda, "cuda_integrated_by_uuid", lambda ids: {second: True, first: False})
    rows = hardware._nvidia()
    assert [(r["integrated"], r["shared_memory"]) for r in rows] == [(False, False), (True, True)]
    monkeypatch.setattr(cuda, "cuda_integrated_by_uuid", lambda ids: {})
    assert all("integrated" not in row for row in hardware._nvidia())
