"""Exact CUDA preprocessing experiment presets, not production qualification.

Explicit profiles select measured runtime variants without activating a role or
choosing a fallback. The two sidecars are not interchangeable with embedded MTP.
"""
from __future__ import annotations

from typing import Any

# This digest pins the executable wrapper, not its DLL/runtime closure. A
# separate packaging/loaded-module witness is required for qualification.
RUNNER_SHA256 = "1a67aa96bbe7d7bf1f3803f8bf754089b3a5bce6d4fa32f297febc4795e31eeb"
RUNNER_CAPABILITY = "preprocessing-short-spec-runtime:" + RUNNER_SHA256

_COMMON = {
    "context_length": 4096,
    "parallel": 1,
    "gpu_layers": 99,
    "cache_type_k": "f16",
    "cache_type_v": "f16",
    "flash_attention": "on",
    "spec_draft_gpu_layers": 99,
    "spec_draft_cache_type_k": "f16",
    "spec_draft_cache_type_v": "f16",
    "spec_draft_p_min": 0.0,
    "spec_draft_sampling": "greedy",
    "reasoning": "off",
    "reasoning_budget": 0,
}

_EXPERIMENTS = {
    "qwen3.5:4b-q4_K_M": {
        "model_filename": "Qwen3.5-4B-Q4_K_M.gguf",
        "model_sha256": "217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14",
        "spec_type": "draft-dflash2",
        "spec_draft_model_filename": "qwen3.5-4b-dflash2-Q4_K_M.gguf",
        "spec_draft_model_sha256": "1f9d639423cf61dc38ced018e6ba37c9549859ef4832240304c506e2a4653636",
        "spec_draft_n_max": 7,
    },
    "gemma4:e2b-it-qat-q4_0": {
        "model_filename": "gemma-4-E2B_q4_0-it.gguf",
        "model_sha256": "fa401b55b07ee70a54c6dae3903c783a6e65064312529ea57175cb5f8dec6634",
        "spec_type": "draft-mtp",
        "spec_draft_model_filename": "mtp-gemma-4-E2B-it-Q4_0.gguf",
        "spec_draft_model_sha256": "718d3a44057924d5840c65a0aeedf7929366adeeda92a2006955ccabaf645ef4",
        "spec_draft_n_max": 3,
    },
}

# A named profile is an explicit operator choice. In particular a failed Q4
# candidate does not select F16 or a shorter context on its own. Preserve the
# original unmarked short-F16 contract for source compatibility.
_PROFILE_KEY = "preprocessing_speculative_profile"
_PROFILES = {
    "qwen3.5:4b-q4_K_M": {
        "short-q4": (4096, "q4_0", 7, 256, 128),
        "short-f16": (4096, "f16", 7, 256, 128),
        "long-q4": (65536, "q4_0", 7, 512, 512),
    },
    "gemma4:e2b-it-qat-q4_0": {
        "short-q4": (4096, "q4_0", 4, 256, 128),
        "short-f16": (4096, "f16", 3, 256, 128),
        "long-q4": (65536, "q4_0", 4, 512, 512),
    },
}
_PROFILE_CAPABILITIES = {
    "--ctx-size", "--n-gpu-layers", "--threads", "--threads-batch",
    "--batch-size", "--ubatch-size", "--load-mode", "--lazy-mode", "--fit",
    "--context-shift", "--no-context-shift",
}

# Only these explicitly requested controls select the strict experiment lane.
# Existing embedded MTP and ordinary DFlash config remain unchanged.
_OPTION_KEYS = {
    "spec_draft_gpu_layers": "spec-draft-ngl",
    "spec_draft_cache_type_k": "spec-draft-type-k",
    "spec_draft_cache_type_v": "spec-draft-type-v",
    "spec_draft_p_min": "spec-draft-p-min",
    "spec_draft_sampling": "spec-draft-sampling",
    "reasoning": "reasoning",
    "reasoning_budget": "reasoning-budget",
}

def short_speculation_requested(entry: dict[str, Any]) -> bool:
    return _PROFILE_KEY in entry or any(
        key.startswith("spec_draft_") and key in entry for key in _OPTION_KEYS
    ) or (
        entry.get("spec_type") == "draft-mtp" and entry.get("spec_draft_model_filename") is not None
    )


def allows_target_only_sizing(entry: dict[str, Any]) -> bool:
    """Incomplete pairs cannot use a single-model memory estimate or credit."""
    return (
        entry.get("spec_type", "none") == "none"
        and entry.get("spec_draft_model_filename") is None
        and entry.get("spec_draft_model_sha256") is None
        and not short_speculation_requested(entry)
    )


def short_speculation_parameters(logical: str, *, profile: str | None = None) -> dict[str, Any]:
    """Return fresh pinned parameters for an explicit experiment, not a role."""
    if logical not in _EXPERIMENTS:
        raise ValueError("No pinned preprocessing speculation experiment")
    parameters = {**_COMMON, **_EXPERIMENTS[logical]}
    if profile is None:
        return parameters
    if type(profile) is not str or profile not in _PROFILES[logical]:
        raise ValueError("Unknown pinned preprocessing speculation profile")
    context, cache, depth, batch, ubatch = _PROFILES[logical][profile]
    parameters.update({
        _PROFILE_KEY: profile,
        "context_length": context,
        "cache_type_k": cache, "cache_type_v": cache,
        "spec_draft_cache_type_k": cache, "spec_draft_cache_type_v": cache,
        "spec_draft_n_max": depth,
        "batch_size": batch, "ubatch_size": ubatch,
        "threads": 2, "threads_batch": 2,
        "load_mode": "mmap", "lazy_mode": "auto", "fit": "off",
        "context_shift": False,
    })
    return parameters


def short_speculation_options(logical: str, entry: dict[str, Any]) -> dict[str, str] | None:
    if not short_speculation_requested(entry):
        return None
    profile = entry.get(_PROFILE_KEY)
    if _PROFILE_KEY in entry and type(profile) is not str:
        raise ValueError("Invalid pinned preprocessing speculation profile")
    expected = short_speculation_parameters(logical, profile=profile)
    for key, value in expected.items():
        actual = entry.get(key)
        # bool must not be accepted as integer/float; TOML zero may be int.
        compatible = (type(actual) in {int, float} if key == "spec_draft_p_min"
                      else type(actual) is type(value))
        if not compatible or actual != value:
            raise ValueError(f"Short preprocessing speculation requires pinned {logical}.{key}")
    if (entry.get("mmproj_filename") is not None or type(entry.get("parallel", 1)) is not int
            or entry.get("parallel", 1) != 1):
        raise ValueError("Short preprocessing speculation requires text-only, one-slot route")
    options = {option: str(entry[key]) for key, option in _OPTION_KEYS.items()}
    if profile is not None:
        # Keep the measured stock host/weight placement and fixed context.
        # These optional generic controls must not change this named variant.
        if (any(entry.get(key) is not None and entry.get(key) is not False
                for key in ("no_host", "no_repack", "moe_cache_fit"))
                or any(entry.get(key) is not None and
                       (type(entry[key]) is not int or entry[key] != 0)
                       for key in ("n_cpu_moe", "moe_cache_mib"))
                or entry.get("moe_cache_cpu_share") is not None
                or entry.get("moe_vram_reserve_mib") is not None):
            raise ValueError("Pinned preprocessing profile disallows conflicting runtime overrides")
        # b13584 preset boolean parsing maps false to --no-context-shift.
        options["context-shift"] = "false"
    return options


def require_short_speculation_capabilities(
    entry: dict[str, Any], options: dict[str, str], supported: frozenset[str] | None
) -> None:
    required = {
        RUNNER_CAPABILITY, "spec-type:" + entry["spec_type"],
        "--spec-type", "--model-draft", "--spec-draft-n-max",
        "--cache-type-k", "--cache-type-v", "--flash-attn", "--parallel", "--no-models-autoload",
        *("--" + key for key in options),
    }
    if _PROFILE_KEY in entry:
        required |= _PROFILE_CAPABILITIES
    missing = required - (supported if supported is not None else frozenset())
    if missing:
        raise ValueError("Pinned short preprocessing speculation runner capabilities unavailable: "
                         + ", ".join(sorted(missing)))
