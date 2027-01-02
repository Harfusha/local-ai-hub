from __future__ import annotations

from .managed_routes import managed_model_names, valid_managed_alias, require_non_vulkan_model_backend

import base64
import copy
from dataclasses import dataclass, field
import hashlib
import ipaddress
import json
import math
import os
import re
import stat
import tempfile
import tomllib
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .file_locks import exclusive_file_update, replace_with_windows_retry


class ConfigError(ValueError):
    """Raised when a Local AI Hub configuration cannot be parsed or validated."""


class RuntimeOverrideConflict(ConfigError):
    """Raised when an operator submits a stale runtime override snapshot."""


def _expand(value: Any) -> Any:
    if isinstance(value, str):
        return os.path.expandvars(os.path.expanduser(value))
    if isinstance(value, list):
        return [_expand(v) for v in value]
    if isinstance(value, dict):
        return {k: _expand(v) for k, v in value.items()}
    return value


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(override, dict):
        return copy.deepcopy(override)
    result = copy.deepcopy(base) if isinstance(base, dict) else {}
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def get_table(data: Any, key: str) -> dict[str, Any]:
    """Safely retrieve a nested dictionary table from a config or section."""
    if not isinstance(data, dict):
        return {}
    val = data.get(key)
    return val if isinstance(val, dict) else {}


def get_feature(data: Any, feature: str, default: bool = True) -> bool:
    """Safely retrieve a boolean feature flag from configuration."""
    features = get_table(data, "features")
    val = features.get(feature)
    if isinstance(val, bool):
        return val
    return default


def _read_toml(path: Path, *, required: bool = False,
               capture_digest: list[str | None] | None = None) -> dict[str, Any]:
    if not path.exists():
        if required:
            raise ConfigError(f"configuration file does not exist: {path}")
        if capture_digest is not None:
            capture_digest.append(None)
        return {}
    if not path.is_file():
        raise ConfigError(f"configuration path is not a file: {path}")
    try:
        with path.open("rb") as fh:
            if capture_digest is None:
                value = tomllib.load(fh)
            else:
                # The receipt binds the exact same bytes consumed by TOML.
                raw = fh.read()
                value = tomllib.loads(raw.decode("utf-8"))
                capture_digest.append(hashlib.sha256(raw).hexdigest())
    except (tomllib.TOMLDecodeError, OSError) as exc:
        raise ConfigError(f"cannot read TOML configuration {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ConfigError(f"configuration root must be a TOML table: {path}")
    return value


def _number(
    section: dict[str, Any],
    key: str,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
    label: str | None = None,
) -> None:
    if key not in section:
        return
    value = section[key]
    setting = label or key
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{setting} must be numeric")
    try:
        numeric = float(value)
    except OverflowError as exc:
        raise ConfigError(f"{setting} is outside the supported numeric range") from exc
    if not math.isfinite(numeric):
        raise ConfigError(f"{setting} must be finite")
    if minimum is not None and numeric < minimum:
        raise ConfigError(f"{setting} must be >= {minimum:g}")
    if maximum is not None and numeric > maximum:
        raise ConfigError(f"{setting} must be <= {maximum:g}")


NAMED_PREPROCESSING_PROFILE_HOLD = (
    "Named preprocessing speculative profiles are not available in public configuration until "
    "the isolated native owner and combined target/draft resource admission are qualified."
)


def named_preprocessing_profile_declared(config: Any) -> bool:
    """A named experiment is not a configured production route."""
    llama = config.get("llama_cpp") if isinstance(config, dict) else None
    routes = llama.get("models") if isinstance(llama, dict) else None
    return isinstance(routes, dict) and any(
        isinstance(entry, dict) and "preprocessing_speculative_profile" in entry
        for entry in routes.values()
    )


def require_public_preprocessing_profile_available(config: Any) -> None:
    if named_preprocessing_profile_declared(config):
        raise ConfigError(NAMED_PREPROCESSING_PROFILE_HOLD)


def validate_config(data: dict[str, Any]) -> None:
    """Validate the small set of invariants that can otherwise fail late at runtime.

    Local AI Hub deliberately leaves most feature-specific keys extensible. Validation
    focuses on transport, resource limits, and code-intelligence lifecycle settings.
    """
    if not isinstance(data, dict):
        raise ConfigError("configuration root must be a TOML table")

    local_hub = data.get("local_ai_hub")
    if not isinstance(local_hub, dict):
        raise ConfigError("[local_ai_hub] with config_schema_version = 1 is required; run the Local AI Hub updater")
    schema_version = local_hub.get("config_schema_version")
    if type(schema_version) is not int or schema_version != 1:
        raise ConfigError("config_schema_version = 1 is required; run the Local AI Hub updater")

    if "debug_traces" in data:
        raise ConfigError("[debug_traces] is retired; update Local AI Hub to migrate it into [telemetry]")
    observability = data.get("observability", {})
    if not isinstance(observability, dict):
        raise ConfigError("[observability] must be a TOML table")
    if "debug_traces" in observability:
        raise ConfigError("[observability.debug_traces] is retired; update Local AI Hub to migrate it into [telemetry]")
    features = data.get("features", {})
    if isinstance(features, dict) and "dashboard" in features:
        raise ConfigError("features.dashboard is retired; run the Local AI Hub updater to remove it")
    for old in ("coord", "coordination"):
        if old in data:
            raise ConfigError(f"[{old}] is retired; run the Local AI Hub updater to migrate it to features.coord")
    if isinstance(features, dict) and type(features.get("coord", True)) is not bool:
        raise ConfigError("features.coord must be a boolean")
    monitoring = data.get("monitoring", {})
    if isinstance(monitoring, dict) and "dashboard_enabled" in monitoring:
        raise ConfigError("monitoring.dashboard_enabled is retired; run the Local AI Hub updater to remove it")
    models = data.get("models")
    if isinstance(models, dict):
        for old, current in (("model_digest", "embedding_digest"), ("model_revision", "embedding_revision")):
            if old in models:
                raise ConfigError(f"models.{old} is retired; run the Local AI Hub updater to migrate it to models.{current}")

    for name in ("server", "security", "hardware", "monitoring", "openvino", "basalt", "scheduler", "laya", "commands", "client", "mcp", "code_intelligence", "code_index", "bundles", "resilience", "ollama", "llama_cpp", "ollama_subagents", "agent_state", "work_orchestrator", "browser_bridge", "headless", "features", "routing", "rag", "worker_pool", "training_capture"):
        if name in data and not isinstance(data[name], dict):
            raise ConfigError(f"[{name}] must be a TOML table")

    if "nomic_shadow" in data:
        from .nomic_retrieval_config import nomic_shadow_owner_config
        try:
            nomic_shadow_owner_config(data, allow_heldout_only=True)
        except (TypeError, ValueError, KeyError) as exc:
            raise ConfigError(str(exc)) from exc

    if "nomic_retrieval" in data or "nomic_cpu_retrieval" in data:
        from .nomic_retrieval_config import declared_nomic_device, nomic_cpu_owner_config, nomic_cuda_owner_config
        try:
            device = declared_nomic_device(data)
            if device == "cpu":
                nomic_cpu_owner_config(data)
            elif device == "cuda:0":
                nomic_cuda_owner_config(data)
        except (TypeError, ValueError, KeyError) as exc:
            raise ConfigError(str(exc)) from exc

    capture = data.get("training_capture", {})
    if "teacher" in capture:
        teacher = capture["teacher"]
        if not isinstance(teacher, dict):
            raise ConfigError("training_capture.teacher must be a TOML table")
        if "enabled" in teacher and type(teacher["enabled"]) is not bool:
            raise ConfigError("training_capture.teacher.enabled must be a boolean")
        if "by_task" in teacher:
            routes = teacher["by_task"]
            if not isinstance(routes, dict) or not routes:
                raise ConfigError("training_capture.teacher.by_task must be a non-empty TOML table")
            supported_tasks = {"decision", "embedding", "preprocessing"}
            if any(task not in supported_tasks for task in routes):
                raise ConfigError(
                    "training_capture.teacher.by_task supports only decision, embedding, and preprocessing"
                )
            for task, route in routes.items():
                if not isinstance(route, dict) or set(route) != {"model", "revision"}:
                    raise ConfigError(
                        f"training_capture.teacher.by_task.{task} must contain exactly model and revision"
                    )
                if any(type(route[key]) is not str or not route[key].strip()
                       for key in ("model", "revision")):
                    raise ConfigError(
                        f"training_capture.teacher.by_task.{task}.model and revision must be nonblank strings"
                    )
        if teacher.get("enabled") is True and "by_task" not in teacher:
            if any(type(teacher.get(key)) is not str or not teacher[key].strip()
                   for key in ("model", "revision")):
                raise ConfigError("enabled training teacher requires a pinned global or per-task route")
    if type(capture.get("enabled", False)) is not bool:
        raise ConfigError("training_capture.enabled must be a boolean")
    if capture.get("mode", "metadata") not in ("metadata", "personal"):
        raise ConfigError("training_capture.mode must be metadata or personal")
    for key in ("personal_roots", "personal_code_roots"):
        roots = capture.get(key, [])
        if (not isinstance(roots, list) or any(type(root) is not str or not root or root.strip() != root
                or "\x00" in root or not Path(root).is_absolute() for root in roots)):
            raise ConfigError(f"training_capture.{key} must be absolute paths")

    magnitude = data.get("magnitude", {})
    if not isinstance(magnitude, dict) or type(magnitude.get("enabled", False)) is not bool:
        raise ConfigError("magnitude must be a table with a boolean enabled setting")
    if magnitude.get("enabled") is True:
        from .magnitude_provider import MagnitudeRoute
        try:
            MagnitudeRoute.from_config(data)
        except (ValueError, OSError) as exc:
            raise ConfigError(str(exc)) from exc

    basalt = data.get("basalt", {})
    if isinstance(basalt, dict):
        from .basalt_profiles import experimental_mini, mini_kv_valid, valid_prefill_chunk
        if "model" in basalt:
            raise ConfigError("basalt.model is retired; run the Local AI Hub updater to migrate to basalt.models")
        if "prefill_chunk_tokens" in basalt:
            raise ConfigError("basalt.prefill_chunk_tokens must be explicit per model")
        if type(basalt.get("enabled", False)) is not bool:
            raise ConfigError("basalt.enabled must be a boolean")
        entries = basalt.get("models", {})
        if not isinstance(entries, dict):
            raise ConfigError("basalt.models must be a table")
        for name, entry in entries.items():
            if (not isinstance(name, str) or not name or name != name.strip() or "\x00" in name
                    or not isinstance(entry, dict)):
                raise ConfigError("basalt.models must map nonempty model names to tables")
            if "enabled" in entry and type(entry["enabled"]) is not bool:
                raise ConfigError("basalt model enabled must be a boolean")
            if entry.get("model", name) != name:
                raise ConfigError("basalt model identity must match its table name")
            # The experimental MiniCPM route has a model-local FP16 KV rule.
            # Its NVFP4 pack name denotes weights, not the cache precision.
            # Common Qwen settings and disabled experiments are not Mini KV.
            if (basalt.get("enabled") is True and entry.get("enabled", True) is True
                    and experimental_mini(name) and "kv" in entry and not mini_kv_valid(entry["kv"])):
                raise ConfigError("Experimental MiniCPM Basalt KV must be fp16 in its basalt.models entry; NVFP4 names the weights")
        prefill_routes = [(name, entry.get("prefill_chunk_tokens"),
                           entry.get("context_tokens", basalt.get("context_tokens", 32768)))
                          for name, entry in entries.items() if isinstance(entry, dict)
                          and "prefill_chunk_tokens" in entry] if isinstance(entries, dict) else []
        for name, chunk, context in prefill_routes:
            if not valid_prefill_chunk(chunk, context) or (experimental_mini(name) and chunk is not None):
                raise ConfigError("Basalt prefill_chunk_tokens must be a positive integer within the exact stable model context")

    routing = data.get("routing", {})
    if isinstance(routing, dict) and "fast_plain_text_model" in routing:
        from .basalt_profiles import experimental_mini
        candidate = routing["fast_plain_text_model"]
        if type(candidate) is not str or (candidate and not experimental_mini(candidate)):
            raise ConfigError("routing.fast_plain_text_model must be empty or the exact experimental MiniCPM native identity")

    preprocessing = data.get("preprocessing", {})
    if not isinstance(preprocessing, dict):
        raise ConfigError("[preprocessing] must be a TOML table")
    if type(preprocessing.get("warm_basalt_model", "")) is not str:
        raise ConfigError("preprocessing.warm_basalt_model must be a string")

    if "scope" in data.get("rag", {}):
        raise ConfigError("rag.scope was removed; use actual workspace/repository scope")

    worker_pool = data.get("worker_pool", {})
    if isinstance(worker_pool, dict):
        _number(worker_pool, "cpu_workers", minimum=1, maximum=32)
        _number(worker_pool, "io_workers", minimum=1, maximum=64)
        _number(worker_pool, "inference_workers", minimum=1, maximum=16)

    server = data.get("server", {})
    if isinstance(server, dict) and server.get("bind", "127.0.0.1") != "127.0.0.1":
        raise ConfigError("server.bind must be 127.0.0.1; Local AI Hub is loopback-only")

    code_index = data.get("code_index", {})
    if isinstance(code_index, dict):
        _number(code_index, "max_index_bytes", minimum=1_048_576, maximum=100 * 1024 * 1024 * 1024)

    for retired_key in ("max_queued_per_tenant", "max_inflight_per_tenant"):
        if retired_key in data.get("scheduler", {}):
            raise ConfigError(f"scheduler.{retired_key} was removed; Local AI Hub has a single local owner")


    work = data.get("work_orchestrator", {})
    if isinstance(work, dict):
        _number(work, "max_active_work_orders", minimum=1, maximum=16)
        _number(work, "max_pending_work_orders", minimum=1, maximum=256)
        _number(work, "worker_idle_seconds", minimum=5, maximum=3600)
        _number(work, "max_steps", minimum=1, maximum=64)
        _number(work, "max_llm_steps", minimum=1, maximum=32)
        _number(work, "max_replans", minimum=0, maximum=4)
        _number(work, "max_seconds", minimum=30, maximum=7200)
        _number(work, "parallel_llm_steps", minimum=1, maximum=8)
        _number(work, "parallel_deterministic_steps", minimum=1, maximum=16)
        _number(work, "step_retry_limit", minimum=0, maximum=4)
        _number(work, "validation_commands", minimum=1, maximum=8)
        _number(work, "max_patch_files", minimum=1, maximum=128)
        _number(work, "max_patch_bytes", minimum=4096, maximum=4 * 1024 * 1024)
        _number(work, "default_max_output_tokens", minimum=64, maximum=4096)
        profile = str(work.get("default_response_profile", "compact")).strip().lower()
        if profile not in {"minimal", "compact", "standard", "debug"}:
            raise ConfigError("work_orchestrator.default_response_profile must be minimal, compact, standard, or debug")

    agent_state = data.get("agent_state", {})
    if isinstance(agent_state, dict):
        _number(agent_state, "event_retention_days", minimum=1, maximum=3650)
        _number(agent_state, "max_payload_bytes", minimum=1024, maximum=10 * 1024 * 1024)
        _number(agent_state, "snapshot_interval_events", minimum=1, maximum=10000)
        _number(agent_state, "cleanup_batch_size", minimum=1, maximum=10000)
        for reviewer_kind in ("problem_reviewers", "learning_reviewers"):
            reviewers = agent_state.get(reviewer_kind, {})
            field = f"agent_state.{reviewer_kind}"
            if not isinstance(reviewers, dict) or len(reviewers) > 64:
                raise ConfigError(f"{field} must map at most 64 reviewer IDs to Ed25519 public keys")
            seen_reviewer_keys: set[bytes] = set()
            for reviewer_id, encoded_key in reviewers.items():
                if (not isinstance(reviewer_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", reviewer_id)
                        or not isinstance(encoded_key, str)):
                    raise ConfigError(f"{field} requires canonical reviewer IDs and base64 Ed25519 keys")
                try:
                    public_key = base64.b64decode(encoded_key, validate=True)
                except (ValueError, TypeError) as exc:
                    raise ConfigError(f"{field} contains invalid base64") from exc
                if len(public_key) != 32 or public_key in seen_reviewer_keys:
                    raise ConfigError(f"{field} keys must be unique 32-byte Ed25519 keys")
                seen_reviewer_keys.add(public_key)

    from .automation import validate_config as validate_automation_config
    try:
        validate_automation_config(data.get("automation", {}))
    except (ValueError, TypeError) as exc:
        raise ConfigError(str(exc)) from exc
    browser_bridge = data.get("browser_bridge", {})
    if isinstance(browser_bridge, dict):
        if "enabled" in browser_bridge and not isinstance(browser_bridge["enabled"], bool):
            raise ConfigError("browser_bridge.enabled must be a boolean")
        allowed_origins = browser_bridge.get("allowed_origins", [])
        if not isinstance(allowed_origins, list) or len(allowed_origins) > 32 or not all(isinstance(item, str) and item.strip() for item in allowed_origins):
            raise ConfigError("browser_bridge.allowed_origins must be a list of non-empty strings")
        if any("*" in item for item in allowed_origins):
            raise ConfigError("browser_bridge.allowed_origins must contain exact origins; wildcards are not allowed")
        if "tenant" in browser_bridge:
            raise ConfigError("browser_bridge.tenant was removed; Local AI Hub has a single local owner")
        _number(browser_bridge, "capability_ttl_seconds", minimum=1, maximum=3600)
        _number(browser_bridge, "max_payload_bytes", minimum=1024, maximum=64 * 1024 * 1024)
        _number(browser_bridge, "max_screenshot_bytes", minimum=1024, maximum=32 * 1024 * 1024)
        _number(browser_bridge, "max_dom_chars", minimum=1024, maximum=16 * 1024 * 1024)
        _number(browser_bridge, "max_context_chars", minimum=1024, maximum=16 * 1024 * 1024)
        _number(browser_bridge, "max_elements", minimum=1, maximum=4096)

    server = data.get("server", {})
    port = server.get("port", 11435)
    if isinstance(port, bool) or not isinstance(port, int) or not (1 <= port <= 65535):
        raise ConfigError("server.port must be an integer between 1 and 65535")
    _number(server, "request_timeout_seconds", minimum=1, maximum=86400)
    if "execution_budget" in data:
        from .request_budget import ExecutionBudget
        configured_budget = data["execution_budget"]
        if not isinstance(configured_budget, dict) or set(configured_budget) - {"limits"}:
            raise ConfigError("[execution_budget] accepts only the limits table")
        try:
            ExecutionBudget.from_request(data)
        except ValueError as exc:
            raise ConfigError(str(exc)) from exc
    _number(server, "request_body_timeout_seconds", minimum=1, maximum=3600)
    _number(server, "max_concurrent_requests", minimum=4, maximum=4096)
    _number(server, "overload_wait_seconds", minimum=0, maximum=10)
    _number(server, "max_request_body_bytes", minimum=1024, maximum=512 * 1024 * 1024)

    headless = data.get("headless", {})
    _number(
        headless,
        "health_probe_timeout_seconds",
        minimum=0.1,
        maximum=5.0,
        label="headless.health_probe_timeout_seconds",
    )

    hardware = data.get("hardware", {})
    models = data.get("models", {})
    if not isinstance(models, dict):
        raise ConfigError("models must be a TOML table")
    primary = models.get("primary", "")
    if not isinstance(primary, str) or primary != primary.strip() or "\x00" in primary:
        raise ConfigError("models.primary must be a trimmed model identifier or an empty string")
    from .model_tiers import max_tier_config_error
    if tier_error := max_tier_config_error(data):
        raise ConfigError(tier_error)
    if not isinstance(models.get("allow_hf_downloads", False), bool):
        raise ConfigError("models.allow_hf_downloads must be boolean")
    profile = str(hardware.get("profile", "auto") or "auto").lower()
    if profile not in {"auto", "cpu", "integrated", "low", "balanced", "medium", "high", "max"}:
        raise ConfigError("hardware.profile must be one of auto, cpu, integrated, low, balanced, medium, high, max")

    openvino = data.get("openvino", {})
    if isinstance(openvino, dict):
        priority = openvino.get("device_priority", ["NPU", "GPU", "CPU"])
        if not isinstance(priority, list) or not priority or not all(isinstance(item, str) and item.strip() for item in priority):
            raise ConfigError("openvino.device_priority must be a non-empty list of device names")

    scheduler = data.get("scheduler", {})
    _number(scheduler, "opencode_gpu_headroom_fraction", minimum=0, maximum=1)
    _number(scheduler, "opencode_gpu_headroom_bytes", minimum=0, maximum=2**50)
    if "opencode_gpu_headroom_bytes" in scheduler and type(scheduler["opencode_gpu_headroom_bytes"]) is not int:
        raise ConfigError("scheduler.opencode_gpu_headroom_bytes must be an integer")
    _number(scheduler, "model_switch_failure_cooldown_seconds", minimum=1, maximum=3600)
    _number(scheduler, "idle_timeout_seconds", minimum=0, maximum=86400)
    _number(scheduler, "max_caller_wait_timeout_seconds", minimum=1, maximum=86400)
    shared_gpu_path = scheduler.get("external_gpu_reservation_path")
    if shared_gpu_path not in (None, ""):
        if not isinstance(shared_gpu_path, str) or "\x00" in shared_gpu_path:
            raise ConfigError("scheduler.external_gpu_reservation_path must be an absolute local path")
        shared_gpu = Path(shared_gpu_path).expanduser()
        if (not shared_gpu.is_absolute() or shared_gpu.name != "external-gpu-reservation"
                or shared_gpu.drive.startswith("\\\\")):
            raise ConfigError(
                "scheduler.external_gpu_reservation_path must name the local external-gpu-reservation fence"
            )

    laya = data.get("laya", {})
    if type(laya.get("enabled", True)) is not bool:
        raise ConfigError("laya.enabled must be boolean")
    if "mode" in laya:
        raise ConfigError("laya.mode is no longer supported; Laya decisions always run as active advisories")
    _number(laya, "idle_unload_seconds", minimum=0, maximum=86_400, label="laya.idle_unload_seconds")
    idle_unload_seconds = laya.get("idle_unload_seconds") if isinstance(laya, dict) else None
    if isinstance(idle_unload_seconds, (int, float)) and not isinstance(idle_unload_seconds, bool) and not math.isfinite(float(idle_unload_seconds)):
        raise ConfigError("laya.idle_unload_seconds must be finite")
    laya_runtime = laya.get("runtime", {}) if isinstance(laya, dict) else {}
    if not isinstance(laya_runtime, dict):
        raise ConfigError("laya.runtime must be a table")
    laya_reviewers = laya.get("reviewers", {}) if isinstance(laya, dict) else {}
    if not isinstance(laya_reviewers, dict):
        raise ConfigError("laya.reviewers must be a table")
    reviewer_public_keys = laya_reviewers.get("public_keys", [])
    if (type(reviewer_public_keys) is not list
            or any(type(key) is not str or not key.strip() for key in reviewer_public_keys)):
        raise ConfigError("laya.reviewers.public_keys must be a list of OpenSSH public-key strings")
    if reviewer_public_keys:
        raise ConfigError("SSH reviewer keys are retired; Laya review is local-only")
    allow_laya_cpu = laya_runtime.get("allow_cpu", False)
    if type(allow_laya_cpu) is not bool:
        raise ConfigError("laya.runtime allow_cpu must be a boolean")
    laya_cpu_only = laya_runtime.get("cpu_only", False)
    if type(laya_cpu_only) is not bool:
        raise ConfigError("laya.runtime cpu_only must be a boolean")
    if laya_cpu_only and not allow_laya_cpu:
        raise ConfigError("laya.runtime cpu_only requires allow_cpu")
    from .trained_models import laya_checkpoint_configuration

    source, invalid_fields = laya_checkpoint_configuration(laya_runtime)
    if source is not None and invalid_fields:
        raise ConfigError(f"laya.runtime invalid checkpoint configuration: {', '.join(invalid_fields)}")

    resilience = data.get("resilience", {})
    if "model_fallback_enabled" in resilience and type(resilience["model_fallback_enabled"]) is not bool:
        raise ConfigError("resilience.model_fallback_enabled must be a boolean")
    max_model_fallbacks = resilience.get("max_model_fallbacks")
    if "max_model_fallbacks" in resilience and (type(max_model_fallbacks) is not int
            or not 0 <= max_model_fallbacks <= 15):
        raise ConfigError("resilience.max_model_fallbacks must be an integer from 0 to 15")
    model_fallbacks = resilience.get("model_fallbacks", {})
    if not isinstance(model_fallbacks, dict):
        raise ConfigError("resilience.model_fallbacks must be a table of explicit model-to-model mappings")
    for requested_model, candidates in model_fallbacks.items():
        if (type(requested_model) is not str or not requested_model or requested_model.strip() != requested_model
                or "\x00" in requested_model):
            raise ConfigError("resilience.model_fallbacks keys must be nonempty model IDs without surrounding whitespace")
        if (not isinstance(candidates, list) or any(
                type(candidate) is not str or not candidate or candidate.strip() != candidate or "\x00" in candidate
                for candidate in candidates)):
            raise ConfigError(f"resilience.model_fallbacks.{requested_model} must be a list of nonempty model IDs")
    _number(resilience, "singleflight_wait_timeout_seconds", minimum=0.1, maximum=3600)
    _number(resilience, "repository_search_timeout_seconds", minimum=0.1, maximum=900)
    _number(resilience, "scheduler_wait_timeout_seconds", minimum=0.1, maximum=86400)

    try:
        require_non_vulkan_model_backend(data)
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc

    ollama = data.get("ollama", {})
    if "enabled" in ollama and type(ollama["enabled"]) is not bool:
        raise ConfigError("ollama.enabled must be a boolean")
    _number(ollama, "startup_timeout_seconds", minimum=1, maximum=300)

    llama_cpp = data.get("llama_cpp", {})
    if isinstance(llama_cpp, dict):
        require_public_preprocessing_profile_available(data)
        mode = str(llama_cpp.get("mode", "auto")).strip().lower()
        if mode not in {"off", "auto", "on"}:
            raise ConfigError("llama_cpp.mode must be off, auto, or on")
        backend = llama_cpp.get("backend", "auto")
        if not isinstance(backend, str) or backend not in {"auto", "cuda"}:
            raise ConfigError("llama_cpp.backend must be auto or cuda")
        cache_types = {"f16", "q4_0", "q4_1", "iq4_nl"}
        for cache_key in ("cache_type_k", "cache_type_v"):
            cache_type = llama_cpp.get(cache_key)
            if cache_type is not None and (not isinstance(cache_type, str) or cache_type not in cache_types):
                raise ConfigError(f"llama_cpp.{cache_key} must use a supported llama.cpp KV cache type (f16 or 4-bit)")
        if "managed_model_sha256" in llama_cpp:
            digest = llama_cpp["managed_model_sha256"]
            if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                raise ConfigError("llama_cpp.managed_model_sha256 must be a lowercase SHA-256 digest")
        _number(llama_cpp, "model_load_timeout_seconds", minimum=1, maximum=3600)
        _number(llama_cpp, "startup_timeout_seconds", minimum=1, maximum=3600)
        configured_model_dir = llama_cpp.get("model_dir")
        if configured_model_dir is not None and (
            not isinstance(configured_model_dir, str) or not configured_model_dir.strip()
            or not Path(configured_model_dir).is_absolute()
        ):
            raise ConfigError("llama_cpp.model_dir must be an absolute local model directory")
        model_filename = str(llama_cpp.get("managed_model_filename", "hub-managed.gguf")).strip()
        if not model_filename or Path(model_filename).name != model_filename or not model_filename.lower().endswith(".gguf"):
            raise ConfigError("llama_cpp.managed_model_filename must be a .gguf filename inside the managed model directory")
        models = llama_cpp.get("models", {})
        if not isinstance(models, dict):
            raise ConfigError("llama_cpp.models must be a TOML table")
        selected_models = managed_model_names(llama_cpp)
        if "managed_model_logical" in llama_cpp or "managed_model_logicals" in llama_cpp:
            if not selected_models or any("vl" in logical.lower() or not isinstance(models.get(logical), dict)
                                          for logical in selected_models):
                raise ConfigError("llama_cpp.managed_model_logical or managed_model_logicals must identify unique configured text models")
            if len(selected_models) > 1:
                if "managed_model_sha256" in llama_cpp:
                    raise ConfigError("Multiple managed models require individual model files, not a global digest")
                if any(not isinstance(models[logical].get("model_filename"), str) for logical in selected_models):
                    raise ConfigError("Multiple managed models require individually configured model filenames")
                routes = [models[name] for name in selected_models]
                aliases = [str(route.get("served_model", name)).strip() for name, route in zip(selected_models, routes)]
                urls = {str(route.get("url", "")).rstrip("/") for route in routes}
                if len(set(aliases)) != len(aliases) or len(urls) != 1:
                    raise ConfigError("Multiple managed models require unique served aliases on one loopback router")
        if "managed_with_ollama" in llama_cpp:
            mixed = llama_cpp["managed_with_ollama"]
            if not isinstance(mixed, bool):
                raise ConfigError("llama_cpp.managed_with_ollama must be a boolean")
            if mixed and (mode != "on" or backend != "cuda" or not selected_models
                          or not isinstance(data.get("ollama"), dict) or data["ollama"].get("enabled") is not True):
                raise ConfigError("llama_cpp.managed_with_ollama requires enabled Ollama, managed CUDA, and an explicit model")
            if mixed and isinstance(data.get("smart_ollama"), dict) and bool(data["smart_ollama"].get("enabled", False)):
                raise ConfigError("llama_cpp.managed_with_ollama does not support smart_ollama")
        for policy in ("lazy_load_models", "allow_cpu_fallback", "explicit_model_loads", "fallback_to_ollama"):
            if policy in llama_cpp and type(llama_cpp[policy]) is not bool:
                raise ConfigError(f"llama_cpp.{policy} must be a boolean")
        if llama_cpp.get("lazy_load_models") is True:
            if (mode != "on" or backend != "cuda" or not selected_models
                    or llama_cpp.get("managed_with_ollama") is True
                    or llama_cpp.get("fallback_to_ollama") is not False
                    or llama_cpp.get("allow_cpu_fallback") is not False):
                raise ConfigError("llama_cpp.lazy_load_models requires explicit managed CUDA routes and no CPU/Ollama fallback")
            if any(not models[name].get("model_filename") or not models[name].get("model_sha256") for name in selected_models):
                raise ConfigError("Lazy managed CUDA routes require exact per-model asset filename and digest")
        if llama_cpp.get("explicit_model_loads") is True:
            vision_model = get_table(data, "models").get("vision")
            vision_entry = models.get(vision_model) if isinstance(vision_model, str) else None
            if (mode != "on" or backend != "cuda" or vision_model not in selected_models
                    or not get_feature(data, "vision") or not isinstance(vision_entry, dict)
                    or llama_cpp.get("fallback_to_ollama") is not False
                    or llama_cpp.get("allow_cpu_fallback") is not False
                    or not all(isinstance(vision_entry.get(key), str) and vision_entry.get(key)
                               for key in ("model_filename", "mmproj_filename"))):
                raise ConfigError("llama_cpp.explicit_model_loads requires the selected managed CUDA vision route with local model and projector files and no fallback")
        for model, entry in models.items():
            if not isinstance(entry, dict):
                raise ConfigError(f"llama_cpp.models.{model} must be a TOML table")
            route_model_dir = entry.get("model_dir")
            if route_model_dir is not None and (
                not isinstance(route_model_dir, str) or not route_model_dir.strip()
                or not Path(route_model_dir).is_absolute()
            ):
                raise ConfigError(f"llama_cpp.models.{model}.model_dir must be an absolute local model directory")
            raw_url = str(entry.get("url", "")).strip()
            try:
                parsed = urlsplit(raw_url)
                if parsed.port is not None and not 1 <= parsed.port <= 65535:
                    raise ValueError("invalid port")
            except ValueError as exc:
                raise ConfigError(f"llama_cpp.models.{model}.url is invalid") from exc
            host = (parsed.hostname or "").lower()
            is_loopback = host in {"localhost", "127.0.0.1", "::1"}
            if not is_loopback:
                try:
                    is_loopback = ipaddress.ip_address(host).is_loopback
                except ValueError:
                    is_loopback = False
            if parsed.scheme not in {"http", "https"} or not is_loopback or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in {"", "/"}:
                raise ConfigError(f"llama_cpp.models.{model}.url must be a loopback HTTP(S) base URL")
            if not valid_managed_alias(entry.get("served_model", model)):
                raise ConfigError(f"llama_cpp.models.{model}.served_model must be a safe model alias")
            _number(entry, "context_length", minimum=512, maximum=131072)
            for filename_key, digest_key in (
                ("model_filename", "model_sha256"), ("mmproj_filename", "mmproj_sha256"),
                ("spec_draft_model_filename", "spec_draft_model_sha256"),
            ):
                filename = entry.get(filename_key)
                digest = entry.get(digest_key)
                if filename is None and digest is None:
                    continue
                if (not isinstance(filename, str) or not filename or Path(filename).name != filename
                        or not filename.lower().endswith(".gguf")):
                    raise ConfigError(f"llama_cpp.models.{model}.{filename_key} must be a .gguf filename inside the managed model directory")
                if digest is not None and (not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)):
                    raise ConfigError(f"llama_cpp.models.{model}.{digest_key} must be a lowercase SHA-256 digest")
            image_min_tokens = entry.get("image_min_tokens")
            if image_min_tokens is not None:
                context_length = entry.get("context_length")
                if (type(image_min_tokens) is not int or type(context_length) is not int
                        or not 1 <= image_min_tokens < context_length):
                    raise ConfigError(f"llama_cpp.models.{model}.image_min_tokens must be a positive integer below context_length")
                if (mode != "on" or backend != "cuda" or model not in selected_models
                        or get_table(data, "models").get("vision") != model or not get_feature(data, "vision")
                        or not all(entry.get(key) for key in ("model_filename", "model_sha256", "mmproj_filename", "mmproj_sha256"))):
                    raise ConfigError(f"llama_cpp.models.{model}.image_min_tokens requires the selected pinned managed CUDA vision route")
            gpu_layers = entry.get("gpu_layers")
            if gpu_layers is not None and (type(gpu_layers) is not int or not 0 <= gpu_layers <= 999):
                raise ConfigError(f"llama_cpp.models.{model}.gpu_layers must be an integer between 0 and 999")
            load_mode = entry.get("load_mode")
            if load_mode is not None and (
                not isinstance(load_mode, str)
                or load_mode not in {"auto", "none", "mmap", "mlock", "mmap+mlock", "dio"}
            ):
                raise ConfigError(
                    f"llama_cpp.models.{model}.load_mode must be auto, none, mmap, mlock, mmap+mlock, or dio"
                )
            lazy_mode = entry.get("lazy_mode")
            if lazy_mode is not None and (
                not isinstance(lazy_mode, str) or lazy_mode not in {"auto", "on", "off"}
            ):
                raise ConfigError(f"llama_cpp.models.{model}.lazy_mode must be auto, on, or off")
            flash_attention = entry.get("flash_attention")
            if flash_attention is not None and (not isinstance(flash_attention, str) or flash_attention not in {"auto", "on", "off"}):
                raise ConfigError(f"llama_cpp.models.{model}.flash_attention must be auto, on, or off")
            if flash_attention == "off" and entry.get("cache_type_v", llama_cpp.get("cache_type_v", "q4_0")) != "f16":
                raise ConfigError(f"llama_cpp.models.{model}.flash_attention=off requires f16 cache_type_v")
            spec_type = entry.get("spec_type")
            if spec_type is not None and (not isinstance(spec_type, str) or spec_type not in {
                "none", "draft-simple", "draft-eagle3", "draft-mtp", "draft-dflash",
                "draft-dflash2", "draft-dspark",
                "ngram-simple", "ngram-map-k", "ngram-map-k4v", "ngram-mod", "ngram-cache",
            }):
                raise ConfigError(f"llama_cpp.models.{model}.spec_type is not supported by the managed runner")
            spec_draft_n_max = entry.get("spec_draft_n_max")
            if spec_draft_n_max is not None and (
                type(spec_draft_n_max) is not int or not 1 <= spec_draft_n_max <= 256
            ):
                raise ConfigError(f"llama_cpp.models.{model}.spec_draft_n_max must be an integer between 1 and 256")
            if spec_draft_n_max is not None and spec_type not in {
                "draft-simple", "draft-eagle3", "draft-mtp", "draft-dflash", "draft-dflash2", "draft-dspark",
            }:
                raise ConfigError(f"llama_cpp.models.{model}.spec_draft_n_max requires a draft spec_type")
            from .preprocessing_speculative_presets import short_speculation_options
            try:
                short_speculation = short_speculation_options(model, entry)
            except ValueError as exc:
                raise ConfigError(str(exc)) from exc
            if short_speculation is not None and (mode != "on" or backend != "cuda" or model not in selected_models
                                                   or type(llama_cpp.get("parallel", 1)) is not int
                                                   or llama_cpp.get("parallel", 1) != 1):
                raise ConfigError("Pinned short preprocessing speculation requires one selected managed CUDA slot")
            draft_filename = entry.get("spec_draft_model_filename")
            if draft_filename is not None and spec_type not in {"draft-simple", "draft-eagle3", "draft-dflash", "draft-dflash2", "draft-dspark"} and short_speculation is None:
                raise ConfigError(f"llama_cpp.models.{model}.spec_draft_model_filename requires a draft model spec_type")
            if spec_type in {"draft-simple", "draft-eagle3", "draft-dflash", "draft-dflash2", "draft-dspark"} and draft_filename is None:
                raise ConfigError(f"llama_cpp.models.{model}.{spec_type} requires spec_draft_model_filename")
            if "moe_cache_fit" in entry and type(entry["moe_cache_fit"]) is not bool:
                raise ConfigError(f"llama_cpp.models.{model}.moe_cache_fit must be a boolean")
            reserve = entry.get("moe_vram_reserve_mib")
            if reserve is not None and (type(reserve) is not int or not 1 <= reserve <= 262144
                                        or entry.get("moe_cache_fit") is not True or entry.get("fit") == "off"):
                raise ConfigError(f"llama_cpp.models.{model}.moe_vram_reserve_mib requires MoE fit and 1 through 262144 MiB")
            cpu_share = entry.get("moe_cache_cpu_share")
            if cpu_share is not None and (
                type(cpu_share) not in {int, float} or not 0 <= cpu_share <= 1
            ):
                raise ConfigError(f"llama_cpp.models.{model}.moe_cache_cpu_share must be between 0 and 1")
            if isinstance(cpu_share, (int, float)) and cpu_share > 0:
                cache_mib = entry.get("moe_cache_mib")
                cpu_experts = entry.get("n_cpu_moe")
                cache_enabled = (
                    type(cache_mib) is int and cache_mib > 0
                    or cache_mib is None and entry.get("moe_cache_fit") is True
                )
                cpu_experts_enabled = (
                    type(cpu_experts) is int and cpu_experts > 0
                    or cpu_experts is None and entry.get("moe_cache_fit") is True
                )
                if not cache_enabled or not cpu_experts_enabled:
                    raise ConfigError(
                        f"llama_cpp.models.{model}.moe_cache_cpu_share requires an enabled GPU MoE cache "
                        "and CPU experts; set positive moe_cache_mib and n_cpu_moe, or leave those values "
                        "unset with moe_cache_fit = true"
                    )
            if (entry.get("moe_cache_fit") is True or cpu_share is not None) and (
                mode != "on" or backend != "cuda"
            ):
                raise ConfigError(
                    f"llama_cpp.models.{model} adaptive MoE cache options require the managed CUDA runner"
                )
            ram_cache_mib = entry.get("moe_ram_cache_mib")
            if ram_cache_mib is not None and (
                type(ram_cache_mib) is not int or not 0 <= ram_cache_mib <= 262_144
            ):
                raise ConfigError(
                    f"llama_cpp.models.{model}.moe_ram_cache_mib must be an integer between 0 and 262144"
                )
            if ram_cache_mib is not None and ram_cache_mib > 0 and (
                mode != "on" or backend != "cuda"
            ):
                raise ConfigError(
                    f"llama_cpp.models.{model}.moe_ram_cache_mib requires the managed CUDA runner"
                )
            if ram_cache_mib is not None and ram_cache_mib > 0 and not (
                entry.get("moe_cache_fit") is True
                or type(entry.get("n_cpu_moe")) is int and entry["n_cpu_moe"] > 0
            ):
                raise ConfigError(
                    f"llama_cpp.models.{model}.moe_ram_cache_mib requires MoE CPU experts"
                )
            for key in ("no_repack", "no_host"):
                flag = entry.get(key)
                if flag is not None and type(flag) is not bool:
                    raise ConfigError(f"llama_cpp.models.{model}.{key} must be a boolean")
            if entry.get("fit") is not None and entry["fit"] not in ("on", "off"):
                raise ConfigError(f"llama_cpp.models.{model}.fit must be on or off")
            kv_cache_types = {"f16", "q4_0", "q4_1", "iq4_nl"}
            for key in ("cache_type_k", "cache_type_v"):
                value = entry.get(key)
                if value is not None and (not isinstance(value, str) or value not in kv_cache_types):
                    raise ConfigError(
                        f"llama_cpp.models.{model}.{key} must use a supported llama.cpp KV cache type (f16 or 4-bit)"
                    )
            for key in ("batch_size", "ubatch_size"):
                value = entry.get(key)
                if value is not None and (type(value) is not int or not 1 <= value <= 131_072):
                    raise ConfigError(f"llama_cpp.models.{model}.{key} must be an integer between 1 and 131072")
            batch_size, ubatch_size = entry.get("batch_size"), entry.get("ubatch_size")
            if batch_size is not None and ubatch_size is not None and ubatch_size > batch_size:
                raise ConfigError(f"llama_cpp.models.{model}.ubatch_size must not exceed batch_size")
            for key, maximum in (("n_cpu_moe", 999), ("moe_cache_mib", 262_144)):
                value = entry.get(key)
                if value is not None and (type(value) is not int or not 0 <= value <= maximum):
                    raise ConfigError(
                        f"llama_cpp.models.{model}.{key} must be an integer between 0 and {maximum}"
                    )
                if key == "moe_cache_mib" and value is not None and mode == "on" and backend != "cuda":
                    raise ConfigError(
                        f"llama_cpp.models.{model}.moe_cache_mib requires the managed CUDA b13584 runner; "
                        "the pinned CPU/SYCL b10964 runner does not support this option"
                    )

    subagents = data.get("ollama_subagents", {})
    if isinstance(subagents, dict):
        profiles = subagents.get("profiles", {})
        if profiles is not None and not isinstance(profiles, dict):
            raise ConfigError("ollama_subagents.profiles must be a TOML table")
        from .features import valid_subagent_profile_name
        for profile_name, profile in (profiles or {}).items():
            if not valid_subagent_profile_name(profile_name):
                raise ConfigError("ollama_subagents profile names must be lowercase letters, digits or hyphens, starting with a letter")
            if not isinstance(profile, dict):
                raise ConfigError(f"ollama_subagents.profiles.{profile_name} must be a TOML table")
            if type(profile.get("enabled", True)) is not bool:
                raise ConfigError(f"ollama_subagents.profiles.{profile_name}.enabled must be a boolean")
            _number(profile, "max_steps", minimum=1, maximum=8)
            _number(profile, "max_tool_calls", minimum=1, maximum=16)
            _number(profile, "max_tokens", minimum=64, maximum=8192)
            _number(profile, "temperature", minimum=0, maximum=1)

    client = data.get("client", {})
    _number(client, "health_timeout_seconds", minimum=0.1, maximum=60)
    _number(client, "startup_wait_seconds", minimum=1, maximum=300)
    _number(client, "max_request_timeout_seconds", minimum=5, maximum=86400)

    commands = data.get("commands", {})
    _number(commands, "timeout_seconds", minimum=1, maximum=86400)
    _number(commands, "coalesced_wait_seconds", minimum=1, maximum=3600)
    _number(commands, "terminate_grace_seconds", minimum=0.1, maximum=30)
    _number(commands, "post_kill_drain_seconds", minimum=0.1, maximum=30)
    _number(commands, "max_output_chars", minimum=1024, maximum=100_000_000)
    _number(commands, "max_output_bytes", minimum=1024, maximum=400_000_000)

    mcp = data.get("mcp", {})
    for key in ("quick_timeout_seconds", "job_control_timeout_seconds", "state_control_timeout_seconds", "job_submit_timeout_seconds",
                "context_timeout_seconds", "model_timeout_seconds", "long_timeout_seconds", "host_tool_timeout_seconds"):
        _number(mcp, key, minimum=1, maximum=86400)

    intel = data.get("code_intelligence", {})
    for key in ("startup_timeout_seconds", "query_timeout_seconds", "index_timeout_seconds", "session_idle_ttl_seconds"):
        _number(intel, key, minimum=1, maximum=86400)
    _number(intel, "soft_timeout_seconds", minimum=0.1, maximum=300)
    _number(intel, "max_sessions_per_backend", minimum=1, maximum=128)
    _number(intel, "failure_threshold", minimum=1, maximum=100)

    bundles = data.get("bundles", {})
    _number(bundles, "max_bundle_bytes", minimum=1024, maximum=512 * 1024 * 1024)
    _number(bundles, "max_json_bytes", minimum=1024, maximum=1024 * 1024 * 1024)
    _number(bundles, "max_rows_per_table", minimum=1, maximum=10_000_000)

    security = data.get("security", {})
    if security is not None:
        if not isinstance(security, dict):
            raise ConfigError("security must be a TOML table")
        for retired_key in ("api_token", "supervisor_token", "action_tokens", "api_token_permissions"):
            if retired_key in security:
                raise ConfigError(f"security.{retired_key} was removed; remove Hub API token configuration")
        if "allow_remote" in security:
            raise ConfigError("security.allow_remote was removed; Local AI Hub has no remote access mode")
        for key in ("allowed_hosts", "allowed_origins"):
            if security.get(key):
                raise ConfigError(f"security.{key} was removed; Local AI Hub accepts local origins only")
        for retired_key in ("api_token_tenant", "api_token_principal", "tenant_derivation_key", "users"):
            if retired_key in security:
                raise ConfigError(f"security.{retired_key} was removed; Local AI Hub has a single local owner")

        allowed_roots = security.get("allowed_roots", [])
        if (
            not isinstance(allowed_roots, list)
            or len(allowed_roots) > 32
            or any(not isinstance(root, str) or not root.strip() or len(root.strip()) > 4096 or "\0" in root for root in allowed_roots)
        ):
            raise ConfigError("security.allowed_roots must be a list of at most 32 non-empty paths of at most 4096 characters")
        try:
            if any(not Path(root.strip()).expanduser().is_absolute() for root in allowed_roots):
                raise ConfigError("security.allowed_roots entries must be absolute paths")
        except (ValueError, OSError) as exc:
            raise ConfigError(f"security.allowed_roots invalid path: {exc}") from exc

        if security.get("allow_anonymous") is True:
            raise ConfigError("security.allow_anonymous was removed; Hub access is loopback-only and uses no API token")
        if "client_host" in server:
            raise ConfigError("server.client_host was removed; Hub clients connect only to 127.0.0.1")
        bind = str(server.get("bind", "127.0.0.1"))
        if bind != "127.0.0.1":
            raise ConfigError("Refusing non-approved Local AI Hub bind: server.bind must be 127.0.0.1")



def _toml_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ConfigError("runtime override numbers must be finite")
        return repr(value)
    if isinstance(value, str):
        escaped = (
            value.replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\n", "\\n")
            .replace("\r", "\\r")
            .replace("\t", "\\t")
        )
        return f'"{escaped}"'
    if isinstance(value, list):
        return "[" + ", ".join(_toml_scalar(v) for v in value) + "]"
    raise ConfigError(f"unsupported runtime override value: {type(value).__name__}")


def _toml_key(key: str) -> str:
    if not isinstance(key, str) or not key:
        raise ConfigError("runtime override keys must be non-empty strings")
    if all(char.isascii() and (char.isalnum() or char in "_-") for char in key):
        return key
    return _toml_scalar(key)


def _dump_toml_tables(data: dict[str, Any]) -> str:
    """Serialize the small runtime-override document.

    This intentionally supports only scalar/list values and nested tables. It is not a
    general TOML writer; the user's primary config file is never rewritten.
    """
    lines: list[str] = []
    def emit(table: dict[str, Any], prefix: tuple[str, ...] = ()) -> None:
        scalars = [(k, v) for k, v in table.items() if not isinstance(v, dict)]
        children = [(k, v) for k, v in table.items() if isinstance(v, dict)]
        if prefix:
            lines.append(f"[{'.'.join(_toml_key(part) for part in prefix)}]")
        for key, value in scalars:
            lines.append(f"{_toml_key(key)} = {_toml_scalar(value)}")
        if prefix and (scalars or children):
            lines.append("")
        for key, child in children:
            emit(child, (*prefix, key))
    emit(data)
    return "\n".join(lines).rstrip() + "\n" if lines else ""


def runtime_override_path(config_path: str | os.PathLike[str]) -> Path:
    if isinstance(config_path, str) and "\0" in config_path:
        raise ConfigError("invalid configuration path: embedded null byte")
    try:
        path = Path(config_path).expanduser().resolve(strict=False)
    except (ValueError, OSError) as exc:
        raise ConfigError(f"invalid configuration path: {exc}") from exc
    return path.with_name("config.runtime.toml")


EMPTY_RUNTIME_REVISION = hashlib.sha256(b"").hexdigest()


def runtime_override_snapshot(config_path: str | os.PathLike[str]) -> tuple[dict[str, Any], str]:
    """Parse and identify one file generation, even if a writer replaces it mid-read."""
    target = runtime_override_path(config_path)
    try:
        raw = target.read_bytes()
    except FileNotFoundError:
        return {}, EMPTY_RUNTIME_REVISION
    return tomllib.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest()


def runtime_override_revision(config_path: str | os.PathLike[str]) -> str:
    target = runtime_override_path(config_path)
    return hashlib.sha256(target.read_bytes() if target.is_file() else b"").hexdigest()


def save_runtime_overrides(
    config_path: str | os.PathLike[str], patch: dict[str, Any], *, reset: bool = False,
    expected_revision: str | None = None, replace: bool = False,
) -> Path:
    """Atomically persist operator-managed overrides without rewriting config.toml."""
    if type(replace) is not bool or (replace and (reset or expected_revision is None)):
        raise ConfigError("runtime override replacement requires an expected revision")
    if expected_revision is not None and (
        not isinstance(expected_revision, str)
        or len(expected_revision) != 64
        or any(char not in "0123456789abcdef" for char in expected_revision)
    ):
        raise ConfigError("runtime override revision is invalid")
    target = runtime_override_path(config_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with exclusive_file_update(target, reentrant=True):
        if expected_revision is not None:
            current_revision = hashlib.sha256(target.read_bytes() if target.is_file() else b"").hexdigest()
            if current_revision != expected_revision:
                raise RuntimeOverrideConflict("runtime overrides changed since they were loaded")
        if reset:
            target.unlink(missing_ok=True)
            return target
        if target.is_file():
            current = _read_toml(target)
            hub = current.get("local_ai_hub", {})
            if not isinstance(hub, dict) or type(hub.get("config_schema_version")) is not int or hub["config_schema_version"] != 1:
                raise ConfigError("runtime override config_schema_version is missing or unsupported; run the Local AI Hub updater")
        else:
            current = {"local_ai_hub": {"config_schema_version": 1}}
        text = _dump_toml_tables(patch if replace else deep_merge(current, patch))
        try:
            serialized = tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError("serialized runtime overrides are invalid TOML") from exc
        hub = serialized.get("local_ai_hub")
        if not isinstance(hub, dict) or type(hub.get("config_schema_version")) is not int or hub["config_schema_version"] != 1:
            raise ConfigError("runtime override config_schema_version is missing or unsupported")
        descriptor, temporary = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=target.parent)
        tmp = Path(temporary)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            replace_with_windows_retry(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)
    return target

def restore_runtime_override_bytes(
    config_path: str | os.PathLike[str], raw: bytes, *, expected_revision: str,
) -> Path:
    """Restore an exact prior override generation under the normal writer lock."""
    if type(raw) is not bytes:
        raise ConfigError("runtime override backup is invalid")
    if raw:
        try:
            parsed = tomllib.loads(raw.decode("utf-8"))
        except (UnicodeError, tomllib.TOMLDecodeError) as exc:
            raise ConfigError("runtime override backup is invalid") from exc
        hub = parsed.get("local_ai_hub")
        if not isinstance(hub, dict) or type(hub.get("config_schema_version")) is not int or hub["config_schema_version"] != 1:
            raise ConfigError("runtime override backup schema is invalid")
    target = runtime_override_path(config_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with exclusive_file_update(target, reentrant=True):
        if runtime_override_revision(config_path) != expected_revision:
            raise RuntimeOverrideConflict("runtime overrides changed since they were loaded")
        if not raw:
            return save_runtime_overrides(config_path, {}, reset=True, expected_revision=expected_revision)
        descriptor, temporary = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=target.parent)
        tmp = Path(temporary)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            replace_with_windows_retry(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)
    return target


def _configuration_paths(path: str | os.PathLike[str] | None = None) -> tuple[Path, Path, Path, bool]:
    if path is None:
        path = os.environ.get("LOCAL_AI_CONFIG")
    if isinstance(path, str) and "\0" in path:
        raise ConfigError("invalid configuration path: embedded null byte")
    package_dir = Path(__file__).resolve().parent
    source_root = Path(__file__).resolve().parents[2]
    if path is None:
        home_config = Path.home() / ".local-ai-hub" / "config.toml"
        source_config = source_root / "config.toml"
        config_path = home_config if home_config.exists() else source_config if source_config.exists() else home_config
    else:
        try:
            config_path = Path(path).expanduser()
        except (ValueError, OSError) as exc:
            raise ConfigError(f"invalid configuration path: {exc}") from exc

    # Prefer defaults next to the selected config (copied install layout), then the
    # source checkout, then package data from a wheel/editable install.
    default_candidates = [
        config_path.resolve(strict=False).parent / "defaults.toml",
        source_root / "defaults.toml",
        package_dir / "defaults.toml",
    ]
    defaults_path = next((candidate for candidate in default_candidates if candidate.is_file()), None)
    if defaults_path is None:
        raise ConfigError("Local AI Hub defaults.toml was not found; reinstall the package")

    return config_path, defaults_path, runtime_override_path(config_path), path is not None


_STATIC_CAPABILITY_INPUT_TABLES = (
    "local_ai_hub", "hardware", "server", "features", "models", "ollama",
    "smart_ollama", "llama_cpp", "basalt", "ollama_subagents", "async_jobs",
    "commands", "artifacts", "preprocessing", "code_intelligence",
    "work_orchestrator", "laya", "deterministic", "automation", "transcription",
    "speculative_lint", "scheduler", "model_execution",
)


def _static_capability_config_revision(*layers: dict[str, Any]) -> str | None:
    """Identify parsed static capability inputs before applying hardware overlays.

    Do not reopen configuration files, consult operational mode or expose raw
    settings. Full and deferred reads of the same declarations share an ID.
    Unsupported values leave the optional projection unavailable, not config
    loading broken.
    """
    try:
        selected = [
            _expand({key: layer[key] for key in _STATIC_CAPABILITY_INPUT_TABLES if key in layer})
            for layer in layers
        ]
        payload = json.dumps(selected, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()
    except (TypeError, ValueError, OverflowError, UnicodeError):
        return None


@dataclass(frozen=True, slots=True)
class GenerationConfigSourceReceipt:
    """Private startup proof; never put full config digests in public config views."""

    paths: tuple[Path, Path, Path] = field(repr=False)
    layer_digests: tuple[str | None, str | None, str | None] = field(repr=False)
    semantic_revision: str = field(repr=False)

    @property
    def override_revision(self) -> str:
        # Preserve the existing runtime override persistence revision convention.
        return self.layer_digests[2] or hashlib.sha256(b"").hexdigest()


class GenerationConfigReceiptError(ConfigError):
    """Typed refusal; no raw values, source paths or digest values in the error."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _expand_generation_value(value: Any, observed_strings: dict[str, str]) -> Any:
    """Reuse the actual expansion of each literal for one opted-in config load."""
    if isinstance(value, str):
        if value not in observed_strings:
            observed_strings[value] = _expand(value)
        return observed_strings[value]
    if isinstance(value, list):
        return [_expand_generation_value(item, observed_strings) for item in value]
    if isinstance(value, dict):
        return {key: _expand_generation_value(item, observed_strings) for key, item in value.items()}
    return value


def _generation_config_semantic_revision(*layers: dict[str, Any],
                                         observed_strings: dict[str, str] | None = None) -> str | None:
    # Unlike the static MCP capability revision this covers ALL declaration
    # tables, including those only used by generators. Keep it app-private.
    try:
        expanded = ([_expand(layer) for layer in layers] if observed_strings is None else
                    [_expand_generation_value(layer, observed_strings) for layer in layers])
        payload = json.dumps(expanded, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"), allow_nan=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()
    except (TypeError, ValueError, OverflowError, UnicodeError, RecursionError):
        return None


_GENERATION_CONFIG_LAYER_LIMIT = 4 * 1024 * 1024


def _read_generation_config_layer(path: Path) -> tuple[dict[str, Any], str | None]:
    from .install_identity import _has_reparse_component

    def identity(info: os.stat_result) -> tuple[int, int, int, int, int, int]:
        return (info.st_dev, info.st_ino, info.st_mode, info.st_nlink, info.st_size, info.st_mtime_ns)

    try:
        if not path.is_absolute() or path != Path(os.path.abspath(path)):
            raise GenerationConfigReceiptError("generation_config_source_invalid")
        if _has_reparse_component(path):
            raise GenerationConfigReceiptError("generation_config_source_linked")
        try:
            before = path.lstat()
        except FileNotFoundError:
            return {}, None
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > _GENERATION_CONFIG_LAYER_LIMIT:
            raise GenerationConfigReceiptError("generation_config_source_invalid")
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
                             | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0))
        with os.fdopen(descriptor, "rb") as stream:
            opened = os.fstat(stream.fileno())
            if identity(opened) != identity(before):
                raise GenerationConfigReceiptError("generation_config_source_changed")
            raw = stream.read(_GENERATION_CONFIG_LAYER_LIMIT + 1)
            final_open = os.fstat(stream.fileno())
        if _has_reparse_component(path):
            raise GenerationConfigReceiptError("generation_config_source_linked")
        final_path = path.lstat()
        # Windows path/descriptor ctime can differ. Check ctime within each
        # observation surface and exact identity across both.
        if (len(raw) != before.st_size or len(raw) > _GENERATION_CONFIG_LAYER_LIMIT
                or identity(opened) != identity(final_open) or opened.st_ctime_ns != final_open.st_ctime_ns
                or identity(before) != identity(final_path) or before.st_ctime_ns != final_path.st_ctime_ns):
            raise GenerationConfigReceiptError("generation_config_source_changed")
        value = tomllib.loads(raw.decode("utf-8"))
        if not isinstance(value, dict):
            raise GenerationConfigReceiptError("generation_config_source_invalid")
        return value, hashlib.sha256(raw).hexdigest()
    except (OSError, UnicodeError, tomllib.TOMLDecodeError, RecursionError):
        raise GenerationConfigReceiptError("generation_config_source_unavailable") from None


def verify_generation_config_source(receipt: GenerationConfigSourceReceipt | None, *,
                                    expected_revision: str) -> None:
    """Read-only preflight of the exact active config declaration layers.

    The caller must hold the existing runtime override lock for the entire
    subsequent operation. This does not acquire install/generation locks or
    authorize rendering. It never loads hardware, model evidence or user data.
    """
    if not isinstance(receipt, GenerationConfigSourceReceipt):
        raise GenerationConfigReceiptError("generation_config_source_unavailable")
    if expected_revision != receipt.override_revision:
        raise GenerationConfigReceiptError("generation_config_not_active")
    observed = [_read_generation_config_layer(path) for path in receipt.paths]
    if (tuple(digest for _, digest in observed) != receipt.layer_digests
            or _generation_config_semantic_revision(*(layer for layer, _ in observed)) != receipt.semantic_revision):
        raise GenerationConfigReceiptError("generation_config_source_changed")


def load_config(
    path: str | os.PathLike[str] | None = None, *, probe_hardware: bool = True,
    include_capability_evidence: bool = True, include_runtime_overrides: bool = True,
    generation_source_receipt: list[GenerationConfigSourceReceipt] | None = None,
) -> dict[str, Any]:
    config_path, defaults_path, runtime_path, explicit_path = _configuration_paths(path)
    capture: list[str | None] | None = [] if generation_source_receipt is not None else None

    def read_layer(source: Path, *, required: bool = False) -> dict[str, Any]:
        # Keep the ordinary client/hot-path parser and signature unchanged.
        if capture is None:
            return _read_toml(source, required=required)
        return _read_toml(source, required=required, capture_digest=capture)

    defaults = read_layer(defaults_path, required=True)
    shipped_models = defaults.get("models", {})
    shipped_models = dict(shipped_models) if isinstance(shipped_models, dict) else {}
    hardware_overlay: dict[str, Any] = {}
    user = read_layer(config_path, required=explicit_path)
    runtime = read_layer(runtime_path) if include_runtime_overrides else {}
    generation_layers = (defaults, user, runtime) if capture is not None else None
    # Startup-only temporary memo. Bind the receipt to the same expansions
    # used by the effective config, not separate before/after environment reads.
    observed_strings: dict[str, str] | None = {} if capture is not None else None

    def expand_active(value: Any) -> Any:
        if observed_strings is None:
            return _expand(value)
        return _expand_generation_value(value, observed_strings)

    for source_path, source, exists in (
        (config_path, user, config_path.is_file()),
        (runtime_path, runtime, include_runtime_overrides and runtime_path.is_file()),
    ):
        if exists:
            hub = source.get("local_ai_hub", {})
            if (not isinstance(hub, dict) or type(hub.get("config_schema_version")) is not int
                    or hub["config_schema_version"] != 1):
                raise ConfigError(
                    f"{source_path} requires config_schema_version = 1; run the Local AI Hub updater to migrate it"
                )

    static_capability_revision = _static_capability_config_revision(defaults, user, runtime)
    # Hardware tuning is an overlay on defaults, then user/runtime overrides.
    # This makes the stock install portable while keeping every knob overridable.
    hardware_cfg = deep_merge(deep_merge(defaults.get("hardware", {}), user.get("hardware", {})), runtime.get("hardware", {}))
    legacy_profile = str(hardware_cfg.get("profile", "auto") or "auto").strip().casefold()
    configured_routes = deep_merge(user, runtime)
    migration_overlay: dict[str, Any] = {}
    if legacy_profile in {"cpu", "integrated"}:
        configured_background = configured_routes.get("background_gpu", {})
        if not isinstance(configured_background, dict) or "enabled" not in configured_background:
            migration_overlay["background_gpu"] = {"enabled": False}
        if legacy_profile == "integrated":
            configured_ollama = configured_routes.get("ollama", {})
            if not isinstance(configured_ollama, dict) or "allow_integrated_gpu" not in configured_ollama:
                migration_overlay["ollama"] = {"allow_integrated_gpu": False}
    try:
        if not probe_hardware:
            # Transport clients read explicit policy/settings without per-client
            # device subprocesses. The shared server owns automatic tuning and
            # model selection; its default full probe/overlay is unchanged.
            # Deferred inventory cannot select default models. Saved hardware.profile
            # remains in merged config for migration, but explicit routes stay intact.
            detected = {"inventory_deferred": True}
        else:
            from .hardware import detect_hardware, profile_overrides
            detected = detect_hardware("auto")
            effective = deep_merge(deep_merge(defaults, user), runtime)
            from .fp4_capabilities import configured_model_provider, static_fp4_routes
            provider = configured_model_provider(effective)
            detected["fp4_model_routes"] = static_fp4_routes(detected, provider)
            if bool(hardware_cfg.get("auto_tune", True)):
                hardware_overlay = profile_overrides("auto", detected)
                # Explicit user/provider and per-role model settings always win.
                # Mixed native defaults are selected only on a compatible host
                # whose operator selected Ollama, without overriding its roles.
                explicit_provider = {"mode", "backend", "managed_with_ollama", "managed_model_logical", "managed_model_logicals", "managed_model_filename", "managed_model_sha256", "models", "lazy_load_models", "allow_cpu_fallback"}
                configured = deep_merge(user, runtime)
                configured_llama = configured.get("llama_cpp", {})
                configured_models = configured.get("models", {})
                configured_features = configured.get("features", {})
                vision_model = configured_models.get("vision") if isinstance(configured_models, dict) else None
                vision_routes = configured_llama.get("models", {}) if isinstance(configured_llama, dict) else {}
                vision_route = vision_routes.get(vision_model) if isinstance(vision_model, str) and isinstance(vision_routes, dict) else None
                managed_logicals = configured_llama.get("managed_model_logicals", []) if isinstance(configured_llama, dict) else []
                if not isinstance(managed_logicals, list):
                    managed_logicals = []
                single_logical = configured_llama.get("managed_model_logical") if isinstance(configured_llama, dict) else None
                if isinstance(single_logical, str):
                    managed_logicals = [*managed_logicals, single_logical]
                exact_explicit_vision = (
                    isinstance(configured_llama, dict)
                    and configured_llama.get("mode") == "on"
                    and configured_llama.get("backend") == "cuda"
                    and configured_llama.get("explicit_model_loads") is True
                    and isinstance(vision_model, str) and bool(vision_model)
                    and vision_model in managed_logicals
                    and isinstance(vision_route, dict)
                    and all(isinstance(vision_route.get(key), str) and vision_route.get(key)
                            for key in ("model_filename", "model_sha256", "mmproj_filename"))
                )
                # Explicit strict vision is an operator opt-in; runtime preflight still gates dispatch.
                if exact_explicit_vision and not (
                    isinstance(configured_features, dict) and configured_features.get("vision") is False
                ):
                    overlay_features = hardware_overlay.get("features")
                    if isinstance(overlay_features, dict):
                        overlay_features.pop("vision", None)
                chosen_provider = str(configured.get("models", {}).get("provider", "") or "").strip().casefold()
                if (effective.get("ollama", {}).get("enabled") is True
                        and effective.get("smart_ollama", {}).get("enabled") is not True
                        and effective.get("features", {}).get("tasks", True) is True
                        and effective.get("features", {}).get("local_models", True) is True
                        and chosen_provider in {"", "auto", "configured"}
                        and not explicit_provider.intersection(configured.get("llama_cpp", {}))
                        and configured.get("llama_cpp", {}).get("explicit_model_loads") is not True):
                    from .hardware import native_cuda_text_routes
                    native = native_cuda_text_routes(detected)
                    if native:
                        # User/runtime overrides win per role. Drop native
                        # artifacts that no selected role or advisory worker uses.
                        selected = deep_merge(native.get("models", {}), configured.get("models", {}))
                        primary = selected.get("primary")
                        if isinstance(primary, str) and primary and primary == primary.strip() and "\x00" not in primary:
                            for role in ("fast_code", "heavy_code", "reasoning", "general"):
                                if not configured.get("models", {}).get(role):
                                    selected[role] = primary
                            if selected.get("opencode") and not configured.get("models", {}).get("opencode"):
                                selected["opencode"] = primary
                        used = {value for value in selected.values() if isinstance(value, str) and value}
                        profiles = native.get("ollama_subagents", {}).get("profiles", {})
                        for name, role in (("qwen-explorer", "fast_code"), ("qwen-drafter", "heavy_code"),
                                           ("qwen-critic", "reasoning")):
                            if name in profiles:
                                profiles[name]["model"] = selected.get(role, "")
                        subagents = deep_merge(native.get("ollama_subagents", {}), configured.get("ollama_subagents", {}))
                        if (subagents.get("enabled", True) is True
                                and effective.get("features", {}).get("subagents", True) is True):
                            used.update(model for profile in subagents.get("profiles", {}).values()
                                        if isinstance(profile, dict) and isinstance(model := profile.get("model"), str))
                        llama = native["llama_cpp"]
                        routes = {name: route for name, route in llama["models"].items() if name in used}
                        if routes:
                            llama["models"] = routes
                            llama["managed_model_logicals"] = list(routes)
                            hardware_overlay = deep_merge(hardware_overlay, native)
                        else:
                            # No managed model remains; avoid implicit provisioning
                            # while retaining the operator's explicit model choices.
                            hardware_overlay = deep_merge(hardware_overlay, {"models": selected})
                defaults = deep_merge(defaults, hardware_overlay)
    except Exception as exc:
        detected = {"detection_error": type(exc).__name__}

    # Migrate legacy CPU/integrated choices to existing explicit device opt-outs.
    # User/runtime device settings remain authoritative.
    defaults = deep_merge(defaults, migration_overlay)
    data: dict[str, Any] = expand_active(deep_merge(deep_merge(defaults, user), runtime))
    # Checkpoint manifests describe one selected snapshot. Merging their keys
    # would retain hashes from a different source and prevents clearing them.
    for override in (user, runtime):
        laya = override.get("laya", {})
        checkpoint = laya.get("runtime", {}) if isinstance(laya, dict) else {}
        effective_laya = data.get("laya")
        effective_runtime = effective_laya.get("runtime") if isinstance(effective_laya, dict) else None
        if isinstance(checkpoint, dict) and isinstance(effective_runtime, dict):
            for key in ("expected_sha256", "hf_sha256"):
                if key in checkpoint:
                    effective_runtime[key] = expand_active(checkpoint[key])
    # Default artifact pins describe the default model. Do not silently apply
    # them to a different model selected by the operator.
    default_models = shipped_models
    effective_models = data.get("models", {})
    if isinstance(default_models, dict) and isinstance(effective_models, dict):
        for kind in ("embedding",):
            pin_keys = {f"{kind}_{suffix}" for suffix in ("revision", "sha256", "digest")}
            selected_model = default_models.get(kind)
            applicable_pins = pin_keys.intersection(default_models)
            for source in (hardware_overlay, user, runtime):
                layer = source.get("models", {})
                if not isinstance(layer, dict):
                    continue
                next_model = layer.get(kind, selected_model)
                if next_model != selected_model:
                    applicable_pins.clear()
                applicable_pins.update(pin_keys.intersection(layer))
                selected_model = next_model
            for key in pin_keys - applicable_pins:
                effective_models.pop(key, None)
    validate_config(data)
    # Primary supplies foreground defaults. Explicit per-role choices win.
    primary = data.get("models", {}).get("primary", "")
    if primary:
        explicit_roles = deep_merge(user, runtime).get("models", {})
        for role in ("fast_code", "heavy_code", "reasoning", "general"):
            if not explicit_roles.get(role):
                data["models"][role] = primary
        if data["models"].get("opencode") and not explicit_roles.get("opencode"):
            data["models"]["opencode"] = primary
    else:
        # Publish a primary identity only when the effective foreground routes
        # agree. Explicitly distinct routes must remain distinct.
        models = data.get("models", {})
        candidate = models.get("fast_code", "")
        if (isinstance(candidate, str) and candidate and candidate == candidate.strip() and "\0" not in candidate
                and all(models.get(role) == candidate for role in ("general", "heavy_code", "reasoning"))
                and models.get("opencode", "") in ("", candidate)):
            models["primary"] = candidate
    # Separate explicit operator budget limits from shipped defaults for measured fixed native contexts.
    data["_explicit_execution_budget_limits"] = sorted({key for layer in (user, runtime)
        if isinstance(layer.get("execution_budget", {}), dict)
        if isinstance(layer.get("execution_budget", {}).get("limits", {}), dict)
        for key in layer.get("execution_budget", {}).get("limits", {})})
    # A shipped token-saving heuristic is not an explicitly selected ceiling.
    data["_explicit_token_saving_limits"] = sorted({
        key for layer in (user, runtime)
        if isinstance(layer.get("token_saving", {}), dict)
        for key in layer.get("token_saving", {})
        if key == "max_local_input_tokens"
    })
    # Mini's explicit measured route may widen an inherited tier heuristic, not
    # an independent operator-selected context or prompt ceiling.
    data["_explicit_model_execution_limits"] = {
        tier: sorted({key for layer in (user, runtime)
                      if isinstance(layer.get("model_execution", {}), dict)
                      if isinstance(layer.get("model_execution", {}).get(tier, {}), dict)
                      for key in layer.get("model_execution", {}).get(tier, {})
                      if key in {"max_context_tokens", "max_prompt_tokens"}})
        for tier in data.get("model_execution", {})
    }
    data["_hardware"] = detected
    data["_static_capability_config_revision"] = static_capability_revision
    # Share the execution projection with capability discovery.
    from .model_capability_matrix import capability_evidence_path, load_capability_projections
    data["_capability_evidence_path"] = str(capability_evidence_path(data) or "")
    # Transport clients defer historical evaluation evidence to explicit diagnostics.
    data["_execution_manifest"], data["_assist_manifest"] = load_capability_projections(
        data, evidence=None if include_capability_evidence else {},
    )
    data["_assist_evidence_path"] = data["_capability_evidence_path"]
    data["_config_path"] = str(config_path.resolve(strict=False))
    data["_defaults_path"] = str(defaults_path.resolve())
    data["_runtime_override_path"] = str(runtime_path)
    if (generation_source_receipt is not None and capture is not None and len(capture) == 3
            and generation_layers is not None and observed_strings is not None):
        semantic_revision = _generation_config_semantic_revision(
            *generation_layers, observed_strings=observed_strings,
        )
        if semantic_revision is not None:
            generation_source_receipt.append(GenerationConfigSourceReceipt(
                paths=(defaults_path.absolute(), config_path.absolute(), runtime_path.absolute()),
                layer_digests=(capture[0], capture[1], capture[2]),
                semantic_revision=semantic_revision,
            ))
    return data


def load_mcp_config(path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Resolve MCP policy without a per-client device probe or evidence load.

    Saved hardware profile labels are migration data only. Deferred clients use
    profile-independent shipped defaults and explicit user/runtime routes.
    """
    return load_config(path, probe_hardware=False, include_capability_evidence=False)


def refresh_mcp_host_snapshot(config: dict[str, Any]) -> bool:
    """Take one host snapshot once host-bound evidence is present.

    This supports evidence added after MCP startup without probing on every
    request/list refresh. The selected profile is retained; no profile tuning
    or model selection is applied here.
    """
    if not isinstance(config, dict) or config.get("_mcp_host_snapshot_attempted") is True:
        return False
    hardware = config.get("_hardware", {})
    if not isinstance(hardware, dict) or hardware.get("inventory_deferred") is not True:
        config["_mcp_host_snapshot_attempted"] = True
        return False
    import json

    evidence_path = config.get("_assist_evidence_path")
    needs_host_identity = False
    try:
        evidence_file = Path(evidence_path) if isinstance(evidence_path, str) and evidence_path else None
        if evidence_file is not None and evidence_file.is_file() and evidence_file.stat().st_size <= 1024 * 1024:
            evidence = json.loads(evidence_file.read_text(encoding="utf-8"))
            needs_host_identity = isinstance(evidence, dict) and any(
                isinstance(evidence.get(key), list) and bool(evidence[key])
                for key in ("qualifications",)
            )
    except (OSError, ValueError, UnicodeError):
        needs_host_identity = False
    if not needs_host_identity:
        return False
    config["_mcp_host_snapshot_attempted"] = True
    try:
        from .hardware import detect_hardware

        snapshot = detect_hardware(str(hardware["profile"]))
        if not isinstance(snapshot, dict):
            return False
        config["_hardware"] = snapshot
        from .model_capability_matrix import load_capability_projections

        config["_execution_manifest"], config["_assist_manifest"] = load_capability_projections(config)
        return True
    except Exception:
        # A missing/failed host inventory must leave host-bound evidence grey.
        return False
