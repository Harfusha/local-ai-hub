"""Use the same server-derived coordination namespace as Agent OS."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .project_config import resolve_project_context
from .repository_scope import _is_redirecting_link
from .state_paths import configured_state_dir


def git_coordination_id(config: dict[str, Any], root: str) -> str:
    context = resolve_project_context(root, configured_state_dir(config))
    identity = context.coordination_id
    if not isinstance(identity, str) or not identity:
        raise ValueError("Repository coordination identity unavailable")
    return identity


def git_worktree_paths(root: str, git: Any) -> dict[str, Path]:
    """Resolve and verify this worktree's Git directory and shared object store."""
    worktree = Path(root)
    marker = worktree / ".git"
    if _is_redirecting_link(marker) or not (marker.is_dir() or marker.is_file()):
        raise ValueError("Expected a Git worktree with local metadata")

    def git_path(*args: str) -> Path:
        raw = os.fsdecode(git("rev-parse", *args).rstrip(b"\r\n"))
        path = Path(raw)
        return Path(os.path.abspath(path if path.is_absolute() else worktree / path))

    git_dir = git_path("--absolute-git-dir")
    common_dir = git_path("--git-common-dir")
    index = git_path("--git-path", "index")
    objects = git_path("--git-path", "objects")
    if _is_redirecting_link(git_dir) or _is_redirecting_link(common_dir):
        raise ValueError("Git metadata cannot use symlinks or junctions")
    git_dir_resolved = git_dir.resolve(strict=True)
    common_dir_resolved = common_dir.resolve(strict=True)
    if marker.is_dir():
        valid_metadata = git_dir_resolved == marker.resolve(strict=True) and common_dir_resolved == git_dir_resolved
    else:
        try:
            marker_text = marker.read_text(encoding="utf-8", errors="strict")
            marker_lines = marker_text.splitlines()
            if len(marker_text) > 4096 or len(marker_lines) != 1 or not marker_lines[0].startswith("gitdir: "):
                raise ValueError
            declared_git_dir = Path(marker_lines[0][len("gitdir: "):])
            if not declared_git_dir.is_absolute():
                declared_git_dir = worktree / declared_git_dir
            gitdir_backref = git_dir / "gitdir"
            commondir_marker = git_dir / "commondir"
            if any(_is_redirecting_link(path) or not path.is_file() or path.stat().st_size > 4096
                   for path in (gitdir_backref, commondir_marker)):
                raise ValueError
            backref = Path(gitdir_backref.read_text(encoding="utf-8").strip())
            if not backref.is_absolute():
                backref = git_dir / backref
            common_ref = Path(commondir_marker.read_text(encoding="utf-8").strip())
            if not common_ref.is_absolute():
                common_ref = git_dir / common_ref
            valid_metadata = (
                declared_git_dir.resolve(strict=True) == git_dir_resolved
                and backref.resolve(strict=True) == marker.resolve(strict=True)
                and common_ref.resolve(strict=True) == common_dir_resolved
                and git_dir_resolved.parent == common_dir_resolved / "worktrees"
            )
        except (OSError, RuntimeError, UnicodeError, ValueError):
            valid_metadata = False
    if (not valid_metadata or _is_redirecting_link(git_dir) or _is_redirecting_link(common_dir)
            or index != git_dir / "index" or objects != common_dir / "objects"
            or _is_redirecting_link(index) or not index.is_file()
            or _is_redirecting_link(objects) or not objects.is_dir()):
        raise ValueError("Unexpected Git worktree metadata or object database")
    return {"git_dir": git_dir, "common_dir": common_dir, "index": index, "objects": objects}
