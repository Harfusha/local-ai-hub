from local_ai_hub.recipe_discovery import build_recipe_discovery_plan


def test_discovery_plan_preserves_hardware_provenance_and_marks_runtime_unknown():
    hardware = {
        "capabilities": {"cpu.avx2": True, "gpu.npu": None},
        "static_capabilities": {
            "architecture": "x86_64",
            "cpu_isa_flags": ["avx2", "fma"],
            "installed_physical_ram_bytes": 32 * 1024**3,
        },
        "static_inventory": {"npu": {"status": "unknown"}, "gpu": {"integrated": True}},
        "available_resources": {"ram_mib": 24000, "vram_mib": 0},
        "sample_provenance": {"cpu_isa": {"available": True}, "gpu_telemetry": {"live_metrics": False}},
    }

    plan = build_recipe_discovery_plan(hardware=hardware, candidates=[], role="embedding")

    evidence = plan["hardware"]
    assert evidence["static_capability_evidence"] == hardware["static_capabilities"]
    assert evidence["static_inventory"] == hardware["static_inventory"]
    assert evidence["sample_provenance"] == hardware["sample_provenance"]
    assert evidence["runtime_evidence"] == {
        "status": "not_probed",
        "runtime_fingerprint": None,
        "qualification_claims_accepted": False,
    }
    assert evidence["hardware_identity_used"] is False
