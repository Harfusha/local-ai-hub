import pytest
from local_ai_hub.basalt_hardware import basalt_hardware_candidate


def inventory(vram=16303, free=15000, cap=12.0, driver="621.47", ram=32.4, available=20, **extra):
    return {"os": "windows", "os_version": "10.0.26300", "arch": "amd64", "ram": {"total_gb": ram, "available_gb": available},
            "gpus": [{"vendor": "nvidia", "backend": "cuda", "compute_cap": cap,
                      "driver": driver, "vram_mb": vram, "vram_free_mb": free}], **extra}


def test_16gb_reference_is_candidate_never_a_qualified_device():
    result = basalt_hardware_candidate(inventory())
    assert result["compatible"] and not result["physically_qualified"] and not result["auto_activate"]
    candidate = result["candidate"]
    assert candidate["pack"].endswith("3.000bpw-16GB.basalt")
    assert candidate["context_tokens"] == 32768 and candidate["vram_reserve_mib"] == 2048
    assert candidate["host_physical_cap_bytes"] == 10_000_000_000
    assert candidate["host_physical_cap_mib"] == 9536
    assert candidate["available_vram_after_reserve_mib"] == 12952
    assert candidate["host_budget_available_mib"] == 9536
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
    ({"driver": ""}, "driver_unknown_or_below_r580"), ({"vram": 4096}, "below_published_6gb_pack_tier")])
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


def test_small_host_can_discover_candidate_without_authorizing_load():
    result = basalt_hardware_candidate(inventory(ram=16, available=8))
    assert result["candidate"]["context_tokens"] == 4096
    assert result["candidate"]["qualification"] == "unverified"
    assert result["reason"] == "insufficient_current_headroom_for_reference_budget"
    assert result["auto_activate"] is False


def test_legacy_hardware_profile_label_does_not_exclude_basalt_but_does_not_activate():
    host = inventory()
    auto = basalt_hardware_candidate(host)
    for label in ("cpu", "integrated", "low", "balanced", "medium", "high", "max"):
        labeled = basalt_hardware_candidate(host, requested_profile=label)
        assert labeled["candidate"] == auto["candidate"]
        assert labeled["compatible"] == auto["compatible"]
        assert labeled["auto_activate"] is False
    host=inventory(); host["gpus"] *= 2
    assert basalt_hardware_candidate(host)["reason"] == "multiple_nvidia_devices_require_explicit_plan"
    host=inventory(cap=12.1, arch="arm64", os="linux")
    result=basalt_hardware_candidate(host)
    assert result["status"] == "platform_candidate_only" and result["candidate"] is None
    assert not result["auto_activate"]


def test_amd_and_igpu_inventory_no_candidate():
    host=inventory();host["gpus"]=[{"vendor": "amd", "backend": "vulkan"}, {"vendor": "intel", "integrated":True}]
    assert basalt_hardware_candidate(host)["reason"] == "no_nvidia_cuda_device"


@pytest.mark.parametrize("driver,reason", [("580.95.04", "linux_driver_below_580_95_05"),
    ("615.71.08", "linux_driver_615_reply_loop")])
def test_linux_driver_exact_version_constraints(driver, reason):
    result=basalt_hardware_candidate(inventory(os="linux",driver=driver))
    assert not result["compatible"] and result["reason"]==reason


@pytest.mark.parametrize("driver", ["580.95.05", "615.71.09", "621.47"])
def test_linux_valid_driver_still_diagnostic_only(driver):
    result=basalt_hardware_candidate(inventory(os="linux",driver=driver))
    assert result["compatible"] and result["status"]=="platform_candidate_only" and result["candidate"] is None
    assert not result["auto_activate"]


@pytest.mark.parametrize("build", [None,"10.0.18361","unknown"])
def test_windows_requires_known_supported_build(build):
    result=basalt_hardware_candidate(inventory(os_version=build))
    assert not result["compatible"] and result["reason"]=="windows_build_unknown_or_unsupported"


def test_windows_arm64_requires_r616_and_windows11():
    old=basalt_hardware_candidate(inventory(arch="arm64",cap=12.1,driver="615.99"))
    assert old["reason"]=="windows_arm64_requires_r616_41"
    old_os=basalt_hardware_candidate(inventory(arch="arm64",cap=12.1,driver="616.41",os_version="10.0.19045"))
    assert old_os["reason"]=="windows_build_unknown_or_unsupported"
    result=basalt_hardware_candidate(inventory(arch="arm64",cap=12.1,driver="616.41"))
    assert result["compatible"] and result["status"]=="platform_candidate_only" and result["candidate"] is None


def test_registered_candidate_exact_pinned_artifact_only():
    from local_ai_hub.basalt_distribution import registered_basalt_install_candidate, STQ3_REFERENCE, WINDOWS_X64_V011
    plan=registered_basalt_install_candidate(inventory())
    assert not plan["provisioned"] and not plan["physically_qualified"] and not plan["auto_activate"]
    assert plan["pack"]["sha256"]==STQ3_REFERENCE["sha256"]
    assert plan["pack"]["size_bytes"]==28_511_192_485
    assert STQ3_REFERENCE["revision"] in plan["pack"]["url"] and "/main/" not in plan["pack"]["url"]
    assert plan["runtime"]==WINDOWS_X64_V011 and plan["runtime"]["size_bytes"]==106_434_979
    assert plan["reference_settings"]["resident_budget_gib"]==4
    assert plan["reference_settings"]["ram_cap_bytes"]==10_000_000_000
    for host in (inventory(vram=8192),inventory(vram=12288),inventory(ram=24),inventory(os="linux"),inventory(cap=8.9),
                 inventory(vram=24576, free=12000), inventory(vram=24576, free=24576, ram=24)):
        assert registered_basalt_install_candidate(host)=={}


@pytest.mark.parametrize("free,available,ram", [
    (None, 20, 32.4), (True, 20, 32.4), (-1, 20, 32.4),
    (16304, 20, 32.4), (float("nan"), 20, 32.4), (float("inf"), 20, 32.4),
    (15000, None, 32.4), (15000, True, 32.4), (15000, -1, 32.4),
    (15000, 33, 32.4), (15000, float("nan"), 32.4), (15000, float("inf"), 32.4),
    (15000, 20, float("nan")), (15000, 20, float("inf")),
])
def test_registered_candidate_requires_known_current_memory(free, available, ram):
    from local_ai_hub.basalt_distribution import registered_basalt_install_candidate
    assert registered_basalt_install_candidate(inventory(free=free, available=available, ram=ram)) == {}


@pytest.mark.parametrize("profile", ["low", "balanced", "medium", "high", "max", "auto"])
@pytest.mark.parametrize("vram,free", [(16303, 15000), (24576, 24000)])
def test_registered_stq3_candidate_is_profile_independent_and_reuses_approved_pack(profile, vram, free):
    from local_ai_hub.basalt_distribution import registered_basalt_install_candidate, STQ3_REFERENCE
    plan = registered_basalt_install_candidate(inventory(vram=vram, free=free), requested_profile=profile)
    assert plan["status"] == "registered_candidate"
    assert plan["pack"]["sha256"] == STQ3_REFERENCE["sha256"]
    assert plan["pack"]["filename"] == STQ3_REFERENCE["filename"]
    assert plan["reference_settings"]["context_tokens"] == 32768
    assert not plan["auto_activate"] and not plan["physically_qualified"]
