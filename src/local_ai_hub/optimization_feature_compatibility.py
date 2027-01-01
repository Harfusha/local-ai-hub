"""Typed, non-executing feature compatibility for matched optimization experiments.

This gate consumes already verified declarations; it does not discover hardware,
probe an executable, select a provider, modify settings, or qualify a candidate.
In particular, the fallback/minimum surface from _runner_options is not a
verified native declaration. A caller must bind actual evidence separately.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any

from .managed_routes import is_vulkan_model_library
from .model_capability_matrix import execution_identity
from .preprocessing_speculative_presets import RUNNER_CAPABILITY, RUNNER_SHA256, short_speculation_parameters


class Backend(str, Enum):
    LLAMA_CPU = "llama.cpp-cpu"
    LLAMA_CUDA = "llama.cpp-cuda"
    LLAMA_SYCL = "llama.cpp-sycl"
    LLAMA_OPENVINO_ARC = "llama.cpp-openvino-arc"
    LLAMA_OPENVINO_NPU = "llama.cpp-openvino-npu"
    BASALT_CUDA = "basalt-cuda"
    MAGNITUDE_CUDA = "magnitude-cuda"
    UNKNOWN = "unknown"


class ModelFamily(str, Enum):
    GEMMA4 = "gemma4"
    QWEN35 = "qwen3.5"
    QWEN36 = "qwen3.6"
    QWEN4 = "qwen4"
    MINICPM5 = "minicpm5"
    NOMIC_V2_MOE = "nomic-v2-moe"
    INKLING2 = "inkling2"
    DORY2 = "dory2"
    NEMOCHONK = "nemochonk"
    UNKNOWN = "unknown"


class Architecture(str, Enum):
    DENSE = "dense"
    HYBRID = "hybrid"
    MOE = "moe"
    HYBRID_MOE = "hybrid-moe"
    UNKNOWN = "unknown"


class Role(str, Enum):
    TEXT = "text"
    PREPROCESS = "preprocess"
    VISION = "vision"
    EMBEDDING = "embedding"
    TRANSCRIPTION = "transcription"
    TTS = "tts"
    UNKNOWN = "unknown"


class Observation(str, Enum):
    VERIFIED_NATIVE = "verified_native"
    PINNED_MINIMUM = "pinned_minimum"
    UNKNOWN = "unknown"


class Feature(str, Enum):
    SPECULATION = "spec_type"
    KV_K = "cache_type_k"
    KV_V = "cache_type_v"
    FLASH_ATTENTION = "flash_attention"
    PROMPT_CACHE = "prompt_cache_mib"
    MOE_GPU_CACHE = "moe_cache_mib"
    MOE_RAM_CACHE = "moe_ram_cache_mib"
    MOE_PREFETCH = "moe_prefetch"
    PRECISION = "precision"
    NPU_COMPILER_DQ = "openvino_compiler_dynamic_quantization"
    NPU_PLUGIN_DQ = "openvino_plugin_dynamic_quantization"


FeatureValue = str | int | bool


@dataclass(frozen=True)
class FeatureSetting:
    feature: Feature
    value: FeatureValue


@dataclass(frozen=True)
class ExecutionScope:
    execution: Mapping[str, Any]
    backend: Backend
    device: str
    host_fingerprint: str
    device_fingerprint: str
    runtime_revision: str
    runner_sha256: str
    runtime_artifact_sha256: str


@dataclass(frozen=True)
class ModelFeatureEvidence:
    model_digest: str
    logical_model: str
    family: ModelFamily
    architecture: Architecture
    role: Role
    declared_values: tuple[FeatureSetting, ...]
    draft_artifact_sha256: str | None = None


@dataclass(frozen=True)
class BackendFeatureEvidence:
    scope: ExecutionScope
    observation: Observation
    flags: frozenset[str]
    declared_values: tuple[FeatureSetting, ...]


@dataclass(frozen=True)
class Recommendation:
    reason: str
    missing_flags: tuple[str, ...] = ()
    requires_fresh_compiled_cache: bool = False

    @property
    def eligible_for_matched_experiment(self) -> bool:
        return self.reason == "eligible_for_matched_experiment"

    @property
    def runnable(self) -> bool:
        return False

    @property
    def promotion_allowed(self) -> bool:
        return False


_LLAMA = frozenset({
    Backend.LLAMA_CPU, Backend.LLAMA_CUDA, Backend.LLAMA_SYCL,
    Backend.LLAMA_OPENVINO_ARC, Backend.LLAMA_OPENVINO_NPU,
})
_OPENVINO = frozenset({Backend.LLAMA_OPENVINO_ARC, Backend.LLAMA_OPENVINO_NPU})
_GENERATION = frozenset({Role.TEXT, Role.PREPROCESS, Role.VISION})
_GENERATION_ONLY = frozenset({Feature.SPECULATION, Feature.KV_K, Feature.KV_V, Feature.PROMPT_CACHE})
_MOE = frozenset({Architecture.MOE, Architecture.HYBRID_MOE})
_MOE_FEATURES = frozenset({Feature.MOE_GPU_CACHE, Feature.MOE_RAM_CACHE, Feature.MOE_PREFETCH})
_DQ = frozenset({Feature.NPU_COMPILER_DQ, Feature.NPU_PLUGIN_DQ})
_GRAPH_SETTINGS = frozenset({Feature.SPECULATION, Feature.KV_K, Feature.KV_V, Feature.FLASH_ATTENTION, *_DQ})
_KV_TYPES = frozenset({"f16", "q4_0", "q4_1", "iq4_nl"})
_SPEC_TYPES = frozenset({"none", "draft-mtp", "draft-dflash", "draft-dflash2"})
_FLAGS = {
    Feature.KV_K: frozenset({"--cache-type-k"}),
    Feature.KV_V: frozenset({"--cache-type-v"}),
    Feature.FLASH_ATTENTION: frozenset({"--flash-attn"}),
    Feature.PROMPT_CACHE: frozenset({"--cache-ram"}),
    Feature.MOE_GPU_CACHE: frozenset({"--moe-cache-mib"}),
    Feature.MOE_RAM_CACHE: frozenset({"env:LLAMA_MOE_RAM_CACHE_MIB"}),
    # These are explicit owner-observed environment/property declarations, not
    # tokens synthesized from --help. An absent current mapping remains blocked.
    Feature.NPU_COMPILER_DQ: frozenset({
        "env:GGML_OPENVINO_NPU_CONFIG", "openvino-property:NPU_COMPILER_DYNAMIC_QUANTIZATION",
    }),
    Feature.NPU_PLUGIN_DQ: frozenset({
        "env:GGML_OPENVINO_NPU_CONFIG", "openvino-property:NPUW_DQ",
    }),
}
_PINNED_SPEC_FAMILIES = {
    "gemma4:e2b-it-qat-q4_0": ModelFamily.GEMMA4,
    "qwen3.5:4b-q4_K_M": ModelFamily.QWEN35,
}


def _digest(value: Any) -> bool:
    return type(value) is str and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _text(value: Any) -> bool:
    return type(value) is str and 0 < len(value) <= 256 and value == value.strip() and "\0" not in value


def _device_provider_matches(scope: ExecutionScope, provider: str) -> bool:
    device = scope.device.casefold()

    def numbered(prefix: str) -> bool:
        suffix = device[len(prefix):]
        return device.startswith(prefix) and suffix.isascii() and suffix.isdigit()

    if scope.backend == Backend.LLAMA_CPU:
        return provider == "llama.cpp-cpu" and device in {"cpu", "none"}
    if scope.backend == Backend.LLAMA_CUDA:
        return provider == "llama.cpp-cuda" and (numbered("cuda:") or numbered("cuda"))
    if scope.backend == Backend.LLAMA_SYCL:
        return provider == "llama.cpp-sycl" and numbered("sycl")
    if scope.backend in _OPENVINO:
        # A numbered alias does not identify a physical accelerator. The backend
        # and device fingerprint must be supplied by the actual owner witness.
        physical_prefix = "gpu." if scope.backend == Backend.LLAMA_OPENVINO_ARC else "npu."
        return provider in {"llama.cpp-openvino", scope.backend.value} and (numbered("openvino") or numbered(physical_prefix))
    return provider == scope.backend.value and device not in {"auto", "unknown", "default"}


def _scope_key(scope: ExecutionScope) -> tuple[Any, ...] | None:
    if not isinstance(scope, ExecutionScope) or not isinstance(scope.backend, Backend) or scope.backend == Backend.UNKNOWN:
        return None
    identity = execution_identity(scope.execution)
    if (identity is None or not _digest(identity.get("model_digest"))
            or not _text(scope.device) or not _text(scope.runtime_revision)
            or not _device_provider_matches(scope, identity["provider"])
            or not all(_digest(value) for value in (scope.host_fingerprint, scope.device_fingerprint,
                                                     scope.runner_sha256, scope.runtime_artifact_sha256))):
        return None
    return (tuple(sorted(identity.items())), scope.backend, scope.device, scope.host_fingerprint,
            scope.device_fingerprint, scope.runtime_revision, scope.runner_sha256, scope.runtime_artifact_sha256)


def _is_vulkan(scope: Any) -> bool:
    if not isinstance(scope, ExecutionScope):
        return False
    identity = scope.execution if isinstance(scope.execution, Mapping) else {}
    return any(is_vulkan_model_library(value) for value in (scope.backend, scope.device, identity.get("provider")))


def _valid_value(feature: Feature, value: Any) -> bool:
    if feature == Feature.SPECULATION:
        return type(value) is str and value in _SPEC_TYPES
    if feature in {Feature.KV_K, Feature.KV_V}:
        return type(value) is str and value in _KV_TYPES
    if feature == Feature.FLASH_ATTENTION:
        return type(value) is str and value in {"auto", "on", "off"}
    if feature == Feature.PROMPT_CACHE:
        return type(value) is int and 0 <= value <= 8192
    if feature == Feature.MOE_GPU_CACHE:
        return type(value) is int and 0 <= value <= 262144
    if feature == Feature.MOE_RAM_CACHE:
        return type(value) is int and value >= 0
    if feature == Feature.MOE_PREFETCH:
        return type(value) is bool
    if feature == Feature.PRECISION:
        return type(value) is str and value in {"f32", "f16", "bf16", "int8", "fp8", "nvfp4", "mxfp4"}
    if feature in _DQ:
        return type(value) is str and value in {"YES", "NO"}
    return False


def _valid_setting(setting: Any) -> bool:
    return isinstance(setting, FeatureSetting) and isinstance(setting.feature, Feature) and _valid_value(setting.feature, setting.value)


def _declares(values: Any, requested: FeatureSetting) -> bool:
    return (type(values) is tuple and len(values) <= 256 and all(_valid_setting(value) for value in values)
            and any(value.feature == requested.feature and type(value.value) is type(requested.value)
                    and value.value == requested.value for value in values))


def option_compatibility_reason(candidate: Mapping[str, Any], parameters: Mapping[str, Any], role: str) -> str | None:
    """Reject structurally incompatible proposals. A pass never proves native support."""
    backend = candidate.get("backend_id")
    backend = backend.casefold() if isinstance(backend, str) else ""
    recipe = candidate.get("recipe")
    recipe = recipe if isinstance(recipe, Mapping) else {}
    generation = role in {"text", "fast_code", "preprocessing", "vision"}
    keys = set(parameters)
    if keys & {"cache_type_k", "cache_type_v", "spec_type", "spec_draft_n_max"} and not generation:
        return "model_role_incompatible"
    if keys & {"spec_type", "spec_draft_n_max"}:
        if role not in {"text", "fast_code", "preprocessing"}:
            return "model_role_incompatible"
        spec = parameters.get("spec_type", recipe.get("spec_type"))
        if spec != "none" and (type(spec) is not str or spec not in {"draft-mtp", "draft-dflash", "draft-dflash2"}
                               or not _digest(recipe.get("spec_draft_model_sha256"))):
            return "speculation_pair_not_declared"
    if keys & {"moe_cache_mib", "moe_ram_cache_mib", "moe_prefetch"}:
        architecture = candidate.get("architecture")
        if type(architecture) is not str or architecture not in {"moe", "hybrid-moe"}:
            return "model_architecture_unreported" if architecture is None else "model_architecture_incompatible"
        if not (backend.endswith(":cuda") or backend == Backend.LLAMA_CUDA.value):
            return "backend_feature_incompatible"
    if keys & {Feature.NPU_COMPILER_DQ.value, Feature.NPU_PLUGIN_DQ.value}:
        if not ("openvino" in backend and backend.endswith("npu")):
            return "backend_feature_incompatible"
    if "precision" in keys:
        return "feature_mapping_not_declared"
    return None


def recommend_feature(
    current: ExecutionScope, model: ModelFeatureEvidence, observed: BackendFeatureEvidence,
    baseline: Mapping[Feature, FeatureValue], request: FeatureSetting,
) -> Recommendation:
    """Return compatibility for a future, isolated, matched experiment only.

    The caller owns validation of the supplied native/model declarations and
    selection of one candidate. This function never interprets config, model
    tags, version labels, generic CLI syntax, or minimum/fallback flags as proof
    of model/backend-specific feature support.
    """
    if _is_vulkan(current) or (isinstance(observed, BackendFeatureEvidence) and _is_vulkan(observed.scope)):
        return Recommendation("vulkan_forbidden")
    if not _valid_setting(request):
        return Recommendation("invalid_requested_feature_value")
    if not isinstance(observed, BackendFeatureEvidence) or observed.observation is not Observation.VERIFIED_NATIVE:
        return Recommendation("native_feature_declaration_unknown")
    key = _scope_key(current)
    if key is None or key != _scope_key(observed.scope):
        return Recommendation("execution_identity_unknown_or_changed")
    if (not isinstance(model, ModelFeatureEvidence) or not isinstance(model.family, ModelFamily)
            or not isinstance(model.architecture, Architecture) or not isinstance(model.role, Role)
            or model.family == ModelFamily.UNKNOWN or model.architecture == Architecture.UNKNOWN
            or model.role == Role.UNKNOWN or not _text(model.logical_model)
            or not _digest(model.model_digest) or model.model_digest != dict(key[0])["model_digest"]):
        return Recommendation("model_family_or_identity_unknown")
    if model.family == ModelFamily.NOMIC_V2_MOE and model.role != Role.EMBEDDING:
        return Recommendation("model_role_incompatible")
    feature, value = request.feature, request.value
    if feature in _GENERATION_ONLY and model.role not in _GENERATION:
        return Recommendation("model_role_incompatible")
    if feature == Feature.SPECULATION and model.role not in {Role.TEXT, Role.PREPROCESS}:
        return Recommendation("model_role_incompatible")
    if feature in _MOE_FEATURES and model.architecture not in _MOE:
        return Recommendation("model_architecture_incompatible")
    if model.role not in _GENERATION | {Role.EMBEDDING}:
        return Recommendation("model_role_incompatible")
    if feature in {Feature.MOE_PREFETCH, Feature.PRECISION}:
        # No generic runtime control is currently exposed by the exact managed
        # contract; weight quantization is an artifact identity, not a setting.
        return Recommendation("feature_mapping_not_declared")
    if current.backend not in _LLAMA:
        return Recommendation("backend_feature_mapping_not_declared")
    if feature in _MOE_FEATURES and current.backend != Backend.LLAMA_CUDA:
        return Recommendation("backend_feature_incompatible")
    if feature in _DQ and current.backend != Backend.LLAMA_OPENVINO_NPU:
        return Recommendation("backend_feature_incompatible")
    if not isinstance(baseline, Mapping) or feature not in baseline or not _valid_value(feature, baseline[feature]):
        return Recommendation("baseline_setting_unknown")
    if type(baseline[feature]) is type(value) and baseline[feature] == value:
        return Recommendation("already_current_setting")
    if feature == Feature.FLASH_ATTENTION and value == "auto":
        return Recommendation("ambiguous_native_value")
    if not _declares(model.declared_values, request):
        return Recommendation("model_feature_value_not_declared")
    if not _declares(observed.declared_values, request):
        return Recommendation("backend_feature_value_not_declared")

    if feature == Feature.KV_V:
        if baseline.get(Feature.FLASH_ATTENTION) != "on" and value != "f16":
            return Recommendation("quantized_v_requires_confirmed_flash_attention")
    if feature == Feature.FLASH_ATTENTION and value == "off" and baseline.get(Feature.KV_V) != "f16":
        return Recommendation("flash_attention_off_requires_f16_v")

    required = _FLAGS.get(feature, frozenset())
    if feature == Feature.SPECULATION:
        # Reuse existing exact target/draft pair registry; an architecture or a
        # generic --spec-type flag alone is insufficient to identify a sidecar.
        if (value not in {"draft-mtp", "draft-dflash2"}
                or _PINNED_SPEC_FAMILIES.get(model.logical_model) != model.family):
            return Recommendation("speculation_pair_not_declared")
        try:
            pair = short_speculation_parameters(model.logical_model)
        except ValueError:
            return Recommendation("speculation_pair_not_declared")
        if (pair.get("spec_type") != value or pair.get("model_sha256") != model.model_digest
                or pair.get("spec_draft_model_sha256") != model.draft_artifact_sha256):
            return Recommendation("speculation_pair_identity_mismatch")
        required = frozenset({"--spec-type", "spec-type:" + value, "--model-draft", "--spec-draft-n-max"})
        # The existing strict CUDA short-spec profile is pinned to one runner.
        # Other backends cannot borrow its capability token.
        if value == "draft-dflash2" and current.backend != Backend.LLAMA_CUDA:
            return Recommendation("backend_feature_incompatible")
        if current.backend == Backend.LLAMA_CUDA:
            if current.runner_sha256 != RUNNER_SHA256:
                return Recommendation("pinned_speculation_runner_identity_mismatch")
            required |= {RUNNER_CAPABILITY}

    if type(observed.flags) is not frozenset or len(observed.flags) > 1024 or any(not _text(flag) for flag in observed.flags):
        return Recommendation("native_flag_declaration_unknown")
    missing = tuple(sorted(required - observed.flags))
    if missing:
        return Recommendation("native_required_flags_missing", missing)
    return Recommendation("eligible_for_matched_experiment",
                          requires_fresh_compiled_cache=current.backend in _OPENVINO and feature in _GRAPH_SETTINGS)
