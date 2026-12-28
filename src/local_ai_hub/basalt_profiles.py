"""Exact optional experimental MiniCPM native profile; not a stable/default role."""
from __future__ import annotations

from typing import Any, Mapping

UNAVAILABLE_BASALT_FILES = frozenset({
    "basalt_model_pack_missing", "basalt_executable_missing", "basalt_python_missing", "basalt_model_files_unavailable",
})

MINICPM_PROFILE = "minicpm5-pr3129"
MINICPM_MODEL = "basalt:minicpm5-15b-nvfp4-dspark-pr3129"
MINICPM_REVISION = "9fc9f56aca3ad1748e5cf7fe74f5dd245e589154"
MINICPM_PACK_SHA = "70bf53f364ce3df25ccedb462f5446ab0d9745ee659bbc2890a1f1f08e19d354"
MINICPM_ENGINE_SHA = "ca9cac06d047f568f222c076bea8e1c3dc15b73b9869335559260778cfb5af77"
MINICPM_META_SHA = "658be563cb2a795c5cf1675e543fc1056c42e7a7866c639fbec7d0eda41ae2e0"
MINICPM_TEMPLATE_SHA = "f921403fdf57b3c8ee5bfef4c8ede0260a80c89e1e4f51b2bf13f5fbdf707a55"
# All 346 files (serve tree and the two project/lock entries), verified against the
# pinned source tree. No local paths, private config or model weights here.
MINICPM_RENDERER_SHA = "c0e98c3487ee46b6e34082592e7e5f2591372eab5d9d3723afdc7b97413f0410"
MINICPM_RENDERER_COUNT = 346
MINICPM_QUANTIZATION = "Basalt MiniCPM5:NVFP4-DSpark"
MINICPM_CONTEXTS = (32768, 65536, 131072)


def mini_native_reserve_mib(context: int) -> int:
    return 2560 if context == 32768 else 3072


def experimental_mini(model: str) -> bool:
    return model == MINICPM_MODEL


def valid_prefill_chunk(value: object, context: object) -> bool:
    """An omitted value retains native auto; explicit chunks are model-local positive integers."""
    return value is None or (type(value) is int and type(context) is int and 0 < value <= context)


def mini_kv_valid(value: object) -> bool:
    """Only the pinned MiniCPM native FP16 KV profile is admitted."""
    return isinstance(value, str) and value == "fp16"


def mini_route_valid(route: Mapping[str, Any]) -> bool:
    """Explicit opt-in exact direct-native FP16 context profiles."""
    return (route.get("model") == MINICPM_MODEL and route.get("native_profile") == MINICPM_PROFILE
            and type(route.get("context_tokens", 32768)) is int and route.get("context_tokens", 32768) in MINICPM_CONTEXTS
            and mini_kv_valid(route.get("kv", "fp16"))
            and route.get("spec", 8) == 8 and route.get("placement_mode", "automatic") == "automatic"
            and route.get("suffix_draft", 0) == 0 and route.get("prefill_chunk_tokens") is None
            and route.get("allow_tools", False) is False and route.get("allow_images", False) is False
            and route.get("resident_budget_gib") is None
            and type(route.get("ram_cap_bytes", 10_000_000_000)) is int
            and 0 < route.get("ram_cap_bytes", 10_000_000_000) <= 10_000_000_000
            and type(route.get("vram_cap_bytes", 12 * 1024**3)) is int
            and 0 < route.get("vram_cap_bytes", 12 * 1024**3) <= 12 * 1024**3
            and type(route.get("ram_reserve_mib", 6144)) is int and route.get("ram_reserve_mib", 6144) >= 6144
            and route.get("vram_reserve_mib", 2048) == 2048)


def mini_native_ready(health: Mapping[str, Any], model: Mapping[str, Any]) -> bool:
    """Native readiness must describe the same measured text/boolean dialect."""
    return (health.get("images") is False
            and model.get("architecture") == {"input_modalities": ["text"], "output_modalities": ["text"]}
            and model.get("reasoning") == {"supported_efforts": ["none"], "default_effort": None})


def mini_plain_request_error(endpoint: str, payload: Mapping[str, Any], *, effort: str | None = None) -> str | None:
    """Pure capability check before resource admission; repeats the transport fence."""
    if endpoint not in {"/api/chat", "/api/generate"} or payload.get("raw"):
        return "Basalt chat route does not admit raw completion"
    if (payload.get("format") not in (None, "") or payload.get("response_format") is not None
            or payload.get("tools") or "tool_choice" in payload or payload.get("images") not in (None, [])
            or payload.get("thinking_budget_tokens") is not None):
        return "Experimental MiniCPM admits only plain text and boolean thinking"
    if payload.get("think") is not None and type(payload["think"]) is not bool:
        return "Experimental MiniCPM reasoning is boolean, not numeric effort"
    if any(value not in (None, "none") for value in (payload.get("reasoning_effort"), effort)):
        return "Experimental MiniCPM reasoning is boolean, not numeric effort"
    if endpoint == "/api/chat" and isinstance(payload.get("messages"), list):
        for message in payload["messages"]:
            if not isinstance(message, dict):
                continue  # Preserve the shared chat conversion contract.
            if (message.get("role") not in ("system", "user", "assistant") or message.get("tool_calls")
                    or message.get("images") not in (None, [])):
                return "Experimental MiniCPM admits only plain text and boolean thinking"
            content = message.get("content")
            if isinstance(content, list) and any(
                not isinstance(part, dict) or part.get("type") != "text"
                or not isinstance(part.get("text"), str) for part in content
            ):
                return "Experimental MiniCPM admits only plain text and boolean thinking"
    return None


def mini_plain_predispatch_rejection(error: str) -> dict[str, Any]:
    return {"success": False, "error_code": "basalt_mini_request_unsupported",
            "error": error, "status_code": 400, "operation_not_started": True,
            "request_not_sent": True, "outcome_unknown": False, "terminal": True,
            "retryable": False}
