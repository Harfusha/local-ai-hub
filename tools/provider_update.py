"""Refresh one installed provider generation after a committed payload update.

Only prior explicitly selected components and existing owned external files
may be updated automatically. Client trust, running host activation and
unsupported external caches remain separate reported outcomes.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from local_ai_hub.generated_assets import generation_matches, read_generation
from tools import setup
from tools.provider_generation_migration import (
    read_provider_update_report, refresh_owned_instruction_block, refresh_owned_json_mcp_entry,
    retire_owned_codex_standalone, retire_owned_json_standalone,
)
from tools.update_transaction import _has_link_component

PROVIDERS = ("codex", "claude", "gemini", "antigravity", "cursor", "windsurf", "copilot", "opencode", "devin")
COMPONENTS = ("mcp", "skills", "instructions")


def _same_path(left: str | Path, right: str | Path) -> bool:
    return os.path.normcase(os.path.abspath(os.fspath(left))) == os.path.normcase(os.path.abspath(os.fspath(right)))


def _selected_components(report: dict | None, cfg: dict[str, Any]) -> dict[str, dict[str, bool]]:
    if report is None or cfg.get("setup", {}).get("install_agent_configs") is not True:
        return {}
    selected = report["selected"]
    if selected.get("agent_config") is not True:
        return {}
    agents = selected.get("agents")
    component_map = selected.get("agent_components")
    effective = cfg.get("agents")
    if not all(isinstance(value, dict) for value in (agents, component_map, effective)):
        return {}
    result = {}
    for provider in PROVIDERS:
        choices = component_map.get(provider)
        if agents.get(provider) is True and effective.get(provider) is True and isinstance(choices, dict):
            result[provider] = {
                name: choices.get(name) is True and (
                    name != "instructions" or cfg.get("tool_policy", {}).get("install_global_instructions") is True
                ) for name in COMPONENTS
            }
    return result


def _profile_authorized(key: str, current: dict[str, Path], prior: dict[str, Any]) -> bool:
    # A default remains the default; an explicitly changed custom profile is
    # not a previous installation's authority to modify another client.
    if key not in current and key not in prior:
        return True
    return (key in current and isinstance(prior.get(key), str) and _same_path(current[key], prior[key]))


def _prior_serena(report: dict | None) -> Path | None:
    installed = report.get("installed", {}) if isinstance(report, dict) else {}
    value = installed.get("serena") if isinstance(installed, dict) else None
    if not isinstance(value, str):
        return None
    path = Path(value)
    return path if path.is_absolute() and path.is_file() and not _has_link_component(path) else None


def refresh_updated_provider_generation(
    install_dir: Path, hub_python: Path, cfg: dict[str, Any], *,
    verified_portable_root: Path | None, previous_codex_transport: bytes | None,
    runtime_ready: bool,
) -> dict[str, Any]:
    """Publish once; refresh only prior-selected, exact owned external routes."""
    report_error = None
    try:
        report = read_provider_update_report(install_dir)
    except (OSError, ValueError, UnicodeError) as exc:
        report = None
        report_error = type(exc).__name__
    selected = _selected_components(report, cfg)
    configured = setup.agent_path_overrides(cfg) if selected else {}
    profiles = {**setup.default_agent_paths(), **configured} if selected else {}
    paths = (report.get("agent_configuration_paths", {}) if report else {})
    prior_custom = paths.get("custom_profiles", {}) if isinstance(paths, dict) else {}
    prior_custom = prior_custom if isinstance(prior_custom, dict) else {}
    backup_enabled = bool(cfg.get("setup", {}).get("backup_existing_configs", True))
    backup_file = lambda path: setup.backup(path, backup_enabled)
    serena = _prior_serena(report)

    authorized = {
        provider: _profile_authorized(provider, configured, prior_custom)
        and profiles[provider].is_dir() and not _has_link_component(profiles[provider])
        for provider in selected
    }
    # The update may have swapped a previously owned HTTP manifest back to
    # portable stdio. Carry the exact verified prior transport if probing is
    # unavailable, and explicitly publish the final desired bytes once.
    selected_transport = setup._canonical_previous_codex_transport(previous_codex_transport)
    codex_plugin = False
    codex_split = False
    codex_standalone_url = None
    codex_http_url = None
    codex_http_readiness = "not_configured"
    codex_route_evidence = None
    codex_inspection_error = None
    codex_config = profiles["codex"] / "config.toml" if "codex" in selected else None
    if codex_config is not None and selected.get("codex", {}).get("mcp") and authorized.get("codex"):
        try:
            if codex_config.is_file() and not _has_link_component(codex_config):
                codex_plugin = setup.codex_hub_plugin_enabled(codex_config)
                if codex_plugin:
                    codex_split, codex_standalone_url = setup.codex_hub_plugin_mcp_override(codex_config)
                    entry = setup.build_codex_mcp_entries(install_dir, hub_python, serena, cfg).get("local-ai", {})
                    url = entry.get("url")
                    if isinstance(url, str):
                        codex_http_url = url
                        if codex_split and codex_standalone_url != url:
                            codex_http_readiness = "not_checked_route_mismatch"
                        elif not runtime_ready:
                            codex_http_readiness = "runtime_not_ready"
                        elif setup._http_mcp_ready(url):
                            codex_http_readiness = "verified"
                            selected_transport = setup.codex_plugin_transport_bytes(url)
                        else:
                            codex_http_readiness = "probe_unavailable"
                    elif not codex_split:
                        selected_transport = setup.codex_plugin_transport_bytes()
        except (OSError, ValueError, RuntimeError) as exc:
            codex_inspection_error = type(exc).__name__
    setup.write_generated_agent_manifests(
        install_dir, hub_python, serena, cfg, installed_codex_transport=selected_transport,
        verified_portable_root=verified_portable_root,
    )
    manifest = read_generation(install_dir)
    generation_id = manifest.get("generation_id")
    if not isinstance(generation_id, str) or not generation_matches(install_dir, generation_id):
        raise RuntimeError("Published provider generation did not verify on disk")

    results: dict[str, Any] = {}
    if report is None:
        return {"status": "published_selection_unavailable", "generation_id": generation_id,
                "providers": results, "host_activation": "not_observed",
                "detail": "Prior setup selection unavailable; no external provider files changed",
                **({"report_error": report_error} if report_error else {})}
    if not selected:
        return {"status": "published", "generation_id": generation_id, "providers": results,
                "host_activation": "not_observed", "detail": "No prior-selected external provider components require refresh"}

    policy = (install_dir / "generated" / "agent-policy.md").read_text(encoding="utf-8").rstrip("\r\n")
    token = (install_dir / "generated" / "token-economy-policy.md").read_text(encoding="utf-8").rstrip("\r\n")
    doc_paths = {
        "codex": profiles["codex"] / ("AGENTS.override.md" if (profiles["codex"] / "AGENTS.override.md").is_file() else "AGENTS.md"),
        "claude": profiles["claude"] / "CLAUDE.md",
        "gemini": profiles["gemini"] / "GEMINI.md",
        "antigravity": profiles["antigravity"] / "GEMINI.md",
        "cursor": profiles["cursor"] / "rules" / "local-ai-hub.mdc",
        "windsurf": profiles["windsurf"] / "memories" / "global_rules.md",
        "copilot": profiles["copilot"] / "copilot-instructions.md",
        "opencode": profiles["opencode"] / "AGENTS.md",
        "devin": profiles["devin_rules"],
    }
    skill_manifest = install_dir / ".local-ai-hub-skill-ownership.json"
    shared_skills = (
        cfg.get("agents", {}).get("agent_skills_standard") is True
        and all(selected.get(name, {}).get("skills") and authorized.get(name) and name not in configured
                for name in ("codex", "cursor", "windsurf", "devin"))
    )
    text_results: dict[tuple[Path, str], tuple[bool, str]] = {}
    skill_results: dict[Path, tuple[bool, str]] = {}

    def text_update(path: Path, begin: str, end: str, replacement: str, limit: int | None = None):
        key = (path, begin)
        if key not in text_results:
            text_results[key] = refresh_owned_instruction_block(
                install_dir, path, begin=begin, end=end, replacement=replacement.rstrip("\r\n"),
                backup_file=backup_file, max_document_chars=limit,
            )
        return text_results[key]

    def skills_update(provider: str, profile: Path):
        roots = [profile / "skills"]
        if provider in {"gemini", "antigravity"}:
            roots.append(profile / "config" / "skills")
        if shared_skills and provider in {"codex", "cursor", "windsurf", "devin"}:
            roots.append(Path.home() / ".agents" / "skills")
        values = []
        for target, root, name in setup._skill_ownership_module.owned_skill_targets(skill_manifest, roots):
            if target not in skill_results:
                source = install_dir / "skills" / name
                if not source.is_dir() or not target.is_dir() or _has_link_component(target):
                    skill_results[target] = (False, f"Owned skill {name} has no current safe source/target; preserved")
                else:
                    detail = setup.install_owned_skill(source, target, root, skill_manifest, name)
                    skill_results[target] = (detail.startswith("installed Hub-owned skill:"), detail)
            values.append(skill_results[target])
        return values or [(False, "No existing owned skill targets observed for this selected profile")]

    def json_route(provider: str, path: Path, *, container: str = "mcpServers", stdio_type: bool = False):
        entry = setup.build_mcp_entries(install_dir, hub_python, serena, provider, cfg).get("local-ai")
        if not isinstance(entry, dict):
            return False, "Current effective configuration did not generate a Hub MCP route"
        def make_entry(old):
            desired = setup.preserve_isolated_hub_args("local-ai", old, dict(entry))
            if stdio_type:
                desired.setdefault("type", "stdio")
            return desired
        return refresh_owned_json_mcp_entry(
            install_dir, path, container=container, make_entry=make_entry, backup_file=backup_file,
        )

    def update_mcp(provider: str, profile: Path) -> tuple[bool, str]:
        if provider == "codex":
            nonlocal codex_route_evidence
            if codex_inspection_error:
                return False, f"Codex configuration unavailable: {codex_inspection_error}"
            if not codex_config.is_file() or _has_link_component(codex_config):
                return False, "Codex configuration unavailable or linked; preserved"
            current_plugin = setup.codex_hub_plugin_enabled(codex_config)
            current_split, current_standalone_url = setup.codex_hub_plugin_mcp_override(codex_config)
            if (current_plugin != codex_plugin or current_split != codex_split
                    or current_standalone_url != codex_standalone_url):
                codex_route_evidence = {
                    "configured_route": "changed_during_update",
                    "endpoint_readiness": "unconfirmed",
                    "plugin_cache_freshness": "not_checked_preserved",
                }
                return False, "Codex route policy changed during update; configuration and plugin cache preserved"
            if codex_split or codex_plugin and codex_http_url is not None:
                # The updater may refresh existing owned external files, but
                # does not have authority to introduce a new split declaration.
                # Neither a ready endpoint nor a cache update authorizes retiring
                # the user's standalone route while bundled MCP is disabled.
                matching_split = codex_split and codex_http_url is not None and codex_standalone_url == codex_http_url
                codex_route_evidence = {
                    "configured_route": ("standalone_http_split" if matching_split else
                                         "explicit_bundled_mcp_disabled" if codex_split else
                                         "plugin_enabled_without_split"),
                    "endpoint_readiness": codex_http_readiness,
                    "plugin_cache_freshness": "not_checked_preserved",
                }
                if matching_split and codex_http_readiness == "verified":
                    return True, ("Explicit Codex standalone HTTP split is configured and endpoint handshake verified. "
                                  "Configuration and plugin cache preserved; cache freshness and host activation not observed.")
                if codex_split:
                    return False, ("Explicit Codex bundled MCP disable preserved; selected HTTP route or endpoint "
                                   "readiness is unconfirmed. Configuration and plugin cache unchanged.")
                return False, ("Codex shared HTTP split needs ownership-aware setup review. Existing configuration "
                               "and plugin cache preserved; no plugin refresh or standalone retirement performed.")
            if codex_plugin:
                ok, detail = setup.refresh_codex_hub_plugin_cache(codex_config, install_dir)
                if not ok:
                    return False, detail + ". Standalone configuration preserved pending verified cutover."
                retired, retire_detail = retire_owned_codex_standalone(install_dir, codex_config, backup_file=backup_file)
                return retired, detail + ". " + retire_detail
            return False, "Standalone Codex route needs ownership-aware setup review; no duplicate plugin route was installed"
        if provider == "claude":
            settings = profile / "settings.json"
            if _has_link_component(settings):
                return False, "Claude settings path is linked; preserved"
            if setup.claude_hub_plugin_enabled(settings):
                ok, detail = setup.refresh_claude_hub_plugin_cache(settings, install_dir)
                if not ok:
                    return False, detail + ". Standalone configuration preserved pending verified cutover."
                if not _profile_authorized("claude_mcp", configured, prior_custom):
                    return False, detail + ". Separate MCP profile changed; standalone route preserved."
                retired, retire_detail = retire_owned_json_standalone(
                    install_dir, profiles["claude_mcp"], backup_file=backup_file,
                )
                return retired, detail + ". " + retire_detail
            if not _profile_authorized("claude_mcp", configured, prior_custom):
                return False, "Separate Claude MCP profile changed; no new route installed"
            return json_route(provider, profiles["claude_mcp"])
        if provider == "gemini":
            if setup.gemini_cli_extension_active(profile):
                ok, detail = setup.gemini_cli_extension_cache_current(profile, install_dir)
                if not ok:
                    return False, detail + ". Standalone route preserved pending verified client refresh."
                retired, retire_detail = retire_owned_json_standalone(
                    install_dir, profile / "settings.json", backup_file=backup_file,
                )
                return retired, detail + ". " + retire_detail
            return json_route(provider, profile / "settings.json")
        if provider == "antigravity":
            if setup.antigravity_plugin_installed(profile):
                if not setup.sync_antigravity_plugin_bundle(profile, backup_enabled, install_dir, allow_install=False):
                    return False, "Antigravity local plugin generation unverified; standalone and unowned files preserved"
                return retire_owned_json_standalone(
                    install_dir, profile / "config" / "mcp_config.json", backup_file=backup_file,
                )
            return json_route(provider, profile / "config" / "mcp_config.json")
        if provider == "cursor":
            if setup.cursor_hub_plugin_installed(profile):
                if not setup.sync_cursor_plugin_bundle(profile, backup_enabled, install_dir):
                    return False, "Cursor local plugin generation unverified; standalone and unowned files preserved"
                return retire_owned_json_standalone(
                    install_dir, profile / "mcp.json", backup_file=backup_file,
                )
            return json_route(provider, profile / "mcp.json")
        if provider == "windsurf":
            return json_route(provider, profile / "mcp_config.json")
        if provider == "copilot":
            if setup.copilot_hub_plugin_enabled(profile):
                return False, "Copilot plugin cache is client-managed; verify client refresh before route cutover"
            return json_route(provider, profile / "mcp-config.json")
        if provider == "devin":
            if cfg.get("agents", {}).get("devin_plugin_route") is True:
                return False, "Devin plugin cache is client-managed; verify client refresh before route cutover"
            return json_route(provider, profile / "mcp_config.json" if provider in configured else setup.devin_mcp_config_path())
        if provider == "opencode":
            # Setup records plugin selection separately from MCP, skills and instructions.
            integration = report.get("provider_integration")
            prior = integration.get(provider) if isinstance(integration, dict) else None
            companion = profile / "opencode.jsonc"
            if (not isinstance(prior, dict) or prior.get("plugin") != "not_selected"
                    or cfg["agents"].get("opencode_plugin_route") is not False
                    or companion.exists() or _has_link_component(companion)):
                return False, "OpenCode plugin or JSONC profile requires separate verification; preserved"

            def standalone(data: dict) -> bool:
                servers = data["mcp"]["servers"]
                return ("local-ai-hub" not in servers and not data.get("plugin")
                        and not data.get("plugins") and not companion.exists()
                        and not _has_link_component(companion))

            def current_server(prior):
                entry = setup.opencode_mcp_servers(install_dir, hub_python, cfg).get("local-ai")
                if not entry or not isinstance(prior, dict):
                    return {}
                command = prior.get("command")
                if (isinstance(command, list) and command[1:] == ["-I", "-m", "local_ai_hub.mcp_server"]
                        and entry["command"][1:] == ["-m", "local_ai_hub.mcp_server"]):
                    entry["command"].insert(1, "-I")
                return entry

            return refresh_owned_json_mcp_entry(
                install_dir, profile / "opencode.json", container="mcp.servers",
                make_entry=current_server, backup_file=backup_file, validate_document=standalone,
            )
        return False, "Provider route requires separate verification"

    pending = False
    for provider, components in selected.items():
        profile = profiles[provider]
        row: dict[str, Any] = {"selected_components": components, "host_activation": "not_observed"}
        results[provider] = row
        for component, enabled in components.items():
            if not enabled:
                row[component] = {"status": "not_selected"}
                continue
            if not authorized[provider]:
                row[component] = {"status": "pending", "detail": "Previously selected profile unavailable or changed; no external file modified"}
                pending = True
                continue
            try:
                if component == "mcp":
                    values = [update_mcp(provider, profile)]
                elif component == "skills":
                    values = skills_update(provider, profile)
                else:
                    target = doc_paths[provider]
                    if provider == "devin" and not _profile_authorized("devin_rules", configured, prior_custom):
                        values = [(False, "Separate Devin instructions path changed; preserved")]
                    elif provider == "windsurf":
                        begin, end, block = setup.windsurf_policy_block(install_dir)
                        values = [text_update(target, begin, end, block, 6000)]
                    else:
                        values = [text_update(target, setup.GLOBAL_POLICY_BEGIN, setup.GLOBAL_POLICY_END, policy),
                                  text_update(target, setup.TOKEN_ECONOMY_POLICY_BEGIN, setup.TOKEN_ECONOMY_POLICY_END, token)]
                        if provider == "codex":
                            values.append(text_update(target, setup.AUTOSETUP_BEGIN, setup.AUTOSETUP_END,
                                                      setup.generate_autosetup_policy(profile / "skills")))
                        if provider == "antigravity" and cfg.get("setup", {}).get("install_antigravity_style_policy") is True:
                            values.append(text_update(profile / "AGENTS.md", setup.ANTIGRAVITY_POLICY_BEGIN,
                                                      setup.ANTIGRAVITY_POLICY_END, setup.generate_antigravity_skill_policy()))
                ok = bool(values) and all(value[0] for value in values)
                row[component] = {"status": "verified_on_disk" if ok else "pending", "details": [value[1] for value in values]}
                if provider == "codex" and component == "mcp" and codex_route_evidence is not None:
                    row[component]["route_evidence"] = codex_route_evidence
                pending = pending or not ok
            except (OSError, ValueError, RuntimeError) as exc:
                row[component] = {"status": "pending", "detail": f"Existing {component} refresh could not be verified: {type(exc).__name__}"}
                pending = True
        # Prior setup reports record hook selection separately from MCP,
        # skills and instructions. Only that explicit selected profile may
        # retire its exact owned callbacks during an update.
        row["hooks"] = "host_reload_not_observed"
        integration = report.get("provider_integration", {})
        previous_provider = integration.get(provider, {}) if isinstance(integration, dict) else {}
        prior_hook = previous_provider.get("hooks") if isinstance(previous_provider, dict) else None
        if provider in {"gemini", "cursor", "copilot"} and prior_hook in {
            "configured", "configured_with_manual_steps", "outcome_unknown_after_batch_error",
        }:
            if not authorized[provider]:
                row["hooks"] = {"status": "pending", "detail": "Previously selected hook profile changed; preserved"}
                pending = True
            else:
                try:
                    path = (profile / "settings.json" if provider == "gemini" else
                            profile / "hooks.json" if provider == "cursor" else
                            profile / "hooks" / "local-ai-hub.json")
                    include_startup = (provider == "gemini" and setup.gemini_cli_extension_active(profile)
                                       and setup.gemini_cli_extension_cache_current(profile, install_dir)[0])
                    ok, detail = setup.migrate_retired_provider_hooks(
                        provider, path, install_dir, hub_python, include_gemini_startup=include_startup,
                        backup_file=backup_file,
                    )
                    row["hooks"] = {"status": "verified_on_disk" if ok else "pending", "detail": detail}
                    pending = pending or not ok
                except (OSError, ValueError, RuntimeError) as exc:
                    row["hooks"] = {"status": "pending", "detail": f"Existing hook migration not verified: {type(exc).__name__}"}
                    pending = True
    return {"status": "published_with_pending" if pending else "published",
            "generation_id": generation_id, "providers": results, "host_activation": "not_observed",
            "detail": "Current installed generation verified on disk; running providers require reload/verification"}
