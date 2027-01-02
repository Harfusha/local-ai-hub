"""Synthetic capability matrix for deterministic recipe discovery planning."""

from __future__ import annotations

import pytest

from local_ai_hub.recipe_discovery import _distribution_platform_failures, build_recipe_discovery_plan
from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates


def test_runtime_distribution_accepts_supported_macos_x64_target():
    candidate = _candidate("macos_cpu", requires=["cpu"])
    candidate["backend_id"] = "llama_cpp:rev:cpu"
    candidate["runtime_distribution_manifest"] = {"platform": "macos-x64"}
    hardware = {
        "capabilities": {"cpu": True},
        "static_capabilities": {"os": "darwin", "architecture": "x86_64"},
    }

    plan = build_recipe_discovery_plan(hardware=hardware, candidates=[candidate], role="inference")

    assert plan["compatible_candidates"] == [{
        "candidate_id": "macos_cpu", "model_id": "approved-model@rev1",
        "backend_id": "llama_cpp:rev:cpu", "preferred_matches": [],
    }]
    assert plan["rejected_candidates"] == []


def test_stock_distribution_target_rejects_wrong_cuda_family_and_openvino_gpu():
    cuda_target = {
        "platform": "windows", "architecture": "x86_64", "backend": "cuda",
        "vendor": "nvidia", "family": "blackwell", "driver_min_major": 580,
    }
    candidate = {"runtime_distribution_manifest": {
        "platform": "windows-amd64", "portable_target": cuda_target,
    }}
    older_gpu = {
        "platform": "windows", "arch": "x86_64",
        "static_capabilities": {"os": "windows", "architecture": "x86_64"},
        "gpus": [{"vendor": "nvidia", "backend": "cuda", "compute_cap": 8.6, "driver": "590.0"}],
    }
    blackwell_gpu = {
        "platform": "windows", "arch": "x86_64",
        "static_capabilities": {"os": "windows", "architecture": "x86_64"},
        "gpus": [{"vendor": "nvidia", "backend": "cuda", "compute_cap": 10.0, "driver": "590.0"}],
    }
    older_failures = _distribution_platform_failures(candidate, older_gpu)
    assert older_failures and older_failures[0].startswith("runtime_distribution_capability_mismatch:")
    assert _distribution_platform_failures(candidate, blackwell_gpu) == []

    openvino = {"runtime_distribution_manifest": {
        "platform": "windows-amd64",
        "portable_target": {
            "platform": "windows", "architecture": "x86_64", "backend": "openvino",
            "vendor": "intel", "family": "integrated", "driver_min_major": None,
        },
    }}
    wrong_intel_gpu = {
        "platform": "windows", "arch": "x86_64",
        "static_capabilities": {"os": "windows", "architecture": "x86_64"},
        "gpus": [{"vendor": "intel", "integrated": False, "name": "Intel Arc"}],
        "openvino_gpu_devices": [{
            "backend": "openvino", "kind": "gpu", "runtime_available": True,
            "device": "GPU.0", "name": "Intel Arc",
        }],
    }
    failures = _distribution_platform_failures(openvino, wrong_intel_gpu)
    assert failures and failures[0].startswith("runtime_distribution_capability_unreported:")


def test_stock_roles_without_registered_recipe_are_empty_not_fabricated():
    for role in ("fast_code", "primary", "max"):
        assert selected_stock_recipe_candidates(role) == []


def _candidate(candidate_id: str, *, requires: list[str], minimums: dict[str, int] | None = None):
    return {
        "id": candidate_id,
        "model_id": "approved-model@rev1",
        "backend_id": f"{candidate_id}-runtime@1",
        "qualification_status": "qualified",
        "roles": ["inference"],
        "requires": requires,
        "min_resources": minimums or {},
        "recipe": {"context_tokens": 4096, "placement": candidate_id},
        "experiment_options": [],
    }


_PROFILES = [
    pytest.param("windows-cpu", ["os:windows", "cpu:x86_64", "backend:cpu-qualified"], {"ram_gib": 16}, "cpu", id="windows-cpu"),
    pytest.param("linux-arm-cpu", ["os:linux", "cpu:arm64", "cpu:neon", "backend:cpu-qualified"], {"ram_gib": 16}, "cpu-arm", id="linux-arm-cpu"),
    pytest.param("mac-metal", ["os:macos", "gpu:apple-integrated", "backend:metal-qualified"], {"ram_gib": 24}, "metal", id="macos-metal"),
    pytest.param("intel-igpu", ["os:windows", "gpu:integrated-intel", "backend:openvino-qualified"], {"ram_gib": 24}, "openvino-intel", id="intel-igpu"),
    pytest.param("amd-igpu", ["os:linux", "gpu:integrated-amd", "backend:rocm-qualified"], {"ram_gib": 24}, "rocm-amd", id="amd-igpu"),
    pytest.param("npu", ["os:windows", "accelerator:npu", "backend:npu-qualified"], {"ram_gib": 24}, "npu", id="npu"),
    pytest.param("small-dgpu", ["os:windows", "gpu:dedicated", "backend:cuda-qualified"], {"ram_gib": 16, "available_vram_gib": 6}, "cuda-small", id="small-dgpu"),
    pytest.param("large-dgpu", ["os:linux", "gpu:dedicated", "backend:cuda-qualified", "feature:flash-attention-qualified"], {"ram_gib": 64, "available_vram_gib": 32}, "cuda-large", id="large-dgpu"),
    pytest.param("multi-dgpu", ["os:linux", "gpu:dedicated", "gpu:multiple", "backend:cuda-qualified"], {"ram_gib": 96, "available_vram_gib": 48}, "cuda-multi", id="multi-dgpu"),
]


@pytest.mark.parametrize("host,capabilities,resources,candidate_id", _PROFILES)
def test_synthetic_platform_and_accelerator_profiles_produce_compatible_plan(
    host: str, capabilities: list[str], resources: dict[str, int], candidate_id: str
):
    candidate = _candidate(candidate_id, requires=capabilities)

    plan = build_recipe_discovery_plan(
        hardware={"name": host, "capabilities": capabilities, "available_resources": resources},
        candidates=[candidate],
        role="inference",
    )

    assert plan["hardware"]["hardware_identity_used"] is False
    assert plan["compatible_candidates"][0]["candidate_id"] == candidate_id
    assert plan["baseline"]["candidate_id"] == candidate_id
    assert plan["baseline"]["recipe"]["placement"] == candidate_id
    assert plan["baseline"]["status"] == "supplied_qualification_claim_unverified"
    assert plan["baseline"]["activation_authorized"] is False


def test_equivalent_capabilities_ignore_host_name_and_choose_same_recipe():
    candidate = _candidate(
        "same-recipe",
        requires=["os:linux", "cpu:x86_64", "backend:cpu-qualified"],
    )
    capabilities = ["os:linux", "cpu:x86_64", "backend:cpu-qualified"]
    resources = {"ram_gib": 32}

    first = build_recipe_discovery_plan(
        hardware={"name": "workstation-a", "capabilities": capabilities, "available_resources": resources},
        candidates=[candidate], role="inference",
    )
    second = build_recipe_discovery_plan(
        hardware={"name": "laptop-b", "capabilities": capabilities, "available_resources": resources},
        candidates=[candidate], role="inference",
    )

    assert first["baseline"]["candidate_id"] == second["baseline"]["candidate_id"] == "same-recipe"
    assert first["baseline"]["recipe"] == second["baseline"]["recipe"]
    assert first["hardware"] == second["hardware"]


def test_missing_runtime_capability_is_rejected_with_reason():
    candidate = _candidate(
        "cuda-only",
        requires=["os:linux", "gpu:dedicated", "backend:cuda-qualified"],
    )

    plan = build_recipe_discovery_plan(
        hardware={
            "name": "cpu-only-host",
            "capabilities": ["os:linux", "cpu:x86_64", "backend:cpu-qualified"],
            "available_resources": {"ram_gib": 32},
        },
        candidates=[candidate],
        role="inference",
    )

    assert plan["baseline"] is None
    assert plan["compatible_candidates"] == []
    rejected = plan["rejected_candidates"][0]
    assert rejected["candidate_id"] == "cuda-only"
    assert "missing_capability:backend:cuda-qualified" in rejected["reasons"]
    assert "missing_capability:gpu:dedicated" in rejected["reasons"]


def test_transient_memory_shortfall_is_reported_without_claiming_activation():
    candidate = _candidate(
        "large-memory-recipe",
        requires=["os:linux", "gpu:dedicated", "backend:cuda-qualified"],
        minimums={"available_vram_gib": 24},
    )
    hardware = {
        "name": "busy-gpu-host",
        "capabilities": ["os:linux", "gpu:dedicated", "backend:cuda-qualified"],
        "available_resources": {"ram_gib": 64, "available_vram_gib": 8},
    }

    plan = build_recipe_discovery_plan(hardware=hardware, candidates=[candidate], role="inference")

    assert plan["hardware"]["static_capabilities"] == sorted(hardware["capabilities"])
    assert plan["hardware"]["available_resources"] == hardware["available_resources"]
    assert plan["baseline"] is None
    assert plan["rejected_candidates"][0]["reasons"] == ["resource_below_minimum:available_vram_gib"]
    assert plan["experiments"] == []


def test_unknown_hardware_does_not_infer_backends_or_select_unqualified_candidate():
    candidate = _candidate(
        "npu-recipe",
        requires=["accelerator:npu", "backend:npu-qualified"],
    )
    candidate["qualification_status"] = "candidate"

    plan = build_recipe_discovery_plan(
        hardware={"name": "unknown", "capabilities": [], "available_resources": {}},
        candidates=[candidate],
        role="inference",
    )

    assert plan["baseline"] is None
    assert plan["compatible_candidates"] == []
    reasons = plan["rejected_candidates"][0]["reasons"]
    assert "candidate_not_qualified" in reasons
    assert "missing_capability:accelerator:npu" in reasons
    assert "missing_capability:backend:npu-qualified" in reasons



@pytest.mark.parametrize(
    "capabilities,expected_candidate,other_candidate",
    [
        (
            ["os:linux", "cpu:x86_64", "cpu:avx2", "backend:cpu-qualified"],
            "x86-avx2",
            "arm-neon",
        ),
        (
            ["os:linux", "cpu:arm64", "cpu:neon", "backend:cpu-qualified"],
            "arm-neon",
            "x86-avx2",
        ),
    ],
)
def test_supported_cpu_architecture_selects_compatible_qualified_recipe(
    capabilities: list[str], expected_candidate: str, other_candidate: str
):
    candidates = [
        _candidate(
            "x86-avx2",
            requires=["os:linux", "cpu:x86_64", "cpu:avx2", "backend:cpu-qualified"],
        ),
        _candidate(
            "arm-neon",
            requires=["os:linux", "cpu:arm64", "cpu:neon", "backend:cpu-qualified"],
        ),
    ]

    plan = build_recipe_discovery_plan(
        hardware={"capabilities": capabilities, "available_resources": {"ram_gib": 32}},
        candidates=candidates,
        role="inference",
    )

    assert plan["baseline"]["candidate_id"] == expected_candidate
    assert plan["baseline"]["activation_authorized"] is False
    rejected = {row["candidate_id"]: row["reasons"] for row in plan["rejected_candidates"]}
    assert other_candidate in rejected
    assert any(reason.startswith("missing_capability:cpu:") for reason in rejected[other_candidate])


def test_vision_candidate_is_capability_visible_but_not_promoted():
    from local_ai_hub.hardware import native_only_text_profile

    def detected(vram_mb: int):
        return {
            "platform": "win32", "arch": "AMD64", "profile": "balanced",
            "gpus": [{"vendor": "nvidia", "integrated": False, "vram_mb": vram_mb}],
            "ram": {"total_gb": 32},
        }

    constrained = native_only_text_profile(detected(6 * 1024))
    roomy = native_only_text_profile(detected(16 * 1024))
    assert constrained["feature_candidates"]["vision"]["eligibility_basis"] == "exact_model_projector_runtime_memory_and_qualification"
    assert "minimum_profile" not in constrained["feature_candidates"]["vision"]
    assert constrained["feature_candidates"]["vision"]["status"] == "unavailable_estimated_vram"
    assert roomy["feature_candidates"]["vision"]["status"] == "candidate_requires_qualification"
    assert roomy["feature_candidates"]["vision"]["dispatch_eligible"] is False
    assert roomy["configuration"]["features"]["vision"] is False
