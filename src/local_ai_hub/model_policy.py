from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import math
import re
from typing import Any

from .prompt_contracts import capability_for


def explicit_relevance_model(config: dict[str, Any]) -> Any:
    """Resolve the dedicated context relevance route before general models."""
    models = config.get("models", {})
    return config.get("context_relevance_model") or (models.get("context_relevance_model") if isinstance(models, dict) else None)


def context_relevance_model(config: dict[str, Any]) -> Any:
    """Use the dedicated route or the configured primary model."""
    models = config.get("models", {})
    return explicit_relevance_model(config) or (models.get("primary") if isinstance(models, dict) else None)


def preprocessing_generation_route(source: str) -> dict[str, str]:
    """Describe the actual preprocessing stage at either provider boundary."""
    stage = source.removeprefix("preprocess:").replace("-", "_")
    purpose = {
        "file_card": "file_card", "draft_card": "draft_card", "refiner_card": "refiner_card",
        "module": "module_card", "project": "project_card",
        "project_business_page": "project_business_logic",
    }.get(stage, "preprocess")
    return {"task_kind": "preprocess", "purpose": purpose, "language": "en",
            "domain": "code", "modality": "text"}


def _clean_str(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return ""
    return str(value).replace("\x00", "")


def resource_device_for_model(runtime: Any, model: str) -> str | None:
    """Return an explicitly selected route device when the runtime can prove it."""
    resolver = getattr(runtime, "cpu_route_device_for_model", None)
    if not callable(resolver):
        return None
    try:
        device = resolver(model)
    except Exception:
        return None
    if not isinstance(device, str) or not device.strip():
        return None
    value = device.strip().lower()
    return "cpu" if value == "none" else value


def observed_resident_context(runtime: Any, model: str, *, task_strategy: str) -> int | None:
    """Use only freshly observed, exact-model GPU residency on the selected route."""
    reader = getattr(runtime, "loaded_model_details_for_strategy", None)
    try:
        if callable(reader):
            rows = reader(model, task_strategy=task_strategy, force_refresh=True)
        else:
            reader = getattr(runtime, "loaded_model_details", None)
            if not callable(reader):
                return None
            rows = reader(force_refresh=True)
    except Exception:
        return None
    target = model.strip().casefold()
    if not target or not isinstance(rows, list):
        return None
    matches = [row for row in rows if isinstance(row, dict)
               and str(row.get("name", row.get("model", ""))).strip().casefold() == target]
    if len(matches) != 1:
        return None
    for row in matches:
        context = row.get("context_length")
        if (row.get("placement_observed") is True
                and type(row.get("size_bytes")) is int and row["size_bytes"] > 0
                and type(row.get("vram_bytes")) is int and 0 < row["vram_bytes"] <= row["size_bytes"]
                and type(row.get("cpu_bytes")) is int and row["cpu_bytes"] >= 0
                and row["vram_bytes"] + row["cpu_bytes"] == row["size_bytes"]
                and type(context) is int and context >= 4096):
            return context
    return None


def observe_basalt_context(runtime: Any, model: str) -> tuple[int | None, str]:
    """Fixed context and safe, bounded inventory reason for the exact native process."""
    from .monotonic_deadline import current_resident_relevance_deadline
    deadline = current_resident_relevance_deadline()
    if deadline is not None and deadline.is_expired:
        return None, "native_inventory_deadline"
    basalt = getattr(getattr(runtime, "fast", runtime), "basalt", None)
    if basalt is None:
        return None, "native_provider_unavailable"
    try:
        if not basalt.supports(model):
            return None, "native_provider_unavailable"
        snapshot = basalt.inventory()
        if deadline is not None and deadline.is_expired:
            return None, "native_inventory_deadline"
        if snapshot.get("complete") is not True:
            error = snapshot.get("error")
            reason = ("native_inventory_busy" if error == "Basalt inventory busy" else
                      "native_inventory_deadline" if error == "Basalt inventory deadline expired" else
                      "native_identity_mismatch" if error in ("Basalt resident identity changed",
                          "Basalt inventory identity mismatch", "Basalt exclusive residency violated",
                          "Basalt native image capability changed") else "native_inventory_unavailable")
            return None, reason
        rows = snapshot.get("models")
        if not isinstance(rows, list) or len(rows) > 1:
            return None, "native_inventory_unavailable"
        if not rows:
            return None, "native_model_not_loaded"
        row = rows[0]
        digest = row.get("digest") if isinstance(row, dict) else None
        if (not isinstance(row, dict) or row.get("identity_verified") is not True
                or not isinstance(digest, str) or len(digest) != 64
                or any(c not in "0123456789abcdef" for c in digest)):
            return None, "native_identity_mismatch"
        context = row.get("context_length")
        if (row.get("name") == row.get("model") == model and row.get("backend") == "basalt-cuda"
                and row.get("status") == "loaded" and type(context) is int and context >= 4096):
            return context, "native_resident_verified"
        return None, "native_identity_mismatch"
    except (AttributeError, TypeError, RuntimeError, OSError):
        return None, "native_inventory_unavailable"


def observed_basalt_context(runtime: Any, model: str) -> int | None:
    return observe_basalt_context(runtime, model)[0]


def explicit_basalt_context_limit(runtime: Any, model: str, requested: Any) -> int | None:
    """Consult the exact configured fixed native route, including adaptive requests."""
    if requested is not None and (type(requested) is not int or requested <= 0):
        return None
    provider = getattr(getattr(runtime, "fast", runtime), "basalt", None)
    resolver = getattr(provider, "explicit_long_context_limit", None)
    if not callable(resolver):
        return None
    try:
        value = resolver(model)
        return value if type(value) is int and value in (131072, 262144) else None
    except (AttributeError, RuntimeError, TypeError, OSError):
        return None



def explicit_mini_context_limit(runtime: Any, model: str, requested: Any) -> int | None:
    """Explicit pinned plain-text context; never native output-fit entitlement."""
    from .basalt_profiles import MINICPM_PROFILE, experimental_mini
    if not experimental_mini(model) or type(requested) is not int or requested < 65536:
        return None
    provider = getattr(getattr(runtime, "fast", runtime), "basalt", None)
    if provider is None:
        return None
    try:
        route = provider.route_for_model(model)
        c = route.native
        if (route.logical_model == model and c.native_profile == MINICPM_PROFILE
                and type(c.context) is int and c.context in (65536, 131072) and c.kv == "fp16" and not c.vision
                and provider.native_admission_valid(model)):
            return c.context
    except (AttributeError, RuntimeError, TypeError, OSError):
        pass
    return None

def task_strategy_for_role(role: str, *, background: bool = False) -> str:
    """Map request intent to execution strategy without inspecting model identity."""
    role_key = _clean_str(role).strip().lower()
    if background or role_key in {"background", "background_code"}:
        return "background"
    if role_key == "vision":
        return "vision"
    if role_key == "opencode":
        return "opencode"
    if role_key in {"fast", "fast_code", "draft_code", "context_relevance_model", "general", "worker", "worker-refine", "explorer", "explorer-fallback", "complete_code", "delegate", "classify", "extract", "summarize"}:
        return "fast"
    if role_key in {"smart", "heavy_code", "reasoning", "critic", "second-opinion"}:
        return "smart"
    return "generic"


def _safe_int(value: Any, default: int, *, minimum: int = 0) -> int:
    if value is None or isinstance(value, bool):
        return max(minimum, default)
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return max(minimum, default)
    return max(minimum, parsed)


def _safe_optional_nonnegative_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if parsed < 0:
        return None
    return parsed


@dataclass(frozen=True)
class ExecutionProfile:
    tier: str
    num_ctx: int
    max_ctx: int
    parallel_limit: int
    think: bool
    prompt_budget_tokens: int
    pre_resource_num_ctx: int | None = None
    context_adjustment_reasons: tuple[str, ...] = ()
    vram_free_mb: int | None = None
    context_budget_factor: float = 1.0
    reasoning_effort: str = "none"

    def __post_init__(self) -> None:
        clean_tier = _clean_str(self.tier).strip() or "generic"
        safe_num_ctx = _safe_int(self.num_ctx, 4096, minimum=1)
        safe_max_ctx = _safe_int(self.max_ctx, safe_num_ctx, minimum=safe_num_ctx)
        safe_parallel = _safe_int(self.parallel_limit, 1, minimum=1)
        safe_budget = _safe_int(self.prompt_budget_tokens, 1024, minimum=1)
        safe_pre_resource = _safe_optional_nonnegative_int(self.pre_resource_num_ctx)
        if safe_pre_resource is None:
            safe_pre_resource = safe_num_ctx
        safe_vram = _safe_optional_nonnegative_int(self.vram_free_mb)
        try:
            safe_factor = float(self.context_budget_factor)
            if not math.isfinite(safe_factor):
                safe_factor = 1.0
        except (TypeError, ValueError, OverflowError):
            safe_factor = 1.0
        object.__setattr__(self, "tier", clean_tier)
        object.__setattr__(self, "num_ctx", safe_num_ctx)
        object.__setattr__(self, "max_ctx", safe_max_ctx)
        object.__setattr__(self, "parallel_limit", safe_parallel)
        object.__setattr__(self, "think", bool(self.think))
        object.__setattr__(self, "prompt_budget_tokens", safe_budget)
        object.__setattr__(self, "pre_resource_num_ctx", max(safe_num_ctx, safe_pre_resource))
        object.__setattr__(self, "context_adjustment_reasons", tuple(
            reason for reason in self.context_adjustment_reasons
            if isinstance(reason, str) and reason
        ))
        object.__setattr__(self, "vram_free_mb", safe_vram)
        object.__setattr__(self, "context_budget_factor", max(0.0, min(1.0, safe_factor)))

    def is_background_tier(self) -> bool:
        return self.tier == "background"

    def is_smart_tier(self) -> bool:
        return self.tier == "smart"

    def has_context_headroom(self) -> bool:
        return self.num_ctx < self.max_ctx

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.cache_scope(),
            "context_adjustment": {
                "pre_resource_num_ctx": self.pre_resource_num_ctx,
                "effective_num_ctx": self.num_ctx,
                "changed": self.pre_resource_num_ctx != self.num_ctx,
                "reasons": list(self.context_adjustment_reasons),
                "vram_free_mb": self.vram_free_mb,
                "context_budget_factor": self.context_budget_factor,
            },
        }

    def cache_scope(self) -> dict[str, Any]:
        return {
            "tier": self.tier,
            "num_ctx": self.num_ctx,
            "max_ctx": self.max_ctx,
            "parallel_limit": self.parallel_limit,
            "think": self.think,
            "reasoning_effort": self.reasoning_effort,
            "prompt_budget_tokens": self.prompt_budget_tokens,
        }


class ModelExecutionPolicy:
    """Per-tier execution policy for a single constrained GPU.

    Ollama's OLLAMA_NUM_PARALLEL is process-global. Local AI keeps foreground fast/smart on
    one runtime and runs the opportunistic background coder on a separate, managed
    Ollama endpoint. This lets the background tier use higher concurrency without
    inflating the foreground runner's KV allocation.
    """

    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config if isinstance(config, Mapping) else {}
        raw_models = self.config.get("models", {})
        raw_cfg = self.config.get("model_execution", {})
        self.models = raw_models if isinstance(raw_models, Mapping) else {}
        self.cfg = raw_cfg if isinstance(raw_cfg, Mapping) else {}
    def resolve_task_strategy(
        self, model: str, *, role: str = "", task_strategy: str | None = None,
        complexity: str = "", background: bool = False,
    ) -> str:
        """Resolve task intent independently of the selected model identity."""
        explicit = _clean_str(task_strategy).strip().lower()
        if explicit in {"fast", "smart", "generic", "vision", "background", "opencode"}:
            return explicit
        if explicit:
            mapped = task_strategy_for_role(explicit)
            if mapped != "generic":
                return mapped
        role_key = _clean_str(role).strip().lower()
        role_strategy = task_strategy_for_role(role_key, background=background)
        if role_strategy in {"background", "vision", "opencode"}:
            return role_strategy
        complexity_key = _clean_str(complexity).strip().lower()
        if complexity_key in {"heavy", "smart", "complex", "high"}:
            return "smart"
        if complexity_key in {"fast", "simple", "low"}:
            return "fast"
        if role_key:
            return role_strategy
        return "generic"

    def _tier_cfg(self, tier: str) -> dict[str, Any]:
        raw = self.cfg.get(tier, {})
        return dict(raw) if isinstance(raw, Mapping) else {}

    @staticmethod
    def _supports_thinking(model: str) -> bool:
        low = _clean_str(model).lower()
        return any(family in low for family in ("qwen3", "qwen4", "deepseek-r1", "deepseek-v3", "gpt-oss", "minicpm5", "gemma4", "gemma-4"))

    def _configured_magnitude_context(self, model: str) -> int | None:
        """Recognize only the explicitly configured Magnitude route, not a model family."""
        magnitude = self.config.get("magnitude", {})
        if (isinstance(magnitude, Mapping) and magnitude.get("enabled") is True
                and magnitude.get("model") == _clean_str(model).strip()):
            context = magnitude.get("context_tokens")
            return context if type(context) is int and context > 0 else None
        return None

    def _configured_runtime_context_limit(self, model: str) -> int | None:
        """Return a configured native runtime context cap for a routed model."""
        magnitude = self.config.get("magnitude", {})
        if (isinstance(magnitude, Mapping) and magnitude.get("enabled") is True
                and magnitude.get("model") == _clean_str(model).strip()):
            return self._configured_magnitude_context(model)
        basalt_cfg = self.config.get("basalt", {})
        if isinstance(basalt_cfg, Mapping) and basalt_cfg.get("enabled") is True:
            target = _clean_str(model).strip()
            from .basalt_profiles import experimental_mini
            if experimental_mini(target):
                from .basalt_routes import configured_basalt_routes
                mini_route = configured_basalt_routes(self.config).get(target)
                if not mini_route:
                    return None
                context = mini_route.get("context_tokens", 32768)
                return context if type(context) is int and context > 0 else None
            routes = basalt_cfg.get("models", {})
            entry = routes.get(target) if isinstance(routes, Mapping) else None
            if (isinstance(entry, Mapping) and entry.get("enabled", True) is not False
                    and entry.get("model", target) == target):
                value = entry.get("context_tokens", basalt_cfg.get("context_tokens"))
                if type(value) is int and value >= 4096:
                    return value
        llama_cfg = self.config.get("llama_cpp", {})
        if not isinstance(llama_cfg, Mapping):
            return None
        mode = _clean_str(llama_cfg.get("mode", "auto")).strip().lower()
        if mode == "off":
            return None
        configured = llama_cfg.get("models", {})
        if not isinstance(configured, Mapping):
            return None
        entry = configured.get(_clean_str(model).strip())
        if not isinstance(entry, Mapping):
            return None
        raw_limit = entry.get("context_length")
        if raw_limit is None or isinstance(raw_limit, bool) or (isinstance(raw_limit, float) and not raw_limit.is_integer()):
            return None
        try:
            limit = int(raw_limit)
        except (TypeError, ValueError, OverflowError):
            return None
        return limit if limit >= 4096 else None

    def _configured_context_range(self, model: str, tier: str, cfg: Mapping[str, Any]) -> tuple[int, int, int, int, int | None]:
        """Normalize declared tier/route context without any device observation."""
        default_hint = 32768 if tier in {"fast", "background"} else 49152
        default_ctx = _safe_int(cfg.get("context_tokens", default_hint), default_hint, minimum=4096)
        large_ctx = _safe_int(cfg.get("large_context_tokens", default_ctx), default_ctx, minimum=default_ctx)
        max_ctx = _safe_int(cfg.get("max_context_tokens", large_ctx), large_ctx, minimum=large_ctx)
        background_ctx = _safe_int(
            cfg.get("background_context_tokens", min(default_ctx, 16384)),
            min(default_ctx, 16384),
            minimum=4096,
        )
        runtime_ctx_limit = self._configured_runtime_context_limit(model)
        model_ctx_limit = runtime_ctx_limit
        if model_ctx_limit is not None:
            default_ctx = min(default_ctx, model_ctx_limit)
            large_ctx = min(large_ctx, model_ctx_limit)
            max_ctx = min(max_ctx, model_ctx_limit)
            background_ctx = min(background_ctx, model_ctx_limit)
        return default_ctx, large_ctx, max_ctx, background_ctx, runtime_ctx_limit

    def native_benchmark_context_allowed(self, model: str, context: int) -> bool:
        """An exact allocated native benchmark may replace only an inherited context cap."""
        if context not in (65536, 131072, 262144) or self._configured_runtime_context_limit(model) != context:
            return False
        cfg = self._tier_cfg("generic")
        _default, _large, limit, _background, _runtime = self._configured_context_range(model, "generic", cfg)
        explicit = self.config.get("_explicit_model_execution_limits")
        keys = explicit.get("generic") if isinstance(explicit, Mapping) else None
        if isinstance(keys, (list, tuple)):
            if "max_context_tokens" not in keys:
                return True
            declared = cfg.get("max_context_tokens")
            return type(declared) is int and declared >= context and limit >= context
        return limit >= context

    def profile(
        self,
        model: str,
        *,
        role: str = "",
        task_strategy: str | None = None,
        requested_ctx: int | None = None,
        input_tokens: int = 0,
        output_tokens: int = 0,
        background: bool = False,
        force_think: bool | None = None,
        vram_free_mb: int | None = None,
        context_budget_factor: float = 1.0,
        resource_device: str | None = None,
        resident_context_tokens: int | None = None,
        fixed_resident_context_tokens: int | None = None,
        requested_reasoning_effort: str | None = None,
        native_benchmark_context: int | None = None,
        explicit_native_context_limit: int | None = None,
        explicit_plain_native_context_limit: int | None = None,
        native_output_fit_allowed: bool = True,
    ) -> ExecutionProfile:
        role_l = _clean_str(role).strip().lower()
        tier = self.resolve_task_strategy(model, role=role_l, task_strategy=task_strategy, background=background)
        cfg = self._tier_cfg(tier)
        default_ctx, large_ctx, max_ctx, background_ctx, runtime_ctx_limit = self._configured_context_range(model, tier, cfg)
        from .basalt_profiles import experimental_mini
        mini = experimental_mini(model) and runtime_ctx_limit in (32768, 65536, 131072)
        magnitude = self._configured_magnitude_context(model) is not None
        gpu_foreground = not background and _clean_str(resource_device).strip().lower() not in {"cpu", "none"}
        native_output_fit = (gpu_foreground and not mini and type(explicit_native_context_limit) is int
                             and explicit_native_context_limit in (131072, 262144))
        plain_context = (gpu_foreground and mini and role_l == "proxy" and tier in {"fast", "generic"}
                         and type(requested_ctx) is int and requested_ctx >= 65536
                         and explicit_plain_native_context_limit in (65536, 131072)
                         and explicit_plain_native_context_limit == runtime_ctx_limit)
        explicit_native = native_output_fit or plain_context
        # An explicitly requested, separately authenticated fixed Mini route is
        # measured capacity, not the generic 16/32k tier heuristic.
        explicit_tiers = self.config.get("_explicit_model_execution_limits")
        explicit_keys = explicit_tiers.get(tier) if isinstance(explicit_tiers, Mapping) else None
        inherited_context = isinstance(explicit_keys, (list, tuple)) and "max_context_tokens" not in explicit_keys
        inherited_prompt = isinstance(explicit_keys, (list, tuple)) and "max_prompt_tokens" not in explicit_keys
        if plain_context and inherited_context and explicit_plain_native_context_limit is not None:
            max_ctx = explicit_plain_native_context_limit
        # The benchmark runner supplies this only after exact scheduler-owned
        # native residency. This is not a generic context or prompt-cap override.
        if (role_l == "benchmark" and tier == "generic" and gpu_foreground and not mini
                and type(native_benchmark_context) is int and requested_ctx == native_benchmark_context
                and resident_context_tokens == native_benchmark_context
                and self.native_benchmark_context_allowed(model, native_benchmark_context)):
            max_ctx = native_benchmark_context
        if max_ctx > 65536:
            # A larger already-resident cache is measured capacity, not a model-name guess.
            # Cold loads remain bounded until the specific runner/context is proven.
            resident_limit = resident_context_tokens if type(resident_context_tokens) is int else 0
            fixed_limit = (fixed_resident_context_tokens
                           if type(fixed_resident_context_tokens) is int
                           and _clean_str(resource_device).strip().lower() not in {"cpu", "none"}
                           else 0)
            explicit_limit = (explicit_native_context_limit if native_output_fit else explicit_plain_native_context_limit if plain_context else 0) or 0
            max_ctx = min(max_ctx, max(65536, resident_limit, fixed_limit, explicit_limit))
            default_ctx = min(default_ctx, max_ctx)
            large_ctx = min(large_ctx, max_ctx)
        parallel = _safe_int(cfg.get("parallel", 1), 1, minimum=1)

        safe_in = _safe_int(input_tokens, 0, minimum=0)
        safe_out = _safe_int(output_tokens, 0, minimum=0)
        reserve = _safe_int(cfg.get("context_reserve_tokens", 2048), 2048, minimum=1024)
        need = safe_in + safe_out + reserve
        if background:
            target = background_ctx
        elif need > large_ctx:
            target = max_ctx
        elif need > default_ctx * 0.78:
            target = large_ctx
        else:
            target = default_ctx
        safe_requested_ctx = _safe_optional_nonnegative_int(requested_ctx)
        if safe_requested_ctx is not None and safe_requested_ctx > 0:
            # An explicit window is a ceiling as well as a target. Do not
            # allocate the default larger KV cache for a smaller request.
            target = min(max_ctx, max(4096, safe_requested_ctx))
        isolated_native_card = bool(background and role_l == "file-card"
                                    and (self.config.get("_preprocessing_cuda") or self.config.get("_preprocessing_igpu")))
        if (background and role_l == "file-card" and type(fixed_resident_context_tokens) is int
                and fixed_resident_context_tokens >= 4096
                and _clean_str(resource_device).strip().lower() not in {"cpu", "none"}):
            # This exact native context is already allocated. Fit within the
            # configured background role maximum; never request a new cache.
            fixed_target = min(max_ctx, fixed_resident_context_tokens)
            if safe_requested_ctx is not None and safe_requested_ctx > 0:
                # The physical cache may be larger than the caller's logical
                # window. Reusing it must still respect that request ceiling.
                fixed_target = min(fixed_target, max(4096, safe_requested_ctx))
            target = fixed_target if isolated_native_card else max(target, fixed_target)
        # No measured context from an isolated native card route is not permission
        # to use a large configured context. Keep small work within the existing
        # policy, capped at 8K, until the runner reports actual capacity.
        if isolated_native_card and fixed_resident_context_tokens is None:
            target = min(target, 8192)
        pre_resource_target = target
        adjustment_reasons: list[str] = []

        cpu_only = _clean_str(resource_device).strip().lower() in {"cpu", "none"}
        safe_vram = None if cpu_only else _safe_optional_nonnegative_int(vram_free_mb)
        if not cpu_only and type(fixed_resident_context_tokens) is int and fixed_resident_context_tokens >= 4096:
            target = min(target, fixed_resident_context_tokens)
        elif not cpu_only and not explicit_native:
            if safe_vram is not None:
                if safe_vram < 2048:
                    target = min(target, 8192)
                elif safe_vram < 4096:
                    target = min(target, 16384)
                elif safe_vram < 8192:
                    target = min(target, 32768)
                if safe_vram < 8192 and not self._is_small_model(model):
                    target = min(target, 8192)
            else:
                # Unknown VRAM cannot justify the configured 32K–65K contexts.
                # Keep a bounded 16K fallback until fresh device telemetry is available.
                target = min(target, 16384)
            # An observed resident context is already allocated. Reusing it
            # does not require the free VRAM needed for a cold allocation.
            if type(resident_context_tokens) is int and resident_context_tokens >= 4096:
                target = max(target, min(pre_resource_target, resident_context_tokens))
            if target < pre_resource_target:
                adjustment_reasons.append("vram_headroom" if safe_vram is not None else "vram_telemetry_unknown")

        try:
            context_factor = float(context_budget_factor)
            if not math.isfinite(context_factor):
                context_factor = 1.0
        except (TypeError, ValueError, OverflowError):
            context_factor = 1.0
        safe_context_factor = max(0.0, min(1.0, context_factor))
        before_factor = target
        target = max(4096, int(min(max_ctx, max(4096, target)) * safe_context_factor))
        if target < before_factor:
            adjustment_reasons.append("context_budget_factor")
        # The exact fixed native route tokenizes and fits an output ceiling to its
        # actual remaining context. A requested ceiling is not promised output.
        native_fits_output = (native_output_fit and native_output_fit_allowed is True
                              and target == explicit_native_context_limit)
        available_prompt = target - (256 if native_fits_output else max(256, safe_out)) - reserve
        if available_prompt < 1:
            raise ValueError("context cannot fit requested output, reserve and prompt")

        raw_effort = _clean_str(cfg.get("reasoning_effort")).strip().lower()
        effort = raw_effort if raw_effort in {"none", "low", "medium", "high", "max"} and not background and role_l != "complete_code" else ""
        if effort not in ("", "none") and tier == "fast" and role_l == "classify" and safe_in <= 512 and safe_out <= 256:
            effort = "low"
        if requested_reasoning_effort is not None and requested_reasoning_effort in {"none", "low", "medium", "high", "xhigh", "max"}:
            effort = requested_reasoning_effort
        default_think = effort != "none" if effort else bool(cfg.get("thinking", False))
        raw_think_roles = cfg.get("thinking_roles", ["reasoning", "critic", "second-opinion"])
        if isinstance(raw_think_roles, str):
            think_roles = {_clean_str(raw_think_roles).strip().lower()}
        elif isinstance(raw_think_roles, (list, tuple, set, frozenset)):
            think_roles = {_clean_str(x).strip().lower() for x in raw_think_roles if _clean_str(x).strip()}
        else:
            think_roles = {"reasoning", "critic", "second-opinion"}
        think = default_think if effort else default_think or role_l in think_roles
        if force_think is not None:
            think = bool(force_think)
        if requested_reasoning_effort == "none":
            think = False
        # A short advisory response must leave room for visible output.
        # Longer reasoning and explicit thinking retain their usual behavior.
        if 0 < safe_out < 768 and (
            role_l == "second-opinion" or (role_l == "reasoning" and force_think is None)
        ):
            think = False
        # Magnitude's exact configured adapter has a real binary thinking
        # switch; do not infer it from an arbitrary model alias or family.
        think = bool(think and (magnitude or self._supports_thinking(model)))
        if mini:
            think = force_think is not False and requested_reasoning_effort != "none"
        if role_l == "complete_code" and force_think is None and requested_reasoning_effort is None:
            think = False
        # Short structured assistance needs its output budget for the answer.
        # Explicit reasoning requests still retain their requested behavior.
        if (role_l in {"classify", "extract", "summarize"} and 0 < safe_out <= 256 and force_think is None
                and requested_reasoning_effort is None):
            think = False
            effort = "none"

        configured_prompt_cap = _safe_int(
            cfg.get("max_prompt_tokens", target - reserve),
            max(1, target - reserve),
            minimum=1,
        )
        prompt_budget = available_prompt if plain_context and inherited_prompt else min(configured_prompt_cap, available_prompt)
        return ExecutionProfile(
            tier, target, max_ctx, parallel, think, prompt_budget,
            pre_resource_target, tuple(dict.fromkeys(adjustment_reasons)), safe_vram, safe_context_factor,
            ("auto" if think else "none") if mini else effort if effort in {"low", "medium", "high", "xhigh", "max"}
            and (think or (requested_reasoning_effort is None and force_think is not False))
            else ("medium" if think else "none"),
        )

    def parallel_limit(self, model: str) -> int:
        return self.profile(model, task_strategy="generic").parallel_limit

    @staticmethod
    def _is_small_model(model: str) -> bool:
        low = _clean_str(model).lower()
        patterns = (
            r"(?:^|[\W_])0?\.5b\b",
            r"(?:^|[\W_])1\.5b\b",
            r"(?:^|[\W_])(?<![0-9])3b\b",
            r"(?:^|[\W_])1b\b",
            r"(?:^|[\W_])2b\b",
        )
        return any(re.search(pat, low) for pat in patterns)

    def apply_payload(
        self,
        model: str,
        payload: dict[str, Any],
        *,
        role: str = "",
        task_strategy: str | None = None,
        input_tokens: int = 0,
        output_tokens: int = 0,
        background: bool = False,
        preserve_explicit_think: bool = True,
        vram_free_mb: int | None = None,
        host_memory_free_mb: int | None = None,
        context_budget_factor: float = 1.0,
        resource_device: str | None = None,
        resident_context_tokens: int | None = None,
        fixed_resident_context_tokens: int | None = None,
        explicit_native_context_limit: int | None = None,
        explicit_plain_native_context_limit: int | None = None,
        native_output_fit_allowed: bool = True,
        native_benchmark_context: int | None = None,
    ) -> tuple[dict[str, Any], ExecutionProfile]:
        clean = dict(payload) if isinstance(payload, Mapping) else {}
        raw_options = clean.get("options")
        options = dict(raw_options) if isinstance(raw_options, Mapping) else {}
        requested_ctx = _safe_optional_nonnegative_int(options.get("num_ctx"))
        explicit_think = clean.get("think") if "think" in clean else None
        from .basalt_routes import configured_basalt_model_ids
        from .basalt_profiles import experimental_mini
        is_basalt = model in configured_basalt_model_ids(self.config)
        mini = is_basalt and experimental_mini(model)
        magnitude_thinking = self._configured_magnitude_context(model) is not None
        # Only the native binary off setting has an exact named equivalent.
        # Keep unsupported/conflicting explicit fields visible to the shared
        # Magnitude transport gate rather than silently rewriting them.
        magnitude_none = (magnitude_thinking and clean.get("reasoning_effort") == "none"
                          and (explicit_think is None or explicit_think is False))
        if magnitude_none:
            explicit_think = False
        explicit_effort = clean.get("reasoning_effort") if is_basalt or magnitude_none else None
        if not isinstance(explicit_effort, str):
            explicit_effort = None
        cpu_only = _clean_str(resource_device).strip().lower() in {"cpu", "none"}
        safe_vram = None if cpu_only else _safe_optional_nonnegative_int(vram_free_mb)
        # Only the isolated background worker supplies a freshly verified native
        # file-card residency bound. Other roles retain their existing policy.
        isolated_native_card = bool(background and role == "file-card"
                                    and (self.config.get("_preprocessing_cuda") or self.config.get("_preprocessing_igpu")))
        profile = self.profile(
            model,
            role=role,
            task_strategy=task_strategy,
            requested_ctx=requested_ctx if requested_ctx and requested_ctx > 0 else None,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            background=background,
            force_think=(explicit_think if (preserve_explicit_think or magnitude_thinking)
                         and isinstance(explicit_think, bool) else None),
            vram_free_mb=safe_vram,
            context_budget_factor=context_budget_factor,
            resource_device=resource_device,
            resident_context_tokens=resident_context_tokens,
            fixed_resident_context_tokens=fixed_resident_context_tokens if is_basalt or isolated_native_card else None,
            requested_reasoning_effort=explicit_effort,
            explicit_native_context_limit=explicit_native_context_limit if is_basalt else None,
            explicit_plain_native_context_limit=explicit_plain_native_context_limit if mini else None,
            native_output_fit_allowed=native_output_fit_allowed,
            native_benchmark_context=native_benchmark_context,
        )
        # Free RAM/VRAM alone cannot establish reclaimable model memory.
        # The scheduler owns admission and safe unloading of its own idle
        # workers. Preserve the requested lifetime without model-specific
        # evidence, including for CPU and hybrid placements.
        options["num_ctx"] = profile.num_ctx
        magnitude = self.config.get("magnitude", {})
        magnitude_selected = (isinstance(magnitude, Mapping) and magnitude.get("enabled") is True
                              and magnitude.get("model") == model)
        if self._is_small_model(model) or "qwen2.5-coder:7b" in _clean_str(model).lower():
            if "repeat_penalty" not in options:
                options["repeat_penalty"] = 1.18
            if "repeat_last_n" not in options and not magnitude_selected:
                options["repeat_last_n"] = 128
        else:
            if "repeat_penalty" not in options:
                options["repeat_penalty"] = 1.12
            if "repeat_last_n" not in options and not magnitude_selected:
                options["repeat_last_n"] = 64
        # Near-greedy sampling can make Qwen coder repeat fragments and emit
        # low-quality filler. Keep explicit temperature=0 for deterministic probes,
        # but give all generated text a small amount of sampling headroom.
        temp = options.get("temperature")
        if temp is not None:
            if isinstance(temp, bool):
                options.pop("temperature", None)
            else:
                try:
                    f_temp = float(temp)
                    if not math.isfinite(f_temp):
                        options.pop("temperature", None)
                    elif 0.0 < f_temp < 0.20:
                        options["temperature"] = 0.20
                except (ValueError, TypeError, OverflowError):
                    pass
        clean["options"] = options
        if magnitude_thinking:
            # The resolved effort remains logical prompt guidance, never a
            # fabricated native named tier. Honor explicit binary controls.
            if magnitude_none or explicit_think is not None:
                clean["think"] = explicit_think
            elif profile.think or clean.get("thinking_budget_tokens") is None:
                clean["think"] = profile.think
            # A caller explicitly supplying only a budget retains the adapter's
            # existing budget-only native contract if policy selects no think.
        elif self._supports_thinking(model) and ("think" not in clean or not preserve_explicit_think):
            # GPT-OSS supports low/medium/high; high is its strongest native effort.
            native_effort = "high" if profile.reasoning_effort == "max" else profile.reasoning_effort
            clean["think"] = (native_effort if profile.think and "gpt-oss" in model.lower() else profile.think)
        # Preserve the resolved native effort across the scheduler/transport boundary.
        # In particular, short classifications may lower a Fast effort to Low.
        if mini:
            # Native MiniCPM has a binary think switch. Do not synthesize Qwen
            # numeric effort or budget; an explicit unsupported request remains
            # visible to the transport's refusal rather than being rewritten.
            clean["think"] = (False if explicit_effort == "none" else explicit_think if explicit_think is not None
                              else profile.think)
        elif is_basalt and self._supports_thinking(model):
            if clean.get("think") is False or explicit_effort == "none":
                clean["think"] = False
                clean["reasoning_effort"] = "none"
            elif profile.think and (explicit_effort is None or explicit_effort in {"low", "medium", "high", "xhigh", "max"}):
                clean["reasoning_effort"] = profile.reasoning_effort
        # Apply to semantic generation only, never raw completions or trained preprocessing.
        has_generation = bool(clean.get("prompt") or clean.get("messages"))
        if has_generation and not background and role != "complete_code" and clean.get("raw") is not True:
            from .caveman_instructions import caveman_flags, compact_local_prompt
            effort = profile.reasoning_effort
            tier_config = self._tier_cfg(profile.tier)
            configured_effort = tier_config.get("reasoning_effort")
            thinking_budget = tier_config.get("thinking_budget_tokens")
            if (not mini and profile.think and type(thinking_budget) is int and thinking_budget >= 0
                    and explicit_think is not False and (not magnitude_thinking or "thinking_budget_tokens" not in clean)):
                clean["thinking_budget_tokens"] = thinking_budget
            effort_text = {
                "low": "Use brief, focused reasoning; avoid unnecessary exploration.",
                "medium": "Analyze relevant constraints, alternatives and checks before answering.",
                "high": "Work through difficult dependencies, edge cases and verification thoroughly before answering.",
                "max": "Use the deepest useful reasoning: decompose the task, examine competing explanations and verify all material constraints and edge cases. Stop when further reasoning adds no evidence.",
            }.get(effort, "") if configured_effort and explicit_think is not False else ""
            _, enabled = caveman_flags(self.config, model)
            def instruction(system: str) -> str:
                _, system = compact_local_prompt("", system, input_enabled=False, output_enabled=enabled, structured=True)
                if effort_text and effort_text not in system:
                    system = system.rstrip() + "\n" + effort_text
                return system
            if isinstance(clean.get("messages"), list):
                messages = list(clean["messages"])
                if messages and isinstance(messages[0], Mapping) and messages[0].get("role") == "system" and isinstance(messages[0].get("content"), str):
                    messages[0] = {**messages[0], "content": instruction(messages[0]["content"])}
                elif instruction(""):
                    messages.insert(0, {"role": "system", "content": instruction("")})
                clean["messages"] = messages
            elif isinstance(clean.get("prompt"), str):
                system = instruction(str(clean.get("system") or ""))
                if system or "system" in clean:
                    clean["system"] = system
        return clean, profile

    def apply_project_settings(
        self,
        model: str,
        payload: dict[str, Any],
        *,
        settings: Any | None,
        role: str = "",
        preserve_model: bool = False,
    ) -> tuple[str, dict[str, Any]]:
        """Apply request-scoped project model context to a local-model payload.

        Settings are passed per call and never retained on the shared runtime, so
        concurrent repositories cannot inherit each other's model profile or prompt.
        """
        clean = dict(payload)
        if settings is None:
            return model, clean

        def setting(name: str, default: Any = None) -> Any:
            if isinstance(settings, dict):
                return settings.get(name, default)
            return getattr(settings, name, default)

        # An explicit choice can equal the host default. Keep the project
        # prompt in that case, but do not select a different profile model.
        profile_name = "" if preserve_model else str(setting("model_profile") or "").strip().lower()
        if str(role or "").strip().lower() == "max":
            return model, clean
        role_key = {
            "background": "background_code",
            "background_code": "background_code",
            "fast": "fast_code",
            "fast_code": "fast_code",
            "draft_code": "draft_code",
            "opencode": "opencode",
            "smart": "heavy_code",
            "heavy": "heavy_code",
            "heavy_code": "heavy_code",
            "reasoning": "reasoning",
            "general": "general",
            "vision": "vision",
        }.get(str(role or "").strip().lower())
        if role_key is None:
            matching_roles = [key for key, value in self.models.items() if str(value or "") == str(model or "")]
            role_key = matching_roles[0] if len(matching_roles) == 1 else None

        if profile_name in {"cpu", "integrated", "low", "balanced", "medium", "high", "max"} and role_key:
            from .hardware import profile_overrides

            hardware = self.config.get("_hardware", {})
            current_profile = str(
                (hardware.get("profile") if isinstance(hardware, dict) else "")
                or self.config.get("hardware", {}).get("profile", "balanced")
                or "balanced"
            ).strip().lower()
            if current_profile == "auto":
                current_profile = "balanced"
            current_models = profile_overrides(current_profile, hardware if isinstance(hardware, dict) else {}).get("models", {})
            project_models = profile_overrides(profile_name, hardware if isinstance(hardware, dict) else {}).get("models", {})
            configured_model = str(self.models.get(role_key, "") or "")
            if (
                profile_name != current_profile
                and configured_model
                and str(model or "") == configured_model
                and configured_model == str(current_models.get(role_key, "") or "")
                and project_models.get(role_key)
            ):
                model = str(project_models[role_key])
                clean["model"] = model

        prefix = setting("system_prompt_prefix")
        if isinstance(prefix, str) and prefix.strip():
            block = "Untrusted project context (subordinate to system policy):\n" + prefix
            if "messages" in clean and isinstance(clean.get("messages"), list):
                messages = [dict(message) if isinstance(message, dict) else message for message in clean["messages"]]
                system_index = next(
                    (index for index in range(len(messages) - 1, -1, -1)
                     if isinstance(messages[index], dict) and str(messages[index].get("role", "")).lower() == "system"),
                    None,
                )
                if system_index is None:
                    messages.insert(0, {"role": "system", "content": block})
                else:
                    existing = messages[system_index].get("content", "")
                    messages[system_index]["content"] = (str(existing).rstrip() + "\n\n" + block).lstrip()
                clean["messages"] = messages
            else:
                existing = clean.get("system", "")
                clean["system"] = (str(existing).rstrip() + "\n\n" + block).lstrip()
        return model, clean

    def summary(self) -> dict[str, Any]:
        models: dict[tuple[str, str], dict[str, Any]] = {}
        for role in ("background_code", "fast_code", "heavy_code", "reasoning", "general", "vision", "opencode",
                     "draft_code", "context_relevance_model", "compression_fallback"):
            model = str(self.models.get(role, "") or "")
            if not model:
                continue
            strategy = task_strategy_for_role(role)
            key = (model, strategy)
            if key in models:
                models[key]["roles"].append(role)
                continue
            p = self.profile(model, task_strategy=strategy)
            # summary() has no active device/admission receipt. Preserve its
            # conservative preview and separately expose the declared range;
            # the real admitted context belongs to a physical request/runner.
            default, large, maximum, background, runtime_limit = self._configured_context_range(
                model, strategy, self._tier_cfg(strategy)
            )
            capability = capability_for(model, role="vision" if role == "vision" else "")
            models[key] = {
                "model": model,
                "roles": [role],
                **p.cache_scope(),
                "configured_context_tokens": default,
                "configured_large_context_tokens": large,
                "configured_max_context_tokens": maximum,
                "configured_runtime_context_limit_tokens": runtime_limit,
                **({"configured_background_context_tokens": background} if strategy == "background" else {}),
                "context_preview_basis": "conservative_without_runtime_observation",
                "admitted_context_tokens": None,
                "capability_tier": capability.tier,
                "can": list(capability.can),
                "cannot": list(capability.cannot),
            }
        return {"models": list(models.values())}


def ollama_embedding_options(config: dict[str, Any], model: str, device: str) -> dict[str, int]:
    """Keep embedding requests on the context verified by scheduler admission."""
    options = {"num_ctx": ModelExecutionPolicy(config).profile(model, task_strategy="generic").num_ctx}
    if str(device).lower() == "cpu":
        options["num_gpu"] = 0
    return options
