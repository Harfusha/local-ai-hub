"""Inspect or restore an interrupted pre-migration state swap offline."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

SOURCE = Path(__file__).absolute().parents[1]
sys.path[:0] = [str(SOURCE), str(SOURCE / "src")]

from local_ai_hub.install_identity import STATE_GUARD_NAME, StateDirectoryLease  # noqa: E402
from tools.state_migrations import (  # noqa: E402
    _make_backup, _reject_link_components, _reject_links, _verify_backup_manifest,
    inspect_state_migration_path, read_state_version, restore_state_backup,
)


def recover_interrupted_state(state: Path, original: Path, *, apply: bool = False) -> dict[str, Any]:
    """Restore only into a missing or empty target, preserving every original."""
    if not state.is_absolute() or not original.is_absolute() or ".." in state.parts or ".." in original.parts:
        raise ValueError("absolute state and original paths without parent traversal are required")
    _reject_link_components(state)
    _reject_link_components(original)
    if (state == state.parent or original.parent != state.parent or not original.is_dir()
            or not re.fullmatch(rf"\.{re.escape(state.name)}\.pre-migration-[0-9]+", original.name)):
        raise ValueError("original must be the explicitly selected sibling pre-migration swap")
    _reject_links(original)
    if state.exists() and (not state.is_dir() or any(p.name != STATE_GUARD_NAME for p in state.iterdir())):
        raise ValueError("target contains state; preserve it and use the documented backup recovery procedure")
    version = read_state_version(original)
    if version is None:
        raise ValueError("original has no valid state version")
    plan = inspect_state_migration_path(original)
    if not apply:
        return {"status": "preview", "state": str(state), "original": str(original),
                "version": version, "migration_status": plan["status"], "offline_lease_verified": False}

    # The original may still be owned by a process whose directory was renamed.
    # Lock both guards before snapshotting or activating anything.
    with StateDirectoryLease(original, timeout=0) as original_lease:
        original_lease.require_active(original)
        with StateDirectoryLease(state, timeout=0) as target_lease:
            target_lease.require_active(state)
            if any(p.name != STATE_GUARD_NAME for p in state.iterdir()):
                raise ValueError("target contains state; recovery refused")
            if read_state_version(original) != version:
                raise ValueError("original state version changed; recovery refused")
            inspect_state_migration_path(original)
            backup = _make_backup(original, version)
            _verify_backup_manifest(backup)
            retained = restore_state_backup(state, backup, lease=target_lease, require_empty_target=True)
    return {"status": "restored", "state": str(state), "version": read_state_version(state),
            "original_retained": str(original), "verified_backup": str(backup),
            "empty_target_retained": str(retained) if retained else None}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--original-swap", required=True, type=Path)
    parser.add_argument("--apply", action="store_true", help="restore after stopping all Hub writers")
    args = parser.parse_args()
    try:
        result = recover_interrupted_state(args.state, args.original_swap, apply=args.apply)
    except (OSError, ValueError, RuntimeError) as exc:
        print(json.dumps({"status": "refused", "error": str(exc)}), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
