"""Isolated OpenCode workspaces and baseline-guarded patch export."""
from __future__ import annotations

import hashlib
import os
import shutil
import stat
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import MappingProxyType
from typing import Mapping

from .process_utils import run_hidden


_DEFAULT_MAX_FILES = 100_000
_DEFAULT_MAX_BYTES = 4 * 1024 * 1024 * 1024
_DEFAULT_GIT_OUTPUT_BYTES = 64_000_000


class WorkspaceSnapshotError(RuntimeError):
    """A project cannot be copied into a safe, independent workspace."""


def _identity(path: Path) -> tuple[int, int]:
    info = path.stat()
    return int(info.st_dev), int(info.st_ino)


@dataclass(frozen=True)
class GitWorkspaceSnapshot:
    source_root: Path
    workspace_root: Path
    baseline_commit: str
    baseline_files: Mapping[str, str | None]
    source_identity: tuple[int, int]
    staging_identity: tuple[int, int]
    max_files: int
    max_bytes: int
    host_metadata: tempfile.TemporaryDirectory[str]

    def close(self) -> None:
        self.host_metadata.cleanup()


def _git(root: Path | None, *args: str, env: Mapping[str, str]) -> bytes:
    command = ["git"]
    if root is not None:
        command.extend(("-C", str(root)))
    command.extend(args)
    result = run_hidden(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        env=dict(env), timeout=300, max_output_bytes=_DEFAULT_GIT_OUTPUT_BYTES,
    )
    if (getattr(result, "stdout_truncated", False)
            or getattr(result, "stderr_truncated", False)):
        raise WorkspaceSnapshotError("Git output exceeds the configured capture limit")
    if result.returncode:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise WorkspaceSnapshotError(f"git {' '.join(args[:3])} failed: {detail}")
    return result.stdout


def _git_environment(temp_root: Path) -> dict[str, str]:
    environment = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP") if key in os.environ}
    empty_config = temp_root / "empty.gitconfig"
    empty_config.touch()
    empty_templates = temp_root / "templates"
    empty_templates.mkdir()
    environment.update({
        "HOME": str(temp_root),
        "USERPROFILE": str(temp_root),
        "GIT_CONFIG_GLOBAL": str(empty_config),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TEMPLATE_DIR": str(empty_templates),
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_LFS_SKIP_SMUDGE": "1",
    })
    return environment


def _git_workspace_is_reparse(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & 0x400)


def _git_workspace_reject_reparse_components(path: Path) -> None:
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current /= part
        try:
            info = current.lstat()
        except FileNotFoundError:
            return
        if stat.S_ISLNK(info.st_mode) or _git_workspace_is_reparse(info):
            raise WorkspaceSnapshotError("workspace paths cannot contain symbolic links or reparse points")


def _relative_path(raw: bytes) -> tuple[str, ...]:
    value = os.fsdecode(raw)
    posix = PurePosixPath(value)
    windows = PureWindowsPath(value)
    if (not value or "\x00" in value or posix.is_absolute() or windows.is_absolute()
            or windows.drive or any(part in {"", ".", ".."} for part in posix.parts)):
        raise WorkspaceSnapshotError("Git returned an unsafe workspace path")
    return posix.parts


def _git_workspace_source_file(
    source: Path, parts: tuple[str, ...], *, allow_missing: bool = False,
) -> Path | None:
    current = source
    for index, part in enumerate(parts):
        current /= part
        try:
            info = current.lstat()
        except FileNotFoundError:
            if allow_missing:
                return None
            raise WorkspaceSnapshotError("listed project file disappeared during snapshot") from None
        if stat.S_ISLNK(info.st_mode) or _git_workspace_is_reparse(info):
            raise WorkspaceSnapshotError("workspace snapshot refuses symbolic links and reparse points")
        if index < len(parts) - 1 and not stat.S_ISDIR(info.st_mode):
            raise WorkspaceSnapshotError("workspace path traverses a non-directory")
        if index == len(parts) - 1 and not stat.S_ISREG(info.st_mode):
            raise WorkspaceSnapshotError("workspace snapshot supports regular files only")
    return current


def _git_workspace_project_paths(source: Path, env: Mapping[str, str]) -> list[tuple[str, ...]]:
    if _git(source, "ls-files", "-u", "-z", env=env):
        raise WorkspaceSnapshotError("workspace snapshot refuses unresolved Git conflicts")
    tracked: dict[str, tuple[str, ...]] = {}
    for entry in _git(source, "ls-files", "--stage", "-z", env=env).split(b"\0"):
        if not entry:
            continue
        try:
            metadata, raw_path = entry.split(b"\t", 1)
            mode = metadata.split(b" ", 1)[0]
        except ValueError as exc:
            raise WorkspaceSnapshotError("Git returned a malformed index entry") from exc
        if mode in {b"120000", b"160000"}:
            raise WorkspaceSnapshotError("workspace snapshot refuses symlinks and submodules")
        parts = _relative_path(raw_path)
        tracked["/".join(parts)] = parts
    untracked = (
        _relative_path(path)
        for path in _git(source, "ls-files", "--others", "--exclude-standard", "-z", env=env).split(b"\0")
        if path
    )
    for parts in untracked:
        tracked.setdefault("/".join(parts), parts)
    if not tracked:
        raise WorkspaceSnapshotError("workspace snapshot refuses empty Git worktrees")
    return list(tracked.values())


def _git_workspace_file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git_workspace_copy_regular_file(source: Path, target: Path, expected_hash: str) -> None:
    before = source.lstat()
    if (stat.S_ISLNK(before.st_mode) or _git_workspace_is_reparse(before)
            or not stat.S_ISREG(before.st_mode)):
        raise WorkspaceSnapshotError("project file changed type during snapshot")
    with source.open("rb") as source_stream:
        opened = os.fstat(source_stream.fileno())
        if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
            raise WorkspaceSnapshotError("project file changed while opening snapshot input")
        with target.open("xb") as target_stream:
            shutil.copyfileobj(source_stream, target_stream, length=1024 * 1024)
    if (_git_workspace_file_hash(target) != expected_hash
            or _git_workspace_file_hash(source) != expected_hash):
        raise WorkspaceSnapshotError("project file changed while snapshot was being copied")


def _git_workspace_current_manifest(root: Path, env: Mapping[str, str]) -> dict[str, str | None]:
    result: dict[str, str | None] = {}
    for parts in _git_workspace_project_paths(root, env):
        path = _git_workspace_source_file(root, parts, allow_missing=True)
        result["/".join(parts)] = _git_workspace_file_hash(path) if path is not None else None
    return result


def _checked_destination(source: Path, requested: Path) -> tuple[Path, Path]:
    destination = Path(os.path.abspath(os.fspath(requested)))
    if destination.exists() or destination.is_symlink():
        raise WorkspaceSnapshotError("workspace destination must not already exist")
    _git_workspace_reject_reparse_components(destination.parent)
    ancestor = destination.parent
    missing: list[str] = []
    while not ancestor.exists():
        missing.append(ancestor.name)
        ancestor = ancestor.parent
    if not ancestor.is_dir():
        raise WorkspaceSnapshotError("workspace destination parent must be a directory")
    prospective_parent = ancestor.resolve(strict=True).joinpath(*reversed(missing))
    canonical = prospective_parent / destination.name
    if canonical == source or canonical.is_relative_to(source) or source.is_relative_to(canonical):
        raise WorkspaceSnapshotError("workspace destination must be outside the source project")
    prospective_parent.mkdir(parents=True, exist_ok=True)
    resolved_parent = prospective_parent.resolve(strict=True)
    if resolved_parent != prospective_parent or destination.exists() or destination.is_symlink():
        raise WorkspaceSnapshotError("workspace destination changed while preparing it")
    return canonical, resolved_parent


def create_git_workspace_snapshot(
    source_root: Path | str,
    workspace_root: Path | str,
    *,
    max_files: int = _DEFAULT_MAX_FILES,
    max_bytes: int = _DEFAULT_MAX_BYTES,
) -> GitWorkspaceSnapshot:
    """Copy tracked and non-ignored untracked files into a standalone private Git repository."""
    if isinstance(max_files, bool) or not isinstance(max_files, int) or max_files < 1:
        raise ValueError("max_files must be a positive integer")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 1:
        raise ValueError("max_bytes must be a positive integer")
    requested_source = Path(os.path.abspath(os.fspath(source_root)))
    _git_workspace_reject_reparse_components(requested_source)
    if not requested_source.is_dir():
        raise WorkspaceSnapshotError("project root must be a real directory")
    source = requested_source.resolve(strict=True)
    source_identity = _identity(source)
    with tempfile.TemporaryDirectory(prefix="lah-opencode-git-") as temp_name:
        git_env = _git_environment(Path(temp_name))
        top = Path(os.fsdecode(_git(source, "rev-parse", "--show-toplevel", env=git_env).strip())).resolve(strict=True)
        if top != source:
            raise WorkspaceSnapshotError("project path must be the Git worktree root")
        _git(source, "rev-parse", "--verify", "HEAD", env=git_env)
        paths = _git_workspace_project_paths(source, git_env)
        if len(paths) > max_files:
            raise WorkspaceSnapshotError("workspace file count exceeds the configured limit")
        destination, _ = _checked_destination(source, Path(workspace_root))
        manifest: dict[str, str | None] = {}
        total_bytes = 0
        created = False
        host_metadata = None
        try:
            destination.mkdir()
            created = True
            _git(destination, "init", "--quiet", env=git_env)
            _git(destination, "config", "core.hooksPath", str(Path(temp_name) / "no-hooks"), env=git_env)
            _git(destination, "config", "core.filemode", "true", env=git_env)
            for parts in paths:
                key = "/".join(parts)
                source_file = _git_workspace_source_file(source, parts, allow_missing=True)
                if source_file is None:
                    manifest[key] = None
                    continue
                size = source_file.stat().st_size
                total_bytes += size
                if total_bytes > max_bytes:
                    raise WorkspaceSnapshotError("workspace size exceeds the configured limit")
                target = destination.joinpath(*parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                source_hash = _git_workspace_file_hash(source_file)
                _git_workspace_copy_regular_file(source_file, target, source_hash)
                manifest[key] = source_hash
            if _git_workspace_current_manifest(source, git_env) != manifest:
                raise WorkspaceSnapshotError("source project changed while snapshot was being created")
            _git(destination, "add", "--force", "-A", env=git_env)
            tree = _git(destination, "write-tree", env=git_env).decode("ascii").strip()
            baseline = _git(
                destination, "commit-tree", tree, "-m", "Local AI Hub workspace baseline",
                env={**git_env, "GIT_AUTHOR_NAME": "Local AI Hub OpenCode",
                     "GIT_AUTHOR_EMAIL": "opencode-snapshot@localhost",
                     "GIT_COMMITTER_NAME": "Local AI Hub OpenCode",
                     "GIT_COMMITTER_EMAIL": "opencode-snapshot@localhost"},
            ).decode("ascii").strip()
            _git(destination, "update-ref", "HEAD", baseline, env=git_env)
            _git(destination, "reset", "--quiet", "--hard", baseline, env=git_env)
            if _identity(source) != source_identity:
                raise WorkspaceSnapshotError("source project root changed while snapshot was being created")
            # The sandbox can change its entire workspace, including Git configuration.
            host_metadata = tempfile.TemporaryDirectory(prefix="lah-opencode-baseline-")
            shutil.copytree(destination / ".git", Path(host_metadata.name) / "git")
            return GitWorkspaceSnapshot(
                source, destination, baseline, MappingProxyType(manifest),
                source_identity, _identity(destination), max_files, max_bytes, host_metadata,
            )
        except BaseException:
            if host_metadata is not None:
                host_metadata.cleanup()
            try:
                info = destination.lstat() if created else None
            except FileNotFoundError:
                info = None
            if (info is not None and stat.S_ISDIR(info.st_mode)
                    and not stat.S_ISLNK(info.st_mode) and not _git_workspace_is_reparse(info)):
                try:
                    shutil.rmtree(destination)
                except OSError as cleanup_error:
                    raise WorkspaceSnapshotError("failed to remove incomplete staged workspace") from cleanup_error
            raise


def export_workspace_patch(snapshot: GitWorkspaceSnapshot) -> bytes:
    """Export changes only while source files still match the captured baseline."""
    with tempfile.TemporaryDirectory(prefix="lah-opencode-git-") as temp_name:
        temp_root = Path(temp_name)
        env = _git_environment(temp_root)
        _git_workspace_reject_reparse_components(snapshot.source_root)
        source = snapshot.source_root.resolve(strict=True)
        top = Path(os.fsdecode(_git(source, "rev-parse", "--show-toplevel", env=env).strip())).resolve(strict=True)
        if (top != source or _identity(source) != snapshot.source_identity
                or _git_workspace_current_manifest(source, env) != dict(snapshot.baseline_files)):
            raise WorkspaceSnapshotError("source project changed since the managed workspace was created")
        _git_workspace_reject_reparse_components(snapshot.workspace_root)
        workspace = snapshot.workspace_root.resolve(strict=True)
        if _identity(workspace) != snapshot.staging_identity:
            raise WorkspaceSnapshotError("managed workspace directory identity changed")
        git_dir = Path(snapshot.host_metadata.name) / "git"
        index = temp_root / "index"
        env.update({"GIT_DIR": str(git_dir), "GIT_WORK_TREE": str(workspace), "GIT_INDEX_FILE": str(index)})
        # Build the index from the baseline tree so Git checks content even when file stats match.
        _git(workspace, "read-tree", snapshot.baseline_commit, env=env)
        paths = _git_workspace_project_paths(workspace, env)
        if len(paths) > snapshot.max_files:
            raise WorkspaceSnapshotError("managed workspace file count exceeds the configured limit")
        total_bytes = 0
        existing_paths: list[tuple[str, ...]] = []
        for parts in paths:
            path = _git_workspace_source_file(workspace, parts, allow_missing=True)
            if path is not None:
                total_bytes += path.stat().st_size
                if total_bytes > snapshot.max_bytes:
                    raise WorkspaceSnapshotError("managed workspace size exceeds the configured limit")
                existing_paths.append(parts)
        # Rebuild the isolated index from the validated project path allowlist.
        # Git's stat cache may miss same-size edits whose mtime matches baseline.
        _git(workspace, "read-tree", "--empty", env=env)
        pathspec_file = temp_root / "workspace-paths.nul"
        pathspec_file.write_bytes(b"".join(
            b":(literal)" + os.fsencode("/".join(parts)) + b"\0"
            for parts in existing_paths
        ))
        if existing_paths:
            _git(
                workspace, "add", "--force", "-A",
                f"--pathspec-from-file={pathspec_file}", "--pathspec-file-nul", env=env,
            )
        return _git(workspace, "diff", "--cached", "--binary", "--no-ext-diff", "--no-textconv",
                    snapshot.baseline_commit, "--", env=env)
