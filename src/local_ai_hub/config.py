from __future__ import annotations

import base64
import copy
import hashlib
import ipaddress
import math
import os
import re
import tempfile
import threading
import time
import tomllib
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .file_locks import exclusive_file_update


class ConfigError(ValueError):
    """Raised when a Local AI Hub configuration cannot be parsed or validated."""


class RuntimeOverrideConflict(ConfigError):
    """Raised when an operator submits a stale runtime override snapshot."""


_MCP_HOST_SNAPSHOT_MAX_AGE_SECONDS = 300.0
_MCP_HOST_SNAPSHOT_RETRY_SECONDS = 5.0
_MCP_HOST_SNAPSHOT_LOCK = threading.RLock()
_MCP_HOST_SNAPSHOT_PROBE_INFLIGHT = False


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


def _read_toml(path: Path, *, required: bool = False) -> dict[str, Any]:
    if not path.exists():
        if required:
            raise ConfigError(f"configuration file does not exist: {path}")
        return {}
    if not path.is_file():
        raise ConfigError(f"configuration path is not a file: {path}")
    try:
        with path.open("rb") as fh:
            value = tomllib.load(fh)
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
    if minimum is not None and numeric < minimum:
        raise ConfigError(f"{setting} must be >= {minimum:g}")
    if maximum is not None and numeric > maximum:
        raise ConfigError(f"{setting} must be <= {maximum:g}")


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

    for name in ("server", "security", "hardware", "monitoring", "openvino", "scheduler", "laya", "commands", "client", "mcp", "code_intelligence", "code_index", "bundles", "resilience", "ollama", "llama_cpp", "ollama_subagents", "agent_state", "work_orchestrator", "browser_bridge", "headless", "features", "rag", "worker_pool", "training_capture"):
        if name in data and not isinstance(data[name], dict):
            raise ConfigError(f"[{name}] must be a TOML table")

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
    _number(laya, "idle_unload_seconds", minimum=600, maximum=600, label="laya.idle_unload_seconds")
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
    checkpoint_path = laya_runtime.get("checkpoint_path", "")
    revision = laya_runtime.get("revision", "")
    expected_hashes = laya_runtime.get("expected_sha256", {})
    checkpoint_configured = checkpoint_path != "" or revision != "" or expected_hashes != {}
    if checkpoint_configured:
        if (not isinstance(checkpoint_path, str) or not checkpoint_path
                or not Path(checkpoint_path).is_absolute()):
            raise ConfigError("laya.runtime requires an absolute checkpoint_path")
        if (not isinstance(revision, str) or not revision or Path(checkpoint_path).name != revision):
            raise ConfigError("laya.runtime requires revision matching the checkpoint directory")
        if not isinstance(expected_hashes, dict) or not expected_hashes:
            raise ConfigError("laya.runtime requires expected_sha256 hashes")
        for filename, digest in expected_hashes.items():
            if (not isinstance(filename, str) or Path(filename).is_absolute()
                    or ".." in Path(filename).parts or not isinstance(digest, str)
                    or not re.fullmatch(r"[0-9a-f]{64}", digest)):
                raise ConfigError("laya.runtime expected_sha256 contains an invalid path or digest")

    resilience = data.get("resilience", {})
    _number(resilience, "singleflight_wait_timeout_seconds", minimum=0.1, maximum=3600)
    _number(resilience, "repository_search_timeout_seconds", minimum=0.1, maximum=900)
    _number(resilience, "scheduler_wait_timeout_seconds", minimum=0.1, maximum=86400)

    ollama = data.get("ollama", {})
    _number(ollama, "startup_timeout_seconds", minimum=1, maximum=300)

    llama_cpp = data.get("llama_cpp", {})
    if isinstance(llama_cpp, dict):
        mode = str(llama_cpp.get("mode", "auto")).strip().lower()
        if mode not in {"off", "auto", "on"}:
            raise ConfigError("llama_cpp.mode must be off, auto, or on")
        backend = llama_cpp.get("backend", "auto")
        if not isinstance(backend, str) or backend not in {"auto", "cuda"}:
            raise ConfigError("llama_cpp.backend must be auto or cuda")
        cache_types = {"q4_0", "q4_1", "iq4_nl"}
        for cache_key in ("cache_type_k", "cache_type_v"):
            cache_type = llama_cpp.get(cache_key)
            if cache_type is not None and (not isinstance(cache_type, str) or cache_type not in cache_types):
                raise ConfigError(f"llama_cpp.{cache_key} must use a supported 4-bit llama.cpp KV cache type")
        if "managed_model_sha256" in llama_cpp:
            digest = llama_cpp["managed_model_sha256"]
            if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                raise ConfigError("llama_cpp.managed_model_sha256 must be a lowercase SHA-256 digest")
        _number(llama_cpp, "model_load_timeout_seconds", minimum=1, maximum=3600)
        _number(llama_cpp, "startup_timeout_seconds", minimum=1, maximum=3600)
        model_filename = str(llama_cpp.get("managed_model_filename", "hub-qwen-15.gguf")).strip()
        if not model_filename or Path(model_filename).name != model_filename or not model_filename.lower().endswith(".gguf"):
            raise ConfigError("llama_cpp.managed_model_filename must be a .gguf filename inside the managed model directory")
        models = llama_cpp.get("models", {})
        if not isinstance(models, dict):
            raise ConfigError("llama_cpp.models must be a TOML table")
        if "managed_model_logical" in llama_cpp:
            logical = llama_cpp["managed_model_logical"]
            if ("managed_model_sha256" not in llama_cpp or not isinstance(logical, str)
                    or not logical or logical != logical.strip() or "vl" in logical.lower()
                    or not isinstance(models.get(logical), dict)):
                raise ConfigError("llama_cpp.managed_model_logical must select one configured text model with a managed model digest")
        if "managed_with_ollama" in llama_cpp:
            mixed = llama_cpp["managed_with_ollama"]
            if not isinstance(mixed, bool):
                raise ConfigError("llama_cpp.managed_with_ollama must be a boolean")
            if mixed and (mode != "on" or backend != "cuda" or "managed_model_logical" not in llama_cpp
                          or not isinstance(data.get("ollama"), dict) or data["ollama"].get("enabled") is not True):
                raise ConfigError("llama_cpp.managed_with_ollama requires enabled Ollama, managed CUDA, and an explicit model")
            if mixed and isinstance(data.get("smart_ollama"), dict) and bool(data["smart_ollama"].get("enabled", False)):
                raise ConfigError("llama_cpp.managed_with_ollama does not support smart_ollama")
        for model, entry in models.items():
            if not isinstance(entry, dict):
                raise ConfigError(f"llama_cpp.models.{model} must be a TOML table")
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
            if not str(entry.get("served_model", model)).strip():
                raise ConfigError(f"llama_cpp.models.{model}.served_model must not be empty")
            _number(entry, "context_length", minimum=512, maximum=131072)
            for filename_key, digest_key in (("model_filename", "model_sha256"), ("mmproj_filename", "mmproj_sha256")):
                filename = entry.get(filename_key)
                digest = entry.get(digest_key)
                if filename is None and digest is None:
                    continue
                if (not isinstance(filename, str) or not filename or Path(filename).name != filename
                        or not filename.lower().endswith(".gguf")):
                    raise ConfigError(f"llama_cpp.models.{model}.{filename_key} must be a .gguf filename inside the managed model directory")
                if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                    raise ConfigError(f"llama_cpp.models.{model}.{digest_key} must be a lowercase SHA-256 digest")
            gpu_layers = entry.get("gpu_layers")
            if gpu_layers is not None and (type(gpu_layers) is not int or not 0 <= gpu_layers <= 999):
                raise ConfigError(f"llama_cpp.models.{model}.gpu_layers must be an integer between 0 and 999")

    subagents = data.get("ollama_subagents", {})
    if isinstance(subagents, dict):
        profiles = subagents.get("profiles", {})
        if profiles is not None and not isinstance(profiles, dict):
            raise ConfigError("ollama_subagents.profiles must be a TOML table")
        for profile_name, profile in (profiles or {}).items():
            if not isinstance(profile, dict):
                raise ConfigError(f"ollama_subagents.profiles.{profile_name} must be a TOML table")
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
    for key in ("quick_timeout_seconds", "context_timeout_seconds", "model_timeout_seconds", "long_timeout_seconds", "host_tool_timeout_seconds"):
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

        knowledge_roots = security.get("knowledge_auto_publish_roots", [])
        if (
            not isinstance(knowledge_roots, list)
            or len(knowledge_roots) > 32
            or any(not isinstance(root, str) or not root.strip() or len(root.strip()) > 4096 or "\0" in root for root in knowledge_roots)
        ):
            raise ConfigError("security.knowledge_auto_publish_roots must be a list of at most 32 non-empty paths of at most 4096 characters")
        try:
            if any(not Path(root.strip()).expanduser().is_absolute() for root in knowledge_roots):
                raise ConfigError("security.knowledge_auto_publish_roots entries must be absolute paths")
        except (ValueError, OSError) as exc:
            raise ConfigError(f"security.knowledge_auto_publish_roots invalid path: {exc}") from exc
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


def runtime_override_revision(config_path: str | os.PathLike[str]) -> str:
    target = runtime_override_path(config_path)
    return hashlib.sha256(target.read_bytes() if target.is_file() else b"").hexdigest()


def save_runtime_overrides(
    config_path: str | os.PathLike[str], patch: dict[str, Any], *, reset: bool = False,
    expected_revision: str | None = None,
) -> Path:
    """Atomically persist operator-managed overrides without rewriting config.toml."""
    if expected_revision is not None and (
        len(expected_revision) != 64
        or any(char not in "0123456789abcdef" for char in expected_revision)
    ):
        raise ConfigError("runtime override revision is invalid")
    target = runtime_override_path(config_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with exclusive_file_update(target):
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
        text = _dump_toml_tables(deep_merge(current, patch))
        try:
            tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError("serialized runtime overrides are invalid TOML") from exc
        descriptor, temporary = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=target.parent)
        tmp = Path(temporary)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                stream.write(text)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, target)
        finally:
            tmp.unlink(missing_ok=True)
    return target

def load_config(path: str | os.PathLike[str] | None = None, *, probe_hardware: bool = True) -> dict[str, Any]:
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

    defaults = _read_toml(defaults_path, required=True)
    user = _read_toml(config_path, required=path is not None)
    runtime_path = runtime_override_path(config_path)
    runtime = _read_toml(runtime_path)

    for source_path, source, exists in (
        (config_path, user, config_path.is_file()),
        (runtime_path, runtime, runtime_path.is_file()),
    ):
        if exists:
            hub = source.get("local_ai_hub", {})
            if (not isinstance(hub, dict) or type(hub.get("config_schema_version")) is not int
                    or hub["config_schema_version"] != 1):
                raise ConfigError(
                    f"{source_path} requires config_schema_version = 1; run the Local AI Hub updater to migrate it"
                )

    # Hardware tuning is an overlay on defaults, then user/runtime overrides.
    # This makes the stock install portable while keeping every knob overridable.
    hardware_cfg = deep_merge(deep_merge(defaults.get("hardware", {}), user.get("hardware", {})), runtime.get("hardware", {}))
    requested_profile = str(hardware_cfg.get("profile", "auto")).lower()
    try:
        if not probe_hardware:
            # Transport clients read explicit policy/settings without per-client
            # device subprocesses. The shared server owns automatic tuning and
            # model selection; its default full probe/overlay is unchanged.
            detected = {"profile": requested_profile, "inventory_deferred": True}
            if bool(hardware_cfg.get("auto_tune", True)):
                from .hardware import PROFILE_OVERRIDES, profile_overrides

                if requested_profile in PROFILE_OVERRIDES:
                    features = profile_overrides(requested_profile, detected).get("features", {})
                    if isinstance(features, dict):
                        defaults = deep_merge(defaults, {"features": features})
        else:
            from .hardware import detect_hardware, profile_overrides
            detected = detect_hardware(requested_profile)
            effective = deep_merge(deep_merge(defaults, user), runtime)
            from .fp4_capabilities import configured_model_provider, static_fp4_routes
            provider = configured_model_provider(effective)
            detected["fp4_model_routes"] = static_fp4_routes(detected, provider)
            if bool(hardware_cfg.get("auto_tune", True)):
                defaults = deep_merge(defaults, profile_overrides(str(detected.get("profile", "balanced")), detected))
    except Exception as exc:
        detected = {"profile": requested_profile, "detection_error": type(exc).__name__}

    data = _expand(deep_merge(deep_merge(defaults, user), runtime))
    validate_config(data)
    data["_hardware"] = detected
    # One reviewed installation projection drives discovery and live admission.
    # Merely naming a model or enabling a rollout flag never qualifies a task.
    from .model_capability_matrix import capability_evidence_path, load_assist_manifest, load_execution_manifest
    data["_capability_evidence_path"] = str(capability_evidence_path(data) or "")
    data["_execution_manifest"] = load_execution_manifest(data)
    data["_assist_evidence_path"] = data["_capability_evidence_path"]
    data["_assist_manifest"] = load_assist_manifest(data)
    if not bool(data.get("_hardware", {}).get("inventory_deferred", False)):
        from .model_capability_matrix import host_fingerprint

        snapshot_fingerprint = host_fingerprint(data["_hardware"])
        if snapshot_fingerprint:
            data["_mcp_host_snapshot_at"] = time.monotonic()
            data["_mcp_host_snapshot_fingerprint"] = snapshot_fingerprint
            data["_mcp_host_snapshot_attempted"] = True
    data["_config_path"] = str(config_path.resolve(strict=False))
    data["_defaults_path"] = str(defaults_path.resolve())
    data["_runtime_override_path"] = str(runtime_path)
    return data


def load_mcp_config(path: str | os.PathLike[str] | None = None) -> dict[str, Any]:
    """Resolve MCP policy and one host snapshot without starting the Hub daemon.

    MCP capability evidence is host-bound. Explicit profile selection skips the
    normal full config probe, so capture the physical host once at MCP startup
    while retaining the operator-selected profile and its feature gates.
    """
    config = load_config(path, probe_hardware=False)
    if config["_hardware"]["profile"] == "auto":
        return load_config(path)
    config["_mcp_host_snapshot_attempted"] = False
    refresh_mcp_host_snapshot(config)
    return config


def _host_evidence_state(config: dict[str, Any]) -> tuple[bool, tuple[int, int] | None]:
    import json

    evidence_path = config.get("_assist_evidence_path")
    evidence_file = Path(evidence_path) if isinstance(evidence_path, str) and evidence_path else None
    if evidence_file is None:
        return False, None
    try:
        evidence_stat = evidence_file.stat()
        if not evidence_file.is_file() or evidence_stat.st_size > 1024 * 1024:
            return False, None
        evidence = json.loads(evidence_file.read_text(encoding="utf-8"))
        needed = isinstance(evidence, dict) and any(
            isinstance(evidence.get(key), list) and bool(evidence[key])
            for key in (
                "qualifications", "reranker_qualifications", "semantic_qualifications",
                "code_generation_qualifications",
            )
        )
        return needed, (evidence_stat.st_mtime_ns, evidence_stat.st_size)
    except (OSError, ValueError, UnicodeError):
        return False, None


def _host_snapshot_probe(config: dict[str, Any], profile: str, generation: int,
                         evidence_signature: tuple[int, int] | None) -> bool:
    global _MCP_HOST_SNAPSHOT_PROBE_INFLIGHT
    try:
        from .hardware import refresh_detect_hardware
        from .model_capability_matrix import host_fingerprint, load_assist_manifest, load_execution_manifest

        snapshot = refresh_detect_hardware(profile)
        if not isinstance(snapshot, dict) or not host_fingerprint(snapshot):
            raise RuntimeError("hardware snapshot is incomplete")
        # Qualification is resolved from the current evidence file at probe completion.
        manifest = load_assist_manifest({**config, "_hardware": snapshot})
        with _MCP_HOST_SNAPSHOT_LOCK:
            if config.get("_mcp_host_snapshot_generation", 0) != generation:
                return False
            config["_hardware"] = snapshot
            config["_execution_manifest"] = load_execution_manifest({**config, "_hardware": snapshot})
            config["_assist_manifest"] = manifest
            config["_mcp_host_snapshot_at"] = time.monotonic()
            config["_mcp_host_snapshot_fingerprint"] = host_fingerprint(snapshot)
            config["_mcp_host_snapshot_attempted"] = True
            config.pop("_mcp_host_snapshot_retry_after", None)
            config.pop("_mcp_host_snapshot_retry_evidence_signature", None)
            config.pop("_mcp_host_snapshot_expired", None)
            return True
    except Exception:
        with _MCP_HOST_SNAPSHOT_LOCK:
            if config.get("_mcp_host_snapshot_generation", 0) == generation:
                profile_value = str(config.get("_hardware", {}).get("profile", profile))
                config["_hardware"] = {"profile": profile_value, "inventory_deferred": True}
                config["_mcp_host_snapshot_attempted"] = False
                config["_mcp_host_snapshot_expired"] = True
                config["_mcp_host_snapshot_retry_after"] = time.monotonic() + _MCP_HOST_SNAPSHOT_RETRY_SECONDS
                config["_mcp_host_snapshot_retry_evidence_signature"] = evidence_signature
                try:
                    from .model_capability_matrix import load_assist_manifest, load_execution_manifest
                    config["_execution_manifest"] = load_execution_manifest(config)
                    config["_assist_manifest"] = load_assist_manifest(config)
                except Exception:
                    pass
        return False
    finally:
        with _MCP_HOST_SNAPSHOT_LOCK:
            config["_mcp_host_snapshot_probe_inflight"] = False
            _MCP_HOST_SNAPSHOT_PROBE_INFLIGHT = False


def refresh_mcp_host_snapshot(config: dict[str, Any], *, background: bool = False) -> bool:
    """Refresh evidence-bound inventory; runtime callers can request a daemon probe.

    Once the snapshot expires, it is invalidated before probing. Host-bound
    capabilities remain grey until one complete, fresh inventory is installed.
    The five-minute window bounds staleness; it does not detect hotplug instantly.
    """
    global _MCP_HOST_SNAPSHOT_PROBE_INFLIGHT
    if not isinstance(config, dict):
        return False
    now = time.monotonic()
    from .model_capability_matrix import host_fingerprint

    raw_hardware = config.get("_hardware", {})
    hardware = raw_hardware if isinstance(raw_hardware, dict) else {}
    deferred = hardware.get("inventory_deferred") is True
    snapshot_at = config.get("_mcp_host_snapshot_at")
    current_fingerprint = ""
    if not deferred:
        current_fingerprint = host_fingerprint(hardware)
    stored_fingerprint = config.get("_mcp_host_snapshot_fingerprint")
    identity_changed = bool(stored_fingerprint and current_fingerprint
                            and stored_fingerprint != current_fingerprint)
    expired = (not deferred and (
        identity_changed
        or (type(snapshot_at) in (int, float) and now - snapshot_at >= _MCP_HOST_SNAPSHOT_MAX_AGE_SECONDS)
        or (not current_fingerprint and type(snapshot_at) in (int, float))
    ))
    if not deferred and not expired:
        if type(snapshot_at) not in (int, float):
            config["_mcp_host_snapshot_at"] = now
            if current_fingerprint:
                config["_mcp_host_snapshot_fingerprint"] = current_fingerprint
        config["_mcp_host_snapshot_attempted"] = True
        return False

    needs_host_identity, evidence_signature = _host_evidence_state(config)
    if not needs_host_identity:
        return False
    with _MCP_HOST_SNAPSHOT_LOCK:
        # Another caller may have invalidated this snapshot while evidence
        # was read. Re-evaluate under the lock so it cannot bump the probe
        # generation or discard the one in-flight refresh twice.
        current_hardware = config.get("_hardware", {})
        current_hardware = current_hardware if isinstance(current_hardware, dict) else {}
        current_deferred = current_hardware.get("inventory_deferred") is True
        current_at = config.get("_mcp_host_snapshot_at")
        if current_deferred:
            current_expired = False
        else:
            current_fingerprint = host_fingerprint(current_hardware)
            current_stored_fingerprint = config.get("_mcp_host_snapshot_fingerprint")
            current_expired = (
                (bool(current_stored_fingerprint) and bool(current_fingerprint)
                 and current_stored_fingerprint != current_fingerprint)
                or (type(current_at) in (int, float)
                    and now - current_at >= _MCP_HOST_SNAPSHOT_MAX_AGE_SECONDS)
                or (not current_fingerprint and type(current_at) in (int, float))
            )
            if not current_expired:
                if type(current_at) not in (int, float):
                    config["_mcp_host_snapshot_at"] = now
                    if current_fingerprint:
                        config["_mcp_host_snapshot_fingerprint"] = current_fingerprint
                config["_mcp_host_snapshot_attempted"] = True
                return False
        profile = str(current_hardware.get("profile", "auto"))
        if current_expired:
            # Do not project routes against expired devices while probing.
            config["_hardware"] = {"profile": profile, "inventory_deferred": True}
            config["_mcp_host_snapshot_attempted"] = False
            config["_mcp_host_snapshot_expired"] = True
            config.pop("_mcp_host_snapshot_at", None)
            config.pop("_mcp_host_snapshot_fingerprint", None)
            from .model_capability_matrix import load_assist_manifest, load_execution_manifest
            config["_execution_manifest"] = load_execution_manifest(config)
            config["_assist_manifest"] = load_assist_manifest(config)
            generation = int(config.get("_mcp_host_snapshot_generation", 0)) + 1
            config["_mcp_host_snapshot_generation"] = generation
        else:
            generation = int(config.get("_mcp_host_snapshot_generation", 0))
        retry_after = config.get("_mcp_host_snapshot_retry_after", 0.0)
        previous_signature = config.get("_mcp_host_snapshot_retry_evidence_signature")
        if (type(retry_after) in (int, float) and now < retry_after
                and evidence_signature == previous_signature):
            return False
        if config.get("_mcp_host_snapshot_probe_inflight") is True or _MCP_HOST_SNAPSHOT_PROBE_INFLIGHT:
            return False
        config["_mcp_host_snapshot_probe_inflight"] = True
        _MCP_HOST_SNAPSHOT_PROBE_INFLIGHT = True

    if background:
        thread = threading.Thread(
            target=_host_snapshot_probe,
            args=(config, profile, generation, evidence_signature),
            name="lah-host-snapshot-refresh", daemon=True,
        )
        try:
            config["_mcp_host_snapshot_probe_thread"] = thread
            thread.start()
        except Exception:
            with _MCP_HOST_SNAPSHOT_LOCK:
                config["_mcp_host_snapshot_probe_inflight"] = False
                config["_mcp_host_snapshot_retry_after"] = now + _MCP_HOST_SNAPSHOT_RETRY_SECONDS
                config["_mcp_host_snapshot_retry_evidence_signature"] = evidence_signature
                _MCP_HOST_SNAPSHOT_PROBE_INFLIGHT = False
            return False
        return False
    return _host_snapshot_probe(config, profile, generation, evidence_signature)
