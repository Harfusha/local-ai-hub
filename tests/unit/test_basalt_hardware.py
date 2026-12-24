import pytest
from local_ai_hub.basalt_hardware import basalt_hardware_candidate


def inventory(vram=16303, free=15000, cap=12.0, driver="621.47", ram=32.4, available=20, **extra):
    return {"os": "windows", "arch": "amd64", "ram": {"total_gb": ram, "available_gb": available},
            "gpus": [{"vendor": "nvidia", "backend": "cuda", "compute_cap": cap,
                      "driver": driver, "vram_mb": vram, "vram_free_mb": free}], **extra}


def test_16gb_reference_is_candidate_never_a_qualified_device():
    result = basalt_hardware_candidate(inventory())
    assert result["compatible"] and not result["physically_qualified"] and not result["auto_activate"]
    candidate = result["candidate"]
    assert candidate["pack"].endswith("3.000bpw-16GB.basalt")
    assert candidate["context_tokens"] == 32768 and candidate["vram_reserve_mib"] == 2048
    assert candidate["host_physical_cap_mib"] == 10240
    assert candidate["available_vram_after_reserve_mib"] == 12952
    assert candidate["host_budget_available_mib"] == 10240
    assert candidate["qualification"] == "unverified"


@pytest.mark.parametrize("vram,pack", [(6144, "2.000bpw-6GB-8GB"), (8192, "2.500bpw-8GB"),
                                        (12288, "2.750bpw-12GB"), (24576, "4.000bpw-24GB")])
def test_theoretical_pack_candidates(vram, pack):
    result = basalt_hardware_candidate(inventory(vram=vram, free=vram-100))
    assert result["candidate"]["pack"].endswith(pack + ".basalt")
    assert result["candidate"]["basis"] == "theoretical_published_pack_tier"
    assert not result["physically_qualified"]


@pytest.mark.parametrize("overrides,reason", [({"cap": 8.9}, "x64_requires_discrete_sm120"),
    ({"cap": None}, "x64_requires_discrete_sm120"), ({"driver": "579.99"}, "driver_unknown_or_below_r580"),
    ({"driver": ""}, "driver_unknown_or_below_r580"), ({"vram": 4096}, "below_published_6gb_pack_tier"),
    ({"ram": 16}, "below_conservative_host_memory_floor")])
def test_no_candidate_for_unqualified_platform_or_memory(overrides,reason):
    result = basalt_hardware_candidate(inventory(**overrides))
    assert result["candidate"] is None and result["reason"] == reason


def test_missing_or_busy_free_memory_does_not_authorize_loading():
    unknown=basalt_hardware_candidate(inventory(free=None))
    assert unknown["reason"] == "free_memory_unknown"
    assert unknown["candidate"]["available_vram_after_reserve_mib"] is None
    pressure=basalt_hardware_candidate(inventory(free=3000, available=8))
    assert pressure["reason"] == "insufficient_current_headroom_for_reference_budget"
    assert pressure["candidate"]["host_budget_available_mib"] == 2048
    assert not pressure["auto_activate"]


def test_explicit_cpu_and_multi_gpu_and_arm_do_not_auto_activate():
    assert basalt_hardware_candidate(inventory(), requested_profile="cpu")["candidate"] is None
    host=inventory(); host["gpus"] *= 2
    assert basalt_hardware_candidate(host)["reason"] == "multiple_nvidia_devices_require_explicit_plan"
    host=inventory(cap=12.1, arch="arm64", os="linux")
    result=basalt_hardware_candidate(host)
    assert result["status"] == "platform_candidate_only" and result["candidate"] is None
    assert not result["auto_activate"]


def test_amd_and_igpu_inventory_no_candidate():
    host=inventory();host["gpus"]=[{"vendor": "amd", "backend": "vulkan"}, {"vendor": "intel", "integrated":True}]
    assert basalt_hardware_candidate(host)["reason"] == "no_nvidia_cuda_device"
