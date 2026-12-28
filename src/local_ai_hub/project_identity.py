from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import uuid
from typing import Any

_GIT_PROJECT_ID_KEY = "local-ai-hub.project-id"
MAX_SOURCE_PATH_INVENTORY_BYTES = 8_000_000
MAX_SOURCE_PATH_INVENTORY_ENTRIES = 100_000

# Task/plan publication changes execution progress, not the source being proved.
# Keep both snapshot implementations on the same precise path boundary; the
# project manifest and configuration remain part of source identity.
CANONICAL_PROGRESS_DIRECTORIES = (
    ".local-ai-hub/agent-os",
    ".local-ai-hub/plans",
)
CANONICAL_PROGRESS_GIT_EXCLUSIONS = tuple(
    f":(exclude){path}/**" for path in CANONICAL_PROGRESS_DIRECTORIES
)


def is_canonical_progress_path(relative_path: str) -> bool:
    path = relative_path.replace("\\", "/").rstrip("/")
    return any(
        path == directory or path.startswith(f"{directory}/")
        for directory in CANONICAL_PROGRESS_DIRECTORIES
    )


def read_git_project_id(repo_root: str | Path) -> str | None:
    root = Path(repo_root).expanduser().resolve(strict=True)
    git_marker = root / ".git"
    if not git_marker.exists() and not git_marker.is_symlink():
        return None
    from .process_utils import GIT_METADATA_TIMEOUT_SECONDS, clean_git_env, hidden_run_kwargs, run_hidden

    try:
        result = run_hidden(
            ["git", "-C", str(root), "config", "--local", "--get-all", _GIT_PROJECT_ID_KEY],
            capture_output=True, timeout=GIT_METADATA_TIMEOUT_SECONDS,
            max_output_bytes=1024, env=clean_git_env(), **hidden_run_kwargs(text=True),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("Git project identity could not be read") from exc
    if result.returncode == 1:
        return None
    if result.returncode != 0:
        raise ValueError("Git project identity could not be read")
    if getattr(result, "stdout_truncated", False):
        raise ValueError("Git project identity is invalid")
    try:
        values = result.stdout.splitlines()
        if len(values) != 1:
            raise ValueError
        if not isinstance(values[0], str):
            raise ValueError
        project_id = values[0].strip()
        if str(uuid.UUID(project_id)) != project_id.lower():
            raise ValueError
    except (TypeError, ValueError) as exc:
        raise ValueError("Git project identity is invalid") from exc
    return project_id.lower()


def _standalone_git_config(root: Path) -> tuple[int, bytes] | None:
    git_dir = root / ".git"
    config = git_dir / "config"
    head = git_dir / "HEAD"
    try:
        directory = git_dir.lstat()
        if not stat.S_ISDIR(directory.st_mode) or getattr(git_dir, "is_junction", lambda: False)():
            return None
        if ((git_dir / "commondir").exists() or (git_dir / "commondir").is_symlink()
                or not (git_dir / "objects").is_dir() or not (git_dir / "refs").is_dir()
                or not stat.S_ISREG(config.lstat().st_mode) or not stat.S_ISREG(head.lstat().st_mode)):
            return None
        with config.open("rb") as source:
            contents = source.read(1024 * 1024 + 1)
        with head.open("rb") as source:
            head_contents = source.read(4097)
    except OSError:
        return None
    # Git still resolves worktree configs and files that can load other configs.
    if len(contents) > 1024 * 1024 or len(head_contents) > 4096 or b"include" in contents.lower():
        return None
    return directory.st_ino, hashlib.sha256(contents + b"\x00" + head_contents).digest()


@lru_cache(maxsize=64)
def _verified_git_project_id(root: Path, config_identity: tuple[int, bytes]) -> str | None:
    project_id = read_git_project_id(root)
    if _standalone_git_config(root) != config_identity:
        raise ValueError("Git project configuration changed during lookup")
    return project_id


def persist_git_project_id(repo_root: str | Path, project_id: str) -> None:
    root = Path(repo_root).expanduser().resolve(strict=True)
    git_marker = root / ".git"
    if not git_marker.exists() and not git_marker.is_symlink():
        return
    try:
        canonical_id = str(uuid.UUID(project_id))
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("project_id must be a UUID") from exc
    if project_id.lower() != canonical_id:
        raise ValueError("project_id must be a canonical UUID")
    from .process_utils import GIT_METADATA_TIMEOUT_SECONDS, clean_git_env, hidden_run_kwargs
    from .file_locks import exclusive_file_update

    # Linked worktrees share the common Git directory and must share this lock.
    from .process_utils import run_hidden
    try:
        common = run_hidden(
            ["git", "-C", str(root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True, timeout=GIT_METADATA_TIMEOUT_SECONDS, max_output_bytes=8192,
            env=clean_git_env(), **hidden_run_kwargs(text=True),
        )
        if common.returncode != 0 or getattr(common, "stdout_truncated", False):
            raise ValueError("Git common directory could not be resolved")
        common_dir = Path(common.stdout.strip()).resolve(strict=True)
        if not common_dir.is_dir():
            raise ValueError("Git common directory could not be resolved")
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("Git common directory could not be resolved") from exc

    try:
        with exclusive_file_update(common_dir / "local-ai-hub-project-id.lock"):
            existing = read_git_project_id(root)
            if existing is not None:
                if existing != canonical_id:
                    raise ValueError("Git project identity conflicts with project manifest")
                return
            result = subprocess.run(
                ["git", "-C", str(root), "config", "--local", "--add", _GIT_PROJECT_ID_KEY, canonical_id],
                capture_output=True, text=True, timeout=GIT_METADATA_TIMEOUT_SECONDS,
                env=clean_git_env(), **hidden_run_kwargs(),
            )
            if result.returncode != 0 or read_git_project_id(root) != canonical_id:
                raise ValueError("Git project identity could not be saved")
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("Git project identity could not be saved") from exc

def _read_project_manifest(root: Path) -> bytes | None:
    """Read a bounded regular manifest without following redirected workspace paths."""
    directory = root / ".local-ai-hub"
    path = directory / "project.json"

    def redirected(info: os.stat_result) -> bool:
        return (stat.S_ISLNK(info.st_mode) or bool(
            getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        ))

    try:
        try:
            directory_info = directory.lstat()
        except FileNotFoundError:
            return None
        if redirected(directory_info) or not stat.S_ISDIR(directory_info.st_mode):
            raise ValueError("project manifest directory must be a regular directory")
        try:
            file_info = path.lstat()
        except FileNotFoundError:
            return None
        if redirected(file_info) or not stat.S_ISREG(file_info.st_mode):
            raise ValueError("project manifest must be a regular file")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(file_info, opened):
                raise ValueError("project manifest changed during lookup")
            contents = stream.read(65537)
        if (len(contents) > 65536 or not os.path.samestat(directory_info, directory.lstat())
                or not os.path.samestat(file_info, path.lstat())):
            raise ValueError("project manifest is oversized or changed during lookup")
        return contents
    except OSError as exc:
        raise ValueError("project manifest is unavailable") from exc


def project_scope_id(repo_root: str | Path, *, reuse_git_config: bool = False) -> str:
    """Return the stable manifest identity; non-project workspaces stay path-local."""
    root = Path(repo_root).expanduser().resolve(strict=True)

    def git_project_id_for_root() -> str | None:
        observed = _standalone_git_config(root) if reuse_git_config else None
        if observed is None:
            return read_git_project_id(root)
        result = _verified_git_project_id(root, observed)
        if _standalone_git_config(root) != observed:
            raise ValueError("Git project configuration changed during lookup")
        return result

    manifest_bytes = _read_project_manifest(root)
    if manifest_bytes is not None:
        try:
            manifest = json.loads(manifest_bytes.decode("utf-8"))
            project_id = manifest["project_id"]
            if (
                not isinstance(manifest, dict)
                or manifest.get("schema_version") != 1
                or not isinstance(project_id, str)
                or str(uuid.UUID(project_id)) != project_id.lower()
            ):
                raise ValueError
        except (OSError, UnicodeError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            raise ValueError("project manifest has no valid stable project_id") from exc
        project_id = str(uuid.UUID(project_id))
        git_project_id = git_project_id_for_root()
        if git_project_id is not None and git_project_id != project_id:
            raise ValueError("Git project identity conflicts with project manifest")
        return project_id
    # A Git checkout must be enrolled by the one-time update migration before
    # project-scoped state can be read or written. A path-derived identity here
    # silently splits one repository into different projects after relocation.
    git_marker = root / ".git"
    if git_marker.exists() or git_marker.is_symlink():
        raise ValueError("Git checkout has no migrated stable project_id")
    local_key = str(root).casefold().encode("utf-8")
    return f"local:{hashlib.sha256(local_key).hexdigest()}"


def worktree_scope_id(repo_root: str | Path) -> str:
    """Return a local-only scope for runtime work tied to one checkout path."""
    root = Path(repo_root).expanduser().resolve(strict=True)
    return hashlib.sha256(str(root).casefold().encode("utf-8")).hexdigest()


def unavailable_task_scope(repo_root: str | Path) -> dict[str, str | int]:
    """Build a non-addressable scope for preserving tasks whose checkout is gone."""
    root = Path(repo_root).expanduser()
    if not root.is_absolute():
        raise ValueError("unavailable task root must be absolute")
    canonical = os.path.normcase(os.path.abspath(os.path.normpath(str(root))))
    unavailable_id = f"unavailable:{hashlib.sha256(canonical.encode('utf-8')).hexdigest()}"
    return {
        "version": 4,
        "project_id": unavailable_id,
        "worktree_id": unavailable_id,
        "repo_root": str(root),
        "snapshot_id": unavailable_id,
    }


def _read_small_sources(batch: list[tuple[bytes, Path]]) -> list[tuple[bytes, Path, os.stat_result | None, bytes | None]]:
    """Overlap Windows file I/O. Large files and special entries stay streaming."""
    from .repo_plan.schema_validation import RepoPlanValidationError

    results = []
    for raw, path in batch:
        data = None
        try:
            before = path.lstat()
        except FileNotFoundError:
            before = None
        if before and stat.S_ISREG(before.st_mode) and before.st_size <= 131072:
            try:
                with path.open("rb") as stream:
                    data = stream.read(before.st_size + 1)
                after = path.lstat()
            except OSError as exc:
                raise RepoPlanValidationError("Cannot verify changed repository source") from exc
            if len(data) != before.st_size or not _same_source_file(before, after):
                raise RepoPlanValidationError("Repository source changed during snapshot verification")
        results.append((raw, path, before, data))
    return results


def _same_source_file(before: os.stat_result, after: os.stat_result) -> bool:
    return (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_mode) == (
        after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_mode
    )


def _snapshot_entries(paths: list[tuple[bytes, Path]]) -> Iterator[tuple[bytes, Path, tuple[os.stat_result, bytes] | None]]:
    if os.name != "nt" or len(paths) < 256:
        for raw, path in paths:
            yield raw, path, None
        return
    from concurrent.futures import ThreadPoolExecutor

    # Keep at most 64 small files per wave. Consume in Git path order so the
    # snapshot stays byte-for-byte identical regardless of completion order.
    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="source-read") as pool:
        for start in range(0, len(paths), 64):
            wave = paths[start:start + 64]
            for batch in pool.map(_read_small_sources, [wave[i:i + 8] for i in range(0, len(wave), 8)]):
                for raw, path, before, data in batch:
                    yield raw, path, (before, data) if before is not None and data is not None else None


def repository_snapshot_id(repo_root: str | Path) -> str:
    """Return a local fence identity for HEAD and dirty source content."""
    root = Path(repo_root).expanduser().resolve(strict=True)
    from .repo_plan.storage import _git_checkout_generation
    from .repo_git_identity import cached_git_checkout_generation
    from .process_utils import clean_git_env, hidden_run_kwargs, run_hidden
    from .repo_plan.schema_validation import RepoPlanValidationError

    generation = cached_git_checkout_generation(root, _git_checkout_generation)
    revision = generation[2] if generation is not None else None
    digest = hashlib.sha256(json.dumps(revision, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    if generation is None:
        return digest.hexdigest()
    base = ["git", "-C", str(root)]
    canonical_state_exclusions = CANONICAL_PROGRESS_GIT_EXCLUSIONS
    untracked_exclusions = [*canonical_state_exclusions, ":(exclude).serena/**"]

    def run_path_inventory(args: list[str]) -> subprocess.CompletedProcess[Any]:
        return run_hidden(
            args, capture_output=True, timeout=10.0,
            max_output_bytes=MAX_SOURCE_PATH_INVENTORY_BYTES,
            env=clean_git_env(), **hidden_run_kwargs(),
        )

    try:
        diff_args = [*base, "diff", "--name-only", "--no-renames", "-z", "--ignore-submodules=none"]
        if revision and revision != "unborn":
            diff_args.append("HEAD")
        else:
            diff_args.append("--cached")
        diffs = [run_path_inventory([*diff_args, "--", ".", *canonical_state_exclusions])]
        if revision == "unborn":
            diffs.append(run_path_inventory(
                [*base, "diff", "--name-only", "--no-renames", "-z", "--", ".", *canonical_state_exclusions]
            ))
        untracked = run_path_inventory(
            [*base, "ls-files", "--others", "--exclude-standard", "-z", "--", ".", *untracked_exclusions]
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RepoPlanValidationError("Cannot verify repository source snapshot") from exc
    if any(getattr(diff, "stdout_truncated", False) for diff in diffs) or getattr(untracked, "stdout_truncated", False):
        raise RepoPlanValidationError("Repository source path inventory exceeded its capture limit")
    if any(diff.returncode != 0 for diff in diffs) or untracked.returncode != 0:
        raise RepoPlanValidationError("Cannot verify repository source snapshot")
    untracked_paths = {path for path in untracked.stdout.split(b"\0") if path}
    dirty_paths = untracked_paths | {
        path for diff in diffs for path in diff.stdout.split(b"\0") if path
    }
    if len(dirty_paths) > MAX_SOURCE_PATH_INVENTORY_ENTRIES:
        raise RepoPlanValidationError("Dirty repository source inventory exceeds its bound")
    # One scratch buffer for the entire scan. Allocating a MiB for each
    # short read (and again for EOF) dominates large dirty Windows trees.
    if not dirty_paths:
        return digest.hexdigest()
    buffer = memoryview(bytearray(128 * 1024))
    paths = []
    for raw_path in sorted(dirty_paths):
        path = Path(root, os.fsdecode(raw_path))
        name = path.name.casefold()
        if raw_path in untracked_paths and any(
            name.endswith(ext) or f"{ext}." in name or f"{ext}-" in name
            for ext in (".sqlite", ".sqlite3", ".db")
        ):
            continue  # Local projections and their sidecars are not source snapshots.
        paths.append((raw_path, path))
    for raw_path, path, prefetched in _snapshot_entries(paths):
        digest.update(b"\0dirty-path\0")
        digest.update(raw_path)
        digest.update(b"\0")
        if prefetched is not None:
            before, data = prefetched
            digest.update(str(before.st_mode & 0o777).encode("ascii"))
            digest.update(b"file\0")
            digest.update(data)
            continue
        try:
            before = path.lstat()
        except FileNotFoundError:
            digest.update(b"missing\0")
            continue
        digest.update(str(before.st_mode & 0o777).encode("ascii"))
        try:
            if stat.S_ISLNK(before.st_mode):
                digest.update(b"link\0")
                digest.update(os.fsencode(os.readlink(path)))
            elif stat.S_ISREG(before.st_mode):
                digest.update(b"file\0")
                with path.open("rb") as source:
                    while count := source.readinto(buffer):
                        digest.update(buffer[:count])
            elif stat.S_ISDIR(before.st_mode) and (path / ".git").exists():
                digest.update(b"submodule\0")
                digest.update(repository_snapshot_id(path).encode("ascii"))
            else:
                digest.update(b"other\0")
            after = path.lstat()
        except OSError as exc:
            raise RepoPlanValidationError("Cannot verify changed repository source") from exc
        if not _same_source_file(before, after):
            raise RepoPlanValidationError("Repository source changed during snapshot verification")
    return digest.hexdigest()
