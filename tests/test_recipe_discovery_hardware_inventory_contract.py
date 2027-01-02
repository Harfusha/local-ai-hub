from local_ai_hub.recipe_discovery_hardware import detect_recipe_discovery_hardware


def test_gpu_inventory_keeps_device_memory_separate_and_reports_unknowns():
    inventory = {
        "cpu": {"logical_cores": 8},
        "gpus": [
            {
                "vendor": "nvidia", "backend": "cuda", "device_id": "GPU-native-0",
                "integrated": False, "shared_memory": False,
                "vram_mb": 8192, "vram_free_mb": 6000, "serial": "private-0",
            },
            {
                "vendor": "intel", "backend": "oneapi", "uuid": "GPU-native-1",
                "integrated": True, "shared_memory": True,
                "vram_mb": 0, "shared_memory_mb": 2048,
                "unified_memory_mb": 4096, "unified_memory_available_mb": 3000,
            },
            {"vendor": "unknown", "name": "untrusted hint", "serial": "private-2"},
        ],
        "npus": [],
    }
    snapshot = detect_recipe_discovery_hardware(
        hardware_detector=lambda *_args, **_kwargs: inventory,
        memory_sampler=lambda: 16384,
        gpu_telemetry_sampler=lambda: {"available": False},
        cpu_isa_detector=lambda: {"avx2": True},
        installed_ram_sampler=lambda: None,
    )

    devices = snapshot["static_inventory"]["accelerators"]["gpus"]
    assert [row["inventory_index"] for row in devices] == [0, 1, 2]
    assert [row["native_device_id"] for row in devices] == ["GPU-native-0", "GPU-native-1", None]
    assert devices[2]["native_device_id_status"] == "unknown"
    assert "static_inventory.accelerators.gpus[2].native_device_id: UNKNOWN" in snapshot["unknowns"]
    assert devices[0]["dedicated_memory_mib"] == 8192
    assert devices[0]["dedicated_available_mib"] == 6000
    assert devices[0]["shared_memory_mib"] is None
    assert devices[1]["dedicated_memory_mib"] is None
    assert devices[1]["shared_memory_mib"] == 2048
    assert devices[1]["unified_memory_mib"] == 4096
    assert devices[1]["unified_available_mib"] == 3000
    assert "private-0" not in str(snapshot["static_inventory"])
    assert "untrusted hint" not in str(snapshot["static_inventory"])
    assert "static_inventory.accelerators.gpus[2].backend_identity: UNKNOWN" in snapshot["unknowns"]
    assert "static_inventory.accelerators.gpus[2].dedicated_memory: UNKNOWN" in snapshot["unknowns"]
    assert "static_inventory.accelerators.gpus[2].shared_memory: UNKNOWN" in snapshot["unknowns"]
    assert "static_inventory.accelerators.gpus[2].unified_available: UNKNOWN" in snapshot["unknowns"]
    assert "vram_mib" not in snapshot["available_resources"]

