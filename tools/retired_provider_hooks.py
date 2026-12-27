"""One-time removal of exact previously setup-owned provider no-op callbacks."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Callable

from tools.install_ownership import MANIFEST_NAME, read_install_manifest
from tools.provider_generation_migration import _bounded_regular, _replace_exact_config, _unique_json
from tools.update_transaction import _has_link_component

_LIMIT = 4 * 1024 * 1024


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _json_digest(value: object) -> str:
    return _digest(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode())


def _serialized(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode()


def _specs(provider: str, install_dir: Path, hub_python: Path):
    # These are the exact old setup writer images, recognized only in this
    # one-time migration. None are emitted by the current runtime/setup path.
    host = "gemini_cli" if provider == "gemini" else provider
    hook_script = install_dir / "src" / "local_ai_hub" / "repo_plan" / "host_hooks.py"
    command = f'"{hub_python.resolve()}" "{hook_script.resolve()}" --host {host}'
    if provider == "gemini":
        entries = {
            "SessionStart": {"hooks": [{"name": "local-ai-hub-session-start", "type": "command",
                                        "command": command, "timeout": 5000}]},
            "BeforeTool": {"matcher": "read_file|run_shell_command", "hooks": [
                {"name": "local-ai-hub-before-tool", "type": "command", "command": command, "timeout": 5000}]},
            "AfterTool": {"matcher": "write_file|replace", "hooks": [
                {"name": "local-ai-hub-after-tool", "type": "command", "command": command, "timeout": 5000}]},
        }
        retired = {"BeforeTool", "AfterTool"}
        initial = [({"hooks": {name: [entry] for name, entry in entries.items()}}, set(entries))]
    elif provider == "cursor":
        entries = {
            "sessionStart": {"command": command},
            "beforeShellExecution": {"command": command + " --event beforeShellExecution", "failClosed": True},
            "afterFileEdit": {"command": command + " --event afterFileEdit", "timeout": 5},
        }
        retired = set(entries)
        initial = [({"hooks": {name: [entry]}, "version": 1}, {name}) for name, entry in entries.items()]
    elif provider == "copilot":
        entries = {event: {"type": "command", "command": command + f" --event {event}", "timeoutSec": 5}
                   for event in ("preToolUse", "postToolUse")}
        retired = set(entries)
        initial = [({"version": 1, "hooks": {name: [entry]}}, {name}) for name, entry in entries.items()]
        initial.append(({"version": 1, "hooks": {name: [entry] for name, entry in entries.items()}}, set(entries)))
    else:
        raise ValueError("unrecognized retired hook provider")
    return host, entries, retired, initial


def _old_image_events(digest: str, initial) -> set[str]:
    matches = []
    for value, events in initial:
        raw = _serialized(value)
        if digest in {_digest(raw), _digest(raw.replace(b"\n", b"\r\n"))}:
            matches.append(events)
    return set(matches[0]) if len(matches) == 1 else set()


def _hub_callback(value: object, host: str) -> bool:
    if isinstance(value, dict):
        command = value.get("command")
        if (isinstance(command, str) and "host_hooks" in command
                and re.search(r"--host\s+" + re.escape(host) + r"(?:\s|$)", command)):
            return True
        return _hub_callback(value.get("hooks"), host)
    if isinstance(value, list):
        return any(_hub_callback(item, host) for item in value)
    return False


def migrate_retired_provider_hooks(
    provider: str, path: Path, install_dir: Path, hub_python: Path, *,
    backup_file: Callable[[Path], None] | None = None, include_gemini_startup: bool = False,
) -> tuple[bool, str]:
    """Retire only uniquely matching prior-owned no-op callbacks; never add one."""
    path = path.absolute()
    install_dir = install_dir.absolute()
    if not path.exists() and not _has_link_component(path):
        return True, f"{provider} has no retired standalone hooks"
    try:
        raw = _bounded_regular(path, _LIMIT)
        data = json.loads(raw, object_pairs_hook=_unique_json)
        if not isinstance(data, dict) or ("hooks" in data and not isinstance(data["hooks"], dict)):
            return False, f"{provider} hook configuration is invalid; preserved"
        hooks = data.get("hooks", {})
        host, expected, retired, initial = _specs(provider, install_dir, hub_python)
        if provider == "gemini" and include_gemini_startup:
            retired.add("SessionStart")
        candidates = {event for event in retired if _hub_callback(hooks.get(event), host)}
        case_variants = {event for event in hooks if isinstance(event, str) and event not in retired
                         and event.casefold() in {name.casefold() for name in retired}
                         and _hub_callback(hooks[event], host)}
        if not candidates and not case_variants:
            return True, f"{provider} has no retired standalone hooks"
        ledger_path = install_dir / MANIFEST_NAME
        ledger_raw = _bounded_regular(ledger_path, _LIMIT)
        ledger_doc = json.loads(ledger_raw, object_pairs_hook=_unique_json)
        ownership = read_install_manifest(install_dir)
        records = list(ownership["external_ownership"])
        whole = [record for record in records if record["path"] == str(path)
                 and record["kind"] == "whole_file" and record.get("created_by_hub") is True]
        whole_current = len(whole) == 1 and whole[0]["last_hub_written_digest"] == _digest(raw)
        whole_events = (_old_image_events(whole[0]["last_hub_written_digest"], initial)
                        if len(whole) == 1 and not whole_current else set())
        removed = set()
        owned_removed = []
        used_whole_proof = False
        for event in retired:
            if event not in candidates:
                continue
            current = hooks.get(event)
            entry = expected[event]
            if not isinstance(current, list) or current.count(entry) != 1:
                continue
            key_marker = {"container": "hooks", "key": event}
            key_records = [record for record in records if record["path"] == str(path)
                           and record["kind"] == "json_key" and record["owner_marker"] == key_marker]
            key_owned = (len(key_records) == 1 and key_records[0].get("created_by_hub") is True
                         and key_records[0]["last_hub_written_digest"] in {
                             _json_digest(current), _json_digest([entry]),
                         })
            # Explicitly adopted/edited key ownership is never overridden by a
            # whole-file receipt. Otherwise the old exact writer image proves
            # its original callback even when the user has added custom hooks.
            may_use_whole = not key_records and (whole_current or event in whole_events)
            if not key_owned and not may_use_whole:
                continue
            remaining = [item for item in current if item != entry]
            if remaining:
                hooks[event] = remaining
            else:
                hooks.pop(event, None)
            removed.add(event)
            if key_owned:
                owned_removed.append(key_records[0])
            used_whole_proof = used_whole_proof or may_use_whole
        if not removed:
            return False, f"{provider} retired standalone hooks are unowned or changed; preserved"
        data["hooks"] = hooks
        updated = _serialized(data)
        # Keep key-level ownership only of unchanged surviving Hub entries.
        # A stale whole-file receipt cannot take ownership of subsequent user
        # additions; replace it with exact known retained key ownership.
        entries = [record for record in records if record not in owned_removed]
        if len(whole) == 1:
            if whole_current:
                entries = [{**record, "last_hub_written_digest": _digest(updated)}
                           if record == whole[0] else record for record in entries]
            elif used_whole_proof or any(record["path"] == str(path) for record in owned_removed):
                entries = [record for record in entries if record != whole[0]]
                for event in whole_events - retired:
                    if hooks.get(event) != [expected[event]]:
                        continue
                    marker = {"container": "hooks", "key": event}
                    if any(record["path"] == str(path) and record["kind"] == "json_key"
                           and record["owner_marker"] == marker for record in entries):
                        continue
                    entries.append({"path": str(path), "kind": "json_key", "owner_marker": marker,
                                    "created_by_hub": True, "preimage_digest": None,
                                    "last_hub_written_digest": _json_digest(hooks[event]), "rollback_reference": None})
        ledger_doc["external_ownership"] = entries
        next_ledger = _serialized(ledger_doc)
        if backup_file is not None:
            backup_file(path)
        if _bounded_regular(ledger_path, _LIMIT) != ledger_raw:
            return False, f"{provider} hook ownership changed; configuration preserved"
        _replace_exact_config(path, raw, updated)
        try:
            _replace_exact_config(ledger_path, ledger_raw, next_ledger)
            if read_install_manifest(install_dir)["external_ownership"] != entries:
                raise ValueError("retired hook ownership did not verify")
        except (OSError, ValueError, RuntimeError) as error:
            try:
                actual_ledger = _bounded_regular(ledger_path, _LIMIT)
            except (OSError, ValueError):
                actual_ledger = None
            if actual_ledger == next_ledger:
                return False, f"{provider} hook migration ownership needs review; configuration preserved"
            try:
                _replace_exact_config(path, updated, raw)
                return False, f"{provider} hook migration rolled back: {type(error).__name__}"
            except (OSError, ValueError):
                return False, f"{provider} hook migration conflict; configuration preserved"
        pending = case_variants | {event for event in retired if _hub_callback(hooks.get(event), host)}
        if pending:
            return False, f"{provider} owned no-op hooks retired; remaining unowned or changed hooks preserved"
        return True, f"{provider} exact owned retired standalone hooks removed; host reload not observed"
    except (OSError, UnicodeError, ValueError, RuntimeError, RecursionError) as error:
        return False, f"{provider} retired standalone hooks could not be verified; preserved ({type(error).__name__})"
