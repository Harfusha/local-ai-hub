"""Verify a temporary, Git-visible source snapshot without altering the checkout."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import tempfile

if __package__:
    from .release_check import candidate_identity, run_checks
else:
    from release_check import candidate_identity, run_checks


def _git_files(root: Path) -> tuple[set[str], set[str]]:
    def paths(*args: str) -> set[str]:
        result = subprocess.run(
            ["git", "-c", "core.quotepath=false", "ls-files", *args, "-z"],
            cwd=root, capture_output=True, check=True, timeout=60,
        )
        return {os.fsdecode(name) for name in result.stdout.split(b"\0") if name}

    return paths("--cached"), paths("--others", "--exclude-standard")


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _copy_git_visible(root: Path, destination: Path) -> int:
    root, destination = root.resolve(), destination.resolve()
    if destination.is_relative_to(root) or root.is_relative_to(destination):
        raise ValueError("snapshot must be outside and separate from the checkout")
    tracked, untracked = _git_files(root)
    copied = 0
    for name in sorted(tracked | untracked):
        relative = PurePosixPath(name)
        if relative.is_absolute() or ".." in relative.parts or "\\" in name or ":" in name:
            raise ValueError(f"unsafe Git path: {name}")
        source = root.joinpath(*relative.parts)
        for parent in (source, *source.parents):
            if parent == root:
                break
            if parent.is_symlink() or getattr(parent, "is_junction", lambda: False)():
                if parent == source or not parent.resolve(strict=True).is_relative_to(root):
                    raise ValueError(f"unsafe linked source: {name}")
        resolved_source = source.resolve()
        if not resolved_source.is_relative_to(root):
            raise ValueError(f"source escapes checkout: {name}")
        try:
            info = source.lstat()
        except FileNotFoundError:
            if name in tracked and name not in untracked:
                continue
            raise ValueError(f"source disappeared: {name}") from None
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"non-regular source is unsupported: {name}")
        target = destination.joinpath(*relative.parts)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        if source.resolve() != resolved_source or _file_digest(source) != _file_digest(target):
            raise ValueError(f"source changed while copying: {name}")
        copied += 1
    return copied


def _verify_copied_snapshot(snapshot: Path, content_hashes: dict[str, str]) -> None:
    """Require the copied bytes to match the initial candidate, including its file set."""
    actual = set()
    for path in snapshot.rglob("*"):
        if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
            raise ValueError(f"linked snapshot path: {path}")
        if path.is_file():
            name = path.relative_to(snapshot).as_posix()
            actual.add(name)
            if content_hashes.get(name) != _file_digest(path):
                raise ValueError(f"snapshot differs from captured candidate: {name}")
    if actual != set(content_hashes):
        raise ValueError("snapshot file inventory differs from captured candidate")


def verify_snapshot(root: Path, temp_parent: Path | None = None) -> dict[str, object]:
    root = root.resolve()
    parent = (temp_parent or Path(tempfile.gettempdir())).resolve()
    if parent.is_relative_to(root):
        raise ValueError("temporary directory must be outside the checkout")
    before = candidate_identity(root, include_content_hashes=True)
    source_checks = run_checks(root, post_test=True, allow_installed=True)
    hygiene = next(check for check in source_checks["checks"] if check["name"] == "workspace-hygiene")
    visibility = hygiene.get("git_visibility", {})
    ignored_only = (hygiene["ok"] or (
        visibility.get("status") == "complete" and visibility.get("other_count") == 0
    ))
    hygiene_errors = set(hygiene.get("violations", []))
    other_errors = [error for error in source_checks["errors"] if error not in hygiene_errors]
    other_ok = (not other_errors and all(
        check["ok"] for check in source_checks["checks"] if check["name"] != "workspace-hygiene"
    ))
    with tempfile.TemporaryDirectory(prefix="local-ai-release-source-", dir=parent) as temporary:
        snapshot = Path(temporary)
        copied = _copy_git_visible(root, snapshot)
        content_hashes = before.get("file_content_sha256")
        if not isinstance(content_hashes, dict):
            raise ValueError("captured candidate content hashes unavailable")
        _verify_copied_snapshot(snapshot, content_hashes)
        staged = run_checks(snapshot, strict_tree=True)
        after = candidate_identity(root, include_content_hashes=True)
    unchanged = before == after
    blockers = []
    if not unchanged:
        blockers.append({"stage": "checkout_identity", "errors": ["checkout changed during verification"]})
    if not ignored_only:
        blockers.append({"stage": "source_hygiene", "errors": sorted(hygiene_errors)[:20],
                         "omitted_error_count": max(0, len(hygiene_errors) - 20)})
    if not other_ok:
        blockers.append({"stage": "source_checks", "errors": other_errors[:20],
                         "omitted_error_count": max(0, len(other_errors) - 20),
                         "failed_checks": [check["name"] for check in source_checks["checks"]
                                           if check["name"] != "workspace-hygiene" and not check["ok"]]})
    if not staged["success"]:
        blockers.append({"stage": "strict_snapshot", "errors": staged["errors"][:20],
                         "omitted_error_count": max(0, len(staged["errors"]) - 20),
                         "failed_checks": [check["name"] for check in staged["checks"] if not check["ok"]]})
    return {
        "success": bool(unchanged and ignored_only and other_ok and staged["success"]),
        "candidate": {"head": before["head"], "sha256": before["sha256"], "unchanged": unchanged},
        "candidate_after": {"head": after["head"], "sha256": after["sha256"]},
        "copied_files": copied,
        "source_workspace_hygiene": {"ok": hygiene["ok"], "git_visibility": visibility},
        "source_other_checks_ok": other_ok,
        "blocking_reasons": blockers,
        "strict_snapshot": staged,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--temp-parent", type=Path)
    args = parser.parse_args()
    try:
        result = verify_snapshot(args.root, args.temp_parent)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(json.dumps({"success": False, "error": str(exc)}))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
