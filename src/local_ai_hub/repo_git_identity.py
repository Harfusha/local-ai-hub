"""Bounded checkout-identity cache with fail-closed Git metadata sentinels."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

GitCheckout = tuple[str, str, str, str] | None
GitCheckoutProbe = Callable[[Path], GitCheckout]

_GATES = tuple(threading.Lock() for _ in range(64))
_CACHE: dict[tuple[str, GitCheckoutProbe], tuple[tuple[Any, ...], GitCheckout]] = {}


def _file_identity(path: Path) -> tuple[int, int, int, int, int]:
    stat_result = path.lstat()
    return (
        stat_result.st_dev,
        stat_result.st_ino,
        stat_result.st_size,
        stat_result.st_mtime_ns,
        stat_result.st_ctime_ns,
    )


def _git_tip_object_sentinel(common_dir: Path, object_id: str | None) -> tuple[Any, ...] | None:
    if object_id is None:
        return ("unborn",)
    if len(object_id) not in (40, 64) or any(
        character not in "0123456789abcdef" for character in object_id
    ):
        return None
    objects = common_dir / "objects"
    try:
        if objects.is_symlink() or not objects.is_dir():
            return None
        alternates = objects / "info" / "alternates"
        if alternates.is_symlink() or alternates.exists():
            return None
        loose_dir = objects / object_id[:2]
        loose = loose_dir / object_id[2:]
        if loose_dir.is_symlink() or loose.is_symlink():
            return None
        if loose.exists():
            if loose.is_symlink() or not loose.is_file():
                return None
            return ("loose", _file_identity(loose))
        packs = objects / "pack"
        if not packs.exists() or packs.is_symlink() or not packs.is_dir():
            return None
        entries = []
        has_pack = has_index = False
        for path in sorted(packs.iterdir(), key=lambda item: item.name.casefold()):
            if path.is_symlink():
                return None
            if path.suffix.casefold() not in {".pack", ".idx"}:
                continue
            if not path.is_file():
                return None
            has_pack |= path.suffix.casefold() == ".pack"
            has_index |= path.suffix.casefold() == ".idx"
            entries.append((path.name, _file_identity(path)))
            if len(entries) > 128:
                return None
        if not has_pack or not has_index:
            return None
        return ("packed", _file_identity(packs), tuple(entries))
    except (OSError, ValueError, RuntimeError):
        return None


def _git_generation_sentinel(root: Path) -> tuple[Any, ...] | None:
    """Return cheap local Git metadata identity, or None for uncertain layouts."""
    try:
        marker = root / ".git"
        marker_stat = marker.lstat()
        if marker.is_symlink():
            return None
        if marker.is_dir():
            git_dir = marker.resolve(strict=True)
            marker_content = "directory"
        elif marker.is_file():
            marker_content = marker.read_text(encoding="utf-8").strip()
            if not marker_content.casefold().startswith("gitdir:"):
                return None
            raw_git_dir = marker_content.split(":", 1)[1].strip()
            git_dir = (root / raw_git_dir).resolve(strict=True)
        else:
            return None
        head = git_dir / "HEAD"
        head_value = head.read_text(encoding="ascii").strip()
        if head.is_symlink():
            return None
        common_file = git_dir / "commondir"
        if common_file.exists():
            if common_file.is_symlink():
                return None
            common_value = common_file.read_text(encoding="utf-8").strip()
            common_dir = (git_dir / common_value).resolve(strict=True)
        else:
            common_value = ""
            common_dir = git_dir
        if (common_dir / "reftable").exists():
            return None
        worktree_config = git_dir / "config.worktree"
        if worktree_config.exists() or worktree_config.is_symlink():
            return None
        config = common_dir / "config"
        if config.is_file() and "refstorage = reftable" in config.read_text(
            encoding="utf-8"
        ).casefold():
            return None
        refs: list[tuple[str, tuple[int, int, int, int, int] | None]] = []
        if head_value.startswith("ref: refs/heads/"):
            ref = head_value.removeprefix("ref: ")
            ref_value = None
            for base in (common_dir, git_dir):
                ref_path = base / Path(*ref.split("/"))
                try:
                    if ref_path.is_symlink():
                        return None
                    if ref_value is None:
                        ref_value = ref_path.read_text(encoding="ascii").strip()
                    refs.append((str(ref_path), _file_identity(ref_path)))
                except FileNotFoundError:
                    refs.append((str(ref_path), None))
            if ref_value is None:
                return None
        elif len(head_value) in (40, 64) and all(
            character in "0123456789abcdef" for character in head_value
        ):
            ref_value = head_value
        else:
            return None
        packed = common_dir / "packed-refs"
        if config.is_symlink() or packed.is_symlink():
            return None
        config_identity = _file_identity(config) if config.exists() else None
        packed_identity = _file_identity(packed) if packed.exists() else None
        object_identity = _git_tip_object_sentinel(common_dir, ref_value)
        if object_identity is None:
            return None
        return (
            (marker_stat.st_dev, marker_stat.st_ino, marker_stat.st_size,
             marker_stat.st_mtime_ns, marker_stat.st_ctime_ns),
            marker_content,
            str(git_dir),
            head_value,
            ref_value,
            _file_identity(head),
            common_value,
            str(common_dir),
            config_identity,
            packed_identity,
            tuple(refs),
            object_identity,
        )
    except (OSError, UnicodeError, ValueError, RuntimeError):
        return None


def cached_git_checkout_generation(root: Path, probe: GitCheckoutProbe) -> GitCheckout:
    """Reuse a checkout probe only while the exact supported metadata sentinel matches."""
    resolved_root = root.resolve(strict=False)
    key = (str(resolved_root), probe)
    gate = _GATES[hash(key) % len(_GATES)]
    with gate:
        sentinel = _git_generation_sentinel(resolved_root)
        if sentinel is not None:
            cached = _CACHE.get(key)
            if cached is not None and cached[0] == sentinel:
                return cached[1]
        checkout = probe(resolved_root)
        after = _git_generation_sentinel(resolved_root)
        if sentinel is not None and after == sentinel:
            if len(_CACHE) >= 256 and key not in _CACHE:
                _CACHE.clear()
            _CACHE[key] = (sentinel, checkout)
        else:
            _CACHE.pop(key, None)
        return checkout


def git_checkout_metadata_sentinel(root: Path) -> tuple[Any, ...] | None:
    """Return supported checkout metadata identity for another bounded cache.

    Callers must add sentinels for the repository state they cache beyond
    checkout identity, such as the worktree-specific Git index.
    """
    return _git_generation_sentinel(root.resolve(strict=False))
