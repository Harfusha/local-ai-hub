"""Strict refresh of existing Hub-owned global instruction blocks.

Unlike setup/generate, this never changes MCP, hooks, plugin caches, installed
skills, the service or runtime configuration. The active schema remains the
authority; clients may need to reload their instructions.
"""
from __future__ import annotations

from contextlib import nullcontext, redirect_stdout
import os
from pathlib import Path
import stat
import sys
from typing import Any

from local_ai_hub.config import load_mcp_config
from local_ai_hub.generator import (
    ANTIGRAVITY_POLICY_BEGIN, ANTIGRAVITY_POLICY_END,
    AUTOSETUP_POLICY_BEGIN, AUTOSETUP_POLICY_END,
    GLOBAL_POLICY_BEGIN, GLOBAL_POLICY_END,
    TOKEN_ECONOMY_POLICY_BEGIN, TOKEN_ECONOMY_POLICY_END,
    generate_antigravity_skill_policy, generate_autosetup_policy,
    generate_global_policy, generate_token_economy_policy,
)
from tools.install_ownership import (
    MANIFEST_NAME, _has_link_component, assert_external_block_writable, read_install_manifest,
)
from tools.update_transaction import installation_update_lock

CLIENTS = ("codex", "claude", "gemini", "antigravity", "opencode")
_MAX_POLICY_BYTES = 1024 * 1024


def _read_existing(path: Path) -> bytes | None:
    if not path.is_absolute() or ".." in path.parts or _has_link_component(path):
        raise ValueError("linked_or_nonabsolute_path")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > _MAX_POLICY_BYTES:
        raise ValueError("unsupported_or_oversized_file")
    identity = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)
    with path.open("rb") as source:
        opened = os.fstat(source.fileno())
        if (opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns) != identity:
            raise ValueError("file_changed_during_read")
        raw = source.read(_MAX_POLICY_BYTES + 1)
        after = os.fstat(source.fileno())
    if (len(raw) > _MAX_POLICY_BYTES or len(raw) != info.st_size
            or (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) != identity):
        raise ValueError("file_changed_during_read")
    return raw


def _target_specs(config: dict[str, Any], clients: tuple[str, ...], setup: Any, ownership: list[dict[str, Any]]):
    """Use only the current account and its explicitly configured host paths."""
    home = Path.home()
    overrides = setup.normalize_agent_paths({
        key: value for key, value in config.get("agent_paths", {}).items() if key in clients
    })
    base_paths = {
        "codex": Path(os.environ.get("CODEX_HOME") or home / ".codex").expanduser(),
        "claude": Path(os.environ.get("CLAUDE_CONFIG_DIR") or home / ".claude").expanduser(),
        "gemini": home / ".gemini", "antigravity": home / ".gemini",
        "opencode": setup.opencode_config_dirs()[0],
    }
    global_spec = ("global", GLOBAL_POLICY_BEGIN, GLOBAL_POLICY_END, generate_global_policy(config))
    token_spec = ("token_economy", TOKEN_ECONOMY_POLICY_BEGIN, TOKEN_ECONOMY_POLICY_END,
                  generate_token_economy_policy(config))
    style_spec = ("antigravity", ANTIGRAVITY_POLICY_BEGIN, ANTIGRAVITY_POLICY_END,
                  generate_antigravity_skill_policy().rstrip("\r\n"))
    targets = {}
    skipped = []
    for client in clients:
        if (config.get("agents", {}).get(client, True) is not True
                or config.get("tool_policy", {}).get("install_global_instructions", True) is not True):
            skipped.append({"clients": [client], "status": "disabled", "blocks": 0})
            continue
        base = Path(overrides.get(client) or base_paths[client])
        if client == "codex":
            override = base / "AGENTS.override.md"
            path = override if override.exists() or override.is_symlink() else base / "AGENTS.md"
        elif client == "claude":
            path = base / "CLAUDE.md"
        elif client in {"gemini", "antigravity"}:
            path = base / "GEMINI.md"
        else:
            path = base / "AGENTS.md"
        specs = [global_spec, token_spec]
        if client == "codex":
            specs.append(("autosetup", AUTOSETUP_POLICY_BEGIN, AUTOSETUP_POLICY_END,
                          generate_autosetup_policy(base / "skills")))
        if client == "antigravity":
            specs.append(style_spec)
        entry = targets.setdefault(path, {"clients": set(), "specs": {}})
        entry["clients"].add(client)
        entry["specs"].update({spec[0]: spec for spec in specs})
        # A separately installed Antigravity global style block is optional.
        # Never inspect or change the current project's AGENTS.md.
        style_path = base / "AGENTS.md"
        if client == "antigravity" and any(
            row["kind"] == "text_block" and Path(row["path"]) == style_path
            and row["owner_marker"] == {"begin": ANTIGRAVITY_POLICY_BEGIN, "end": ANTIGRAVITY_POLICY_END}
            for row in ownership
        ):
            entry = targets.setdefault(style_path, {"clients": set(), "specs": {}})
            entry["clients"].add(client)
            entry["specs"][style_spec[0]] = style_spec
    return targets, skipped


def _plan_file(root: Path, path: Path, specs, raw: bytes, ownership: list[dict[str, Any]]):
    text = raw.decode("utf-8")
    rows = []
    for name, begin, end, rendered in specs:
        begin_count, end_count = text.count(begin), text.count(end)
        if not begin_count and not end_count:
            continue  # refresh only an already installed marked block
        if begin_count != 1 or end_count != 1 or text.index(begin) >= text.index(end):
            raise ValueError("ambiguous_policy_markers")
        start, stop = text.index(begin), text.index(end) + len(end)
        before = text[start:stop]
        marker = {"begin": begin, "end": end}
        matches = [row for row in ownership if row["kind"] == "text_block"
                   and Path(row["path"]) == path and row["owner_marker"] == marker]
        if len(matches) != 1:
            raise ValueError("unowned_or_ambiguous_policy_block")
        assert_external_block_writable(root, path, owner_marker=marker, current_block=before)
        if "\r\n" in before:
            if "\n" in before.replace("\r\n", ""):
                raise ValueError("mixed_policy_line_endings")
            rendered = rendered.replace("\n", "\r\n")
        rows.append((start, stop, name, begin, end, before, rendered))
    rows.sort()
    if any(left[1] > right[0] for left, right in zip(rows, rows[1:])):
        raise ValueError("overlapping_policy_markers")
    return rows


def _safe_failure_reason(error: Exception) -> str:
    message = str(error)
    if message.startswith("owned external block was edited:"):
        return "edited_owned_policy_block"
    if message.startswith("external block has no ownership record:"):
        return "unowned_policy_block"
    if message in {
        "linked_or_nonabsolute_path", "unsupported_or_oversized_file", "file_changed_during_read",
        "ambiguous_policy_markers", "unowned_or_ambiguous_policy_block", "mixed_policy_line_endings",
        "overlapping_policy_markers", "policy_changed_after_preflight", "policy_write_unconfirmed",
    }:
        return message
    return type(error).__name__


def refresh_policy(config_path: str | None, clients: tuple[str, ...], *, apply: bool = False) -> dict[str, Any]:
    """Preview or refresh exact current owned blocks, with no route/service action."""
    from tools import setup

    if not clients or any(client not in CLIENTS for client in clients):
        raise ValueError("unknown_or_missing_client")
    path = Path(config_path).expanduser() if config_path else Path.home() / ".local-ai-hub" / "config.toml"
    if path.name != "config.toml" or _read_existing(path) is None:
        raise ValueError("managed_config_required")
    root = path.parent
    if _read_existing(root / MANIFEST_NAME) is None:
        raise ValueError("managed_install_ownership_required")
    result = {"success": True, "complete": True, "apply_requested": apply, "applied": False, "targets": [],
              "runtime_changed": False, "mcp_or_plugin_changed": False, "skills_changed": False,
              "client_reload_may_be_required": True}
    lock = installation_update_lock(root) if apply else nullcontext()
    with lock:
        manifest = read_install_manifest(root)
        config_files = (path, root / "config.runtime.toml", root / "defaults.toml")
        config_images = tuple(_read_existing(item) for item in config_files)
        if config_images[0] is None:
            raise ValueError("managed_config_required")
        # Match MCP startup policy. Explicit profiles do not probe hardware;
        # auto mode may perform its existing single hardware detection. No
        # model evidence, downloads, backend start, or installed-config write.
        config = load_mcp_config(path)
        if tuple(_read_existing(item) for item in config_files) != config_images:
            raise ValueError("configuration_changed")
        if Path(config.get("setup", {}).get("install_dir", "")).expanduser() != root:
            raise ValueError("config_install_root_mismatch")
        targets, skipped = _target_specs(config, clients, setup, manifest["external_ownership"])
        result["targets"].extend(skipped)
        plans = []
        for target, entry in targets.items():
            report = {"clients": sorted(entry["clients"]), "file": target.name, "blocks": 0}
            result["targets"].append(report)
            try:
                raw = _read_existing(target)
                if raw is None:
                    report["status"] = "not_installed"
                    continue
                rows = _plan_file(root, target, entry["specs"].values(), raw, manifest["external_ownership"])
                if not rows:
                    report["status"] = "not_installed"
                    continue
                changed = [row for row in rows if row[-2] != row[-1]]
                report["blocks"] = len(rows)
                report["absent_blocks"] = sorted(set(entry["specs"]) - {row[2] for row in rows})
                report["changed_blocks"] = len(changed)
                report["status"] = "planned" if changed else "current"
                if changed:
                    plans.append((target, raw, changed, report))
            except (OSError, ValueError, UnicodeError) as error:
                report["status"] = "preserved_conflict"
                report["reason"] = _safe_failure_reason(error)
        if apply and plans:
            if tuple(_read_existing(item) for item in config_files) != config_images:
                raise ValueError("configuration_changed")
            previous = (setup._ACTIVE_INSTALL_ROOT, setup._ADOPT_UNOWNED_HUB_BLOCKS, setup._REPLACE_EDITED_HUB_BLOCKS)
            setup._ACTIVE_INSTALL_ROOT = root
            setup._ADOPT_UNOWNED_HUB_BLOCKS = False
            setup._REPLACE_EDITED_HUB_BLOCKS = False
            try:
                for target, raw, rows, report in plans:
                    count = 0
                    try:
                        if _read_existing(target) != raw:
                            raise ValueError("policy_changed_after_preflight")
                        # Honor existing backup preference once per file.
                        with redirect_stdout(sys.stderr):
                            setup.backup(target, bool(config.get("setup", {}).get("backup_existing_configs", True)))
                        expected = raw
                        for _start, _stop, _name, begin, end, before, rendered in rows:
                            if _read_existing(target) != expected:
                                raise ValueError("policy_changed_after_preflight")
                            setup._merge_owned_text_block(target, rendered, begin, end, False)
                            expected = expected.replace(before.encode("utf-8"), rendered.encode("utf-8"), 1)
                            if _read_existing(target) != expected:
                                raise ValueError("policy_write_unconfirmed")
                            count += 1
                        report["status"] = "refreshed"
                    except (OSError, ValueError, RuntimeError) as error:
                        # Earlier confirmed blocks remain valid. Never claim
                        # success or blindly retry after an uncertain write.
                        report["status"] = "refresh_incomplete"
                        report["reason"] = _safe_failure_reason(error)
                    report["confirmed_changed_blocks"] = count
            finally:
                setup._ACTIVE_INSTALL_ROOT, setup._ADOPT_UNOWNED_HUB_BLOCKS, setup._REPLACE_EDITED_HUB_BLOCKS = previous
    result["applied"] = any(row.get("confirmed_changed_blocks", 0) > 0 for row in result["targets"])
    result["success"] = not any(row["status"] in {"preserved_conflict", "refresh_incomplete"} for row in result["targets"])
    enabled = [row for row in result["targets"] if row["status"] != "disabled"]
    result["complete"] = result["success"] and bool(enabled) and all(
        row["status"] in {"current", "planned", "refreshed"} for row in enabled)
    return result
