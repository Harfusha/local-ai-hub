"""Explain the next qualification path when the stock catalog has no match.

Catalog declarations are estimates and documentation pointers, never runtime
proof. This planner does not acquire artifacts or authorize execution.
"""
from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from pathlib import Path
import os
import re
import sys
import time
from typing import Any


_LLAMA_DOCS = (
    "https://github.com/ggml-org/llama.cpp/blob/master/docs/build.md",
    "https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md",
)


_CAPABILITY_RECIPE_MATRIX = {
    "schema": "hub.capability-recipe-matrix.v1",
    "evidence_states": ["source_candidate", "theoretical", "untested", "unsupported"],
    "qualification_rule": "No state is native qualification; exact signed recipe evidence and target-device execution proof remain required.",
    "axes": {
        "os_architecture": ["windows-x86_64", "windows-arm64", "linux-x86_64", "linux-arm64", "macos-arm64"],
        "cpu_isa": ["x86_64-baseline", "avx2", "avx512", "amx", "arm64-neon"],
        "accelerator_topology": ["cpu-only-host-ram", "nvidia-dgpu-dedicated-vram", "amd-dgpu-dedicated-vram",
                                  "amd-apu-igpu-shared-memory", "intel-gpu-shared-or-dedicated-memory",
                                  "apple-soc-unified-memory", "intel-npu", "unknown"],
        "memory_policy": {
            "shared_is_dedicated_vram": False,
            "multi_device_memory_is_pooled": False,
            "missing_topology_or_memory_evidence": "unknown",
        },
    },
    "backend_routes": [
        {"backend": "cpu", "status": "source_candidate", "selector": "Windows x86_64 stock CPU manifest only; exact ISA and RAM still required.",
         "qualification": "source manifest is not device or performance qualification"},
        {"backend": "cpu", "status": "theoretical", "selector": "Other listed OS/architecture pairs with a compatible upstream build.",
         "qualification": "no matching Hub stock manifest"},
        {"backend": "cuda", "status": "source_candidate", "selector": "Windows x86_64 NVIDIA Blackwell stock runtime manifest.",
         "qualification": "requires exact GPU identity, compute capability, dedicated VRAM, driver and measured dispatch"},
        {"backend": "cuda", "status": "theoretical", "selector": "Other NVIDIA/OS/architecture combinations.",
         "qualification": "upstream/build possibility does not establish a Hub package or support"},
        {"backend": "rocm-hip", "status": "theoretical", "selector": "Only exact AMD device and OS listed by current ROCm and llama.cpp guidance.",
         "qualification": "no Hub stock manifest; AMD APU shared memory is not dGPU VRAM; device visibility is not dispatch proof"},
        {"backend": "metal", "status": "theoretical", "selector": "macOS Apple GPU on a supported arm64 host.",
         "qualification": "no Hub stock manifest or local recipe qualification"},
        {"backend": "sycl", "status": "theoretical", "selector": "Supported Intel GPU on Windows or Linux with exact runtime build.",
         "qualification": "no Hub stock manifest or local recipe qualification"},
        {"backend": "openvino", "status": "source_candidate", "selector": "Windows x86_64 Intel integrated GPU stock runtime manifest.",
         "qualification": "manifest does not prove device placement; CPU, GPU and NPU routes remain separate"},
        {"backend": "openvino-npu", "status": "theoretical", "selector": "Exact Intel NPU and supported OS/runtime/operator/precision combination.",
         "qualification": "no Hub stock NPU manifest; expose candidate only after device and workload checks"},
        {"backend": "qualcomm-geniex-gguf", "status": "theoretical", "selector": "Exact Snapdragon device with the vendor-supported GenieX llama_cpp GGUF runtime and selected CPU, Adreno GPU or Hexagon NPU unit.",
         "qualification": "no Hub stock manifest; runtime and model format are device-specific and require parity, resources and placement proof"},
        {"backend": "unknown", "status": "untested", "selector": "Unreported or ambiguous OS, ISA, topology, backend, memory or runtime evidence.",
         "qualification": "retain unknown; request bounded inventory and benchmark evidence"},
        {"backend": "vulkan", "status": "unsupported", "selector": "No recipe discovery route.",
         "qualification": "excluded from supported backend candidates"},
    ],
    "isa_policy": "AVX2, AVX-512, AMX and NEON must be explicitly observed for the exact process/runtime; unknown is not absent or supported.",
    "role_targets": [
        {"role": "fast", "model": "MiniCPM5 15B-A2.5B NVFP4+DSpark", "distribution": "Basalt",
         "status": "untested", "availability": "unavailable_until_registered_recipe",
         "notes": "Existing pack choice; no registered stock recipe binding yet. Flexible GPU/RAM target, no exact-device promise."},
        {"role": "main", "model": "Qwen4 35B STQ3", "distribution": "Basalt",
         "status": "untested", "availability": "unavailable_until_registered_recipe",
         "notes": "Existing pack choice; no registered stock recipe binding yet. Exact backend and resource fit required."},
        {"role": "max", "model": "Mistral95 IQ2", "distribution": "Magnitude",
         "status": "untested", "availability": "configured_route_required",
         "notes": "Magnitude is separate from Basalt; unavailable provider means Max unavailable, no silent substitute."},
        {"role": "embedding", "model": "Nomic Embed v2 MoE Q5", "distribution": "existing role artifact",
         "status": "source_candidate", "notes": "Preserve model identity; CPU is baseline. CUDA needs exact architecture, topology, compute and VRAM qualification."},
        {"role": "preprocessing", "model": "Qwen3.5 4B", "distribution": "existing role artifact",
         "status": "source_candidate", "notes": "DFlash2 only on exact validated backend; generic Windows backend evidence is not CUDA proof."},
        {"role": "preprocessing-fallback", "model": "Gemma E2B QAT", "distribution": "existing role artifact",
         "status": "untested", "notes": "Weak CPU fallback candidate; AMD iGPU only after exact ROCm device and workload qualification."},
    ],
    "vendor_candidate_routes": [
        {"role": "embedding", "model": "Nomic Embed v2 MoE Q5", "status": "theoretical",
         "candidate_backends": ["rocm-hip", "metal", "openvino-npu", "qualcomm-geniex-gguf"],
         "requirements": ["exact_vendor_device_runtime_architecture_match", "model_operator_and_precision_support",
                          "embedding_parity_quality_gate", "resource_fit", "native_device_placement_receipt"],
         "fallback_route": "separate_cpu_nomic_q5", "index_reuse_on_route_change": False},
        {"role": "preprocessing", "model": "Qwen3.5 4B", "status": "theoretical",
         "candidate_backends": ["rocm-hip", "metal", "openvino-npu", "qualcomm-geniex-gguf"],
         "requirements": ["exact_vendor_device_runtime_architecture_match", "model_operator_and_precision_support",
                          "preprocessing_quality_gate", "resource_fit", "native_device_placement_receipt"],
         "dflash2": "only_exact_validated_backend", "fallback_route": "separate_cpu_gemma_e2b_qat"},
        {"role": "preprocessing-fallback", "model": "Gemma E2B QAT", "status": "theoretical",
         "candidate_backends": ["rocm-hip", "metal", "openvino-npu", "qualcomm-geniex-gguf"],
         "requirements": ["exact_vendor_device_runtime_architecture_match", "model_operator_and_precision_support",
                          "preprocessing_quality_gate", "resource_fit", "native_device_placement_receipt"],
         "fallback_route": "separate_cpu_gemma_e2b_qat"},
    ],
    "vision_role_contract": {
        "eligibility_basis": "exact_model_projector_runtime_memory_and_qualification",
        "current_stock_candidate": "qwen3.5:9b-nvfp4-vision",
        "artifact_bytes": 9383719936,
        "qualification_status": "candidate_partial_quality_gap",
        "dispatch_eligible": False,
        "resource_policy": "require model+projector+runtime+KV headroom from actual memory; shared RAM is not dedicated VRAM",
        "when_unavailable": "show candidate or explicit resource/qualification gap; keep feature opt-out and CPU fallback policy separate",
    },
    "model_role_contract": {
        "max": {
            "provider": "Magnitude", "model": "Mistral95 IQ2",
            "eligibility_basis": "exact_configured_route_and_current_resource_admission",
            "admission": ["exact_configured_magnitude_route", "current_resource_admission",
                          "measured_quality_latency_throughput_receipt"],
            "when_unavailable": "report_unsupported_preserve_fast_and_heavy",
        },
    },
    "candidate_selection_policy": {
        "preferred_distributions": ["Basalt", "Magnitude"],
        "preference_applies_only_after": ["exact_registered_identity", "backend_os_device_driver_match",
                                           "resource_admission", "qualified_quality_and_performance_evidence"],
        "fallback": "best_qualified_pareto_fit_among_existing_registered_candidates",
        "profile_effect": "changes_resource_budget_context_concurrency_and_limits_not_feature_or_model_role_existence",
        "vulkan": "unsupported",
        "automatic_promotion": False,
    },
    "unmatched_profile_actions": ["report_observed_and_unknown_capabilities", "separate_candidate_from_upstream_theory",
                                   "inspect_exact_runtime_and_device_inventory", "estimate_peak_ram_and_dedicated_vram_without_pooling",
                                   "benchmark_one_approved_existing_artifact_on_exact_backend", "retain_unsupported_features_and_confidence"],
    "automatic_promotion": False,
}


def capability_recipe_matrix() -> dict:
    """Return portable discovery metadata, never a hardware qualification claim."""
    return deepcopy(_CAPABILITY_RECIPE_MATRIX)


# Publisher results describe the original model, not the quantized artifact or this host.
# Match declared artifact repository and revision to avoid applying results to other builds.
_PUBLISHER_REFERENCES = {
    ("ggml-org/Qwen3.5-4B-GGUF", "8d43d974efc48399cb58957ad49c8b26bf5a109c"): {
        "source": "https://huggingface.co/Qwen/Qwen3.5-4B",
        "model": "Qwen3.5-4B",
        "role": "preprocessing",
        "benchmarks": [{"name": "IFBench", "value": 59.2, "unit": "publisher_score"},
                       {"name": "LiveCodeBench v6", "value": 55.8, "unit": "publisher_score"}],
    },
    ("google/gemma-4-E2B-it-qat-q4_0-gguf", "675cff42a74c774d6cb76f76d8eacb49b48c9b93"): {
        "source": "https://huggingface.co/google/gemma-4-E2B-it",
        "model": "Gemma 4 E2B IT",
        "role": "preprocessing",
        "benchmarks": [{"name": "MMLU Pro", "value": 60.0, "unit": "percent"},
                       {"name": "LiveCodeBench v6", "value": 44.0, "unit": "percent"}],
    },
    ("nomic-ai/nomic-embed-text-v2-moe-GGUF", "ffbcf4c99e5d617dda10ec8c0e9f75754b0cbb80"): {
        "source": "https://huggingface.co/nomic-ai/nomic-embed-text-v2-moe",
        "model": "Nomic Embed v2 MoE",
        "role": "embedding",
        "benchmarks": [{"name": "BEIR", "value": 52.86, "unit": "publisher_score"},
                       {"name": "MIRACL", "value": 65.80, "unit": "publisher_score"}],
    },
    ("prithivMLmods/Qwen3.5-9B-NVFP4-GGUF", "f8f2233aa6e1710b3823c9329d42a5b124c46ff3"): {
        "source": "https://huggingface.co/Qwen/Qwen3.5-9B",
        "model": "Qwen3.5-9B",
        "role": "vision",
        "benchmarks": [{"name": "MMMU Pro Vision", "value": 70.1, "unit": "publisher_score"}],
    },
}


def _hardware_execution_evidence(plan: Mapping, candidate: Mapping) -> dict:
    """Report inventory hints separately per device; never infer runtime placement."""
    unknown = {"supported_operations": "unknown", "supported_precisions": "unknown",
               "device_placement": "unverified"}
    guidance = plan.get("fallback_guidance")
    snapshot = guidance.get("hardware_snapshot") if isinstance(guidance, Mapping) else None
    inventory = snapshot.get("static_inventory") if isinstance(snapshot, Mapping) else None
    accelerators = inventory.get("accelerators") if isinstance(inventory, Mapping) else None
    backend = candidate.get("backend_id")
    backend = backend.rsplit(":", 1)[-1].casefold() if isinstance(backend, str) else ""
    if not isinstance(accelerators, Mapping) or backend not in {"cuda", "openvino", "rocm", "metal"}:
        return unknown
    operation = {"preprocessing": "generation", "text": "generation", "fast_code": "generation",
                 "embedding": "embedding", "vision": "vision"}.get(plan.get("role"))
    precision = candidate.get("required_precision")
    precision = precision.casefold() if type(precision) is str and precision.strip() == precision else None

    def reported(value):
        if (not isinstance(value, list) or len(value) > 64
                or any(type(item) is not str or not item.strip() for item in value)):
            return None
        return sorted({item.strip().casefold() for item in value})

    devices = []
    for group in ("gpus", "npus"):
        rows = accelerators.get(group)
        for row in rows if isinstance(rows, list) else ():
            if not isinstance(row, Mapping) or row.get("backend") != backend:
                continue
            operations = reported(row.get("supported_operations"))
            precisions = reported(row.get("supported_precisions"))
            if operations is None and precisions is None:
                continue
            devices.append({
                "inventory_group": group,
                "inventory_index": row.get("inventory_index") if type(row.get("inventory_index")) is int else None,
                "supported_operations": operations, "supported_precisions": precisions,
                "required_operation": operation, "required_precision": precision,
                "operation_status": "reported_supported" if operation and operations is not None
                                    and operation in operations else "unknown",
                "precision_status": "reported_supported" if precision and precisions is not None
                                    and precision in precisions else "unknown",
                "runtime_available": row.get("runtime_available") if type(row.get("runtime_available")) is bool else None,
                "runtime_binding_verified": False,
            })
    if not devices:
        return unknown
    return {**unknown, "supported_operations": "reported_unverified"
            if any(row["supported_operations"] is not None for row in devices) else "unknown",
            "supported_precisions": "reported_unverified"
            if any(row["supported_precisions"] is not None for row in devices) else "unknown",
            "devices": devices}


def _publisher_reference(candidate: Mapping) -> dict | None:
    artifacts = candidate.get("artifact_provenance")
    if not isinstance(artifacts, (list, tuple)):
        return None
    matches = []
    for artifact in artifacts:
        if not isinstance(artifact, Mapping) or artifact.get("kind") != "model":
            continue
        repo, revision = artifact.get("repository"), artifact.get("revision")
        if type(repo) is str and type(revision) is str:
            reference = _PUBLISHER_REFERENCES.get((repo, revision))
            if reference is not None:
                matches.append(reference)
    if len(matches) != 1:
        return None
    reference = matches[0]
    return {**reference, "benchmarks": [dict(row) for row in reference["benchmarks"]],
            "scope": "publisher_original_model_reference_only",
            "artifact_identity_verified": False, "local_quality_verified": False,
            "comparison_limit": "Quantization, workload and runtime differ. Measure the same held-out suite before ranking."}


def _estimate_local_gguf(candidate: Mapping[str, Any], raw_path: str, model_root: Path, deadline: float) -> dict:
    """Inspect an explicitly named local GGUF header without loading or hashing weights.

    Size and filename do not authenticate the model. Estimates remain advisory
    until the installation owner verifies the pinned digest and actual placement.
    """
    unavailable = {"status": "unavailable", "identity_verified": False}
    if time.monotonic() >= deadline:
        return unavailable
    recipe = candidate.get("recipe", {})
    if not isinstance(recipe, Mapping):
        return unavailable
    context, slots = recipe.get("context_length"), recipe.get("parallel", 1)
    if type(context) is not int or type(slots) is not int:
        return unavailable
    artifacts = candidate.get("artifact_provenance", [])
    matches = [item for item in artifacts if isinstance(item, Mapping)
               and item.get("kind") == "model" and item.get("filename") == recipe.get("model_filename")]
    if len(matches) != 1 or matches[0].get("sha256") != recipe.get("model_sha256"):
        return unavailable
    try:
        path = Path(raw_path)
        if (not path.is_absolute() or not model_root.is_absolute() or not path.is_relative_to(model_root)
                or model_root.resolve(strict=True) != model_root or path.resolve(strict=True) != path
                or path.name != matches[0].get("filename") or path.suffix.casefold() != ".gguf"):
            return unavailable
        before = path.stat()
        if before.st_size != matches[0].get("size_bytes"):
            return unavailable
        from .backend_execution_identity import inspect_gguf_cpu_memory

        estimate = inspect_gguf_cpu_memory(path, context, slots=slots, deadline=deadline)
        after = path.stat()
        if (estimate is None or path.resolve(strict=True) != path
                or (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)):
            return unavailable
        return {"status": "gguf_header_estimate", "identity_verified": False, "estimate": estimate}
    except (OSError, ValueError, RuntimeError):
        return unavailable


def _configured_model_root(config: Mapping | None) -> Path | None:
    """Resolve the same central model root used by stock setup without creating it."""
    policy = config.get("recipe_discovery", {}) if isinstance(config, Mapping) else {}
    raw = (policy.get("models_root") if isinstance(policy, Mapping) else None) or os.environ.get(
        "LOCAL_AI_HUB_MODELS_ROOT"
    )
    if raw is None and sys.platform == "win32":
        raw = "C:/AI/models"
    if not isinstance(raw, (str, Path)) or not str(raw).strip() or str(raw).startswith(("\\\\", "//")):
        return None
    root = Path(raw)
    try:
        return root if root.is_absolute() and root.resolve() == root else None
    except (OSError, RuntimeError):
        return None


def _comparison_evidence(candidate: Mapping[str, Any]) -> dict:
    """Expose pinned references without treating historical claims as measurements."""
    def pinned_rows(value, fields):
        if not isinstance(value, (list, tuple)) or len(value) > 32:
            return []
        rows = []
        for item in value:
            if not isinstance(item, Mapping):
                continue
            digest = item.get("sha256")
            if (type(digest) is not str or len(digest) != 64
                    or any(char not in "0123456789abcdef" for char in digest)):
                continue
            rows.append({key: item[key] for key in fields if key in item
                         and type(item[key]) in (str, int)})
        return rows

    model = pinned_rows(candidate.get("artifact_provenance"),
                        ("kind", "filename", "size_bytes", "sha256", "repository", "revision"))
    cards = []
    for item in model:
        repository, revision = item.get("repository"), item.get("revision")
        if (type(repository) is str and re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", repository)
                and repository.split("/")[1] not in {".", ".."}
                and type(revision) is str and re.fullmatch(r"[0-9a-f]{40}", revision)):
            cards.append({"kind": item.get("kind"), "repository": repository, "revision": revision,
                          "url": f"https://huggingface.co/{repository}/blob/{revision}/README.md",
                          "publisher_identity_verified": False, "reviewed": False})
    distribution = candidate.get("runtime_distribution_manifest")
    runtime = pinned_rows(distribution.get("sources") if isinstance(distribution, Mapping) else None,
                          ("filename", "size_bytes", "sha256", "source_url", "source_revision", "attestation_url"))
    receipt = candidate.get("qualification_evidence")
    receipt = receipt if (type(receipt) is str and len(receipt) == 64
                          and all(char in "0123456789abcdef" for char in receipt)) else None
    scope = candidate.get("historical_evidence_scope")
    publisher = _publisher_reference(candidate)
    return {
        "publisher_reference_review": publisher,
        "model_artifact_references": model,
        "publisher_model_cards": cards,
        "runtime_documentation": list(_LLAMA_DOCS) if str(candidate.get("backend_id", "")).startswith("llama_cpp:") else [],
        "runtime_distribution_references": runtime,
        "historical_receipt_sha256": receipt,
        "historical_scope": scope if type(scope) is str else None,
        "historical_evidence_status": "reference_only" if receipt else "unavailable",
        "comparable_benchmark_status": "requires_verified_same_workload_measurements",
        "documentation_reviewed": publisher is not None,
        "documentation_review_scope": "original_model_card_only" if publisher else "unreviewed",
    }


def _declared_artifact_bytes(candidate: Mapping[str, Any]) -> int | None:
    artifacts = candidate.get("artifact_provenance")
    if not isinstance(artifacts, (list, tuple)) or not artifacts:
        return None
    sizes = [item.get("size_bytes") for item in artifacts if isinstance(item, Mapping)]
    if len(sizes) != len(artifacts) or any(type(size) is not int or size <= 0 for size in sizes):
        return None
    return sum(sizes)


def _estimate_local_cpu(candidate: Mapping[str, Any], raw_path: str, model_root: Path, deadline: float) -> dict:
    if not str(candidate.get("backend_id", "")).endswith(":cpu"):
        return {"status": "unavailable", "identity_verified": False}
    return _estimate_local_gguf(candidate, raw_path, model_root, deadline)


def _estimate_local_gpu(candidate: Mapping[str, Any], raw_path: str, model_root: Path, deadline: float) -> dict:
    """Estimate a single-GPU full-offload scenario, never actual device placement."""
    unavailable = {"status": "unavailable", "identity_verified": False}
    backend = str(candidate.get("backend_id", "")).split(":")
    recipe = candidate.get("recipe")
    artifacts = candidate.get("artifact_provenance")
    if (len(backend) != 3 or backend[0] != "llama_cpp" or backend[2] != "cuda"
            or not isinstance(recipe, Mapping) or type(recipe.get("gpu_layers")) is not int
            or recipe["gpu_layers"] < 99 or recipe.get("spec_type", "none") != "none"
            or recipe.get("mmproj_filename") or recipe.get("spec_draft_model_filename")
            or not isinstance(artifacts, (list, tuple)) or len(artifacts) != 1):
        return unavailable
    metadata = _estimate_local_gguf(candidate, raw_path, model_root, deadline)
    estimate = metadata.get("estimate")
    if metadata.get("status") != "gguf_header_estimate" or not isinstance(estimate, Mapping):
        return unavailable
    required = estimate.get("required_memory_bytes")
    if type(required) is not int or required <= 0:
        return unavailable
    return {
        "status": "gguf_full_offload_scenario",
        "identity_verified": False,
        "placement_verified": False,
        "estimated_vram_bytes": required,
        "header_estimate": dict(estimate),
        "assumptions": ["single_gpu_full_weight_and_cache_offload", "f16_kv_cache",
                        "weight_size_times_1_25_heuristic", "host_staging_memory_unknown"],
    }


def _operator_comparison(candidate: Mapping) -> dict | None:
    """Describe existing operator routes without granting execution or installation."""
    profile = candidate.get("source_profile_id")
    if profile != candidate.get("id"):
        return None
    routes = {
        "gemma-cpu-short-4k": ("evaluate_cpu_preprocessing_recipes", []),
        "nomic-notebook-cpu-batch8-t4": ("evaluate_cpu_embedding_recipes", ["--embedding"]),
        "qwen-cuda-short-q4-dflash2-n7": ("evaluate_cuda_preprocessing_recipes", ["--cuda"]),
        "qwen-cuda-long-q4-dflash2-n7": ("evaluate_cuda_preprocessing_recipes", ["--cuda"]),
    }
    if profile not in routes:
        return None
    action, flags = routes[profile]
    fields = ["comparison_id", "hardware_sha256", "memory_limit_mib", "arms",
              "stage_receipt_b64", "stage_receipt_sha256"]
    fields += ["dataset_json", "quality_floor"] if "--embedding" in flags else ["cases", "output_schema"]
    if "--cuda" in flags:
        fields += ["gpu_identity", "gpu_limit_mib"]
    return {
        "action": action,
        "baseline_recipe": dict(candidate.get("recipe", {})),
        "candidate_options": [{"id": option["id"], "parameters": dict(option["parameters"])}
                              for option in candidate.get("experiment_options", [])
                              if isinstance(option, Mapping) and type(option.get("id")) is str
                              and isinstance(option.get("parameters"), Mapping)],
        "request_fields": fields,
        "cli_template": ["python", "tools/recipe_preprocessing_execute.py", *flags,
                         "--request", "<reviewed-absolute-request-file>",
                         "--sha256", "<reviewed-request-sha256>", "--confirm"],
        "prerequisites": ["verify_runtime_syntax_and_candidate_options", "stage_pinned_pack_with_approval",
                          "verify_hardware_and_available_capacity", "obtain_explicit_operator_confirmation"],
        "execution_authorized": False, "installation_authorized": False,
    }


def _backend_contract_gap(candidate: Mapping, backend: str) -> dict | None:
    """Report exact source controls without treating them as qualified runtime options."""
    family = backend.split(":", 1)[0].casefold()
    if family == "basalt":
        from .basalt_distribution import STQ3_REFERENCE

        if candidate.get("model_id") == STQ3_REFERENCE["logical_model"]:
            controls = [
                {"name": name, "source": "basalt_distribution.registered_basalt_install_candidate.reference_settings",
                 "evidence": "reference_value_only_unverified"}
                for name in ("context_tokens", "kv", "spec", "resident_budget_gib", "ram_cap_bytes", "vram_cap_bytes")
            ]
            runtime_evidence = "Qwen4 STQ3 registered reference; not provisioned or physically qualified"
            source = "src/local_ai_hub/basalt_distribution.py:registered_basalt_install_candidate"
        else:
            controls = []
            runtime_evidence = "candidate-bound Basalt distribution manifest not found"
            source = "src/local_ai_hub/basalt_profiles.py and model candidate declaration"
    elif family == "magnitude":
        controls = [{
            "name": "context_tokens",
            "source": "ModelExecutionPolicy._configured_magnitude_context and MagnitudeOwnedService.configure_context",
            "evidence": "service_api_exists_candidate_support_unverified",
        }]
        runtime_evidence = "owned service API exists; per-candidate manifest and admission remain unverified"
        source = "src/local_ai_hub/model_policy.py and src/local_ai_hub/magnitude_service.py"
    else:
        return None
    return {
        "candidate_id": candidate.get("id"), "role": candidate.get("role"),
        "model_id": candidate.get("model_id"),
        "model_revision": candidate.get("revision", candidate.get("model_revision")),
        "artifact_kind": candidate.get("artifact_kind"), "artifact_sha256": candidate.get("artifact_sha256"),
        "backend_id": backend, "backend_family": family,
        "status": "backend_evidence_required", "source_contract": source,
        "runtime_evidence": runtime_evidence, "observed_controls": controls,
        "supported_runtime_parameters": [], "command_templates": [],
        "missing_evidence": ["candidate_bound_runtime_manifest", "runtime_parameter_syntax",
                             "same_workload_benchmark_receipt", "verified_device_placement",
                             "resource_estimate_for_this_candidate"],
        "advisory_schedule": [
            {"step": "verify_candidate_runtime_manifest_and_device_capabilities", "execution_authorized": False},
            {"step": "obtain_explicit_artifact_and_run_approval", "execution_authorized": False},
            {"step": "measure_repeated_same_workload_baseline", "execution_authorized": False},
            {"step": "benchmark_only_verified_single_parameter_changes", "execution_authorized": False},
        ],
        "execution_authorized": False, "installation_authorized": False, "activation_authorized": False,
    }


def _resource_assessment(estimate: Mapping, available: Mapping) -> dict:
    """Compare advisory peak estimates to reported free memory without claiming fit."""
    comparisons = {}
    for kind in ("ram", "vram"):
        required = estimate.get(f"{kind}_bytes")
        if type(required) is not int or required <= 0:
            continue
        free = None
        for unit, multiplier in (("mib", 1024**2), ("gib", 1024**3)):
            value = available.get(f"{kind}_{unit}")
            if type(value) is int and value >= 0:
                free = value * multiplier
                break
        comparisons[kind] = {
            "estimated_bytes": required, "reported_available_bytes": free,
            "estimated_headroom_bytes": None if free is None else free - required,
        }
    headroom = [row["estimated_headroom_bytes"] for row in comparisons.values()
                if row["estimated_headroom_bytes"] is not None]
    status = ("estimated_exceeds_available" if any(value < 0 for value in headroom) else
              "within_reported_estimate" if headroom else "unknown")
    return {"status": status, "comparisons": comparisons, "placement_verified": False}


def plan_discovery_alternatives(plan: Mapping[str, Any], candidates: list[dict], *,
                                preferred_model_ids: tuple[str, ...] = (),
                                local_model_paths: Mapping[str, str] | None = None,
                                model_config: Mapping | None = None) -> dict:
    """Rank declared alternatives only after the qualified path is exhausted."""
    if (not isinstance(preferred_model_ids, (list, tuple))
            or any(type(item) is not str or not item.strip() for item in preferred_model_ids)):
        raise ValueError("recipe_preferred_model_ids_invalid")
    if plan.get("baseline") is not None:
        return {"status": "qualified_path_available", "alternatives": [], "execution_authorized": False}
    preference_source = "caller" if preferred_model_ids else "none"
    if not preferred_model_ids:
        guidance = plan.get("fallback_guidance")
        nearest = guidance.get("nearest_qualified_recipes", []) if isinstance(guidance, Mapping) else []
        if isinstance(nearest, list):
            preferred_model_ids = tuple(dict.fromkeys(
                row["model_id"] for row in nearest if isinstance(row, Mapping)
                and type(row.get("model_id")) is str and row["model_id"].strip()
                and row.get("qualification_evidence") in ("candidate_declared", "signed_verified")
            ))
        if preferred_model_ids:
            preference_source = ("verified_qualified_recipes" if any(
                isinstance(row, Mapping) and row.get("qualification_evidence") == "signed_verified"
                for row in nearest) else "declared_qualified_recipes")
    rejected = {row["candidate_id"]: row.get("reasons", []) for row in plan.get("rejected_candidates", [])}
    # CLI and HTTP can rebuild this advisory after loading local evidence. Keep
    # the pinned role reference here so an empty stock catalog still explains
    # the exact backend gap, without making it an experiment candidate.
    role_candidate = plan.get("selected_role_candidate_reference")
    if isinstance(role_candidate, Mapping):
        role_candidate_id = f"selected-role:{role_candidate['tier_id']}"
        exact_identity_present = any(
            candidate.get("model_id") == role_candidate.get("model_id")
            and candidate.get("artifact_sha256") == role_candidate.get("artifact_sha256")
            and candidate.get("revision", candidate.get("model_revision")) == role_candidate.get("revision")
            and type(candidate.get("backend_id")) is str
            and candidate["backend_id"].split(":", 1)[0].casefold() == role_candidate["provider"].casefold()
            for candidate in candidates
        )
        if not exact_identity_present and not any(candidate.get("id") == role_candidate_id for candidate in candidates):
            candidates = [*candidates, {
                "id": role_candidate_id,
                "role": role_candidate["role"],
                "model_id": role_candidate["model_id"],
                "revision": role_candidate["revision"],
                "artifact_kind": role_candidate["artifact_kind"],
                "artifact_sha256": role_candidate["artifact_sha256"],
                "backend_id": f"{role_candidate['provider']}:unverified",
                "qualification_status": "candidate",
                "runtime_identity": None,
                "recipe": {},
            }]
            rejected[role_candidate_id] = ["candidate_not_qualified"]
    guidance = plan.get("fallback_guidance")
    fingerprints = {}
    if isinstance(guidance, Mapping):
        for row in guidance.get("candidates", []):
            if isinstance(row, Mapping) and isinstance(row.get("runtime_fingerprint"), Mapping):
                evidence = row["runtime_fingerprint"]
                if evidence.get("status") == "runtime_syntax_observed":
                    fingerprints[row.get("candidate_id")] = evidence

    def runtime_evidence(candidate_id, candidate):
        observed = fingerprints.get(candidate_id, {})
        return {
            "status": observed.get("status", "not_observed"), "confidence": "syntax_only" if observed else "unknown",
            "sha256": observed.get("sha256"), "declared_identity": candidate.get("runtime_identity"),
            **({key: observed[key] for key in ("digest_kind", "runtime_roster_sha256", "manifest_sha256",
                                               "device_placement_verified") if key in observed} if observed else {}),
        }

    benchmark = plan.get("benchmark", {})
    groups = benchmark.get("candidate_schedules", []) if isinstance(benchmark, Mapping) else []
    schedules = ([row.get("schedule", []) for row in groups if isinstance(row, Mapping)]
                 if isinstance(groups, list) else [])
    if not schedules and isinstance(benchmark, Mapping):
        schedules = [benchmark.get("schedule", [])]
    alternatives, excluded, capability_evidence_gaps, backend_evidence_gaps = [], [], [], []
    for candidate in candidates:
        cid = candidate["id"]
        backend = str(candidate.get("backend_id", ""))
        reasons = list(rejected.get(cid, []))
        missing_capabilities = sorted({
            reason.partition(":")[2] for reason in reasons
            if reason.startswith("missing_capability:") and reason.partition(":")[2]
        })
        missing_resources = sorted({
            reason.partition(":")[2] for reason in reasons
            if reason.startswith("resource_unreported:") and reason.partition(":")[2]
        })
        missing_runtime_evidence = sorted({
            reason for reason in reasons if reason == "runtime_distribution_platform_unreported"
        })
        # A qualification gap alone is actionable. Hardware, role and unknown
        # capability failures must be resolved before proposing a run.
        blockers = [reason for reason in reasons if reason != "candidate_not_qualified"]
        if ("candidate_not_qualified" in reasons and "qualification_status" in candidate
                and candidate["qualification_status"] != "candidate"):
            blockers.append("qualification_status_not_candidate")
        if "vulkan" in backend.casefold() or not backend.startswith("llama_cpp:"):
            blockers.append("backend_not_supported_for_discovery")
        if blockers:
            excluded.append({"candidate_id": cid, "reasons": sorted(set(blockers))})
            backend_gap = _backend_contract_gap(candidate, backend)
            if backend_gap is not None and "vulkan" not in backend.casefold():
                backend_evidence_gaps.append(backend_gap)
            unknown_blockers = (
                {f"missing_capability:{name}" for name in missing_capabilities}
                | {f"resource_unreported:{name}" for name in missing_resources}
                | set(missing_runtime_evidence)
            )
            if (unknown_blockers and set(blockers) == unknown_blockers
                    and candidate.get("qualification_status", "candidate") == "candidate"):
                next_actions = []
                if missing_capabilities:
                    next_actions.append("verify_capability_evidence")
                if missing_resources:
                    next_actions.append("measure_available_resources")
                if missing_runtime_evidence:
                    next_actions.append("verify_runtime_platform")
                next_actions.append("rebuild_recipe_discovery_plan")
                capability_evidence_gaps.append({
                    "candidate_id": cid,
                    "model_id": candidate.get("model_id"),
                    "backend_id": backend,
                    "status": "unknown",
                    "confidence": "unknown",
                    "resource_estimate": {
                        "artifact_bytes": _declared_artifact_bytes(candidate),
                        "ram_bytes": None, "vram_bytes": None, "status": "artifact_size_only",
                    },
                    "candidate_declaration": {
                        "recipe": dict(candidate.get("recipe", {}))
                        if isinstance(candidate.get("recipe", {}), Mapping) else {},
                        "minimum_requirements": dict(candidate.get("min_resources", {}))
                        if isinstance(candidate.get("min_resources", {}), Mapping) else {},
                        "runtime_identity": candidate.get("runtime_identity"),
                        "evidence": "candidate_declared_unverified",
                    },
                    "hardware_evidence": {
                        "capability_status": dict(plan.get("hardware", {}).get("capability_status", {}))
                        if isinstance(plan.get("hardware"), Mapping)
                        and isinstance(plan["hardware"].get("capability_status"), Mapping) else {},
                        "static_capabilities": list(plan.get("hardware", {}).get("static_capabilities", []))
                        if isinstance(plan.get("hardware"), Mapping)
                        and isinstance(plan["hardware"].get("static_capabilities"), list) else [],
                        "available_resources": dict(plan.get("hardware", {}).get("available_resources", {}))
                        if isinstance(plan.get("hardware"), Mapping)
                        and isinstance(plan["hardware"].get("available_resources"), Mapping) else {},
                        "snapshot_reference": "hardware_evidence.snapshot",
                        "physical_device_verified": False,
                    },
                    "runtime_fingerprint_evidence": runtime_evidence(cid, candidate),
                    "missing_capabilities": missing_capabilities,
                    "missing_resources": missing_resources,
                    "missing_runtime_evidence": missing_runtime_evidence,
                    "qualification_needed": "candidate_not_qualified" in reasons,
                    "runnable": False,
                    "next_actions": next_actions,
                    "optimization_plan": {
                        "status": "blocked_pending_capability_evidence",
                        "confidence": "unknown",
                        "baseline": {
                            "recipe": dict(candidate.get("recipe", {}))
                            if isinstance(candidate.get("recipe", {}), Mapping) else {},
                            "qualification": "unqualified_candidate_declaration",
                        },
                        "supported_parameters": list(candidate.get("runtime_supported_parameters", []))
                        if isinstance(candidate.get("runtime_supported_parameters", []), list) else [],
                        "parameter_evidence": "candidate_declared_unverified",
                        "verification": {
                            "suite": benchmark.get("suite") if isinstance(benchmark, Mapping) else None,
                            "workload_identity_status": benchmark.get("workload_identity_status", "unknown")
                            if isinstance(benchmark, Mapping) else "unknown",
                            "workload_identity_fields_missing": list(
                                benchmark.get("workload_identity_fields_missing", [])
                            ) if isinstance(benchmark, Mapping)
                            and isinstance(benchmark.get("workload_identity_fields_missing", []), list) else [],
                            "comparison_rule": benchmark.get("comparison_rule")
                            if isinstance(benchmark, Mapping) else None,
                            "required_metrics": list(benchmark.get("required_metrics", []))
                            if isinstance(benchmark, Mapping)
                            and isinstance(benchmark.get("required_metrics", []), list) else [],
                            "optional_metrics": list(benchmark.get("optional_metrics", []))
                            if isinstance(benchmark, Mapping)
                            and isinstance(benchmark.get("optional_metrics", []), list) else [],
                            "measurement_method": dict(benchmark.get("measurement_method", {}))
                            if isinstance(benchmark, Mapping)
                            and isinstance(benchmark.get("measurement_method", {}), Mapping) else {},
                            "acceptance": list(benchmark.get("acceptance", []))
                            if isinstance(benchmark, Mapping)
                            and isinstance(benchmark.get("acceptance", []), list) else [],
                            "source": "hub_recipe_discovery_benchmark_contract",
                        },
                        "proposed_experiments": [
                            {
                                "id": item.get("id"),
                                "parameters": dict(item.get("parameters", {})),
                                "expected_gain": item.get("expected_gain", 0),
                                "expected_benefit": item.get("expected_benefit"),
                                "risks": list(item.get("risks", []))
                                if isinstance(item.get("risks", []), list) else [],
                                "requires_approval": True,
                                "evidence": "candidate_declared_unverified",
                            }
                            for item in candidate.get("experiment_options", [])
                            if isinstance(item, Mapping) and isinstance(item.get("parameters"), Mapping)
                            and item["parameters"]
                            and isinstance(candidate.get("runtime_supported_parameters"), (list, tuple))
                            and all(key in candidate["runtime_supported_parameters"]
                                    for key in item["parameters"])
                            and item.get("requires_approval") is True
                        ] if isinstance(candidate.get("experiment_options", []), list) else [],
                        "steps": [
                            {"action": "verify_capability_evidence", "status": "required",
                             "items": missing_capabilities},
                            {"action": "measure_available_resources", "status": "required",
                             "items": missing_resources},
                            *([{"action": "verify_runtime_platform", "status": "required",
                                "items": missing_runtime_evidence}] if missing_runtime_evidence else []),
                            {"action": "rebuild_recipe_discovery_plan", "status": "after_evidence"},
                            {"action": "measure_repeated_baseline", "status": "after_runtime_qualification",
                             "metrics": list(benchmark.get("required_metrics", [])),
                             "optional_metrics": list(benchmark.get("optional_metrics", [])),
                             "measurement_method": dict(benchmark.get("measurement_method", {}))},
                            {"action": "benchmark_supported_single_parameter_changes",
                             "status": "after_baseline", "compare_same_workload_seed_and_context": True},
                        ],
                        "execution_authorized": False,
                        "qualification_claimed": False,
                    },
                })
            continue
        artifacts = candidate.get("artifact_provenance", [])
        sizes = [item.get("size_bytes") for item in artifacts if isinstance(item, Mapping)]
        weight_bytes = sum(sizes) if sizes and all(type(n) is int and n > 0 for n in sizes) else None
        model_id = candidate.get("model_id")
        alternatives.append({
            "candidate_id": cid, "model_id": model_id, "backend_id": backend,
            "reuses_preferred_model": model_id in preferred_model_ids,
            "qualification_needed": "candidate_not_qualified" in reasons,
            "documentation": list(_LLAMA_DOCS),
            "resource_estimate": {"artifact_bytes": weight_bytes, "ram_bytes": None,
                                  "vram_bytes": None, "status": "artifact_size_only"},
            "minimum_requirements": dict(candidate.get("min_resources", {}))
            if isinstance(candidate.get("min_resources", {}), Mapping) else {},
            "recipe": dict(candidate.get("recipe", {})),
            "runtime_supported_parameters": list(candidate.get("runtime_supported_parameters", [])),
            "runtime_parameter_evidence": "candidate_declared_unverified",
            "runtime_fingerprint_evidence": runtime_evidence(cid, candidate),
            "runtime_syntax_evidence": [
                {"experiment_id": item.get("experiment_id"), "kind": item.get("kind"),
                 "command_template": item.get("command_template"), "state": "syntax_only"}
                for schedule in schedules if isinstance(schedule, list)
                for item in schedule if isinstance(item, Mapping)
                and item.get("candidate_id") == cid and item.get("runtime_command_state") == "syntax_only"
                and isinstance(item.get("command_template"), list)
            ],
            "hardware_execution_evidence": {
                "supported_operations": "unknown",
                "supported_precisions": "unknown",
                "device_placement": "unverified",
            },
            "next_actions": ["verify_runtime_and_device_capabilities", "estimate_peak_memory",
                             "obtain_artifact_and_execution_approval", "measure_repeated_baseline"],
        })
    by_id = {candidate["id"]: candidate for candidate in candidates}
    for row in [*alternatives, *capability_evidence_gaps]:
        candidate = by_id[row["candidate_id"]]
        row["hardware_execution_evidence"] = _hardware_execution_evidence(plan, candidate)
        row["comparison_evidence"] = _comparison_evidence(candidate)
        operator = _operator_comparison(candidate)
        if operator is not None:
            row["operator_comparison"] = operator
    if local_model_paths is not None:
        if (not isinstance(local_model_paths, Mapping) or len(local_model_paths) > 16
                or any(type(k) is not str or type(v) is not str for k, v in local_model_paths.items())):
            raise ValueError("recipe_local_model_paths_invalid")
        deadline = time.monotonic() + 2.0
        model_root = _configured_model_root(model_config)
        by_id = {candidate["id"]: candidate for candidate in candidates}
        for row in [*alternatives, *capability_evidence_gaps]:
            path = local_model_paths.get(row["candidate_id"])
            if path is not None:
                metadata = (_estimate_local_cpu(by_id[row["candidate_id"]], path, model_root, deadline)
                            if model_root is not None else {"status": "model_root_unconfigured", "identity_verified": False})
                row["resource_estimate"]["local_cpu_metadata"] = metadata
                estimate = metadata.get("estimate") if metadata.get("status") == "gguf_header_estimate" else None
                peak_ram = estimate.get("required_memory_bytes") if isinstance(estimate, Mapping) else None
                if type(peak_ram) is int and peak_ram > 0:
                    row["resource_estimate"]["ram_bytes"] = peak_ram
                    row["resource_estimate"]["status"] = "gguf_header_estimate_advisory"
                elif model_root is not None and str(by_id[row["candidate_id"]].get("backend_id", "")).endswith(":cuda"):
                    gpu = _estimate_local_gpu(by_id[row["candidate_id"]], path, model_root, deadline)
                    row["resource_estimate"]["local_gpu_metadata"] = gpu
                    if gpu.get("status") == "gguf_full_offload_scenario":
                        row["resource_estimate"]["vram_bytes"] = gpu["estimated_vram_bytes"]
                        row["resource_estimate"]["status"] = "gguf_full_offload_scenario_advisory"
    hardware = plan.get("hardware")
    available = hardware.get("available_resources", {}) if isinstance(hardware, Mapping) else {}
    if not isinstance(available, Mapping):
        available = {}
    for row in [*alternatives, *capability_evidence_gaps]:
        assessment = _resource_assessment(row["resource_estimate"], available)
        row["resource_assessment"] = assessment
        if assessment["status"] == "estimated_exceeds_available" and row in alternatives:
            row["next_actions"] = ["review_memory_estimate_and_placement",
                                   *row["next_actions"]]

    alternatives.sort(key=lambda row: (
        row["resource_assessment"]["status"] == "estimated_exceeds_available",
        not row["reuses_preferred_model"],
        row["resource_estimate"]["ram_bytes"] is None,
        row["resource_estimate"]["ram_bytes"]
        if type(row["resource_estimate"]["ram_bytes"]) is int
        else row["resource_estimate"]["artifact_bytes"] is None,
        row["resource_estimate"]["ram_bytes"]
        if type(row["resource_estimate"]["ram_bytes"]) is int
        else row["resource_estimate"]["artifact_bytes"] or 0,
        row["candidate_id"],
    ))
    status = ("qualification_required" if alternatives else
              "capability_evidence_required" if capability_evidence_gaps else
              "backend_evidence_required" if backend_evidence_gaps else
              "no_suitable_alternative")
    return {"status": status, "model_preference_source": preference_source,
            "next_actions": [
                "inspect_local_runtime_and_model_inventory",
                "compare_compatible_formats_of_approved_models",
                "check_official_backend_support_for_role_and_device",
                "estimate_peak_memory_and_rebuild_discovery_plan",
            ] if status in {"no_suitable_alternative", "backend_evidence_required"} else [],
            "alternatives": alternatives, "excluded": sorted(excluded, key=lambda row: row["candidate_id"]),
            "capability_evidence_gaps": sorted(capability_evidence_gaps, key=lambda row: row["candidate_id"]),
            "backend_evidence_gaps": sorted(backend_evidence_gaps, key=lambda row: row["candidate_id"]),
            "capability_recipe_matrix": capability_recipe_matrix(),
            "execution_authorized": False, "installation_authorized": False, "activation_authorized": False}
