"""Check a disposable copy of Git-visible source without changing the checkout."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile

from tools.release_check import ROOT, candidate_identity, run_checks


def _fingerprint(name: str, mode: int | None, content: bytes | None,
                 links: list[tuple[str, str]]) -> str:
    digest = hashlib.sha256()

    def add(value: bytes) -> None:
        digest.update(len(value).to_bytes(8, "big"))
        digest.update(value)

    add(os.fsencode(name))
    for link, target in links:
        add(os.fsencode(link))
        add(os.fsencode(target))
    if mode is None:
        add(b"missing")
    else:
        add(str(mode).encode("ascii"))
        add(b"file")
        add(content)
    return digest.hexdigest()


def capture_snapshot(root: Path, destination: Path, *, materialized_links: set[str] | None = None) -> dict[str, object]:
    """Copy bound files, materializing internal directory links for static checks."""
    root = root.resolve()
    destination = destination.resolve()
    if destination.is_relative_to(root) or not destination.is_dir() or any(destination.iterdir()):
        raise ValueError("snapshot destination must be an empty directory outside the checkout")
    before = candidate_identity(root, include_file_fingerprints=True)
    for name, expected in before["file_fingerprints"].items():
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("snapshot path escapes checkout")
        source = root / relative
        links = []
        for parent in source.parents:
            if parent == root:
                break
            if parent.is_symlink() or getattr(parent, "is_junction", lambda: False)():
                resolved = parent.resolve(strict=True)
                if not resolved.is_relative_to(root):
                    raise ValueError(f"snapshot link escapes checkout: {name}")
                links.append((parent.relative_to(root).as_posix(), resolved.relative_to(root).as_posix()))
        if materialized_links is not None:
            materialized_links.update(link for link, _ in links)
        if source.is_symlink():
            raise ValueError(f"snapshot does not support file links: {name}")
        if not source.exists():
            if _fingerprint(name, None, None, links) != expected:
                raise ValueError(f"source disappeared during capture: {name}")
            continue
        if not source.is_file():
            raise ValueError(f"snapshot requires a regular file: {name}")
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        digest = hashlib.sha256()
        with target.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        actual = _fingerprint(name, stat.S_IMODE(target.stat().st_mode), digest.digest(), links)
        if actual != expected:
            raise ValueError(f"source changed during capture: {name}")
    return before


def _snapshot_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
            raise ValueError("snapshot acquired a linked path")
        if not path.is_file():
            continue
        name = os.fsencode(path.relative_to(root).as_posix())
        digest.update(len(name).to_bytes(8, "big"))
        digest.update(name)
        digest.update(stat.S_IMODE(path.stat().st_mode).to_bytes(4, "big"))
        file_hash = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                file_hash.update(chunk)
        digest.update(file_hash.digest())
    return digest.hexdigest()


def check_snapshot(root: Path) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="hub-release-snapshot-") as directory:
        snapshot = Path(directory)
        links: set[str] = set()
        before = capture_snapshot(root, snapshot, materialized_links=links)
        snapshot_before = _snapshot_digest(snapshot)
        source_checks = run_checks(snapshot)
        release_checks = run_checks(snapshot, strict_tree=True)
        snapshot_unchanged = _snapshot_digest(snapshot) == snapshot_before
        try:
            unchanged = candidate_identity(root, include_file_fingerprints=True) == before
        except (OSError, ValueError, subprocess.SubprocessError):
            unchanged = False
        return {
            "success": source_checks["success"] is True and release_checks["success"] is True
                       and unchanged and snapshot_unchanged,
            "scope": "disposable_git_visible_source_snapshot",
            "materialized_directory_links": sorted(links),
            "candidate": {"head": before["head"], "sha256": before["sha256"], "unchanged": unchanged},
            "snapshot": {"sha256": snapshot_before, "unchanged": snapshot_unchanged},
            "source_checks": source_checks,
            "release_checks": release_checks,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    try:
        result = check_snapshot(args.root)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        result = {"success": False, "error": str(exc)}
    print(json.dumps(result, indent=2))
    return 0 if result["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
