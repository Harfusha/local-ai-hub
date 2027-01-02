#!/usr/bin/env python3
"""Verify agent configurations, MCP manifests, skills, and live Hub handshake."""
from __future__ import annotations

import json
import hashlib
import os
import sys
import argparse
import subprocess
import tempfile
import tomllib
import re
import shutil
from pathlib import Path
from typing import Any

def check_json_file(path: Path) -> tuple[bool, str]:
    if not path.exists():
        return False, "File does not exist"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return False, "JSON is not an object"
        return True, f"Valid JSON ({len(data)} keys)"
    except Exception as exc:
        return False, f"JSON error: {exc}"


def release_version_relation(installed: str, source: str) -> int | None:
    """Compare stable numeric releases; unknown forms remain unverified."""
    pattern = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
    installed_match = pattern.fullmatch(installed)
    source_match = pattern.fullmatch(source)
    if installed_match is None or source_match is None:
        return None
    left = tuple(int(part) for part in installed_match.groups())
    right = tuple(int(part) for part in source_match.groups())
    return (left > right) - (left < right)

def check_file_exists(path: Path) -> tuple[bool, str]:
    if not path.exists():
        return False, "Not found"
    return True, f"Found ({path.stat().st_size} bytes)"

def check_mcp_json_file(path: Path, containers: tuple[str, ...] = ("mcpServers",)) -> tuple[str, str]:
    if not path.is_file():
        return "MISSING", "File does not exist"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return "INVALID_CONFIG", f"JSON error: {exc}"
    if not isinstance(data, dict):
        return "INVALID_CONFIG", "JSON is not an object"
    for key in containers:
        servers = data.get(key)
        if isinstance(servers, dict) and "local-ai" in servers:
            return "HUB_ROUTE_CONFIGURED", f"Hub MCP route configured: {key}.local-ai"
    return "CONFIG_PRESENT_NO_HUB_ROUTE", f"Valid JSON; no local-ai route in {', '.join(containers)}"

DEFAULT_CODEX_HTTP_URL = "http://127.0.0.1:11436/mcp"


def _configured_codex_http_url() -> str | None:
    """Use the effective installation configuration, without probing hardware or the service."""
    root = Path(__file__).resolve().parents[1]
    explicit = os.environ.get("LOCAL_AI_CONFIG")
    config = root / Path(explicit).expanduser() if explicit else root / "config.toml"
    if not explicit and not config.is_file():
        config = Path.home() / ".local-ai-hub" / "config.toml"
        if not config.is_file():
            return DEFAULT_CODEX_HTTP_URL
    source = str(root / "src")
    if source not in sys.path:
        sys.path.insert(0, source)
    from local_ai_hub.config import load_config

    settings = load_config(config, probe_hardware=False, include_capability_evidence=False)["mcp_http"]
    if settings["enabled"] is False:
        return None
    port = settings["port"]
    if settings["enabled"] is not True or type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Invalid mcp_http configuration")
    return f"http://127.0.0.1:{port}/mcp"


def _codex_config_state(path: Path, expected_http_url: str | None) -> tuple[str, str, bool]:
    """Inspect the declared Hub route; plugin selection is independent of route validity."""
    if not path.is_file():
        return "MISSING", "File does not exist", False
    try:
        with path.open("rb") as source:
            data = tomllib.load(source)
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as exc:
        return "INVALID_CONFIG", f"TOML error: {exc}", False
    plugins = data.get("plugins", {})
    plugin = plugins.get("local-ai-hub@local-ai-hub", {}) if isinstance(plugins, dict) else None
    if not isinstance(plugin, dict) or type(plugin.get("enabled", False)) is not bool:
        return "INVALID_CONFIG", "Invalid Hub plugin configuration", False
    plugin_enabled = plugin.get("enabled") is True
    plugin_detail = "Plugin enabled in config: plugins.local-ai-hub@local-ai-hub (skills/hooks)"
    plugin_servers = plugin.get("mcp_servers", {})
    scoped = plugin_servers.get("local-ai", {}) if isinstance(plugin_servers, dict) else None
    if not isinstance(scoped, dict) or type(scoped.get("enabled", True)) is not bool:
        return "INVALID_CONFIG", "Invalid plugin-scoped local-ai MCP configuration", plugin_enabled
    bundled_active = plugin_enabled and scoped.get("enabled") is not False
    servers = data.get("mcp_servers", {})
    direct = servers.get("local-ai") if isinstance(servers, dict) else None
    if not isinstance(servers, dict) or ("local-ai" in servers and (
            not isinstance(direct, dict) or type(direct.get("enabled", True)) is not bool)):
        return "INVALID_CONFIG", "Invalid standalone mcp_servers.local-ai configuration", plugin_enabled
    direct_active = isinstance(direct, dict) and direct.get("enabled") is not False
    if bundled_active and direct_active:
        return ("DUPLICATE_HUB_MCP_ROUTE", "Enabled Hub plugin MCP and standalone mcp_servers.local-ai; "
                "disable the plugin-scoped MCP route before selecting the standalone route", plugin_enabled)
    if plugin_enabled and not bundled_active:
        plugin_detail += "; plugin-scoped local-ai MCP disabled"
    if direct_active:
        if expected_http_url is not None:
            if direct.get("url") != expected_http_url or {"command", "args", "env", "cwd"}.intersection(direct):
                return ("INVALID_CONFIG", f"Standalone mcp_servers.local-ai must use HTTP {expected_http_url} "
                        "without stdio options", plugin_enabled)
            route_detail = f"Hub MCP route configured: mcp_servers.local-ai HTTP {expected_http_url}"
        else:
            command = direct.get("command")
            if "url" in direct or not isinstance(command, str) or not command.strip():
                return "INVALID_CONFIG", "Standalone mcp_servers.local-ai must use stdio when Hub HTTP is disabled", plugin_enabled
            route_detail = "Hub MCP route configured: mcp_servers.local-ai stdio"
        if plugin_enabled:
            route_detail = f"{route_detail}; {plugin_detail}"
        return "HUB_ROUTE_CONFIGURED", route_detail, plugin_enabled
    if bundled_active:
        if expected_http_url is not None:
            return ("LEGACY_PLUGIN_MCP_ROUTE", f"{plugin_detail}; no standalone HTTP {expected_http_url} route. "
                    "The enabled plugin's bundled MCP remains selected", plugin_enabled)
        return "PLUGIN_ENABLED_CONFIGURED", f"{plugin_detail}; bundled MCP selected (Hub HTTP disabled)", plugin_enabled
    detail = "Valid TOML; no enabled local-ai MCP route"
    if plugin_enabled:
        detail = f"{detail}; {plugin_detail}"
    return "CONFIG_PRESENT_NO_HUB_ROUTE", detail, plugin_enabled


def check_codex_config(path: Path, *, expected_http_url: str | None = DEFAULT_CODEX_HTTP_URL) -> tuple[str, str]:
    status, detail, _plugin_enabled = _codex_config_state(path, expected_http_url)
    return status, detail


def check_codex_mcp_config(path: Path) -> tuple[str, str]:
    return check_codex_config(path)


def verified_plugin_generation(plugin_dir: Path) -> tuple[dict[str, Any] | None, str]:
    """Verify the generated contract against its real files, without mutating a cache."""
    marker_path = plugin_dir / "capability-generation.json"
    try:
        if marker_path.is_symlink() or marker_path.stat().st_size > 1024 * 1024:
            return None, "capability marker is not a bounded regular file"
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
        required = {"schema_version", "capability_generation", "generator_contract", "files", "content_id"}
        if (not isinstance(marker, dict) or set(marker) != required
                or type(marker.get("schema_version")) is not int or marker["schema_version"] != 1
                or type(marker.get("generator_contract")) is not int or marker["generator_contract"] != 2
                or type(marker.get("capability_generation")) is not str or not marker["capability_generation"]):
            return None, "capability marker schema or generation is unavailable"
        files = marker.get("files")
        if not isinstance(files, dict) or not 1 <= len(files) <= 1024:
            return None, "capability marker does not list a bounded generated payload"
        basis = {key: value for key, value in marker.items() if key != "content_id"}
        digest = hashlib.sha256(json.dumps(basis, sort_keys=True, ensure_ascii=False,
                                          separators=(",", ":")).encode("utf-8")).hexdigest()
        if marker.get("content_id") != digest:
            return None, "capability marker content identity is inconsistent"
        total_bytes = 0
        for name, expected in files.items():
            if (type(name) is not str or not name or "\\" in name or "\0" in name
                    or name.startswith("/") or ":" in name or ".." in name.split("/")
                    or type(expected) is not str or re.fullmatch(r"[0-9a-f]{64}", expected) is None):
                return None, "capability marker contains an unsafe path or digest"
            target = plugin_dir / name
            for component in (target, *target.parents):
                if component == plugin_dir.parent:
                    break
                metadata = component.lstat()
                if component.is_symlink() or getattr(metadata, "st_file_attributes", 0) & 0x400:
                    return None, "generated payload traverses a symbolic link or reparse point"
            if not target.is_file() or target.stat().st_size > 8 * 1024 * 1024:
                return None, f"generated payload is absent or oversized: {name}"
            total_bytes += target.stat().st_size
            if total_bytes > 64 * 1024 * 1024:
                return None, "generated plugin payload exceeds its verification bound"
            if hashlib.sha256(target.read_bytes()).hexdigest() != expected:
                return None, f"generated payload differs from the marker: {name}"
        return marker, "generated payload bytes verified"
    except (OSError, UnicodeError, ValueError, RecursionError):
        return None, "capability marker or generated payload is missing or invalid"


def check_plugin_generation(plugin_dir: Path, source_plugin: Path) -> tuple[str, str]:
    """Compare installed instructions with one complete locally generated source."""
    expected, error = verified_plugin_generation(source_plugin)
    if expected is None:
        return "PLUGIN_GENERATION_UNVERIFIED", f"Source {error}; regenerate installed provider instructions"
    actual, error = verified_plugin_generation(plugin_dir)
    if actual is None:
        return "STALE_PLUGIN_CACHE", f"Cached {error}; refresh the selected plugin"
    if (actual["capability_generation"] != expected["capability_generation"]
            or actual["content_id"] != expected["content_id"]):
        return "STALE_PLUGIN_CACHE", "Cached capability generation differs from the effective installation"
    return ("PLUGIN_CACHE_CURRENT", f"Generated payload {actual['capability_generation']} verified on disk; "
            "running provider activation remains pending reconnect/restart unless separately observed")


def check_codex_plugin_cache(codex_home: Path, expected_version: str, *,
                             source_plugin: Path | None = None) -> tuple[str, str]:
    """Detect an installed Codex plugin snapshot older than the source bundle."""
    cache_root = codex_home / "plugins" / "cache"
    versions: set[str] = set()
    candidates: list[Path] = []
    for manifest_path in cache_root.glob("local-ai-hub/local-ai-hub/*/plugin.json"):
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if isinstance(manifest, dict) and manifest.get("name") == "local-ai-hub":
            version = manifest.get("version")
            if isinstance(version, str) and version.strip():
                versions.add(version.strip())
                if version.strip() == expected_version:
                    candidates.append(manifest_path.parent)
    if not versions:
        return "PLUGIN_CACHE_NOT_OBSERVED", "No installed Local AI Hub Codex plugin cache found"
    # A cached source-version copy does not establish that the running host
    # selected it. Preserve newer or uncomparable candidates before claiming
    # that the exact source-version payload is current.
    relations = {
        version: 0 if version == expected_version else release_version_relation(version, expected_version)
        for version in versions
    }
    if any(relation is None for relation in relations.values()):
        rendered = ", ".join(sorted(versions))
        return "STALE_PLUGIN_CACHE", f"Codex plugin cache version(s) {rendered} cannot be compared safely with source {expected_version}"
    newer = sorted(version for version, relation in relations.items() if relation is not None and relation > 0)
    if newer:
        return "PLUGIN_CACHE_NEWER_PRESERVED", f"Codex plugin cache has newer release(s) {', '.join(newer)} than source {expected_version}; preserved, capability generation unverified"
    if expected_version in versions:
        source_plugin = source_plugin or Path(__file__).resolve().parents[1] / "plugins" / "codex" / "local-ai-hub"
        if len(candidates) != 1:
            return "PLUGIN_GENERATION_UNVERIFIED", "Codex source-version cache is ambiguous"
        return check_plugin_generation(candidates[0], source_plugin)
    rendered = ", ".join(sorted(versions))
    return (
        "STALE_PLUGIN_CACHE",
        f"Codex plugin cache version(s) {rendered} differ from source {expected_version}; reload the Local AI Hub plugin",
    )


def check_claude_plugin_cache(claude_home: Path, expected_version: str, *,
                              source_plugin: Path | None = None) -> tuple[str, str]:
    """Check the enabled Claude plugin's recorded install and cached manifest versions."""
    installed_path = claude_home / "plugins" / "installed_plugins.json"
    try:
        installed = json.loads(installed_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return "PLUGIN_CACHE_NOT_OBSERVED", "Claude plugin installation registry is missing"
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return "INVALID_CONFIG", f"Claude plugin installation registry is invalid: {type(exc).__name__}"
    plugins = installed.get("plugins") if isinstance(installed, dict) else None
    records = plugins.get("local-ai-hub@local-ai-hub") if isinstance(plugins, dict) else None
    if not isinstance(records, list):
        return "PLUGIN_CACHE_NOT_OBSERVED", "No installed Claude Local AI Hub plugin record found"
    user_records = [
        item for item in records
        if isinstance(item, dict) and str(item.get("scope") or "").casefold() == "user"
    ]
    if len(user_records) != 1:
        return "PLUGIN_CACHE_NOT_OBSERVED", "Claude user-scope Hub plugin install is missing or ambiguous"
    record = user_records[0]
    installed_version = record.get("version")
    install_path = record.get("installPath")
    if not isinstance(installed_version, str) or not installed_version.strip() or not isinstance(install_path, str) or not install_path.strip():
        return "INVALID_CONFIG", "Claude Hub plugin install record lacks its version or install path"
    manifest_path = Path(install_path).expanduser() / ".claude-plugin" / "plugin.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return "INVALID_CONFIG", f"Claude Hub plugin cache manifest is invalid: {type(exc).__name__}"
    cached_version = manifest.get("version") if isinstance(manifest, dict) else None
    manifest_name = manifest.get("name") if isinstance(manifest, dict) else None
    if manifest_name != "local-ai-hub" or cached_version != installed_version:
        return "INVALID_CONFIG", "Claude Hub plugin registry and cached manifest disagree"
    relation = release_version_relation(installed_version.strip(), expected_version)
    if relation is None or relation < 0:
        return (
            "STALE_PLUGIN_CACHE",
            f"Enabled Claude plugin cache version {installed_version.strip()} is older than Hub source {expected_version}; update the plugin and restart Claude Code",
        )
    if relation > 0:
        return "PLUGIN_CACHE_NEWER_PRESERVED", f"Enabled Claude plugin cache version {installed_version.strip()} is newer than Hub source {expected_version}; preserved, capability generation unverified"
    source_plugin = source_plugin or Path(__file__).resolve().parents[1] / "plugins" / "claude" / "local-ai-hub"
    return check_plugin_generation(manifest_path.parent.parent, source_plugin)


def check_codex_active_mcp_processes(
    codex_home: Path,
    expected_version: str,
    *,
    process_commands: list[str] | None = None,
    expected_http: bool = False,
) -> tuple[str, str]:
    """Compare observed Codex Hub stdio launcher processes with the configured transport."""
    if process_commands is None:
        if os.name != "nt":
            return "RUNTIME_PROCESS_UNKNOWN", "Live Codex MCP process inspection is supported on Windows only"
        powershell = shutil.which("powershell")
        if not powershell:
            return "RUNTIME_PROCESS_UNKNOWN", "PowerShell is unavailable; live Codex MCP version was not inspected"
        env = os.environ.copy()
        env["LOCAL_AI_CODEX_HOME"] = str(codex_home.expanduser().resolve())
        script = r"""
$prefix = [regex]::Escape($env:LOCAL_AI_CODEX_HOME + '\plugins\cache\local-ai-hub\local-ai-hub\')
$pattern = $prefix + '([^\\/]+)[\\/]+scripts[\\/]+run_hub\.py"?\s+"?mcp_server"?(?:\s|$)'
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and $_.CommandLine -match $pattern } | ForEach-Object {
  $match = [regex]::Match($_.CommandLine, $pattern, [System.Text.RegularExpressions.RegexOptions]::IgnoreCase)
  if ($match.Success) { $match.Groups[1].Value }
}
"""
        try:
            result = subprocess.run(
                [powershell, "-NoProfile", "-Command", script],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=10, env=env, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return "RUNTIME_PROCESS_UNKNOWN", f"Live Codex MCP process inspection failed: {type(exc).__name__}"
        if result.returncode != 0:
            return "RUNTIME_PROCESS_UNKNOWN", "Live Codex MCP process inspection failed"
        process_commands = result.stdout.splitlines()

    if all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]*", value.strip()) for value in process_commands):
        observed = [
            version for value in process_commands
            if (version := value.strip())
        ]
    else:
        parts = [part for part in re.split(r"[\\/]+", str(codex_home.expanduser().resolve())) if part]
        home_pattern = r"[\\/]+".join(re.escape(part) for part in parts)
        pattern = re.compile(
            home_pattern
            + r"[\\/]+plugins[\\/]+cache[\\/]+local-ai-hub[\\/]+local-ai-hub[\\/]+"
            + r'([^\\/]+)[\\/]+scripts[\\/]+run_hub\.py"?\s+"?mcp_server"?(?:\s|$)',
            re.IGNORECASE,
        )
        observed = [
            match.group(1).strip()
            for command in process_commands
            for match in [pattern.search(command)]
            if match and match.group(1).strip()
        ]
    versions = sorted(set(observed))
    if not versions:
        return "RUNTIME_NOT_OBSERVED", "No running Codex Local AI Hub MCP subprocess was observed"
    if expected_http:
        return (
            "STALE_ACTIVE_MCP_PROCESS",
            f"{len(observed)} legacy Codex Hub stdio launcher processes observed "
            f"(cache version(s) {', '.join(versions)}); Hub configuration requests shared HTTP. "
            "These are processes, not active requests. Let affected sessions finish, "
            "check plugin cache freshness separately, then reconnect Codex; do not terminate active clients.",
        )
    relations = {version: release_version_relation(version, expected_version) for version in versions}
    if any(relation is None or relation < 0 for relation in relations.values()):
        return (
            "STALE_ACTIVE_MCP_PROCESS",
            f"Running Codex MCP cache version(s) {', '.join(versions)} differ from source {expected_version}; restart Codex to reload",
        )
    newer = sorted(version for version, relation in relations.items() if relation is not None and relation > 0)
    if newer:
        return "ACTIVE_MCP_GENERATION_UNVERIFIED", f"Running Codex MCP process uses newer release(s) {', '.join(newer)}; loaded capability generation is unverified"
    return "ACTIVE_MCP_GENERATION_UNVERIFIED", f"Running Codex MCP process uses source cache version {expected_version}; loaded instructions need a separately observed refresh or restart"

def check_claude_settings(path: Path) -> tuple[str, str]:
    if not path.is_file():
        return "MISSING", "File does not exist"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return "INVALID_CONFIG", f"JSON error: {exc}"
    if not isinstance(data, dict):
        return "INVALID_CONFIG", "JSON is not an object"
    enabled = data.get("enabledPlugins")
    if isinstance(enabled, dict) and enabled.get("local-ai-hub@local-ai-hub") is True:
        return "PLUGIN_ENABLED_CONFIGURED", "Hub plugin enabled in config: enabledPlugins.local-ai-hub@local-ai-hub"
    return "CONFIG_PRESENT_NO_HUB_ROUTE", "Valid Claude settings; Hub plugin is not enabled"

def source_hub_version() -> str | None:
    """Read the release version used to generate provider plugin bundles."""
    project_file = Path(__file__).resolve().parents[1] / "pyproject.toml"
    try:
        project = tomllib.loads(project_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, tomllib.TOMLDecodeError):
        return None
    project_data = project.get("project")
    version = project_data.get("version") if isinstance(project_data, dict) else None
    return version.strip() if isinstance(version, str) and version.strip() else None


def check_plugin_manifest(manifest_path: Path, expected_name: str) -> tuple[str, str]:
    if not manifest_path.is_file():
        return "MISSING", "Native Hub plugin manifest is not installed"
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return "INVALID_CONFIG", f"Plugin manifest JSON error: {exc}"
    if not isinstance(data, dict) or data.get("name") != expected_name:
        return "INVALID_CONFIG", f"Plugin manifest does not identify {expected_name}"
    expected_version = source_hub_version()
    if expected_version is None:
        return "SOURCE_VERSION_UNAVAILABLE", "Cannot verify plugin version without the Hub source version"
    installed_version = data.get("version")
    if not isinstance(installed_version, str) or not installed_version.strip():
        return "INVALID_CONFIG", "Plugin manifest does not declare a version"
    relation = release_version_relation(installed_version.strip(), expected_version)
    if relation is None or relation < 0:
        return (
            "STALE_PLUGIN_VERSION",
            f"Installed plugin version {installed_version.strip()} differs from Hub source {expected_version}; refresh the provider bundle",
        )
    if relation > 0:
        return "PLUGIN_MANIFEST_PRESENT", f"Installed plugin version {installed_version.strip()} is newer than Hub source {expected_version}"
    return "PLUGIN_MANIFEST_PRESENT", f"Native Hub plugin manifest present: {manifest_path}"

def check_antigravity_plugin(plugin_dir: Path) -> tuple[str, str]:
    return check_plugin_manifest(plugin_dir / "plugin.json", "local-ai-hub")


def check_antigravity_plugin_bundle(gemini_dir: Path) -> tuple[str, str]:
    """Verify the generated MCP, hook, and skill files behind an installed manifest."""
    plugin_dir = gemini_dir / "config" / "plugins" / "local-ai-hub"
    status, detail = check_antigravity_plugin(plugin_dir)
    if status != "PLUGIN_MANIFEST_PRESENT":
        return status, detail
    mcp_status, mcp_detail = check_mcp_json_file(plugin_dir / "mcp_config.json")
    if mcp_status != "HUB_ROUTE_CONFIGURED":
        return "INVALID_CONFIG", f"Plugin manifest present but its MCP route is invalid: {mcp_detail}"
    try:
        hooks = json.loads((plugin_dir / "hooks.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return "INVALID_CONFIG", f"Plugin manifest present but hooks are invalid: {exc}"
    hook_group = hooks.get("local-ai-hub") if isinstance(hooks, dict) else None
    required_events = {"SessionStart"}
    if (
        not isinstance(hook_group, dict)
        or not required_events.issubset(hook_group)
        or any(not isinstance(hook_group[event], list) or not hook_group[event] for event in required_events)
    ):
        return "INVALID_CONFIG", "Plugin manifest present but required Hub hook events are missing"
    runner = plugin_dir / "scripts" / "run_hub.py"
    if not runner.is_file():
        return "INVALID_CONFIG", f"Plugin bundle runner is missing: {runner}"
    marker, marker_detail = verified_plugin_generation(plugin_dir)
    if marker is None:
        return "INVALID_CONFIG", f"Plugin capability payload is unverified: {marker_detail}"
    required_files = {"mcp_config.json", "hooks.json", "scripts/run_hub.py"}
    skill = "skills/local-ai-orchestrator/SKILL.md"
    if skill in marker["files"]:
        skill_status = "bundled orchestrator skill verified"
    elif required_files.issubset(marker["files"]):
        if any((root / skill).is_file() for root in (gemini_dir, gemini_dir / "config")):
            skill_status = "separate profile skill present"
        else:
            skill_status = "optional profile skill absent"
    else:
        return "INVALID_CONFIG", "Plugin capability payload does not cover the installed bundle"
    return "PLUGIN_MANIFEST_PRESENT", f"Native plugin bundle present: MCP route, session guidance, runner, {skill_status}"


def discover_multigravity_profile_homes(user_home: Path) -> list[tuple[str, Path]]:
    """Find isolated MultiGravity profile homes for config-only verification."""
    configured = os.environ.get("MULTIGRAVITY_PROFILES") or os.environ.get("MULTIGRAVITY_HOME")
    profiles_dir: Path | None = None
    if configured:
        candidate = Path(configured).expanduser()
        profiles_dir = candidate if candidate.name.casefold() == "profiles" else candidate / "profiles"
    else:
        for parent in (user_home, *user_home.parents):
            candidate = parent / "Desktop" / "Multigravity" / "profiles"
            if candidate.is_dir():
                profiles_dir = candidate
                break
    if profiles_dir is None or not profiles_dir.is_dir():
        return []
    found: list[tuple[str, Path]] = []
    for profile in sorted((item for item in profiles_dir.iterdir() if item.is_dir()), key=lambda item: item.name.casefold()):
        home = profile / "home" if (profile / "home").is_dir() else profile
        if home.is_dir():
            found.append((profile.name, home / ".gemini"))
    return found


def check_gemini_cli_extension(extension_dir: Path) -> tuple[str, str]:
    """Report an installed Gemini CLI extension manifest without asserting it is enabled."""
    manifest_path = extension_dir / "gemini-extension.json"
    if not manifest_path.is_file():
        return "MISSING", "Gemini CLI Hub extension manifest is not installed"
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return "INVALID_CONFIG", f"Gemini CLI extension manifest JSON error: {exc}"
    if not isinstance(data, dict) or data.get("name") != "local-ai-hub":
        return "INVALID_CONFIG", "Gemini CLI extension manifest does not identify local-ai-hub"
    hooks_path = extension_dir / "hooks" / "hooks.json"
    if hooks_path.is_file():
        try:
            hooks_data = json.loads(hooks_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            return "INVALID_CONFIG", f"Gemini CLI extension hooks JSON error: {exc}"
        if not isinstance(hooks_data, dict) or not isinstance(hooks_data.get("hooks"), dict):
            return "INVALID_CONFIG", f'Gemini CLI extension hooks missing "hooks" object: {hooks_path}'
    marker_path = extension_dir / "capability-generation.json"
    if marker_path.exists() or marker_path.is_symlink():
        marker, detail = verified_plugin_generation(extension_dir)
        if marker is None:
            return "INVALID_CONFIG", f"Gemini CLI extension capability payload is unverified: {detail}"
    return "EXTENSION_MANIFEST_PRESENT", f"Gemini CLI Hub extension manifest present: {manifest_path}"


def check_gemini_cli_mcp_route(settings_path: Path, extension_dir: Path) -> tuple[str, str]:
    """Accept either a settings MCP route or the Hub route declared by its extension."""
    status, detail = check_mcp_json_file(settings_path)
    if status != "CONFIG_PRESENT_NO_HUB_ROUTE":
        return status, detail
    manifest_path = extension_dir / "gemini-extension.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return status, detail
    servers = manifest.get("mcpServers") if isinstance(manifest, dict) else None
    route = servers.get("local-ai") if isinstance(servers, dict) else None
    if isinstance(route, dict) and route.get("command"):
        return (
            "EXTENSION_ROUTE_CONFIGURED",
            "Standalone mcpServers.local-ai route is not required; Gemini extension declares the Hub MCP server",
        )
    return status, detail

def _opencode_setup():
    """Use setup's profile and route detection without starting the client."""
    repo_root = Path(__file__).resolve().parents[1]
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    from tools import setup
    return setup


def opencode_config_dirs() -> list[Path]:
    return _opencode_setup().opencode_config_dirs()


def check_opencode_config(config_dir: Path) -> tuple[str, str]:
    files = [path for path in (config_dir / "opencode.json", config_dir / "opencode.jsonc") if path.is_file()]
    if not files:
        return "CONFIGURED_WHEN_OPENCODE_INSTALLED", f"No user config found in {config_dir}"
    setup = _opencode_setup()
    direct = []
    plugins = []
    try:
        for path in files:
            data = setup._load_opencode_config(path)
            mcp = data.get("mcp", {})
            servers = mcp.get("servers", {}) if isinstance(mcp, dict) else {}
            if not isinstance(servers, dict):
                return "INVALID_CONFIG", f"Invalid MCP servers in {path.name}"
            for name in ("local-ai", "local-ai-hub"):
                if name not in servers:
                    continue
                route = servers[name]
                if not isinstance(route, dict) or type(route.get("enabled", True)) is not bool:
                    return "INVALID_CONFIG", f"Invalid Hub MCP entry in {path.name}"
                if route.get("enabled", True):
                    direct.append((path.name, name, route))
            for key in ("plugin", "plugins"):
                entries = data.get(key, [])
                for entry in entries if isinstance(entries, list) else [entries]:
                    package = entry.get("package") if isinstance(entry, dict) else entry
                    if not isinstance(package, str):
                        continue
                    # A goal plugin can live under .local-ai-hub without providing MCP.
                    leaf = package.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].casefold()
                    if leaf not in {"local-ai-hub", "local-ai-hub-opencode-mcp"}:
                        continue
                    options = entry.get("options", {}) if isinstance(entry, dict) else {}
                    server = options.get("server", {}) if isinstance(options, dict) else None
                    if not isinstance(server, dict) or type(server.get("nativeMcp", False)) is not bool:
                        return "INVALID_CONFIG", f"Invalid Hub plugin options in {path.name}"
                    plugins.append((path.name, server))
    except (OSError, UnicodeError, ValueError, RuntimeError) as exc:
        return "INVALID_CONFIG", f"Cannot inspect {path.name} ({type(exc).__name__})"
    if len(direct) > 1 or len(plugins) > 1:
        return "INVALID_CONFIG", "Multiple OpenCode Hub registrations require review"
    if plugins and plugins[0][1].get("nativeMcp"):
        # The bundled plugin delegates transport to the native MCP entry.
        if not direct or direct[0][1] != "local-ai-hub":
            return "INVALID_CONFIG", "Hub plugin requires an enabled native local-ai-hub MCP entry"
        filename, _, route = direct[0]
        server = plugins[0][1]
        if (route.get("type") != "local" or not route.get("command")
                or any(route.get(key) != server.get(key) for key in ("command", "cwd", "environment"))):
            return "INVALID_CONFIG", "Hub plugin and native MCP settings differ"
        return "HUB_ROUTE_CONFIGURED", f"Hub MCP route configured: native MCP in {filename} with Hub plugin"
    if direct and plugins:
        return "INVALID_CONFIG", "Standalone Hub MCP and plugin-managed MCP both configured"
    if direct:
        return "HUB_ROUTE_CONFIGURED", f"Hub MCP route configured: standalone MCP in {direct[0][0]}"
    if plugins:
        return "HUB_ROUTE_CONFIGURED", f"Hub MCP route configured: plugin in {plugins[0][0]}"
    return "CONFIG_PRESENT_NO_HUB_ROUTE", ", ".join(path.name for path in files)


def probe_mcp_stdio(repo_root: Path, *, timeout_seconds: float = 15.0) -> tuple[bool, str]:
    """Verify the bundled MCP server against the selected configuration and client adapter."""
    root = repo_root.resolve()
    env = os.environ.copy()
    source_path = str(root / "src")
    existing_pythonpath = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = os.pathsep.join(
        part for part in (source_path, existing_pythonpath) if part
    )
    try:
        import anyio
        from mcp import ClientSession, types
        from mcp.client.stdio import StdioServerParameters, stdio_client

        verifier_source = str(Path(__file__).resolve().parents[1] / "src")
        if verifier_source not in sys.path:
            sys.path.insert(0, verifier_source)
        from local_ai_hub.client_adapters.registry import ClientRegistry
        from local_ai_hub.config import load_mcp_config
        from local_ai_hub.features import FeatureSet

        async def exchange(parameters: StdioServerParameters) -> set[str]:
            # Closing stdin with communicate(input=...) races the asynchronous
            # tools/list response. The SDK observes initialize before sending
            # initialized and keeps the transport open until the catalog arrives.
            # End the exchange deadline before the SDK's bounded process cleanup.
            with tempfile.TemporaryFile(mode="w+b") as stderr:
                async with stdio_client(parameters, errlog=stderr) as (read, write):
                    async with ClientSession(
                        read, write, client_info=types.Implementation(
                            name="local-ai-hub-handshake-check", version="1",
                        ),
                    ) as session:
                        with anyio.fail_after(timeout_seconds):
                            await session.initialize()
                            listing = await session.list_tools()
                            return {tool.name for tool in listing.tools}

        with tempfile.TemporaryDirectory(prefix="local-ai-hub-handshake-") as temporary:
            explicit_config = env.get("LOCAL_AI_CONFIG")
            config = root / Path(explicit_config).expanduser() if explicit_config else root / "config.toml"
            if not explicit_config and not config.is_file():
                scratch = Path(temporary)
                config = scratch / "config.toml"
                config.write_text(
                    "[local_ai_hub]\nconfig_schema_version = 1\n"
                    "[server]\nstate_dir = " + json.dumps((scratch / "state").as_posix()) + "\n",
                    encoding="utf-8",
                )
            env["LOCAL_AI_CONFIG"] = str(config)
            features = FeatureSet.from_config(load_mcp_config(config))
            adapter = ClientRegistry.get(agent_header=env.get("LOCAL_AI_AGENT"))
            expected = set(adapter.filter_tools(features.enabled_tools))
            names = anyio.run(exchange, StdioServerParameters(
                command=sys.executable, args=["-m", "local_ai_hub.mcp_server"],
                cwd=str(root), env=env,
            ))
    except Exception as exc:
        return False, f"MCP stdio handshake could not complete ({type(exc).__name__})"
    missing = sorted(expected - names)
    if missing:
        return False, f"MCP handshake omitted required tools: {', '.join(missing)}"
    unexpected = sorted(names - expected)
    if unexpected:
        return False, f"MCP handshake advertised disabled tools: {', '.join(unexpected)}"
    return True, f"MCP stdio handshake OK ({len(names)} tools: {', '.join(sorted(names))})"

def _http_catalog(port: int) -> set[str]:
    """List the local shared Hub catalog without starting a server or invoking tools."""
    import http.client

    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}

    def exchange(method, payload=None):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            connection.request(method, "/mcp", body=json.dumps(payload) if payload else None, headers=headers)
            response = connection.getresponse()
            if response.status == 200 and payload and payload.get("method") == "initialize":
                session = response.getheader("Mcp-Session-Id")
                if not session or not re.fullmatch(r"[!-~]{1,256}", session):
                    raise ValueError("Missing MCP session")
                headers["Mcp-Session-Id"] = session
            if response.status not in ((200, 204) if method == "DELETE" else (200, 202, 204)):
                raise ValueError("Unexpected MCP HTTP status")
            if not payload or "id" not in payload:
                return None
            raw = response.read(2_097_153)
            if len(raw) > 2_097_152 or response.status != 200:
                raise ValueError("Invalid MCP response")
            data = json.loads(raw)
            if (data.get("jsonrpc") != "2.0" or type(data.get("id")) is not int
                    or data["id"] != payload["id"] or "error" in data or type(data.get("result")) is not dict):
                raise ValueError("Invalid MCP envelope")
            return data["result"]
        finally:
            connection.close()

    try:
        version = "2025-03-26"
        result = exchange("POST", {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": version, "capabilities": {},
            "clientInfo": {"name": "local-ai-hub-handshake-check", "version": "1"},
        }})
        if (result["serverInfo"]["name"] != "Local AI Hub (compact)"
                or result["protocolVersion"] != version):
            raise ValueError("Unexpected MCP identity")
        headers["MCP-Protocol-Version"] = version
        exchange("POST", {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        listing = exchange("POST", {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tools = listing["tools"]
        if type(tools) is not list or listing.get("nextCursor") is not None:
            raise ValueError("Incomplete MCP catalog")
        names = {tool["name"] for tool in tools}
        if len(names) != len(tools) or any(type(name) is not str or not name for name in names):
            raise ValueError("Invalid MCP tool names")
        return names
    finally:
        if "Mcp-Session-Id" in headers:
            exchange("DELETE")


def probe_mcp_http() -> tuple[bool, str]:
    """Compare the shared listener with the generic HTTP adapter's effective tool set."""
    try:
        url = _configured_codex_http_url()
        if not url:
            return False, "Shared MCP HTTP is disabled"
        from urllib.parse import urlsplit
        from local_ai_hub.client_adapters.registry import ClientRegistry
        from local_ai_hub.config import load_mcp_config
        from local_ai_hub.features import FeatureSet

        root = Path(__file__).resolve().parents[1]
        explicit = os.environ.get("LOCAL_AI_CONFIG")
        config = root / Path(explicit).expanduser() if explicit else root / "config.toml"
        if not explicit and not config.is_file():
            config = Path.home() / ".local-ai-hub" / "config.toml"
        features = FeatureSet.from_config(load_mcp_config(config))
        expected = set(ClientRegistry.get(client_id="generic_mcp").filter_tools(features.enabled_tools))
        names = _http_catalog(urlsplit(url).port)
    except Exception as exc:
        return False, f"MCP HTTP handshake or session cleanup failed ({type(exc).__name__})"
    if names != expected:
        missing = ", ".join(sorted(expected - names)) or "none"
        return False, f"MCP HTTP catalog mismatch (missing {missing}, unexpected count {len(names - expected)})"
    return True, f"MCP HTTP handshake and session cleanup OK ({len(names)} tools)"


def probe_hub_readiness() -> tuple[bool, str]:
    """Check only the selected local listener without auto-start or redirects."""
    import http.client

    root = Path(__file__).resolve().parents[1]
    explicit = os.environ.get("LOCAL_AI_CONFIG")
    config = root / Path(explicit).expanduser() if explicit else root / "config.toml"
    port = 11435
    source = str(root / "src")
    if source not in sys.path:
        sys.path.insert(0, source)
    if explicit or config.is_file():
        from local_ai_hub.config import load_config
        cfg = load_config(config, probe_hardware=False, include_capability_evidence=False)
        port = int(cfg["server"]["port"])
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        connection.request("GET", "/ready")
        response = connection.getresponse()
        if response.status != 200:
            return False, f"Hub readiness at 127.0.0.1:{port} returned HTTP {response.status}"
        raw = response.read(65537)
        if len(raw) > 65536:
            return False, "Hub readiness response exceeds 64 KiB"
        data = json.loads(raw)
        label = f"Hub readiness at 127.0.0.1:{port}"
        if not isinstance(data, dict) or data.get("ready") is not True:
            return False, f"{label} (ready=False)"
        from local_ai_hub.install_identity import INSTALL_MANIFEST_NAME, read_install_identity
        from local_ai_hub.runtime_source_identity import package_source_fingerprint

        try:
            (root / INSTALL_MANIFEST_NAME).lstat()
        except FileNotFoundError:
            if "success" in data and data["success"] is not True:
                return False, f"{label} (success not confirmed)"
            return True, f"{label} (ready=True, listener only; installation not verified)"
        identity = read_install_identity(root)
        version = source_hub_version()
        if data.get("success") is not True:
            return False, f"{label} (success not confirmed)"
        if not version or data.get("version") != version:
            return False, f"{label} (version_mismatch)"
        if data.get("install_id") != identity.install_id:
            return False, f"{label} (installation_mismatch)"
        expected = package_source_fingerprint(identity.install_root / "src" / "local_ai_hub")
        if data.get("runtime_source_sha256") != expected:
            actual = data.get("runtime_source_sha256")
            if actual is None:
                observed = "missing"
            elif isinstance(actual, str) and re.fullmatch(r"[0-9a-f]{64}", actual) is not None:
                observed = actual
            else:
                observed = "invalid"
            return False, f"{label} (runtime_source_mismatch, expected={expected}, observed={observed})"
        return True, f"{label} (ready=True, installation and runtime source verified)"
    finally:
        connection.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect provider configuration and optionally probe Hub/MCP readiness.")
    parser.add_argument(
        "--probe-hub",
        action="store_true",
        help="Check local Hub readiness on the configured loopback port (default 11435).",
    )
    parser.add_argument(
        "--probe-mcp",
        action="store_true",
        help="Launch bundled MCP stdio and verify the tool catalog for the effective configuration.",
    )
    parser.add_argument("--probe-mcp-http", action="store_true",
                        help="Verify the configured shared loopback MCP catalog without launching stdio.")
    args = parser.parse_args(sys.argv[1:])

    print("=" * 60)
    print("Agent Configuration Check (configuration is not a live handshake)")
    print("=" * 60)

    user_home = Path.home()
    results: list[dict[str, Any]] = []

    # 1. Antigravity / Gemini CLI
    g_dir = user_home / ".gemini"
    antigravity_mcp = g_dir / "config" / "mcp_config.json"
    status_mcp, msg_mcp = check_mcp_json_file(antigravity_mcp)
    plugin_status, plugin_detail = check_antigravity_plugin_bundle(g_dir)
    if plugin_status == "PLUGIN_MANIFEST_PRESENT":
        status_mcp, msg_mcp = plugin_status, plugin_detail
    elif plugin_status in {"INVALID_CONFIG", "STALE_PLUGIN_VERSION", "SOURCE_VERSION_UNAVAILABLE"}:
        status_mcp, msg_mcp = plugin_status, plugin_detail
    results.append({"agent": "Antigravity", "status": status_mcp, "detail": msg_mcp})
    for profile_name, profile_gemini_dir in discover_multigravity_profile_homes(user_home):
        profile_status, profile_detail = check_antigravity_plugin_bundle(profile_gemini_dir)
        if profile_status == "MISSING":
            profile_status, profile_detail = check_mcp_json_file(
                profile_gemini_dir / "config" / "mcp_config.json"
            )
        results.append({
            "agent": f"Antigravity (MultiGravity: {profile_name})",
            "status": profile_status,
            "detail": profile_detail,
        })
    gemini_settings = g_dir / "settings.json"
    gemini_extension_dir = g_dir / "extensions" / "local-ai-hub"
    gemini_status, gemini_detail = check_gemini_cli_mcp_route(
        gemini_settings, gemini_extension_dir
    )
    results.append({"agent": "Gemini CLI (settings.json)", "status": gemini_status, "detail": gemini_detail})
    extension_status, extension_detail = check_gemini_cli_extension(gemini_extension_dir)
    results.append({"agent": "Gemini CLI extension", "status": extension_status, "detail": extension_detail})

    # 2. Codex
    codex_home = Path(os.environ.get("CODEX_HOME", user_home / ".codex"))
    codex_cfg = codex_home / "config.toml"
    expected_http_url = DEFAULT_CODEX_HTTP_URL
    config_error = None
    if codex_cfg.is_file():
        try:
            expected_http_url = _configured_codex_http_url()
        except Exception as exc:
            config_error = f"Effective Hub MCP configuration could not be verified ({type(exc).__name__})"
    codex_status, msg_codex, plugin_selected = _codex_config_state(codex_cfg, expected_http_url)
    if config_error is not None:
        if codex_status == "DUPLICATE_HUB_MCP_ROUTE":
            msg_codex = f"{msg_codex}; {config_error}"
        else:
            codex_status, msg_codex = "INVALID_CONFIG", config_error
    results.append({"agent": "Codex (config.toml)", "status": codex_status, "detail": msg_codex})
    if plugin_selected:
        source_manifest = Path(__file__).resolve().parents[1] / "plugins" / "codex" / "local-ai-hub" / "plugin.json"
        try:
            source_data = json.loads(source_manifest.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            source_data = {}
        source_version = source_data.get("version") if isinstance(source_data, dict) else None
        if isinstance(source_version, str) and source_version.strip():
            cache_status, cache_detail = check_codex_plugin_cache(codex_home, source_version.strip())
        else:
            cache_status, cache_detail = "SOURCE_VERSION_UNAVAILABLE", "Codex source plugin version unavailable"
        cache_detail += "; cached files do not establish activation of skills/hooks"
        results.append({"agent": "Codex plugin cache", "status": cache_status, "detail": cache_detail})
        if isinstance(source_version, str) and source_version.strip():
            # Cached plugin instructions and legacy processes are independent facts;
            # neither proves (or prevents) a fresh standalone HTTP session.
            runtime_status, runtime_detail = check_codex_active_mcp_processes(
                codex_home, source_version.strip(), expected_http=config_error is None and expected_http_url is not None,
            )
            results.append({"agent": "Codex MCP runtime", "status": runtime_status, "detail": runtime_detail})

    # 3. Claude Code
    claude_mcp = user_home / ".claude.json"
    claude_status, msg_claude = check_claude_settings(user_home / ".claude" / "settings.json")
    if claude_status == "PLUGIN_ENABLED_CONFIGURED":
        expected_claude_version = source_hub_version()
        if expected_claude_version is None:
            claude_status, msg_claude = "SOURCE_VERSION_UNAVAILABLE", "Cannot verify Claude plugin version without the Hub source version"
        else:
            cache_status, cache_detail = check_claude_plugin_cache(
                user_home / ".claude", expected_claude_version,
            )
            if cache_status != "PLUGIN_CACHE_CURRENT":
                claude_status, msg_claude = cache_status, cache_detail
            else:
                msg_claude = f"{msg_claude}; {cache_detail}"
    if claude_status != "PLUGIN_ENABLED_CONFIGURED":
        if claude_status not in {"STALE_PLUGIN_CACHE", "INVALID_CONFIG", "SOURCE_VERSION_UNAVAILABLE",
                                 "PLUGIN_GENERATION_UNVERIFIED", "PLUGIN_CACHE_NEWER_PRESERVED"}:
            mcp_status, mcp_detail = check_mcp_json_file(claude_mcp)
            if mcp_status in {"HUB_ROUTE_CONFIGURED", "INVALID_CONFIG"}:
                claude_status, msg_claude = mcp_status, mcp_detail
    results.append({"agent": "Claude Code", "status": claude_status, "detail": msg_claude})

    # 4. Cursor
    cursor_mcp = user_home / ".cursor" / "mcp.json"
    cursor_status, msg_cursor = check_mcp_json_file(cursor_mcp)
    cursor_plugin_status, cursor_plugin_detail = check_plugin_manifest(
        user_home / ".cursor" / "plugins" / "local" / "local-ai-hub" / ".cursor-plugin" / "plugin.json",
        "local-ai-hub",
    )
    if cursor_plugin_status == "PLUGIN_MANIFEST_PRESENT":
        cursor_status, msg_cursor = cursor_plugin_status, cursor_plugin_detail
    elif cursor_plugin_status in {"INVALID_CONFIG", "STALE_PLUGIN_VERSION", "SOURCE_VERSION_UNAVAILABLE"}:
        cursor_status, msg_cursor = cursor_plugin_status, cursor_plugin_detail
    results.append({"agent": "Cursor", "status": cursor_status, "detail": msg_cursor})

    # 5. Windsurf
    windsurf_mcp = user_home / ".codeium" / "windsurf" / "mcp_config.json"
    windsurf_status, msg_windsurf = check_mcp_json_file(windsurf_mcp)
    results.append({"agent": "Windsurf (mcp_config.json)", "status": windsurf_status, "detail": msg_windsurf})

    # 6. Devin Local
    devin_dir = (
        Path(os.environ["APPDATA"]) / "devin"
        if sys.platform == "win32" and os.environ.get("APPDATA")
        else user_home / ".config" / "devin"
    )
    devin_status, msg_devin = check_mcp_json_file(devin_dir / "mcp_config.json")
    results.append({"agent": "Devin Local (mcp_config.json)", "status": devin_status, "detail": msg_devin})

    # 7. VS Code / Copilot
    copilot_mcp = user_home / ".copilot" / "mcp-config.json"
    copilot_status, msg_copilot = check_mcp_json_file(copilot_mcp)
    results.append({"agent": "Copilot (mcp-config.json)", "status": copilot_status, "detail": msg_copilot})

    # OpenCode supports canonical JSON/JSONC settings, including OPENCODE_HOME.
    oc_status, oc_detail = check_opencode_config(opencode_config_dirs()[0])
    results.append({"agent": "OpenCode", "status": oc_status, "detail": oc_detail})

    # Print table: file presence and syntax do not prove host trust or a live MCP connection.
    for r in results:
        status_sym = "[x]" if r["status"] in {"OK", "CONFIGURED_WHEN_OPENCODE_INSTALLED", "HUB_ROUTE_CONFIGURED", "PLUGIN_ENABLED_CONFIGURED", "PLUGIN_MANIFEST_PRESENT", "EXTENSION_MANIFEST_PRESENT", "EXTENSION_ROUTE_CONFIGURED", "ACTIVE_MCP_PROCESS_CURRENT", "PLUGIN_CACHE_CURRENT"} else "[-]"
        print(f"{status_sym} {r['agent']:<32} | {r['status']:<32} | {r['detail']}")

    print("-" * 60)
    hub_failed = False
    if args.probe_hub:
        try:
            ok, detail = probe_hub_readiness()
        except Exception as exc:
            ok, detail = False, f"Hub readiness probe failed ({type(exc).__name__})"
        print(f"[{'OK' if ok else 'FAIL'}] {detail}")
        hub_failed = not ok
    else:
        print("[SKIP] Hub readiness probe skipped; pass --probe-hub to opt in.")

    mcp_failed = False
    if args.probe_mcp:
        ok, detail = probe_mcp_stdio(Path(__file__).resolve().parents[1])
        print(f"[{'OK' if ok else 'FAIL'}] {detail}")
        mcp_failed = not ok
    else:
        print("[SKIP] MCP stdio handshake skipped; pass --probe-mcp to opt in.")

    if args.probe_mcp_http:
        ok, detail = probe_mcp_http()
        print(f"[{'OK' if ok else 'FAIL'}] {detail}")
        mcp_failed = mcp_failed or not ok
    print("=" * 60)
    return 1 if hub_failed or mcp_failed else 0

if __name__ == "__main__":
    sys.exit(main())
