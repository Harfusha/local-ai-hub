"""Shared, read-only path checks for managed setup and its front ends."""

from __future__ import annotations

import os
from pathlib import Path

from tools.update_transaction import PAYLOAD_DIRECTORIES, PAYLOAD_FILES, _has_link_component, update_recovery_path


def expand_directory(value: str) -> Path:
    """Expand a path without hiding symlinks or substituting the source directory."""
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError("Installation paths must be nonempty paths without null bytes")
    return Path(os.path.abspath(os.path.expandvars(os.path.expanduser(value))))


def validate_install_paths(install_dir: Path, state_dir: Path, *, source_root: Path) -> None:
    """Reject paths that would replace source, user files, or the Hub's own data."""
    install = expand_directory(str(install_dir))
    state = expand_directory(str(state_dir))
    source = expand_directory(str(source_root))
    home = expand_directory(str(Path.home()))
    for label, path in (("Installation", install), ("State", state)):
        if path == path.parent or home.is_relative_to(path):
            raise ValueError(f"{label} directory cannot be the home directory or its parent: {path}")
        in_place = install == source and (
            (label == "Installation" and path == source)
            or (label == "State" and path == source / "state")
        )
        if not in_place and (path.is_relative_to(source) or source.is_relative_to(path)):
            raise ValueError(f"{label} directory overlaps the source checkout: {path}")
        for component in (*reversed(path.parents), path):
            if component.exists() and not component.is_dir():
                raise ValueError(f"{label} directory has a file in its path: {component}")
        if _has_link_component(path):
            raise ValueError(f"{label} directory contains a symlink or junction: {path}")
    if install.is_relative_to(state):
        raise ValueError(f"State directory cannot contain the installation directory: {state}")
    reserved = (
        *(install / name for name in PAYLOAD_FILES),
        *(install / name for name in PAYLOAD_DIRECTORIES),
        *(install / name for name in (
            ".venv", "tool-envs", "models",
            "config.toml", "config.runtime.toml", "setup-report.json", ".desktop-disabled",
        )),
        update_recovery_path(install),
    )
    if any(state.is_relative_to(path) or path.is_relative_to(state) for path in reserved):
        raise ValueError(f"State directory overlaps managed installation files: {state}")
