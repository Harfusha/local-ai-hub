import subprocess

import pytest

from local_ai_hub import hardware
from local_ai_hub.recipe_accelerator_inventory import (
    MAX_ACCELERATORS,
    match_portable_capability,
    normalize_accelerator_inventory,
)


TARGET = {
    "platform": "windows", "architecture": "x86_64", "backend": "cuda",
    "vendor": "nvidia", "family": "blackwell", "driver_min_major": 580,
}


def gpu(cap=12.0, driver="581.42"):
    return {"vendor": "nvidia", "backend": "cuda", "compute_cap": cap,
            "driver": driver, "name": "private name", "uuid": "private id"}


def host(*devices):
    return {"platform": "win32", "arch": "AMD64", "gpus": list(devices)}


def test_single_device_matches_hardware_only():
    result = match_portable_capability(TARGET, host(gpu()))
    assert result == {"status": "compatible", "reason": "cuda_hardware_matches",
                      "inventory_index": 0, "runtime_binding_verified": False}
    inventory = normalize_accelerator_inventory(host(gpu()))
    assert inventory["devices"] == [{"inventory_index": 0, "vendor": "nvidia",
                                     "backend": "cuda", "family": "blackwell", "driver_major": 581}]


def test_multiple_devices_require_explicit_snapshot_index():
    hardware = host(gpu(8.9), gpu(12.0))
    assert match_portable_capability(TARGET, hardware)["reason"] == "device_selection_required"
    assert match_portable_capability(TARGET, hardware, inventory_index=0)["status"] == "incompatible"
    chosen = match_portable_capability(TARGET, hardware, inventory_index=1)
    assert chosen["status"] == "compatible"
    assert chosen["inventory_index"] == 1
    assert chosen["runtime_binding_verified"] is False


@pytest.mark.parametrize("index", [-1, 2, True, "1", 1.0])
def test_invalid_selection_fails_closed(index):
    assert match_portable_capability(TARGET, host(gpu(), gpu()), inventory_index=index)["status"] == "unknown"


@pytest.mark.parametrize("cap,driver,status", [
    (10.0, "580.1", "compatible"), (12.0, "579.9", "incompatible"),
    (8.9, "581.0", "incompatible"), (13.0, "581.0", "unknown"),
    (None, "581", "unknown"), (float("nan"), "581", "unknown"),
    (True, "581", "unknown"), ("12.0", "581", "unknown"),
    (12.0, None, "unknown"), (12.0, "580garbage", "unknown"),
])
def test_capability_requires_evidence(cap, driver, status):
    assert match_portable_capability(TARGET, host(gpu(cap, driver)))["status"] == status


def test_unknown_rows_cannot_hide_implicit_ambiguity():
    hardware = host(gpu(), None)
    assert match_portable_capability(TARGET, hardware)["status"] == "unknown"
    assert match_portable_capability(TARGET, hardware, inventory_index=0)["status"] == "compatible"
    assert match_portable_capability(TARGET, hardware, inventory_index=1)["status"] == "unknown"


def test_inventory_is_never_silently_truncated():
    assert match_portable_capability(TARGET, host(*[gpu()] * (MAX_ACCELERATORS + 1)))["status"] == "unknown"
    assert match_portable_capability(TARGET, {"platform": "win32", "arch": "AMD64"})["status"] == "unknown"
    assert match_portable_capability(TARGET, host())["status"] == "incompatible"


def test_host_identity_and_cpu_target():
    cpu = {**TARGET, "backend": "cpu", "vendor": "cpu", "family": "x86_64", "driver_min_major": None}
    assert match_portable_capability(cpu, host())["status"] == "compatible"
    assert match_portable_capability(cpu, host(), inventory_index=0)["status"] == "unknown"
    assert match_portable_capability(TARGET, {**host(gpu()), "platform": "linux"})["status"] == "incompatible"
    assert match_portable_capability(TARGET, {**host(gpu()), "arch": None})["status"] == "unknown"


def test_non_cuda_device_does_not_count_as_cuda():
    hardware = host({"vendor": "intel", "backend": "openvino"}, gpu())
    assert match_portable_capability(TARGET, hardware)["inventory_index"] == 1
    assert match_portable_capability(TARGET, hardware, inventory_index=0)["status"] == "incompatible"


def test_unsupported_target_cannot_qualify():
    assert match_portable_capability({**TARGET, "driver_min_major": True}, host(gpu()))["status"] == "unknown"
    assert match_portable_capability({**TARGET, "family": "future"}, host(gpu()))["status"] == "unknown"


def test_openvino_requires_matching_integrated_physical_and_runtime_inventory():
    from local_ai_hub.selected_pack_installer import normalize_host_capability, portable_capability_for_profile

    profile = "gemma-notebook-arc-ov-4096"
    target = portable_capability_for_profile(profile)
    physical = {"vendor": "intel", "backend": "oneapi", "integrated": True, "name": "Intel Arc Graphics"}
    runtime = {"vendor": "intel", "backend": "openvino", "kind": "gpu", "runtime_available": True,
               "device": "GPU.0", "name": "Intel(R) Arc(TM) Graphics"}
    hardware = {**host(physical), "openvino_gpu_devices": [runtime]}
    match = match_portable_capability(target, hardware)
    assert match["status"] == "compatible"
    assert match["runtime_binding_verified"] is False
    assert normalize_host_capability(profile, hardware)["backend"] == "openvino"
    for changed in (
        {**hardware, "openvino_gpu_devices": []},
        {**hardware, "openvino_gpu_devices": [{**runtime, "name": "Intel Arc A770"}]},
        {**hardware, "gpus": [{**physical, "integrated": False}]},
        {**hardware, "gpus": [physical, None]},
        {**hardware, "openvino_gpu_devices": [runtime, runtime]},
    ):
        assert match_portable_capability(target, changed)["status"] != "compatible"


def test_rocm_matches_only_exact_snapshot_hardware_identity():
    target = {
        "platform": "windows", "architecture": "x86_64", "backend": "rocm",
        "vendor": "amd", "family": "gfx1100",
    }
    device = {"vendor": "amd", "backend": "rocm", "family": "gfx1100"}
    match = match_portable_capability(target, host(device))
    assert match == {
        "status": "compatible", "reason": "rocm_hardware_matches",
        "inventory_index": 0, "runtime_binding_verified": False,
    }
    assert normalize_accelerator_inventory(host(device))["devices"][0]["family"] == "gfx1100"
    assert match_portable_capability(target, host({**device, "family": "gfx900"}))["status"] == "incompatible"
    assert match_portable_capability(target, host({k: v for k, v in device.items() if k != "family"}))["status"] == "unknown"
    assert match_portable_capability(target, host({**device, "vendor": "unknown"}))["status"] == "incompatible"


def test_metal_requires_exact_snapshot_identity_and_index_for_multiple_devices():
    target = {
        "platform": "macos", "architecture": "aarch64", "backend": "metal",
        "vendor": "apple", "family": "apple-m3",
    }
    first = {"vendor": "apple", "backend": "metal", "family": "apple-m2"}
    second = {"vendor": "apple", "backend": "metal", "family": "apple-m3"}
    hardware = {"platform": "darwin", "arch": "arm64", "gpus": [first, second]}
    assert match_portable_capability(target, hardware)["reason"] == "device_selection_required"
    assert match_portable_capability(target, hardware, inventory_index=0)["status"] == "incompatible"
    chosen = match_portable_capability(target, hardware, inventory_index=1)
    assert chosen == {
        "status": "compatible", "reason": "metal_hardware_matches",
        "inventory_index": 1, "runtime_binding_verified": False,
    }
    assert match_portable_capability(target, {**hardware, "gpus": [None, second]})["status"] == "unknown"
    assert match_portable_capability(target, {**hardware, "gpus": [second], "arch": None})["status"] == "unknown"


def _mock_amd_tools(monkeypatch, rocm_json, agent_output):
    monkeypatch.setattr(
        hardware.shutil, "which",
        lambda name: {"rocm-smi": "rocm-smi", "rocm_agent_enumerator": "rocm_agent_enumerator"}.get(name),
    )

    def run(command, timeout=2.5):
        output = rocm_json if command[0] == "rocm-smi" else agent_output
        return subprocess.CompletedProcess(command, 0, output, "")

    monkeypatch.setattr(hardware, "_run", run)


def test_amd_static_family_detection_connects_to_portable_matcher(monkeypatch):
    _mock_amd_tools(
        monkeypatch,
        '{"card0": {"Card series": "Radeon RX 7900 XTX", "VRAM Total Memory (B)": "24 GB"}}',
        "gfx1100\ngfx000\n",
    )
    snapshot = {"platform": "linux", "arch": "x86_64", "gpus": hardware._amd()}
    target = {"platform": "linux", "architecture": "amd64", "backend": "rocm",
              "vendor": "amd", "family": "gfx1100"}

    assert snapshot["gpus"][0]["family"] == "gfx1100"
    assert match_portable_capability(target, snapshot)["status"] == "compatible"
    assert match_portable_capability(target, snapshot)["runtime_binding_verified"] is False


@pytest.mark.parametrize("agent_output", ["gfx1100\ngfx1101\n", "gfx1100\n", "malformed\n"])
def test_amd_family_stays_unknown_when_agent_mapping_is_ambiguous(monkeypatch, agent_output):
    _mock_amd_tools(
        monkeypatch,
        '{"card0": {"Card series": "Radeon RX 7900 XTX"}, '
        '"card1": {"Card series": "Radeon RX 7900 XT"}}',
        agent_output,
    )
    snapshot = {"platform": "linux", "arch": "x86_64", "gpus": hardware._amd()}
    target = {"platform": "linux", "architecture": "amd64", "backend": "rocm",
              "vendor": "amd", "family": "gfx1100"}

    assert all(device["family"] is None for device in snapshot["gpus"])
    assert match_portable_capability(target, snapshot)["status"] == "unknown"


def _mock_intel_tools(monkeypatch, response):
    import json

    monkeypatch.setattr(hardware.shutil, "which", lambda name: "xpu-smi" if name == "xpu-smi" else None)
    monkeypatch.setattr(
        hardware, "_run",
        lambda command, timeout=2.5: subprocess.CompletedProcess(command, 0, json.dumps(response), ""),
    )


def test_intel_unavailable_provider_stays_empty(monkeypatch):
    monkeypatch.setattr(hardware.shutil, "which", lambda name: None)
    assert hardware._intel() == []
    monkeypatch.setattr(hardware.shutil, "which", lambda name: "xpu-smi")
    for result in (None, subprocess.CompletedProcess([], 1, "failed", ""),
                   subprocess.CompletedProcess([], 0, "not json", "")):
        monkeypatch.setattr(hardware, "_run", lambda *args, **kwargs: result)
        assert hardware._intel() == []


def test_intel_discovery_accepts_both_reported_device_list_shapes(monkeypatch):
    devices = [
        {"device_name": "Intel Arc A770", "memory_physical_size_byte": 8 * 1024**3},
        {"name": "Intel Arc Graphics", "memory_physical_size_byte": str(512 * 1024**2)},
    ]
    expected = [
        {"vendor": "intel", "name": "Intel Arc A770", "vram_mb": 8192, "backend": "oneapi",
         "integrated": False, "shared_memory": False},
        {"vendor": "intel", "name": "Intel Arc Graphics", "vram_mb": 512, "backend": "oneapi",
         "integrated": True, "shared_memory": True},
    ]
    for response in ({"device_list": devices}, devices):
        _mock_intel_tools(monkeypatch, response)
        assert hardware._intel() == expected


def test_intel_discovery_ignores_non_device_json(monkeypatch):
    for response in (None, True, 123, "unavailable", {}, {"device_list": "N/A"}, [None, 42, {}]):
        _mock_intel_tools(monkeypatch, response)
        assert hardware._intel() == []


def test_intel_invalid_memory_stays_unknown_and_other_devices_survive(monkeypatch):
    prefix = {"vendor": "intel", "name": "Intel GPU", "backend": "oneapi"}
    valid = {"name": "Intel Arc A770", "memory_physical_size_byte": str(8 * 1024**3)}
    invalid = (None, True, -1, 1.5, "N/A", "nan", "", 2**64, str(2**64))
    for value in invalid:
        _mock_intel_tools(monkeypatch, {"device_list": [
            {"name": "Intel GPU", "memory_physical_size_byte": value}, valid,
        ]})
        first, second = hardware._intel()
        assert first == prefix
        assert second == {"vendor": "intel", "name": "Intel Arc A770", "backend": "oneapi",
                          "vram_mb": 8192, "integrated": False, "shared_memory": False}
    _mock_intel_tools(monkeypatch, {"device_list": [
        {"name": "Intel Arc Graphics"}, {"name": "Intel Arc A770", "memory_physical_size_byte": "N/A"},
        {"memory_physical_size_byte": "N/A"},
    ]})
    assert hardware._intel() == [
        {"vendor": "intel", "name": "Intel Arc Graphics", "backend": "oneapi",
         "integrated": True, "shared_memory": True},
        {"vendor": "intel", "name": "Intel Arc A770", "backend": "oneapi",
         "integrated": False, "shared_memory": False},
    ]


def test_optional_intel_probe_does_not_lose_cpu_or_amd_fallback(monkeypatch):
    amd = {"vendor": "amd", "name": "AMD Radeon 780M Graphics", "backend": "windows",
           "integrated": True, "shared_memory": True, "vram_mb": 512}
    monkeypatch.setattr(hardware, "_memory_bytes", lambda: (16 * 1024**3, 8 * 1024**3))
    monkeypatch.setattr(hardware, "_nvidia", lambda: [])
    monkeypatch.setattr(hardware, "_amd", lambda: [])
    monkeypatch.setattr(hardware, "_generic_windows", lambda: [dict(amd)])
    monkeypatch.setattr(hardware, "_windows_npus", lambda: [])
    monkeypatch.setattr(hardware, "_openvino_devices", lambda: [])
    monkeypatch.setattr(hardware, "sys_platform", lambda: "win32")
    monkeypatch.setattr(hardware.platform, "system", lambda: "Windows")
    monkeypatch.setattr(hardware.platform, "version", lambda: "fixture")
    monkeypatch.setattr(hardware.platform, "machine", lambda: "AMD64")
    monkeypatch.setattr(hardware.platform, "processor", lambda: "AMD fixture")
    monkeypatch.setattr(hardware.os, "cpu_count", lambda: 8)
    for response in ("unavailable", {"device_list": [{"memory_physical_size_byte": "N/A"}]}):
        _mock_intel_tools(monkeypatch, response)
        snapshot = hardware._detect_hardware_snapshot.__wrapped__("auto", False, 0)
        assert snapshot["cpu"] == {"name": "AMD fixture", "logical_cores": 8}
        assert snapshot["ram"] == {"total_gb": 16.0, "available_gb": 8.0}
        assert snapshot["gpus"] == [amd] and snapshot["npus"] == []
        assert snapshot["openvino_devices"] == []
        config = hardware.profile_overrides("auto", snapshot)
        assert config["models"]["embedding_device"] == "cpu"
        assert config["models"]["embedding_backend"] == "llama_cpp"
        assert config["preprocessing"]["model"] == "gemma4:e2b-it-qat-q4_0"
        assert config["background_gpu"]["enabled"] is False
        assert config["background_gpu"]["cpu_fallback_enabled"] is True
        assert config["ollama"]["enable_vulkan"] is False


def test_apple_soc_family_connects_to_metal_matcher(monkeypatch):
    monkeypatch.setattr(hardware, "sys_platform", lambda: "darwin")
    monkeypatch.setattr(hardware.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(
        hardware, "_run",
        lambda command, timeout=2.5: subprocess.CompletedProcess(command, 0, "Apple M3 Pro\n", ""),
    )
    snapshot = {"platform": "darwin", "arch": "arm64", "gpus": hardware._apple(16 * 1024**3)}
    target = {"platform": "macos", "architecture": "aarch64", "backend": "metal",
              "vendor": "apple", "family": "apple-m3"}

    assert snapshot["gpus"][0]["family"] == "apple-m3"
    assert match_portable_capability(target, snapshot)["status"] == "compatible"
    assert match_portable_capability(target, snapshot)["runtime_binding_verified"] is False


def test_apple_unknown_soc_identity_does_not_infer_family(monkeypatch):
    monkeypatch.setattr(hardware, "sys_platform", lambda: "darwin")
    monkeypatch.setattr(hardware.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(
        hardware, "_run",
        lambda command, timeout=2.5: subprocess.CompletedProcess(command, 0, "Apple Silicon\n", ""),
    )
    assert hardware._apple(16 * 1024**3)[0]["family"] is None
