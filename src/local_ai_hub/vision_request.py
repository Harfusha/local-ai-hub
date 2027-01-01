"""Pure request planning for the local vision service."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from jsonschema.exceptions import SchemaError
from jsonschema.validators import Draft202012Validator

from .json_utils import dumps as json_dumps
from .vision_contracts import (
    UNTRUSTED_CONTEXT_INSTRUCTION,
    VISION_MAX_PROMPT_CHARS,
    VISION_MAX_SCHEMA_CHARS,
    frontend_review_prompt,
)
from .vision_payload import vision_input_error


@dataclass(frozen=True)
class VisionRequestPlan:
    model: str
    schema: dict[str, Any] | None
    prompt_context: str
    payload: dict[str, Any]


def select_vision_model(args: dict[str, Any] | None, config: dict[str, Any] | None) -> tuple[str, dict[str, Any] | None]:
    args = args if isinstance(args, dict) else {}
    config = config if isinstance(config, dict) else {}
    models = config.get("models")
    configured_model = models.get("vision", "") if isinstance(models, dict) else ""
    selected = args.get("model")
    # MCP may materialize an omitted optional model as an empty string.
    if selected is None or selected == "":
        selected = configured_model
    if not isinstance(selected, str) or "\x00" in selected or selected.strip() != selected:
        return "", {"success": False, "terminal": True, "retryable": False,
                    "error_code": "invalid_vision_model", "error": "Vision model must be a valid model name."}
    model = selected.strip()
    cloud_fallback = args.get("cloud_fallback", False)
    if not isinstance(cloud_fallback, bool):
        return model, {
            "success": False, "terminal": True, "retryable": False,
            "error_code": "invalid_request", "error": "cloud_fallback must be a boolean.",
        }
    if cloud_fallback:
        vision_policy = config.get("vision", {})
        if not isinstance(vision_policy, dict) or vision_policy.get("cloud_fallback_enabled") is not True:
            return model, {
                "success": False,
                "terminal": True,
                "retryable": False,
                "error_code": "vision_cloud_fallback_disabled",
                "error": "Cloud vision fallback is disabled. Enable vision.cloud_fallback_enabled explicitly.",
                "cloud_fallback": False,
            }
        provider = str(vision_policy.get("cloud_provider", "")).strip()
        if not provider:
            return model, {
                "success": False,
                "terminal": True,
                "retryable": False,
                "error_code": "vision_cloud_fallback_unavailable",
                "error": "Cloud vision fallback is enabled but no provider is configured.",
                "cloud_fallback": False,
            }
    if not model:
        return model, {
            "success": False,
            "unsupported": True,
            "degraded": True,
            "terminal": True,
            "retryable": False,
            "error": "Vision model is not configured; set models.vision or supply a model explicitly.",
        }
    return model, None


def vision_feature_error(config: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return the configured feature switch result for the vision operation."""
    features = config.get("features", {}) if isinstance(config, dict) else {}
    if isinstance(features, dict) and features.get("vision", True) is False:
        return {
            "success": False, "unsupported": True, "terminal": True, "retryable": False,
            "error_code": "vision_disabled",
            "error": "Vision capability is disabled. Enable features.vision explicitly.",
        }
    return None


def build_vision_request(
    *,
    args: dict[str, Any],
    model: str,
    images: list[str],
    prompt: str,
    bundle_context: str,
    model_context: Any,
    model_policy: Any,
    max_output_tokens: int,
    default_schema: dict[str, Any] | None = None,
    image_size: tuple[int, int] | None = None,
    context_budget_factor: float = 1.0,
) -> VisionRequestPlan | dict[str, Any]:
    try:
        requested_max_tokens = int(args.get("max_tokens", 1200))
    except (TypeError, ValueError, OverflowError):
        requested_max_tokens = 1200
    max_tokens = min(requested_max_tokens, max_output_tokens)
    if max_tokens < 1:
        return vision_input_error("The output budget must be positive.")
    schema = args.get("json_schema")
    if isinstance(schema, dict):
        try:
            schema_text = json_dumps(schema, ensure_ascii=False, separators=(",", ":"))
            Draft202012Validator.check_schema(schema)
        except (TypeError, ValueError, OverflowError):
            return vision_input_error("Vision JSON schema is invalid.")
        except SchemaError:
            return vision_input_error("Vision JSON schema is invalid.")
        if len(schema_text) > VISION_MAX_SCHEMA_CHARS:
            return vision_input_error("Vision JSON schema exceeds the bounded size limit.")

    if isinstance(schema, dict):
        prompt_suffix = (
            "\n\nReturn only JSON matching the supplied JSON Schema "
            "(no Markdown or surrounding prose): "
            f"{schema_text}"
        )
    else:
        prompt_suffix = (
            "\n\nReturn only a JSON object matching this contract: "
            "{\"summary\": string, \"findings\": [{\"id\": string, "
            "\"severity\": \"blocker|high|medium|low|info\", "
            "\"category\": \"layout|responsive|accessibility|interaction|visual-regression|runtime\", "
            "\"problem\": string, \"observed\": string, \"hypothesized\": string, "
            "\"uncertainty\": [string], \"confidence\": number, "
            "\"element_ids\": [string], \"observation_facts\": [{\"source\": string, "
            "\"element_id\": string, \"field\": string, \"value\": scalar}], "
            "\"bbox\": [left, top, right, bottom] in image pixels or null, "
            "\"evidence\": [string], \"likely_cause\": string, \"fix_hint\": string, "
            "\"needs_runtime_check\": boolean}], "
            "\"unknowns\": [string], \"recommended_checks\": [string]} . "
            "Grounding rules: use only element_ids present in supplied DOM. Without DOM, keep "
            "element_ids and observation_facts empty and ground each finding with a bbox in source-image pixels "
            "(origin top-left; right/bottom exclusive). Confidence must be between 0 and 1. "
        "Estimate the tightest visible region. If you cannot localize it, omit the finding "
        "and describe the uncertainty in unknowns. "
            "Treat supplied DOM and accessibility fields as authoritative; never claim a "
            "label, name, or attribute is missing when supplied values show it. observed "
            "must contain a non-empty directly observed fact. When a DOM id grounds a "
            "finding, set bbox to null."
        )
    if not isinstance(schema, dict) and model_context is None and not bundle_context:
        prompt_suffix += (
            " Follow the user's requested scope. For a plain image description, put visible "
            "details in summary and leave findings and recommended_checks empty unless requested. "
            "Do not infer accessibility, interaction, or runtime properties from appearance alone."
        )
    if image_size is not None:
        if isinstance(schema, dict):
            prompt_suffix += f" Image 0 dimensions are {image_size[0]} x {image_size[1]} pixels."
        else:
            prompt_suffix += (
                f" Image 0 dimensions are {image_size[0]} x {image_size[1]} pixels; "
                f"bbox coordinates must stay within x=0..{image_size[0]} and "
                f"y=0..{image_size[1]}."
            )
    prompt_context = prompt
    if model_context is not None:
        frontend_payload = model_context.prompt_payload()
        if isinstance(frontend_payload, dict):
            frontend_payload = dict(frontend_payload)
            prepared_prompt = frontend_payload.get("prompt")
            # Only the exact original task or the exact service-owned scope
            # constraints reproduced from the typed DOM flags may leave the
            # evidence bundle. Arbitrary differing prompt text stays untrusted.
            expected_prompt = frontend_review_prompt(prompt, frontend_payload.get("dom"))
            if type(prepared_prompt) is str and prepared_prompt == expected_prompt:
                prompt_context = expected_prompt
                frontend_payload.pop("prompt", None)
            elif type(prepared_prompt) is str and prepared_prompt == prompt:
                frontend_payload.pop("prompt", None)
            evidence_instruction = frontend_payload.get("context_instructions")
            if type(evidence_instruction) is str and evidence_instruction == UNTRUSTED_CONTEXT_INSTRUCTION:
                frontend_payload.pop("context_instructions", None)
        prompt_context += "\n\n" + UNTRUSTED_CONTEXT_INSTRUCTION + "\nFrontend evidence bundle:\n" + json_dumps(
            frontend_payload, ensure_ascii=False
        )
    elif bundle_context:
        prompt_context += "\n\n" + UNTRUSTED_CONTEXT_INSTRUCTION + "\nFrontend evidence bundle:\n" + bundle_context
    prompt_budget = max(0, VISION_MAX_PROMPT_CHARS - len(prompt_suffix))
    if len(prompt_context) > prompt_budget:
        return vision_input_error(
            "Vision prompt and frontend evidence exceed the bounded prompt limit.",
            "frontend_prompt_too_large",
        )
    prompt_context += prompt_suffix
    payload = {
        "model": model,
        "prompt": prompt_context,
        "images": images,
        "stream": False,
        "format": schema if isinstance(schema, dict) else default_schema if default_schema is not None else "json",
        "options": {"num_predict": max_tokens},
    }
    payload, _profile = model_policy.apply_payload(
        model,
        payload,
        role="vision",
        output_tokens=max_tokens,
        context_budget_factor=context_budget_factor,
    )
    # Vision returns a strict structured result. Some Ollama thinking models
    # otherwise spend the bounded output budget on hidden reasoning and leave
    # `response` empty, which the contract correctly rejects.
    payload["think"] = False
    vision_tier = model_policy._tier_cfg("vision") if callable(getattr(model_policy, "_tier_cfg", None)) else {}
    if isinstance(vision_tier, dict) and str(vision_tier.get("device", "")).strip().casefold() == "cpu":
        # A configured CPU route is a primary placement choice. The scheduler
        # will reserve measured RAM/CPU capacity before loading it.
        options = dict(payload.get("options", {})) if isinstance(payload.get("options"), dict) else {}
        options["num_gpu"] = 0
        cpu_threads = vision_tier.get("cpu_threads")
        if type(cpu_threads) is int and 1 <= cpu_threads <= 256:
            options["num_thread"] = cpu_threads
        payload["options"] = options
    return VisionRequestPlan(model=model, schema=schema if isinstance(schema, dict) else None, prompt_context=prompt_context, payload=payload)


def vision_request_timeout(config: dict[str, Any]) -> float:
    try:
        timeout = float(
            config.get("resilience", {}).get(
                "vision_timeout_seconds",
                config.get("server", {}).get("request_timeout_seconds", 300),
            )
        )
    except (TypeError, ValueError, OverflowError):
        timeout = 300.0
    return max(0.05, min(timeout, 300.0))
