from types import SimpleNamespace

from local_ai_hub.laya_runtime import discover_torch_devices, select_laya_device


def test_device_properties_supply_names_without_backend_name_accessor():
    cuda = SimpleNamespace(
        is_available=lambda: True,
        device_count=lambda: 1,
        get_device_properties=lambda index: SimpleNamespace(name="NVIDIA RTX", is_discrete=True),
    )
    xpu = SimpleNamespace(
        is_available=lambda: True,
        device_count=lambda: 1,
        get_device_properties=lambda index: SimpleNamespace(name="Intel integrated", is_integrated_gpu=True),
    )
    devices = discover_torch_devices(torch_module=SimpleNamespace(cuda=cuda, xpu=xpu, __version__="test"))
    assert {device.device_class for device in devices} == {"dgpu", "igpu", "cpu"}
    assert select_laya_device(devices).device == "cuda:0"
