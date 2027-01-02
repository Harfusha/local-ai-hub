"""Read-only planning and deterministic setup invocation for the Windows wizard."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tomllib
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]

from local_ai_hub import __version__
from local_ai_hub.config import deep_merge, load_config
from local_ai_hub.llama_cpp_runtime import DEFAULT_MANAGED_MODEL_FILENAME, MANAGED_MODEL_ASSETS, llama_cpp_backend_selection, llama_cpp_managed_selected
from local_ai_hub.managed_routes import managed_model_names
from local_ai_hub.model_distribution import DISTRIBUTION_REGISTRY
from tools import setup, setup_wizard
from tools.config_migrations import _set_table_value, run_config_migrations
from tools.setup_preflight import validate_install_paths
from tools.setup_report import setup_needs_repair
from tools.update_transaction import _has_link_component

BACKENDS = ("preserve", "off", "external", "managed", "ollama")
OPTION_LABELS = {
    "pull_ollama_models": "Provision selected local models (native CUDA or Ollama)",
    "download_hf_models": "Allow pinned Hugging Face model downloads",
    "local_nlp": "Local embedding dependencies",
    "openvino": "OpenVINO for compatible Intel hardware",
    "ast_index": "Tree-sitter language packages",
    "performance": "Performance packages and Cython",
    "profiling": "Diagnostics with py-spy and Scalene",
    "serena": "Serena code intelligence",
    "token_economy": "Token Economy tools",
    "agent_config": "Configure selected coding agents",
    "service": "Start Hub automatically at sign-in",
    "companion_skills": "Companion skills and supported Superpowers",
    "antigravity_style_policy": "Apply the optional Gemini and Antigravity style policy",
    "agent_opencode_plugin": "Use the native OpenCode plugin",
    "agent_devin_plugin_route": "Use the local Devin plugin route",
}
AGENT_NAMES = {
    "codex": "Codex", "claude": "Claude Code", "gemini": "Gemini CLI",
    "antigravity": "Antigravity", "opencode": "OpenCode", "cursor": "Cursor",
    "windsurf": "Windsurf", "copilot": "VS Code / Copilot", "devin": "Devin Local",
}
INSTALLER_SETTINGS = {
    "semantic_search": ("features", "rag", True, "Search by meaning", "Use local embeddings to find relevant project files."),
    "background_indexing": ("features", "preprocessing", True, "Prepare project indexes in the background", "Index explicitly registered projects while the Hub is idle."),
    "local_ai_tasks": ("features", "tasks", True, "Local model tools for coding agents", "Expose the Hub's local model tools to configured coding agents."),
    "image_analysis": ("features", "vision", True, "Analyze screenshots and images", "Enable the local vision tool and include its configured model in the Ollama recommendations."),
    "transcription": ("transcription", "enabled", True, "Transcribe audio locally", "Use verified cached Whisper weights; model downloads remain separate."),
    "transcription_downloads": ("transcription", "allow_model_downloads", False, "Allow audio-model downloads", "Allow Whisper to download missing verified weights when first used."),
    "laya": ("laya", "enabled", True, "Enable CPU Decision advisories", "Use qualified classical Decision artifacts on demand."),
    "diagnostics": ("telemetry", "mode", ("off", "minimal", "full"), "Local diagnostics detail", "Full diagnostics can keep more request details on this PC."),
    "codex_http": ("mcp_http", "enabled", True, "Share Codex MCP over local HTTP", "Use one loopback MCP listener across Codex sessions; disable to use stdio."),
    "codex_http_port": ("mcp_http", "port", 11436, "Codex HTTP MCP port", "Choose a separate port for the loopback MCP endpoint."),
}
MODEL_ROLES = {
    "background_code": "Background work", "fast_code": "Fast code", "heavy_code": "Heavy code",
    "reasoning": "Reasoning", "general": "General", "opencode": "OpenCode", "vision": "Vision",
    "embedding": "Embeddings", "draft_code": "Draft code", "max": "Maximum tier",
}


def _settings_schema() -> dict[str, tuple]:
    return {
        **INSTALLER_SETTINGS,
        **{
            f"model_{key}": ("models", key, "", label, "Model ID for this role.")
            for key, label in MODEL_ROLES.items()
            if key != "embedding"
        },
        "model_preprocessing": ("preprocessing", "model", "", "Repository preprocessing", "Model ID for background preprocessing."),
    }


def _settings_changes(selected: Any) -> dict[str, Any]:
    if not isinstance(selected, dict):
        raise ValueError("Invalid installer setting selection.")
    schema = _settings_schema()
    changes: dict[str, Any] = {}
    for key, value in selected.items():
        if key not in schema:
            raise ValueError(f"Unknown installer setting: {key}")
        table, field, default, _label, _help = schema[key]
        if isinstance(default, tuple):
            valid = isinstance(value, str) and value in default
        elif type(default) is int:
            valid = type(value) is int and 1 <= value <= 65535
        elif isinstance(default, str):
            valid = isinstance(value, str) and len(value) <= 256 and not any(c.isspace() or ord(c) < 32 for c in value)
        else:
            valid = type(value) is bool
        if not valid:
            raise ValueError(f"Invalid installer setting: {key}")
        changes.setdefault(table, {})[field] = value
    return changes


def _effective_settings(cfg: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    values, descriptions = {}, {}
    for key, (table, field, default, label, help_text) in _settings_schema().items():
        options = default if isinstance(default, tuple) else None
        values[key] = cfg.get(table, {}).get(field, "minimal" if options else default)
        descriptions[key] = {"label": label, "help": help_text, "options": options}
    return values, descriptions


def option_labels() -> dict[str, str]:
    parts = {"mcp": "MCP connection", "skills": "Hub skills", "instructions": "Global instructions"}
    return {
        **OPTION_LABELS,
        **{key: AGENT_NAMES[agent] for key, agent in setup_wizard.AGENT_CHOICE_KEYS.items()},
        **{key: parts[part] for key, (_agent, part) in setup_wizard.AGENT_COMPONENT_CHOICE_KEYS.items()},
        **{key: "Host hooks" for key in setup_wizard.AGENT_HOOK_CHOICE_KEYS},
    }


def _agents() -> dict[str, bool]:
    home = Path.home()
    appdata = Path(os.environ.get("APPDATA") or home)
    paths = {
        "codex": (home / ".codex",), "claude": (home / ".claude",),
        "gemini": (home / ".gemini",), "antigravity": (home / ".gemini" / "antigravity",),
        "opencode": (home / ".config" / "opencode", appdata / "OpenCode"),
        "cursor": (home / ".cursor", appdata / "Cursor"),
        "windsurf": (home / ".codeium" / "windsurf", appdata / "Windsurf"),
        "copilot": (appdata / "Code", home / ".vscode"),
        "devin": (home / ".devin", appdata / "Devin"),
    }
    return {
        agent: bool(shutil.which(exe) or any(path.is_dir() for path in paths[agent]))
        for agent, exe in (
            ("codex", "codex"), ("claude", "claude"), ("gemini", "gemini"),
            ("antigravity", "antigravity"), ("opencode", "opencode"), ("cursor", "cursor"),
            ("windsurf", "windsurf"), ("copilot", "code"), ("devin", "devin"),
        )
    }


def _read_optional(path: Path) -> bytes | None:
    if _has_link_component(path):
        raise ValueError(f"Configuration must be a regular file: {path}")
    if path.exists() and not path.is_file():
        raise ValueError(f"Configuration must be a regular file: {path}")
    return path.read_bytes() if path.exists() else None


def _directory(value: Any) -> Path:
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError("Choose an absolute directory path.")
    path = Path(os.path.expandvars(value)).expanduser()
    if not path.is_absolute() or path == path.parent:
        raise ValueError(f"Choose an absolute path below a drive root: {path}")
    if _has_link_component(path):
        raise ValueError(f"Choose a location without links or junctions: {path}")
    return Path(os.path.abspath(path))


def _validate_request(request: Any) -> None:
    if not isinstance(request, dict):
        raise ValueError("Setup choices must be a JSON object.")
    strings = {"config", "install_dir", "state_dir", "profile", "backend", "review_id"}
    booleans = {"desktop", "skip_ollama_install", "skip_local_nlp_preload", "provision_basalt"}
    objects = {"choices", "settings", "agent_paths", "extra_agent_files"}
    for key, value in request.items():
        if key in strings:
            if not isinstance(value, str) or "\0" in value:
                raise ValueError(f"Invalid option: {key}")
        elif key in booleans:
            if type(value) is not bool:
                raise ValueError(f"Invalid option: {key}")
        elif key in objects:
            if not isinstance(value, dict):
                raise ValueError(f"Invalid option: {key}")
        elif key == "port":
            if type(value) is not int or not 1 <= value <= 65535:
                raise ValueError("The loopback port must be between 1 and 65535.")
        elif key == "ollama_models":
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                raise ValueError("Selected Ollama models must be a list of model IDs.")
        elif key == "managed_models":
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                raise ValueError("Selected managed models must be a list of model IDs.")
        else:
            raise ValueError(f"Unknown installer option: {key}")


def _disk_free(path: Path) -> int | None:
    for parent in (path, *path.parents):
        if parent.is_dir():
            try:
                return shutil.disk_usage(parent).free
            except OSError:
                return None
    return None


def _write_config(path: Path, text: str, changes: dict[str, Any]) -> None:
    original = tomllib.loads(text)
    lines = text.splitlines(keepends=True)
    for table, names in changes.items():
        for key, value in names.items():
            if original.get(table, {}).get(key) != value:
                _set_table_value(lines, table, key, value)
    rendered = "".join(lines)
    if tomllib.loads(rendered) != deep_merge(original, changes):
        raise ValueError("Unable to preserve this TOML layout. Edit the conflicting settings in the config file and reload it.")
    path.write_bytes(rendered.encode("utf-8"))


def _config(request: dict[str, Any], work: Path) -> tuple[dict[str, Any], str, str, bool]:
    _validate_request(request)
    default_root = Path.home() / ".local-ai-hub"
    imported = request.get("config")
    imported_path = Path(os.path.expandvars(imported)).expanduser() if imported else None
    if imported_path is not None and not imported_path.is_absolute():
        raise ValueError("Choose an absolute path to the imported configuration file.")
    imported_bytes = _read_optional(imported_path) if imported_path is not None else None
    if imported and imported_bytes is None:
        raise ValueError(f"Config file not found: {imported}")
    imported_config = tomllib.loads(imported_bytes.decode("utf-8")) if imported_bytes else {}
    target_config = imported_config
    requested_root = request.get("install_dir")
    if not requested_root and not imported:
        default_bytes = _read_optional(default_root / "config.toml")
        target_config = tomllib.loads(default_bytes.decode("utf-8")) if default_bytes else {}
    configured_root = target_config.get("setup", {}).get("install_dir", str(default_root))
    root = _directory(requested_root or configured_root)
    installed = _read_optional(root / "config.toml")
    runtime = _read_optional(root / "config.runtime.toml")
    existing = installed is not None and (root / "tools" / "service.py").is_file()
    explicit_config = imported_bytes if imported else installed
    baseline = explicit_config.decode("utf-8") if explicit_config is not None else "[local_ai_hub]\nconfig_schema_version = 1\n"
    raw = tomllib.loads(baseline)
    default_state = (default_root if existing else root) / "state"
    raw_state = raw.get("server", {}).get("state_dir", str(default_state))
    effective_existing = tomllib.loads(installed.decode("utf-8")) if installed else {}
    runtime_config = tomllib.loads(runtime.decode("utf-8")) if runtime else {}
    current_state = deep_merge(effective_existing, runtime_config).get("server", {}).get("state_dir", str(default_state))
    state_dir = _directory(request.get("state_dir") or runtime_config.get("server", {}).get("state_dir") or raw_state)
    validate_install_paths(root, state_dir, source_root=ROOT)
    if existing and state_dir.resolve() != _directory(current_state).resolve():
        raise ValueError("The state directory of an existing installation must be moved separately before running setup.")
    if not installed and root.is_dir() and any(root.iterdir()):
        raise ValueError("Choose an empty directory or an existing Hub installation.")

    changes: dict[str, Any] = {"setup": {"install_dir": str(root)}, "server": {"state_dir": str(state_dir)}}
    port = request.get("port")
    if port is not None:
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("The loopback port must be between 1 and 65535.")
        changes["server"]["port"] = port
    choices = setup_wizard.parse_explicit_choices(request.get("choices", {}))
    if "download_hf_models" in choices:
        changes["models"] = {"allow_hf_downloads": choices["download_hf_models"]}
    if "service" in choices:
        changes["setup"]["install_service"] = choices["service"]
        changes["headless"] = {"enabled": choices["service"]}
    if "pull_ollama_models" in choices:
        changes["features"] = {"pull_models_during_setup": choices["pull_ollama_models"]}
    backend = request.get("backend", "preserve")
    if backend not in BACKENDS:
        raise ValueError("Unknown inference backend.")
    if backend != "preserve":
        changes["ollama"] = {"enabled": backend == "ollama"}
        changes["server"]["auto_start_ollama"] = backend == "ollama"
        changes["llama_cpp"] = {
            "mode": {"off": "off", "external": "auto", "managed": "on", "ollama": "off"}[backend],
            "fallback_to_ollama": backend == "ollama",
        }
    changes = deep_merge(changes, _settings_changes(request.get("settings", {})))
    if "agent_paths" in request:
        changes["agent_paths"] = setup.normalize_agent_paths(request["agent_paths"])
    if "extra_agent_files" in request:
        extras = setup.normalize_extra_agent_files(request["extra_agent_files"])
        if extras:
            changes["agents"] = extras
    config_path = work / "config.toml"
    runtime_path = work / "config.runtime.toml"
    if runtime is None:
        runtime_path.unlink(missing_ok=True)
    else:
        runtime_path.write_bytes(runtime)
    if existing:
        # Preview the same registered update migrations on disposable copies.
        # The live files remain unchanged and bound to the reviewed revision.
        config_path.write_text(baseline, encoding="utf-8")
        run_config_migrations(config_path)
        baseline = config_path.read_text(encoding="utf-8")
        if runtime is not None:
            runtime_config = tomllib.loads(runtime_path.read_text(encoding="utf-8"))
    for table, values in changes.items():
        for key, value in values.items():
            override = runtime_config.get(table, {})
            if key in override and override[key] != value:
                if key in {"install_dir", "state_dir"} and _directory(override[key]) == _directory(value):
                    continue
                raise ValueError(f"An active runtime override controls {table}.{key}. Change it in the Hub before rerunning setup.")

    _write_config(config_path, baseline, changes)
    cfg = load_config(config_path)
    native_plan = setup.fresh_native_text_plan(tomllib.loads(config_path.read_text(encoding="utf-8")), cfg, root,
        allow_download=not bool(request.get("ollama_models")))
    if native_plan:
        setup.apply_fresh_native_text_plan(config_path, native_plan)
        cfg = load_config(config_path)
        if "basalt_candidate" in native_plan:
            cfg["_basalt_install_candidate"] = native_plan["basalt_candidate"]
    if "extra_agent_files" in request:
        agents = cfg["agents"]
        standard = {os.path.normcase(path) for path in agents.get("extra_mcp_json_paths", [])}
        vscode = {os.path.normcase(path) for path in agents.get("extra_vscode_mcp_paths", [])}
        if standard & vscode:
            raise ValueError("An agent configuration file must use one MCP format. Choose standard MCP or VS Code.")
    if cfg.get("mcp_http", {}).get("enabled") and cfg["mcp_http"].get("port", 11436) == cfg["server"]["port"]:
        raise ValueError("The installer setting for standalone Codex must use a different local port from the Hub.")
    fingerprint = hashlib.sha256()
    for item in (config_path.read_bytes(), explicit_config or b"", installed or b"", runtime or b""):
        fingerprint.update(len(item).to_bytes(8, "big"))
        fingerprint.update(item)
    return cfg, fingerprint.hexdigest(), setup.install_config_revision(installed, runtime), existing


def _selection(request: dict[str, Any], cfg: dict[str, Any], existing: bool, agents: dict[str, bool]) -> dict[str, Any]:
    preserve_config = existing or bool(request.get("config"))
    choices = setup_wizard.remembered_choices(
        cfg, setup_wizard.load_preferences() if existing else {}, preserve_config=preserve_config,
    )
    choices.pop("profile", None)
    if not preserve_config:
        choices.update({f"agent_{agent}": detected for agent, detected in agents.items()})
        choices.update({"download_hf_models": False, "pull_ollama_models": False})
    choices["pull_ollama_models"] = bool(
        cfg.get("features", {}).get("pull_models_during_setup", False)
        and (
            cfg.get("llama_cpp", {}).get("lazy_load_models") is True
            or (
                cfg.get("ollama", {}).get("enabled") is True
                and cfg.get("server", {}).get("auto_start_ollama") is True
                and (
                    cfg.get("llama_cpp", {}).get("fallback_to_ollama") is True
                    or (
                        cfg.get("llama_cpp", {}).get("mode") == "on"
                        and cfg.get("llama_cpp", {}).get("backend") == "cuda"
                        and cfg.get("llama_cpp", {}).get("managed_with_ollama") is True
                    )
                )
            )
        )
    )
    choices.update(setup_wizard.parse_explicit_choices(request.get("choices", {})))
    return choices


def _recommendations(cfg: dict[str, Any], agents: dict[str, bool]) -> tuple[str, dict[str, bool], dict[str, str]]:
    features = cfg.get("features", {})
    setup_config = cfg.get("setup", {})
    code_intelligence = cfg.get("code_intelligence", {})
    models = cfg.get("models", {})
    llama_cfg = cfg.get("llama_cpp", {})
    ollama_cfg = cfg.get("ollama", {})

    effective_backend = llama_cpp_backend_selection(cfg)
    if ollama_cfg.get("enabled") is True:
        backend = "ollama"
        backend_reason = "An Ollama provider is configured. Setup preserves it; this review does not establish runtime availability."
    elif effective_backend != "disabled":
        backend = "preserve"
        backend_reason = "A llama.cpp route is configured. Setup preserves it; this review does not establish runtime readiness."
    else:
        backend = "off"
        backend_reason = "No exact foreground route is configured; route availability is unknown."

    openvino_route = str(models.get("embedding_backend", "")).lower() == "openvino"
    ov_cfg = cfg.get("openvino", {})
    openvino = (
        openvino_route and features.get("install_openvino_dependencies", True) is True
        and ov_cfg.get("enabled", True) is True and ov_cfg.get("auto_install", True) is True
    )
    search = bool(features.get("rag", True))
    companion = bool(setup_config.get("install_companion_skills", True)) and any(agents.values())
    choices = {
        "pull_ollama_models": False, "download_hf_models": False,
        "local_nlp": search and bool(features.get("install_local_nlp_dependencies", True)),
        "openvino": bool(openvino),
        "ast_index": True, "performance": True, "profiling": False,
        "serena": bool(setup_config.get("install_optional_tools", True) and code_intelligence.get("serena_enabled", True)),
        "token_economy": True,
        "companion_skills": companion,
        "antigravity_style_policy": bool(setup_config.get("install_antigravity_style_policy", False)),
    }
    reasons = {
        "backend": backend_reason,
        "pull_ollama_models": "Opt in to provision the selected local models. Inference starts only when requested.",
        "download_hf_models": "Opt in to download models for semantic search." if search else "Semantic search is disabled.",
        "local_nlp": "Install dependencies for local search when enabled.",
        "openvino": (
            "An OpenVINO embedding route is configured; dependency selection does not establish runtime qualification."
            if openvino else "No exact OpenVINO embedding route is configured; device/runtime compatibility is unknown."
        ),
        "ast_index": "Adds language-aware code navigation.",
        "performance": "Installs optional packages that speed up Hub operations.",
        "profiling": "Diagnostics for performance investigations. Leave off for everyday use.",
        "serena": "Adds semantic code navigation for supported languages.",
        "token_economy": "Adds helpers for smaller command output and agent context.",
        "companion_skills": "Adds supported companion skills for detected clients." if companion else "Recommended when a compatible coding client is detected.",
        "antigravity_style_policy": "Changes writing instructions for Gemini and Antigravity. Choose it if you want that behavior.",
    }
    return backend, choices, reasons


def _models(cfg: dict[str, Any], choices: dict[str, Any], request: dict[str, Any]) -> list[dict[str, Any]]:
    models: list[dict[str, Any]] = []
    def add(model: str, source: str, purpose: str, selected: bool, size: int | None = None) -> None:
        if model:
            models.append({"model": model, "source": source, "purpose": purpose, "selected": selected, "bytes": size})

    candidates = setup._configured_ollama_model_candidates(cfg) if setup.ollama_setup_required(cfg) else []
    requested = request.get("ollama_models")
    if "ollama_models" not in request:
        requested = setup._configured_ollama_model_candidates(cfg, defaults_only=True) if candidates else []
    if not isinstance(requested, list) or not all(isinstance(item, str) and item in candidates for item in requested):
        raise ValueError("A selected Ollama model is outside the configured profile. Refresh the model selection.")
    for model in candidates:
        size = DISTRIBUTION_REGISTRY.get(model, {}).get("size_bytes")
        purposes = [role for key, role in MODEL_ROLES.items() if cfg["models"].get(key) == model]
        prep = cfg.get("preprocessing", {})
        for role, purpose in (("model", "Repository preprocessing"), ("draft_model", "Preprocessing draft"), ("refiner_model", "Preprocessing refinement")):
            if prep.get(role) == model:
                purposes.append(purpose)
        add(
            model, "Ollama", ", ".join(purposes) or "Agent model",
            choices["pull_ollama_models"] and model in requested, size,
        )
        models[-1]["runtime_admitted"] = None  # Runtime checks the actual provider at dispatch.
    local_preload = not request.get("skip_local_nlp_preload", False)
    for key, feature, purpose in (("embedding", "rag", "Semantic search"),):
        add(str(cfg["models"].get(key, "")), "Hugging Face", purpose,
            local_preload and choices["download_hf_models"] and cfg["features"].get(feature, True)
            and cfg["models"].get(f"{key}_backend") != "ollama" and (choices["local_nlp"] or choices["openvino"]))
    if llama_cpp_managed_selected(cfg):
        llama = cfg.get("llama_cpp", {})
        requested_managed = request.get("managed_models")
        managed_candidates = list(managed_model_names(llama))
        if requested_managed is not None and (
            not isinstance(requested_managed, list)
            or not all(isinstance(item, str) and item in managed_candidates for item in requested_managed)
        ):
            raise ValueError("A selected managed model is outside the configured model routes. Refresh the model selection.")
        if llama.get("lazy_load_models") is True:
            for name in managed_candidates:
                route = llama.get("models", {}).get(name, {})
                asset = MANAGED_MODEL_ASSETS.get(name)
                size = asset[3] if asset and route.get("model_filename") == asset[2] and route.get("model_sha256") == asset[4] else None
                purposes = [role for key, role in MODEL_ROLES.items() if cfg["models"].get(key) == name]
                add(name, "Native CUDA", (", ".join(purposes) or "Native model") + " (on demand)",
                    choices["pull_ollama_models"] and (requested_managed is None or name in requested_managed), size)
                models[-1]["runtime_admitted"] = None
        else:
            add(DEFAULT_MANAGED_MODEL_FILENAME, "Managed llama.cpp", "Pinned foreground model and runtime", True)
    basalt_candidate = cfg.get("_basalt_install_candidate")
    from local_ai_hub.basalt_distribution import review_basalt_provisioning
    basalt_review = review_basalt_provisioning(basalt_candidate, requested=request.get("provision_basalt", False))
    if basalt_review:
        pack = basalt_candidate["pack"]
        add(pack["logical_model"], "Basalt candidate",
            "Optional reference pack; provisioning requires explicit local prerequisites through CLI; native fallback retained",
            False, pack["size_bytes"])
        models[-1].update(basalt_review)
    return models


def inspect_installation(request: dict[str, Any], work: Path) -> dict[str, Any]:
    cfg, fingerprint, install_config_revision, existing = _config(request, work)
    agents = _agents()
    locations = setup.agent_path_overrides(cfg)
    defaults = setup.default_agent_paths()
    location_fields = {
        key: {"agent": agent, "label": label, "kind": kind, "default": str(defaults[key]),
              "path": str(locations.get(key, defaults[key])), "custom": key in locations}
        for key, (agent, label, kind) in setup.AGENT_PATH_FIELDS.items()
    }
    for key, path in {**defaults, **locations}.items():
        if path.exists():
            agents[setup.AGENT_PATH_FIELDS[key][0]] = True
    choices = _selection(request, cfg, existing, agents)
    root = Path(cfg["setup"]["install_dir"])
    state = Path(cfg["server"]["state_dir"])
    hardware = cfg["_hardware"]
    settings, setting_options = _effective_settings(cfg)
    recommended_backend, recommended_choices, reasons = _recommendations(cfg, agents)
    model_rows = _models(cfg, choices, request)
    selected_ollama_models = [
        row["model"] for row in model_rows if row.get("source") == "Ollama" and row.get("selected") is True
    ]
    selected_managed_models = [
        row["model"] for row in model_rows if row.get("source") == "Native CUDA" and row.get("selected") is True
    ]
    model_plan = setup.build_setup_model_plan(
        cfg,
        requested_ollama_models=selected_ollama_models,
        requested_managed_models=selected_managed_models,
        allow_downloads=choices.get("pull_ollama_models") is True and bool(selected_ollama_models or selected_managed_models),
    )
    return {
        "existing": existing, "install_dir": str(root), "state_dir": str(state),
        "port": cfg["server"]["port"], "service": choices["service"],
        "desktop": request.get("desktop", not (root / ".desktop-disabled").exists()),
        "ollama_installed": bool(setup.find_ollama_executable()),
        "whisper_available": bool(shutil.which("whisper")),
        "backend": request.get("backend", "preserve" if existing or request.get("config") or recommended_backend == "preserve" else "off"),
        "effective_backend": llama_cpp_backend_selection(cfg),
        "recommended_backend": recommended_backend, "recommended_choices": recommended_choices,
        "recommendation_reasons": reasons,
        "hardware": {key: hardware[key] for key in ("cpu", "ram", "gpus", "npus", "detection_error") if key in hardware},
        "disk_free": _disk_free(root), "state_disk_free": _disk_free(state),
        "choices": choices, "options": option_labels(), "agents": agents, "agent_names": AGENT_NAMES,
        "agent_locations": location_fields,
        "extra_agent_files": {key: cfg["agents"].get(key, []) for key in setup.EXTRA_AGENT_FILE_FIELDS},
        "extra_agent_fields": setup.EXTRA_AGENT_FILE_FIELDS,
        "settings": settings, "setting_options": setting_options,
        "models": model_rows, "model_plan": model_plan, "config_fingerprint": fingerprint,
        "install_config_revision": install_config_revision,
    }


def review_installation(request: dict[str, Any], work: Path) -> dict[str, Any]:
    result = inspect_installation(request, work)
    if result["choices"]["agent_config"]:
        extra_files = result["extra_agent_files"]
        for field, container in (("extra_mcp_json_paths", "mcpServers"), ("extra_vscode_mcp_paths", "servers")):
            for value in extra_files[field]:
                path = Path(value)
                raw = _read_optional(path)
                if not raw or not raw.strip():
                    continue
                try:
                    data = json.loads(raw.decode("utf-8-sig"))
                except (ValueError, UnicodeError) as exc:
                    raise ValueError(f"{path} requires standard JSON for automatic setup. Review its comments or syntax before continuing.") from exc
                if not isinstance(data, dict) or not isinstance(data.get(container, {}), dict):
                    raise ValueError(f"{path} must be a JSON object with an object-valued {container} section.")
    payload = {key: value for key, value in request.items() if key != "review_id"}
    payload["config_fingerprint"] = result.pop("config_fingerprint")
    payload["effective_profile"] = result["hardware"].get("profile")
    payload["effective_choices"] = result["choices"]
    payload["capability_evidence"] = result["hardware"]
    payload["desktop"] = result["desktop"]
    payload["agent_locations"] = result["agent_locations"]
    payload["models"] = result["models"]
    payload["model_plan"] = result["model_plan"]
    result["review_id"] = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    return result


def verify_review(request: dict[str, Any], work: Path) -> dict[str, Any]:
    plan = review_installation(request, work)
    if plan["review_id"] != request.get("review_id"):
        raise ValueError("The installation plan changed. Go back and review it again.")
    return plan


def _service_readiness_reason(port: int, install_dir: Path) -> str | None:
    try:
        # The final wizard probe must still belong to the reviewed installation.
        # A same-version listener alone is not evidence that setup activated it.
        from local_ai_hub.install_identity import read_install_identity
        from local_ai_hub.runtime_source_identity import package_source_fingerprint

        identity = read_install_identity(install_dir)
        expected_source = package_source_fingerprint(identity.install_root / "src" / "local_ai_hub")
    except (OSError, ValueError):
        return "local_identity_unavailable"

    # Report only fixed categories. A listener can return arbitrary private data.
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/ready", timeout=5) as response:
            payload = json.load(response)
            if response.status != 200 or not isinstance(payload, dict) or payload.get("ready") is not True:
                reason = "not_ready"
            elif payload.get("version") != __version__:
                reason = "version_mismatch"
            elif payload.get("install_id") != identity.install_id:
                reason = "installation_mismatch"
            elif payload.get("runtime_source_sha256") != expected_source:
                reason = "runtime_source_mismatch"
            else:
                return None
    except (OSError, ValueError):
        reason = "response_unavailable"
    return reason


def install(request: dict[str, Any], work: Path, revision: str) -> dict[str, Any]:
    plan = verify_review(request, work)
    if request.get("provision_basalt"):
        # Stage A only. Never claim or perform a deferred Basalt installation.
        raise ValueError("Graphical Basalt provisioning is not yet available. Use the documented setup CLI with explicit local prerequisites, or deselect it to install the reviewed native fallback.")
    plan["choices"]["pull_ollama_models"] = any(
        model["source"] in {"Ollama", "Native CUDA"} and model["selected"] for model in plan["models"]
    )
    choices = work / "choices.json"
    choices.write_text(json.dumps(plan["choices"]), encoding="utf-8")
    report_path = Path(plan["install_dir"]) / "setup-report.json"
    previous_report = _read_optional(report_path)
    command = [
        sys.executable, "-u", str(ROOT / "tools" / "setup.py"), "--non-interactive",
        "--progress-events",
        "--expected-revision", revision, "--config", str(work / "config.toml"),
        "--expected-install-config", plan["install_config_revision"],
        "--accept-model-plan", plan["model_plan"]["plan_id"],
        "--setup-choices", str(choices), "--with-desktop" if plan["desktop"] else "--skip-desktop",
    ]
    for option in ("skip_ollama_install", "skip_local_nlp_preload"):
        if request.get(option):
            command.append("--" + option.replace("_", "-"))
    for model in plan["models"]:
        if model["source"] == "Ollama" and model["selected"]:
            command.append(f"--ollama-model={model['model']}")
        elif model["source"] == "Native CUDA" and model["selected"]:
            command.append(f"--managed-model={model['model']}")
    command.append("--managed-model-selection-reviewed")
    command.append("--ollama-model-selection-reviewed")
    code = subprocess.run(command, cwd=ROOT, stdin=subprocess.DEVNULL, check=False).returncode
    current = _read_optional(report_path)
    report = json.loads(current) if current and current != previous_report else {}
    if not isinstance(report, dict):
        raise ValueError(f"Setup wrote an invalid result report: {report_path}. Review the installation log before retrying.")
    status = report.get("status", "missing_report") if code == 0 else "failed"
    actions = report.get("manual_actions", [])
    if not isinstance(actions, list) or not all(isinstance(item, str) for item in actions):
        raise ValueError(f"Setup wrote invalid manual steps in its report: {report_path}.")
    manual = list(actions)
    if code != 0:
        failure = report.get("failure") or report.get("migration") or {}
        if isinstance(failure, dict) and failure.get("error"):
            stage = str(failure.get("stage") or "installation").replace("_", " ")
            manual.append(f"Setup stopped during {stage}: {failure['error']}")
        elif not manual:
            manual.append(f"Setup stopped with exit code {code}. Review the installation log before retrying.")
    if code == 0 and status not in {"completed", "completed_with_manual_steps"}:
        code = 1
        if status == "missing_report":
            manual.append("Setup did not write a fresh result report. Review the installation log before retrying.")
        elif not manual:
            manual.append("Setup did not complete successfully. Review the result report and installation log before retrying.")
    ready = None
    readiness_reason = None
    if code == 0 and plan["service"]:
        print("LOCAL_AI_HUB_SETUP_STAGE\tChecking that the Hub service is ready", flush=True)
        readiness_reason = _service_readiness_reason(plan["port"], Path(plan["install_dir"]))
        ready = readiness_reason is None
        if readiness_reason is not None:
            print(f"Hub readiness failed: {readiness_reason}", file=sys.stderr)
    if ready is False:
        code = 1
        status = "failed"
        manual.append(f"The installed Hub did not report readiness for the reviewed installation and expected runtime source ({readiness_reason}). Review the installation report and log, then use Review and retry.")
    if plan["settings"]["transcription"] and not plan["whisper_available"]:
        manual.append("Audio transcription needs the Whisper CLI on PATH. Add it and restart the Hub before using transcription.")
    if code == 0 and report:
        try:
            setup_wizard.save_preferences(plan["choices"])
        except OSError as exc:
            manual.append(f"Could not save your installation preferences: {exc}")
    if manual and status == "completed":
        status = "completed_with_manual_steps"
    return {
        "status": status, "exit_code": code, "report": str(report_path) if report else "",
        "needs_repair": code != 0 or setup_needs_repair(report),
        "ready": ready, "readiness_reason": readiness_reason,
        "manual_actions": manual, "desktop": report.get("desktop", {}),
        "laya_cpu_verified": report.get("model_provisioning", {}).get("laya_cpu_verified"),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("inspect", "review", "install"))
    parser.add_argument("request", type=Path)
    parser.add_argument("result", type=Path)
    parser.add_argument("--revision", default="")
    args = parser.parse_args()
    try:
        request = json.loads(args.request.read_text(encoding="utf-8-sig"))
        work = args.request.parent
        if args.action == "inspect":
            result = inspect_installation(request, work)
        elif args.action == "review":
            result = review_installation(request, work)
        else:
            result = install(request, work, args.revision)
    except (ValueError, OSError, RuntimeError) as exc:
        result = {"error": str(exc)}
    args.result.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return 1 if "error" in result or result.get("exit_code", 0) else 0


if __name__ == "__main__":
    raise SystemExit(main())
