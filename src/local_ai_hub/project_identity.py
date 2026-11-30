from __future__ import annotations

import hashlib
import json
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
import os
=======
>>>>>>> origin/feat/native-desktop-hub
from pathlib import Path
=======
import os
from pathlib import Path
import stat
>>>>>>> codex/pr9-v4-snapshot
=======
import os
from pathlib import Path
import stat
>>>>>>> codex/pr9-v4-clean-publish
=======
import os
from pathlib import Path
import stat
>>>>>>> codex/pr9-v4-completion
=======
import os
from pathlib import Path
import stat
>>>>>>> codex/pr9-v4-final-publish-20261130
import subprocess
import uuid

_GIT_PROJECT_ID_KEY = "local-ai-hub.project-id"


def read_git_project_id(repo_root: str | Path) -> str | None:
    root = Path(repo_root).expanduser().resolve(strict=True)
    git_marker = root / ".git"
    if not git_marker.exists() and not git_marker.is_symlink():
        return None
    from .process_utils import clean_git_env, hidden_run_kwargs

    try:
        result = subprocess.run(
            ["git", "-C", str(root), "config", "--local", "--get", _GIT_PROJECT_ID_KEY],
            capture_output=True, text=True, timeout=2.0, env=clean_git_env(), **hidden_run_kwargs(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("Git project identity could not be read") from exc
    if result.returncode == 1:
        return None
    if result.returncode != 0:
        raise ValueError("Git project identity could not be read")
    try:
        project_id = result.stdout.strip()
        if str(uuid.UUID(project_id)) != project_id.lower():
            raise ValueError
    except (TypeError, ValueError) as exc:
        raise ValueError("Git project identity is invalid") from exc
    return project_id.lower()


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
    existing = read_git_project_id(root)
    if existing is not None:
        if existing != canonical_id:
            raise ValueError("Git project identity conflicts with project manifest")
        return
    from .process_utils import clean_git_env, hidden_run_kwargs

    try:
        subprocess.run(
            ["git", "-C", str(root), "config", "--local", "--replace-all", _GIT_PROJECT_ID_KEY, canonical_id],
            capture_output=True, text=True, timeout=2.0, env=clean_git_env(), **hidden_run_kwargs(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError("Git project identity could not be saved") from exc
    if read_git_project_id(root) != canonical_id:
        raise ValueError("Git project identity could not be saved")

def project_scope_id(repo_root: str | Path) -> str:
    """Return the stable manifest identity; non-project workspaces stay path-local."""
    root = Path(repo_root).expanduser().resolve(strict=True)
    manifest_path = root / ".local-ai-hub" / "project.json"
    if manifest_path.is_symlink():
        raise ValueError("project manifest must not be a symlink")
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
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
        git_project_id = read_git_project_id(root)
        if git_project_id is not None and git_project_id != project_id:
            raise ValueError("Git project identity conflicts with project manifest")
        return project_id
    # A Git checkout must be enrolled by the one-time update migration before
    # project-scoped state can be read or written. A path-derived identity here
    # silently splits one repository into different projects after relocation.
    git_marker = root / ".git"
    if git_marker.exists() or git_marker.is_symlink():
        project_id = read_git_project_id(root)
        if project_id is not None:
            return project_id
        raise ValueError("Git checkout has no migrated stable project_id")
    local_key = str(root).casefold().encode("utf-8")
    return f"local:{hashlib.sha256(local_key).hexdigest()}"


def worktree_scope_id(repo_root: str | Path) -> str:
    """Return a local-only scope for runtime work tied to one checkout path."""
    root = Path(repo_root).expanduser().resolve(strict=True)
    return hashlib.sha256(str(root).casefold().encode("utf-8")).hexdigest()


<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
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


=======
>>>>>>> origin/feat/native-desktop-hub
def repository_snapshot_id(repo_root: str | Path) -> str:
    """Return a local fence identity for HEAD and dirty source content."""
    root = Path(repo_root).expanduser().resolve(strict=True)
    from .repo_knowledge import _git_checkout_generation
    from .process_utils import clean_git_env, hidden_run_kwargs
    from .repo_plan.schema_validation import RepoPlanValidationError

    generation = _git_checkout_generation(root)
    revision = generation[2] if generation is not None else None
<<<<<<< HEAD
<<<<<<< HEAD
    encoded = json.dumps(revision, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()
=======
=======
>>>>>>> codex/pr9-v4-clean-publish
def repository_snapshot_id(repo_root: str | Path) -> str:
    """Return a local fence identity for HEAD and dirty source content."""
    root = Path(repo_root).expanduser().resolve(strict=True)
    from .repo_knowledge import _git_checkout_generation
    from .process_utils import clean_git_env, hidden_run_kwargs
    from .repo_plan.schema_validation import RepoPlanValidationError

    generation = _git_checkout_generation(root)
    revision = generation[2] if generation is not None else None
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
    digest = hashlib.sha256(json.dumps(revision, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    if generation is None:
        return digest.hexdigest()
    base = ["git", "-C", str(root)]
    canonical_state_exclusions = [
        ":(exclude).local-ai-hub/agent-os/**",
        ":(exclude).local-ai-hub/plans/**",
    ]
    untracked_exclusions = [*canonical_state_exclusions, ":(exclude).serena/**"]
    try:
        diff_args = [*base, "diff", "--name-only", "--no-renames", "-z", "--ignore-submodules=none"]
        if revision and revision != "unborn":
            diff_args.append("HEAD")
        else:
            diff_args.append("--cached")
        diffs = [subprocess.run(
            [*diff_args, "--", ".", *canonical_state_exclusions], capture_output=True, timeout=10.0,
            env=clean_git_env(), **hidden_run_kwargs(),
        )]
        if revision == "unborn":
            diffs.append(subprocess.run(
                [*base, "diff", "--name-only", "--no-renames", "-z", "--", ".", *canonical_state_exclusions],
                capture_output=True, timeout=10.0, env=clean_git_env(), **hidden_run_kwargs(),
            ))
        untracked = subprocess.run(
            [*base, "ls-files", "--others", "--exclude-standard", "-z", "--", ".", *untracked_exclusions],
            capture_output=True, timeout=10.0, env=clean_git_env(), **hidden_run_kwargs(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RepoPlanValidationError("Cannot verify repository source snapshot") from exc
    if any(diff.returncode != 0 for diff in diffs) or untracked.returncode != 0:
        raise RepoPlanValidationError("Cannot verify repository source snapshot")
    untracked_paths = {path for path in untracked.stdout.split(b"\0") if path}
    dirty_paths = untracked_paths | {
        path for diff in diffs for path in diff.stdout.split(b"\0") if path
    }
    if len(dirty_paths) > 100_000:
        raise RepoPlanValidationError("Dirty repository source inventory exceeds its bound")
    for raw_path in sorted(dirty_paths):
        path = Path(root, os.fsdecode(raw_path))
        name = path.name.casefold()
        if raw_path in untracked_paths and any(
            name.endswith(ext) or f"{ext}." in name or f"{ext}-" in name
            for ext in (".sqlite", ".sqlite3", ".db")
        ):
            continue  # Local projections and their sidecars are not source snapshots.
        digest.update(b"\0dirty-path\0")
        digest.update(raw_path)
        digest.update(b"\0")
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
                    for chunk in iter(lambda: source.read(1024 * 1024), b""):
                        digest.update(chunk)
            elif stat.S_ISDIR(before.st_mode) and (path / ".git").exists():
                digest.update(b"submodule\0")
                digest.update(repository_snapshot_id(path).encode("ascii"))
            else:
                digest.update(b"other\0")
            after = path.lstat()
        except OSError as exc:
            raise RepoPlanValidationError("Cannot verify changed repository source") from exc
        if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_mode) != (
            after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_mode
        ):
            raise RepoPlanValidationError("Repository source changed during snapshot verification")
    return digest.hexdigest()
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-clean-publish
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
