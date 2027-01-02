from __future__ import annotations

import sys

from local_ai_hub import recipe_discovery_hardware
from local_ai_hub.recipe_discovery_hardware import (
    _darwin_cpu_isa,
    _detect_cpu_isa,
    _linux_cpu_isa,
    _windows_cpu_isa,
    detect_recipe_discovery_hardware,
)


def _providers(*, telemetry=None, detector=None, ram=8192, isa=None, disk_path=None, disk_sampler=None):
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
        installed_ram_sampler=lambda: None,
        disk_path=disk_path,
        disk_sampler=disk_sampler,
    )
    return result, calls


def test_installed_memory_is_distinct_from_current_available_memory():
    providers = dict(hardware_detector=lambda *a, **k: {"os": "windows", "arch": "AMD64"},
                     memory_sampler=lambda: 1024, gpu_telemetry_sampler=lambda: {},
                     cpu_isa_detector=lambda: {"avx2": True})
    result = detect_recipe_discovery_hardware(**providers, installed_ram_sampler=lambda: 32 * 1024 ** 3)
    assert result["static_capabilities"]["installed_physical_ram_bytes"] == 32 * 1024 ** 3
    assert result["available_resources"]["ram_mib"] == 1024
    failed = detect_recipe_discovery_hardware(**providers, installed_ram_sampler=lambda: True)
    assert failed["static_capabilities"]["installed_physical_ram_bytes"] is None


def test_reports_explicit_backend_hints_without_inventing_operation_precision_or_isa():
    result, calls = _providers()

    assert calls == [("auto", False)]
    assert result["capabilities"] == {
        "cpu": True,
        "reported_accelerator_backends": ["cuda"],
        "cuda": True,
        "npu_device_present": True,
    }
    assert "cpu.isa: detector unavailable" in result["unknowns"]
    assert "device.supported_operations: not established by hardware inventory" in result["unknowns"]
    assert "device.supported_precisions: not established by hardware inventory" in result["unknowns"]
    assert "gpus" not in result["static_inventory"]
    assert "Example CPU" not in str(result["static_inventory"])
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
    assert result["static_inventory"]["gpu_count"] == 3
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


def test_rocm_single_discrete_estimate_keeps_measured_free_memory_unknown():
    import json
    from unittest.mock import patch
    from local_ai_hub import gpu_monitor

    card = {"Card series": "AMD Radeon RX 7600", "VRAM Total Memory (B)": str(8192 * 1024**2)}
    for used, expected in ((0, 8192), (2816 * 1024**2, 5376), (8192 * 1024**2, 0)):
        raw = {"card0": {**card, "VRAM Total Used Memory (B)": str(used)}}
        with patch.object(gpu_monitor.shutil, "which", return_value="rocm-smi"), \
                patch.object(gpu_monitor.subprocess, "run", return_value=gpu_monitor.subprocess.CompletedProcess(
                    [], 0, json.dumps(raw), "")) as run:
            sample = gpu_monitor._rocm_live()
        assert sample.get("rocm_unallocated_vram_mib") == expected
        assert "--showproductname" in run.call_args.args[0]
        assert sample.get("vram_available_mb") is None


def test_rocm_unallocated_estimate_omits_ambiguous_or_invalid_cards():
    import json
    from unittest.mock import patch
    from local_ai_hub import gpu_monitor

    card = {"Card series": "AMD Radeon RX 7600", "VRAM Total Memory (B)": str(8192 * 1024**2),
            "VRAM Total Used Memory (B)": str(1024**2)}
    cases = [{"card0": {**card, "Card series": name}} for name in
             ("AMD Radeon 780M Graphics", "AMD Radeon Graphics", "AMD GPU", "")]
    cases += [{"card0": {**card, "VRAM Total Used Memory (B)": used}} for used in
              (None, True, -1, "nan", "inf", "1.5", "1e6", 8192 * 1024**2 + 1)]
    cases += [{"card0": {**card, "VRAM Total Memory (B)": total}} for total in (0, None, 2**64)]
    cases += [{"card0": card, "card1": card}, {"system": card},
              {"card0": {key: value for key, value in card.items() if key != "VRAM Total Used Memory (B)"}}]
    for raw in cases:
        with patch.object(gpu_monitor.shutil, "which", return_value="rocm-smi"), \
                patch.object(gpu_monitor.subprocess, "run", return_value=gpu_monitor.subprocess.CompletedProcess(
                    [], 0, json.dumps(raw), "")):
            sample = gpu_monitor._rocm_live()
        assert sample.get("rocm_unallocated_vram_mib") is None
        assert sample.get("vram_available_mb") is None


def test_rocm_discovery_exposes_only_same_card_unallocated_advisory():
    card = {"vendor": "amd", "backend": "rocm", "name": "AMD Radeon RX 7600"}
    sample = {"vendor": "amd", "backend": "rocm", "gpu_name": card["name"],
              "available": True, "live_metrics": True, "vram_total_mb": 8192,
              "rocm_unallocated_vram_mib": 5376}
    cases = [
        ([card], {}, 5376),
        ([card], {"rocm_unallocated_vram_mib": 0}, 0),
        ([card], {"telemetry_stale": True}, None),
        ([card], {"live_metrics": False}, None),
        ([card], {"available": False}, None),
        ([card], {"vendor": "nvidia"}, None),
        ([card], {"backend": "windows"}, None),
        ([card], {"integrated": True}, None),
        ([card], {"shared_memory": True}, None),
        ([card], {"shared_memory": 0}, None),
        ([card], {"integrated": "false"}, None),
        ([card], {"gpu_name": "AMD Radeon RX 7700"}, None),
        ([card], {"rocm_unallocated_vram_mib": -1}, None),
        ([card], {"rocm_unallocated_vram_mib": True}, None),
        ([card], {"rocm_unallocated_vram_mib": 8193}, None),
        ([card], {"vram_total_mb": None}, None),
        ([card], {"vram_total_mb": float("inf")}, None),
        ([card], {"vram_total_mb": 10**400}, None),
        ([card, card], {}, None),
        ([], {}, None),
        ([{**card, "integrated": True}], {}, None),
        ([{**card, "shared_memory": True}], {}, None),
        ([{**card, "backend": "windows"}], {}, None),
        ([{**card, "integrated": 0}], {}, None),
        ([{**card, "name": "AMD Radeon 780M Graphics"}], {"gpu_name": "AMD Radeon 780M Graphics"}, None),
        ([{**card, "name": "AMD GPU"}], {"gpu_name": "AMD GPU"}, None),
    ]
    for cards, changes, expected in cases:
        result = detect_recipe_discovery_hardware(
            hardware_detector=lambda *a, **k: {"cpu": {"logical_cores": 8}, "gpus": cards, "npus": []},
            memory_sampler=lambda: 8192, gpu_telemetry_sampler=lambda: {**sample, **changes},
            cpu_isa_detector=lambda: {}, installed_ram_sampler=lambda: None,
            disk_media_detector=lambda path: {},
        )
        assert result["available_resources"] == {"ram_mib": 8192}
        assert result["capabilities"]["cpu"] is True
        assert any("vram_mib" in item for item in result["unknowns"])
        provenance = result["sample_provenance"]["gpu_telemetry"]
        assert provenance.get("rocm_unallocated_vram_mib") == expected
        assert "AMD Radeon" not in str(provenance)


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


def test_detected_cpu_isa_preserves_explicit_boolean_statuses():
    result, _ = _providers(isa={"avx2": True, "amx_int8": False})
    assert result["capabilities"]["avx2"] is True
    assert result["capabilities"]["amx_int8"] is False
    assert result["static_capabilities"]["cpu_isa_flags"] == ["avx2"]
    assert result["static_capabilities"]["cpu_isa_status"] == {
        "avx2": True,
        "amx_int8": False,
    }
    assert result["static_inventory"]["cpu"]["isa_flags"] == ["avx2"]
    assert result["static_inventory"]["cpu"]["isa_status"] == {
        "avx2": True,
        "amx_int8": False,
    }


def test_unknown_cpu_isa_keys_are_preserved_as_unknown():
    result, _ = _providers(isa={"avx2": None, "avx": 0, "avx512f": []})
    for key in ("avx2", "avx", "avx512f"):
        assert result["capabilities"][key] is None
    assert result["static_capabilities"]["cpu_isa_flags"] == []
    assert result["static_capabilities"]["cpu_isa_status"] == {
        "avx2": None, "avx": None, "avx512f": None,
    }
    assert result["static_inventory"]["cpu"]["isa_status"] == {
        "avx2": None, "avx": None, "avx512f": None,
    }


def test_accelerator_snapshot_preserves_reported_architecture_and_memory_kind():
    detector = {
        "cpu": {"logical_cores": 8},
        "gpus": [
            {"vendor": "nvidia", "backend": "cuda", "compute_cap": 12.0,
             "integrated": False, "shared_memory": False, "vram_mb": 16384, "name": "private"},
            {"vendor": "intel", "backend": "oneapi", "integrated": True,
             "shared_memory": True, "name": "private"},
        ],
        "npus": [{"vendor": "intel", "backend": "openvino", "kind": "npu",
                   "runtime_available": True, "name": "private"}],
    }
    result, _ = _providers(detector=detector, isa={"avx2": True})

    assert result["capabilities"]["sm_120"] is True
    assert result["capabilities"]["dgpu"] is True
    assert result["capabilities"]["igpu"] is True
    assert result["capabilities"]["npu_device_present"] is True
    assert result["static_inventory"]["accelerators"]["gpus"] == [
        {"inventory_index": 0, "kind": "dgpu", "vendor": "nvidia", "backend": "cuda",
         "architecture": None, "family": None, "family_kind": None,
         "compute_capability": 12.0, "integrated": False,
         "shared_memory": False, "reported_memory_mib": 16384, "memory_kind": "dedicated",
         "runtime_available": None, "supported_operations": None,
         "supported_precisions": None, "runtime_binding_verified": False},
        {"inventory_index": 1, "kind": "igpu", "vendor": "intel", "backend": "oneapi",
         "architecture": None, "family": None, "family_kind": None,
         "compute_capability": None, "integrated": True,
         "shared_memory": True, "reported_memory_mib": None, "memory_kind": "shared",
         "runtime_available": None, "supported_operations": None,
         "supported_precisions": None, "runtime_binding_verified": False},
    ]
    assert result["static_inventory"]["accelerators"]["npus"][0]["kind"] == "npu"
    assert "name" not in result["static_inventory"]["accelerators"]["gpus"][0]


def test_empty_or_unknown_inventory_does_not_prove_accelerator_absence():
    result, _ = _providers(detector={"gpus": [], "npus": []})

    assert "igpu" not in result["capabilities"]
    assert "dgpu" not in result["capabilities"]
    assert "npu_device_present" not in result["capabilities"]


def test_recipe_predicate_distinguishes_reported_cuda_architecture_from_unknown():
    from local_ai_hub.recipe_discovery import build_recipe_discovery_plan

    candidate = {
        "id": "blackwell", "model_id": "approved/model",
        "backend_id": "llama_cpp:rev:cuda", "roles": ["embedding"],
        "qualification_status": "candidate", "requires": ["sm_120"], "recipe": {},
    }
    detected, _ = _providers(detector={
        "cpu": {"logical_cores": 8},
        "gpus": [{"vendor": "nvidia", "backend": "cuda", "compute_cap": 12.0}],
        "npus": [],
    })
    observed = build_recipe_discovery_plan(hardware=detected, candidates=[candidate], role="embedding")
    unknown_hw, _ = _providers(detector={
        "cpu": {"logical_cores": 8},
        "gpus": [{"vendor": "nvidia", "backend": "cuda"}],
        "npus": [],
    })
    unknown = build_recipe_discovery_plan(hardware=unknown_hw, candidates=[candidate], role="embedding")
    unsupported_hw = {**detected, "capabilities": {**detected["capabilities"], "sm_120": False}}
    unsupported = build_recipe_discovery_plan(hardware=unsupported_hw, candidates=[candidate], role="embedding")

    assert observed["rejected_candidates"][0]["reasons"] == ["candidate_not_qualified"]
    assert "missing_capability:sm_120" in unknown["rejected_candidates"][0]["reasons"]
    assert "unsupported_capability:sm_120" in unsupported["rejected_candidates"][0]["reasons"]


def test_windows_cpu_isa_uses_documented_positive_feature_ids():
    result = _windows_cpu_isa(lambda feature_id: feature_id in {40, 41})
    assert result == {"avx2": True, "avx512f": True}


def test_darwin_intel_isa_uses_only_explicit_optional_sysctl_flags():
    queried = []

    def sysctl(name):
        queried.append(name)
        return {
            "hw.optional.arm64": False,
            "hw.optional.avx1_0": True,
            "hw.optional.avx2_0": True,
            "hw.optional.avx512f": True,
        }.get(name)

    assert _darwin_cpu_isa(sysctl) == {"avx": True, "avx2": True, "avx512f": True}
    assert queried == [
        "hw.optional.arm64",
        "hw.optional.avx1_0",
        "hw.optional.avx2_0",
        "hw.optional.avx512f",
    ]


def test_darwin_intel_missing_optional_sysctls_stay_unknown():
    def sysctl(name):
        return {
            "hw.optional.arm64": False,
            "hw.optional.avx2_0": False,
        }.get(name)

    assert _darwin_cpu_isa(sysctl) == {"avx2": False}


def test_darwin_arm64_uses_arm_sysctls_without_querying_x86_flags():
    queried = []

    def sysctl(name):
        queried.append(name)
        return {
            "hw.optional.arm64": True,
            "hw.optional.AdvSIMD": True,
            "hw.optional.avx1_0": True,
            "hw.optional.avx2_0": True,
            "hw.optional.avx512f": True,
        }.get(name)

    assert _darwin_cpu_isa(sysctl) == {"arm_neon": True}
    assert queried == ["hw.optional.arm64", "hw.optional.AdvSIMD"]


def test_darwin_unknown_architecture_stays_unknown():
    queried = []

    def sysctl(name):
        queried.append(name)
        return None

    assert _darwin_cpu_isa(sysctl) is None
    assert queried == ["hw.optional.arm64"]


def test_provider_failure_returns_partial_snapshot_and_explicit_unknowns():
    calls = []

    def detector(*args, **kwargs):
        calls.append((args, kwargs))
        raise RuntimeError("no device probe")

    result = detect_recipe_discovery_hardware(
        hardware_detector=detector,
        memory_sampler=lambda: 8192,
        gpu_telemetry_sampler=lambda: {"available": False},
        cpu_isa_detector=lambda: None,
    )
    assert result["capabilities"]["cpu"] is False
    assert result["static_inventory"]["architecture"] is None
    assert result["static_inventory"]["gpu_count"] is None
    assert result["static_inventory"]["npu_count"] is None
    assert any("static_inventory.gpu_count" in item for item in result["unknowns"])
    assert any("static_inventory.npu_count" in item for item in result["unknowns"])
    assert result["sample_provenance"]["static_inventory"]["error"] == "RuntimeError"
    assert calls == [(("auto",), {"include_openvino": False})]


def test_device_counts_distinguish_unknown_from_explicit_empty_inventory():
    import json

    for detector, expected in (
        ({}, (None, None)),
        ({"gpus": [], "npus": []}, (0, 0)),
        ({"gpus": [], "npus": None}, (0, None)),
        ({"gpus": {"name": "not a list"}, "npus": [{"vendor": "intel"}]}, (None, 1)),
        ({"gpus": [None], "npus": []}, (None, 0)),
        ({"gpus": [{"backend": "cuda"}, {"backend": "rocm"}], "npus": ["invalid"]}, (2, None)),
    ):
        result, _ = _providers(detector=detector)
        snapshot = json.loads(json.dumps(result))["static_inventory"]
        for key, count in zip(("gpu_count", "npu_count"), expected):
            assert snapshot[key] == count
            assert any(f"static_inventory.{key}:" in item for item in result["unknowns"]) is (count is None)


def test_static_snapshot_is_portable_and_excludes_device_identifiers():
    for os_name, platform_name, arch in (
        ("windows", "win32", "amd64"),
        ("linux", "linux", "x86_64"),
        ("darwin", "darwin", "arm64"),
    ):
        inventory = {
            "os": os_name,
            "platform": platform_name,
            "arch": arch,
            "cpu": {"name": "Private CPU model", "logical_cores": 12},
            "ram": {"total_gb": 32.0},
            "gpus": [{"name": "Private GPU model", "backend": "cuda", "vram_mb": 1}],
            "npus": [],
        }
        result, _ = _providers(detector=inventory, isa={"avx2": True})
        snapshot = result["static_capabilities"]
        assert snapshot["os"] == os_name
        assert snapshot["platform"] == platform_name
        assert snapshot["architecture"] == arch
        assert snapshot["logical_cpu_threads"] == 12
        assert snapshot["physical_memory_mib"] == 32768
        assert snapshot["cpu_isa_flags"] == ["avx2"]
        assert "Private" not in str(result["static_inventory"])
        assert "Private" not in str(snapshot)


def test_static_inventory_preserves_only_exact_amd_and_apple_family_facts():
    detector = {
        "cpu": {"logical_cores": 8},
        "gpus": [
            {"vendor": "amd", "backend": "rocm", "family": "GFX1100"},
            {"vendor": "apple", "backend": "metal", "family": "Apple-M3"},
            {"vendor": "amd", "backend": "rocm", "family": "gfx-unknown"},
            {"vendor": "apple", "backend": "metal", "family": None},
        ],
        "npus": [],
    }
    result, _ = _providers(detector=detector)
    rows = result["static_inventory"]["accelerators"]["gpus"]

    assert (rows[0]["family"], rows[0]["family_kind"]) == ("gfx1100", "amd_gfx")
    assert (rows[1]["family"], rows[1]["family_kind"]) == ("apple-m3", "apple_m")
    assert rows[2]["family"] is None and rows[2]["family_kind"] is None
    assert rows[3]["family"] is None and rows[3]["family_kind"] is None
    assert rows[0]["runtime_available"] is None
    assert rows[1]["runtime_available"] is None


def test_dynamic_disk_space_is_sampled_only_for_supplied_absolute_path():
    seen = []

    def disk_sampler(path):
        seen.append(path)
        return type("Usage", (), {"free": 5 * 1024 * 1024})()

    result, _ = _providers(disk_path="C:/cache", disk_sampler=disk_sampler)
    assert result["available_resources"]["disk_free_mib"] == 5
    assert seen and seen[0].name == "cache"
    assert result["sample_provenance"]["disk"]["path_accepted"] is True


def test_disk_sample_failure_and_unsafe_paths_are_unknown():
    def fail(_path):
        raise OSError("unavailable")

    result, _ = _providers(disk_path="C:/cache", disk_sampler=fail)
    assert "disk_free_mib" not in result["available_resources"]
    assert result["sample_provenance"]["disk"]["error"] == "OSError"

    called = []
    result, _ = _providers(
        disk_path="//server/share/cache",
        disk_sampler=lambda path: called.append(path),
    )
    assert "disk_free_mib" not in result["available_resources"]
    assert result["sample_provenance"]["disk"]["path_accepted"] is False
    assert called == []


def test_missing_static_inventory_fields_are_explicitly_unknown():
    result, _ = _providers(detector={"cpu": {}, "ram": {}})
    assert result["static_capabilities"]["architecture"] is None
    assert result["static_capabilities"]["logical_cpu_threads"] is None
    assert any("static_capabilities.architecture" in item for item in result["unknowns"])
    assert any("static_capabilities.logical_cpu_threads" in item for item in result["unknowns"])


def test_darwin_arm64_advsimd_is_read_from_explicit_sysctl_values(monkeypatch):
    values = {"hw.optional.arm64": True, "hw.optional.AdvSIMD": True}
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(recipe_discovery_hardware, "_darwin_sysctl_bool", values.get)

    assert _detect_cpu_isa() == {"arm_neon": True}
    assert _darwin_cpu_isa(values.get) == {"arm_neon": True}


def test_darwin_unknown_or_unrecognized_sysctl_values_stay_unknown(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    values = {"hw.optional.arm64": True}
    monkeypatch.setattr(recipe_discovery_hardware, "_darwin_sysctl_bool", values.get)
    assert _detect_cpu_isa() is None

    assert _darwin_cpu_isa(lambda name: 1) is None
    assert _darwin_cpu_isa(lambda name: True if name.endswith("arm64") else None) is None


def test_darwin_intel_does_not_infer_arm_or_x86_isa(monkeypatch):
    values = {"hw.optional.arm64": False, "hw.optional.AdvSIMD": False}
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(recipe_discovery_hardware, "_darwin_sysctl_bool", values.get)

    assert _detect_cpu_isa() is None


def test_darwin_explicit_no_advsimd_reports_no_flags(monkeypatch):
    values = {"hw.optional.arm64": True, "hw.optional.AdvSIMD": False}
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(recipe_discovery_hardware, "_darwin_sysctl_bool", values.get)

    assert _detect_cpu_isa() == {"arm_neon": False}
