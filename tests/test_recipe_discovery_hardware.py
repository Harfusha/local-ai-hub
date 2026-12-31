from __future__ import annotations

from local_ai_hub.recipe_discovery_hardware import (
    _linux_cpu_isa,
    _windows_cpu_isa,
    detect_recipe_discovery_hardware,
)


def _providers(*, telemetry=None, detector=None, ram=8192, isa=None):
    calls = []

    def detect(profile, *, include_openvino=True):
        calls.append((profile, include_openvino))
        return detector if detector is not None else {
            "cpu": {"name": "Example CPU", "logical_cores": 8},
            "gpus": [
                {"vendor": "nvidia", "name": "GPU A", "backend": "cuda", "vram_mb": 8192,
                   "serial": "private"},
                {"vendor": "nvidia", "name": "GPU B", "backend": "cuda", "vram_mb": 16384},
                {"vendor": "mystery", "name": "Fast thing", "tops": 900},
            ],
            "npus": [{"vendor": "intel", "name": "NPU", "tops": 40}],
        }

    result = detect_recipe_discovery_hardware(
        hardware_detector=detect,
        memory_sampler=lambda: ram,
        gpu_telemetry_sampler=lambda: telemetry or {"available": False},
        cpu_isa_detector=lambda: isa,
    )
    return result, calls


def test_reports_explicit_backend_hints_without_inventing_operation_precision_or_isa():
    result, calls = _providers()

    assert calls == [("auto", False)]
    assert result["capabilities"] == {
        "cpu": True,
        "reported_accelerator_backends": ["cuda"],
        "cuda": True,
    }
    assert "cpu.isa: detector unavailable" in result["unknowns"]
    assert "device.supported_operations: not established by hardware inventory" in result["unknowns"]
    assert "device.supported_precisions: not established by hardware inventory" in result["unknowns"]
    assert "serial" not in result["static_inventory"]["gpus"][0]
    assert result["available_resources"] == {"ram_mib": 8192}


def test_uses_only_one_live_dedicated_gpu_reading_and_keeps_static_inventory_separate():
    result, _ = _providers(telemetry={
        "available": True,
        "live_metrics": True,
        "integrated": False,
        "shared_memory": False,
        "vram_available_mb": 1234,
        "timestamp": 123.0,
    })

    assert result["available_resources"] == {"ram_mib": 8192, "vram_mib": 1234}
    assert len(result["static_inventory"]["gpus"]) == 3
    assert result["sample_provenance"]["gpu_telemetry"]["selected_gpu_only"] is True
    assert result["sample_provenance"]["static_inventory"]["may_be_cached"] is True
    assert result["sample_provenance"]["ram"]["sample_age_seconds"] is None


def test_omits_shared_or_stale_gpu_memory_and_marks_unknown():
    for telemetry in (
        {"live_metrics": True, "integrated": True, "shared_memory": True,
         "vram_available_mb": 7000},
        {"live_metrics": True, "integrated": False, "shared_memory": False,
         "telemetry_stale": True, "vram_available_mb": 7000},
        {"live_metrics": False, "integrated": False, "shared_memory": False,
         "vram_available_mb": 7000},
    ):
        result, _ = _providers(telemetry=telemetry)
        assert "vram_mib" not in result["available_resources"]
        assert any("vram_mib" in item for item in result["unknowns"])


def test_missing_or_invalid_ram_does_not_invent_available_capacity():
    for ram in (None, float("inf"), float("nan"), -1):
        result, _ = _providers(ram=ram)
        assert "ram_mib" not in result["available_resources"]
        assert any("ram_mib" in item for item in result["unknowns"])


def test_linux_cpu_isa_uses_intersection_across_heterogeneous_cpu_records():
    cpuinfo = (
        "processor: 0\nflags: sse avx avx2 avx512f amx_tile amx_int8\n\n"
        "processor: 1\nflags: sse avx avx2 amx_tile amx_int8\n"
    )
    assert _linux_cpu_isa(cpuinfo) == {"avx": True, "avx2": True, "amx_tile": True, "amx_int8": True}

    arm_cpuinfo = "processor: 0\nFeatures: fp asimd asimddp sve sve2\n"
    assert _linux_cpu_isa(arm_cpuinfo) == {
        "arm_neon": True, "arm_dotprod": True, "arm_sve": True, "arm_sve2": True
    }


def test_detected_cpu_isa_flags_become_static_capabilities():
    result, _ = _providers(isa={"avx2": True, "amx_int8": False})
    assert result["capabilities"]["avx2"] is True
    assert result["capabilities"].get("amx_int8") is None
    assert result["static_inventory"]["cpu"]["isa_flags"] == ["avx2"]


def test_windows_cpu_isa_uses_documented_positive_feature_ids():
    result = _windows_cpu_isa(lambda feature_id: feature_id in {40, 41})
    assert result == {"avx2": True, "avx512f": True}


def test_provider_failure_returns_partial_snapshot_and_explicit_unknowns():
    calls = []

    def detector(*args, **kwargs):
        calls.append((args, kwargs))
        raise RuntimeError("no device probe")

    result = detect_recipe_discovery_hardware(
        hardware_detector=detector,
        memory_sampler=lambda: 8192,
        gpu_telemetry_sampler=lambda: {"available": False},
    )
    assert result["capabilities"]["cpu"] is False
    assert result["static_inventory"] == {}
    assert result["sample_provenance"]["static_inventory"]["error"] == "RuntimeError"
    assert calls == [(("auto",), {"include_openvino": False})]
