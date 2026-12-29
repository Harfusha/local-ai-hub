"""Inspect or explicitly reset a broken runtime override without starting the Hub."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from local_ai_hub.config import (  # noqa: E402
    ConfigError, RuntimeOverrideConflict, load_config, runtime_override_path, save_runtime_overrides,
)
from local_ai_hub.file_locks import exclusive_file_update  # noqa: E402


def _read_override(target: Path) -> bytes:
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise ValueError("override must be a regular file")
    try:
        return target.read_bytes()
    except FileNotFoundError:
        return b""


def _inspect(config: Path) -> dict:
    # A reset is safe only when the base itself can be loaded and validated.
    load_config(config, probe_hardware=False, include_capability_evidence=False, include_runtime_overrides=False)
    raw = _read_override(runtime_override_path(config))
    revision = hashlib.sha256(raw).hexdigest()
    try:
        load_config(config, probe_hardware=False, include_capability_evidence=False)
    except (ConfigError, UnicodeError, ValueError):
        return {"success": True, "recovery_required": True, "revision": revision}
    return {"success": True, "recovery_required": False, "revision": revision}


def recover(config: Path, expected_revision: str | None = None) -> dict:
    if not config.is_absolute() or not config.is_file() or config != config.resolve():
        raise ValueError("config must be an absolute regular path without links")
    target = runtime_override_path(config)
    if expected_revision is None:
        return _inspect(config)
    if len(expected_revision) != 64 or any(c not in "0123456789abcdef" for c in expected_revision):
        raise ValueError("invalid revision")
    with exclusive_file_update(target, reentrant=True):
        raw = _read_override(target)
        if hashlib.sha256(raw).hexdigest() != expected_revision:
            raise RuntimeOverrideConflict("runtime overrides changed")
        state = _inspect(config)
        if state["revision"] != expected_revision:
            raise RuntimeOverrideConflict("runtime overrides changed")
        if not state["recovery_required"] or not raw:
            raise ValueError("override does not require recovery")
        # Preserve potentially recoverable settings before the explicit reset.
        descriptor, name = tempfile.mkstemp(prefix=target.name + ".recovery-", suffix=".bak", dir=target.parent)
        with os.fdopen(descriptor, "wb") as backup:
            backup.write(raw)
            backup.flush()
            os.fsync(backup.fileno())
        save_runtime_overrides(config, {}, reset=True, expected_revision=expected_revision)
        return {"success": True, "reset": True, "backup": name}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path, help="Absolute path to config.toml")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("inspect")
    reset = commands.add_parser("reset")
    reset.add_argument("--expected-revision", required=True)
    args = parser.parse_args(argv)
    try:
        result = recover(args.config, getattr(args, "expected_revision", None))
    except (ConfigError, OSError, ValueError) as exc:
        print(json.dumps({"success": False, "error_type": type(exc).__name__}))
        return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
