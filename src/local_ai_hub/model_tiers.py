"""Task-model tiers, kept separate from hardware capability profiles."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .basalt_distribution import STQ3_REFERENCE
from .basalt_profiles import MINICPM_MODEL, MINICPM_PACK_SHA, MINICPM_REVISION


MAX_MODEL_ID = "magnitude:nemochonk-nano-95b-a7b-iq2-xxs"
MAX_MODEL_REVISION = "b99721efdfe499cb2bd82ef70085ea26277194a2"
MAX_MODEL_SHA256 = "94871ab5ac1f5dee757dd244dbf304eb9788f3568918d660b581b0c8ea8a5988"
MAX_FALLBACK_MODEL_ID = "basalt:qwen4-35b-a3b-stq3"


@dataclass(frozen=True)
class ModelTierDefinition:
    tier_id: str
    model_role: str
    provider: str
    model_id: str
    is_default: bool
    hardware_profile: None
    intended_for: tuple[str, ...]
    qualification_required: bool
    model_revision: str | None = None
    artifact_kind: str | None = None
    artifact_sha256: str | None = None


MAX_TIER = ModelTierDefinition(
    tier_id="max",
    model_role="max",
    provider="magnitude",
    model_id=MAX_MODEL_ID,
    is_default=False,
    hardware_profile=None,
    intended_for=("hardest_tasks", "explicit_escalation", "opencode"),
    qualification_required=True,
    model_revision=MAX_MODEL_REVISION,
    artifact_kind="gguf",
    artifact_sha256=MAX_MODEL_SHA256,
)

# Selected role identities stay candidates until a compatible backend and
# current qualification evidence are available. None binds a machine profile.
FAST_TIER = ModelTierDefinition(
    tier_id="fast",
    model_role="fast_code",
    provider="basalt",
    model_id=MINICPM_MODEL,
    is_default=False,
    hardware_profile=None,
    intended_for=("fast_code", "flexible_gpu_or_ram_admission"),
    qualification_required=True,
    model_revision=MINICPM_REVISION,
    artifact_kind="basalt_pack",
    artifact_sha256=MINICPM_PACK_SHA,
)
MAIN_TIER = ModelTierDefinition(
    tier_id="main",
    model_role="primary",
    provider="basalt",
    model_id=STQ3_REFERENCE["logical_model"],
    is_default=False,
    hardware_profile=None,
    intended_for=("primary", "general_reasoning"),
    qualification_required=True,
    model_revision=STQ3_REFERENCE["revision"],
    artifact_kind="basalt_model_pack",
    artifact_sha256=STQ3_REFERENCE["sha256"],
)
SELECTED_ROLE_CANDIDATES: Mapping[str, ModelTierDefinition] = {
    "fast_code": FAST_TIER,
    "primary": MAIN_TIER,
    "max": MAX_TIER,
}


def selected_role_candidate_reference(role: str) -> dict[str, Any] | None:
    """Return pinned identity only; never claim compatibility or authorization."""
    if type(role) is not str:
        return None
    tier = SELECTED_ROLE_CANDIDATES.get(role)
    if tier is None:
        return None
    return {
        "role": tier.model_role,
        "tier_id": tier.tier_id,
        "provider": tier.provider,
        "model_id": tier.model_id,
        "revision": tier.model_revision,
        "artifact_kind": tier.artifact_kind,
        "artifact_sha256": tier.artifact_sha256,
        "qualification_status": "candidate",
        "compatibility_status": "not_evaluated",
        "hardware_profile": None,
        "qualification_required": True,
        "execution_authorized": False,
        "installation_authorized": False,
        "activation_authorized": False,
    }


# `max` is a model role/tier. Hardware profile `max` remains a separate
# capability class in hardware.py and operation_contracts.py.
MODEL_ROLE_KEYS = frozenset({
    "primary", "background_code", "draft_code", "fast_code", "heavy_code",
    "reasoning", "general", "opencode", "max",
})
MODEL_OVERRIDE_ROLE_KEYS = (
    "primary", "background_code", "draft_code", "fast_code", "heavy_code", "reasoning", "general", "opencode", "max",
)
FOREGROUND_TEXT_ROLE_KEYS = ("fast_code", "heavy_code", "reasoning", "general", "opencode", "max")
OPEN_CODE_MODEL_ROLE_KEYS = frozenset({
    "primary", "opencode", "general", "fast_code", "heavy_code", "reasoning", "background_code", "max",
})
MODEL_GUIDANCE_ROLE_KEYS = (
    "background_code", "fast_code", "heavy_code", "reasoning", "general", "opencode", "max",
    "draft_code", "context_relevance_model", "compression_fallback", "vision",
)


def max_model_route_ready(config: Mapping[str, Any]) -> bool:
    """Require exact IQ2 identity, enabled Magnitude route and quality receipt."""
    models = config.get("models", {})
    magnitude = config.get("magnitude", {})
    if not isinstance(models, Mapping) or not isinstance(magnitude, Mapping):
        return False
    if models.get("max") != MAX_MODEL_ID:
        return False
    if (magnitude.get("enabled") is not True or magnitude.get("model") != MAX_MODEL_ID
            or magnitude.get("qualification_status") != "qualified"):
        return False
    receipt = magnitude.get("qualification_receipt_id")
    if not isinstance(receipt, str) or not receipt.strip() or receipt != receipt.strip():
        return False
    try:
        from .magnitude_provider import MagnitudeRoute

        route = MagnitudeRoute.from_config(dict(config))
    except (OSError, ValueError, TypeError):
        return False
    return bool(route and route.model == MAX_MODEL_ID
                and route.revision == MAX_MODEL_REVISION and route.sha256 == MAX_MODEL_SHA256)


def max_tier_config_error(config: Mapping[str, Any]) -> str | None:
    """Validate opt-in Max config without consulting or changing hardware profile."""
    models = config.get("models", {})
    if not isinstance(models, Mapping):
        return "models must be a table"
    model = models.get("max", "")
    if not isinstance(model, str) or model != model.strip() or "\x00" in model:
        return "models.max must be a trimmed model identifier or an empty string"
    if model and model != MAX_MODEL_ID:
        return "models.max must use the selected Magnitude IQ2_XXS identity"
    if any(value == MAX_MODEL_ID for role, value in models.items() if role != "max") and not model:
        return "the selected Max identity must be registered through models.max"
    routing = config.get("routing", {})
    if not isinstance(routing, Mapping):
        return "routing must be a table"
    enabled = routing.get("max_tier_enabled", False)
    if type(enabled) is not bool:
        return "routing.max_tier_enabled must be boolean"
    threshold = routing.get("max_min_score")
    if threshold is not None and (type(threshold) is not int or not 1 <= threshold <= 100):
        return "routing.max_min_score must be an integer from 1 through 100"
    if threshold is not None:
        heavy_thresholds = [routing.get("heavy_min_score", 5), routing.get("review_heavy_min_score", 5)]
        if any(type(value) is not int for value in heavy_thresholds):
            return "routing heavy thresholds must be integers before configuring Max"
        if threshold <= max(heavy_thresholds):
            return "routing.max_min_score must exceed every Heavy threshold"
    if model and not max_model_route_ready(config):
        return "models.max requires the exact qualified Magnitude route and quality receipt"
    return None


def qualified_max_fallback(model: str) -> str | None:
    """Return scoped evidence for the only currently qualified Heavy fallback."""
    if model != MAX_FALLBACK_MODEL_ID:
        return None
    return ("Qwen4 STQ3 Heavy baseline: historical 128K common27 recorded 20/27 strict, "
            "26/27 completed; fallback scope remains limited to that measured profile")
