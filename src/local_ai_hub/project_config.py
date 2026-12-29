"""Typed, bounded project configuration and evidence-bound path hints."""

from __future__ import annotations

import base64
import fnmatch
import hashlib
import json
import math
import os
import stat
import re
import sqlite3
import subprocess
import tempfile
import threading
import tomllib
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, fields, is_dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal, Mapping

from .process_utils import clean_git_env, hidden_run_kwargs, run_hidden
from .sqlite_support import connect_sqlite


_MAX_CONFIG_BYTES = 256 * 1024
_MAX_RELATIVE_PATH = 1024
_MAX_PATH_OVERRIDES = 512
_MAX_HINTS_PER_SCOPE = 256
_MAX_HINTS_PER_PROJECT = 4096
_MAX_REQUEST_PATH_HINTS = 64
_GIT_TIMEOUT_SECONDS = 1.5
_GIT_HEAD_MAX_BYTES = 1024
_PHASES = frozenset({"rag", "call_graph", "modules"})
_PATH_POLICY_PHASES = _PHASES | {"search", "repository_search", "preprocess", "test"}
_MODEL_PROFILES = frozenset({"cpu", "integrated", "low", "balanced", "medium", "high", "max"})
_ENV_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ENV_REFERENCE = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")
_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$")
_EXTENSION = re.compile(r"^\.[a-z0-9][a-z0-9._+-]{0,15}$")
_PROJECT_CONFIG = ".local-ai.toml"
_WORKTREE_OVERRIDE = ".local-ai.worktree.toml"
_LOCAL_CONFIG_FILES = frozenset({_PROJECT_CONFIG, _WORKTREE_OVERRIDE})
_COMMON_DIR_UNSET = object()
_PROJECT_LAYER_UNSET = object()
_PROJECT_CONFIG_WRITE_LOCK = threading.Lock()
_TOP_LEVEL = frozenset(
    {
        "exclude_paths",
        "force_include_paths",
        "path_overrides",
        "preprocess",
        "custom_extensions",
        "file_limits",
        "skip_phases",
        "commands",
        "affected_tests_mapping",
        "verified_execution_exclusions",
        "env",
        "verification_rules",
        "pinned_context",
        "entry_points",
        "shared_path_hints",
        "retrieval_weights",
        "project_type",
        "solution_path",
        "language_overrides",
        "model_profile",
        "system_prompt_prefix",
        "shared_namespace",
        "workspace",
    }
)


class ProjectConfigError(ValueError):
    """Invalid project configuration with a safe, machine-readable reason."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _validate_workspace_relative_path(value: object) -> str:
    if not isinstance(value, str):
        raise ProjectConfigError("invalid_config")
    path = value.strip()
    if (
        not path
        or len(path) > _MAX_RELATIVE_PATH
        or "\\" in path
        or path.startswith("/")
        or re.match(r"^[A-Za-z]:", path)
        or ":" in path
        or any(ord(char) < 32 for char in path)
        or any(segment in {"", ".", ".."} for segment in path.split("/"))
    ):
        raise ProjectConfigError("invalid_config")
    return path


def validate_document_language(value: Any) -> str | None:
    if value is None:
        return None
    if (type(value) is not str or value != value.strip()
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}", value)
            or value.casefold() in {"*", "auto", "default", "unknown", "unspecified", "none"}):
        raise ValueError("document language must be an explicit, qualified language identifier")
    return value


def _preprocess_document_languages(value: Any) -> dict[str, str]:
    if not isinstance(value, dict) or len(value) > 4096:
        raise ProjectConfigError("invalid_config")
    labels: dict[str, str] = {}
    seen: set[str] = set()
    for path, language in value.items():
        relative = _validate_workspace_relative_path(path)
        key = os.path.normcase(relative)
        if relative != path or any(char in relative for char in "*?[]") or key in seen:
            raise ProjectConfigError("invalid_config")
        try:
            label = validate_document_language(language)
        except ValueError as exc:
            raise ProjectConfigError("invalid_config") from exc
        if label is None:
            raise ProjectConfigError("invalid_config")
        labels[relative] = label
        seen.add(key)
    return labels


@dataclass(frozen=True)
class CommandDefinition:
    argv: tuple[str, ...]
    description: str = ""
    env_references: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "argv", _freeze(self.argv))
        object.__setattr__(self, "env_references", _freeze(self.env_references))


@dataclass(frozen=True)
class WorkspaceSettings:
    plans_dir: str = ".local-ai-hub/plans"
    specs_dir: str = "docs/superpowers/specs"
    decisions_dir: str = ".local-ai-hub/decisions"
    knowledge_dir: str = ".local-ai-hub/knowledge"
    local_dir: str = ".local-ai-hub/local"
    intents_dir: str = ".local-ai-hub/local/intents"

    def __post_init__(self) -> None:
        for name in ("plans_dir", "specs_dir", "decisions_dir", "knowledge_dir", "local_dir", "intents_dir"):
            object.__setattr__(self, name, _validate_workspace_relative_path(getattr(self, name)))


@dataclass(frozen=True)
class ProjectSettings:
    exclude_paths: tuple[str, ...] = ()
    force_include_paths: tuple[str, ...] = ()
    path_overrides: Mapping[str, str] = field(default_factory=dict)
    preprocess_exclude_paths: tuple[str, ...] = ()
    text_extensions: tuple[str, ...] = ()
    binary_extensions: tuple[str, ...] = ()
    max_file_size_bytes: int | None = None
    skip_phases: tuple[str, ...] = ()
    commands: Mapping[str, str | CommandDefinition] = field(default_factory=dict)
    affected_tests_mapping: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    verified_execution_exclusions: tuple[Mapping[str, str], ...] = ()
    env_references: Mapping[str, str] = field(default_factory=dict)
    verification_rules: Mapping[str, bool | tuple[str, ...]] = field(default_factory=dict)
    pinned_context: tuple[str, ...] = ()
    entry_points: tuple[str, ...] = ()
    retrieval_weights: Mapping[str, float] = field(default_factory=dict)
    project_type: str | None = None
    solution_path: str | None = None
    language_overrides: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    model_profile: str = "balanced"
    system_prompt_prefix: str | None = None
    shared_namespace: str | None = None
    workspace: WorkspaceSettings = field(default_factory=WorkspaceSettings)
    env: Mapping[str, str] = field(default_factory=dict, repr=False)
    shared_path_hints: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    preprocess_document_languages: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in (
            "exclude_paths",
            "force_include_paths",
            "preprocess_exclude_paths",
            "text_extensions",
            "binary_extensions",
            "skip_phases",
            "pinned_context",
            "entry_points",
        ):
            object.__setattr__(self, name, _freeze(getattr(self, name)))
        for name in (
            "commands",
            "path_overrides",
            "affected_tests_mapping",
            "env",
            "env_references",
            "verification_rules",
            "retrieval_weights",
            "shared_path_hints",
            "language_overrides",
            "verified_execution_exclusions",
            "preprocess_document_languages",
        ):
            object.__setattr__(self, name, _freeze(getattr(self, name)))


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    return value


def _canonical(value: Any) -> Any:
    if is_dataclass(value):
        return {
            item.name: _canonical(getattr(value, item.name))
            for item in fields(value)
        }
    if isinstance(value, Mapping):
        return {key: _canonical(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_canonical(item) for item in value]
    return value


def _json_compatible(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float) and math.isfinite(value):
        return value
    if isinstance(value, list):
        return [_json_compatible(item) for item in value]
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        return {key: _json_compatible(item) for key, item in value.items()}
    raise ProjectConfigError("invalid_config")


@dataclass(frozen=True)
class ProjectConfigResolution:
    settings: ProjectSettings
    active_sources: tuple[str, ...]
    error_codes: tuple[str, ...]
    config_digest: str


_ConfigFileSignature = tuple[Any, ...]
_MISSING_CONFIG_SIGNATURE = ("missing",)


def _config_file_change_time(path: Path, info: os.stat_result) -> int | None:
    if os.name == "nt" and stat.S_ISREG(info.st_mode):
        # Windows st_ctime_ns is birth time, not the last metadata change.
        from .repo_tools_search_backend import RepoToolsSearchBackendMixin

        observed = RepoToolsSearchBackendMixin._windows_change_time(path)
        return observed if type(observed) is int and observed > 0 else None
    return info.st_ctime_ns


def _config_file_signature(path: Path) -> _ConfigFileSignature | None:
    """Cheap identity of the observed file; None means freshness is unknown."""
    def identity(info: os.stat_result) -> tuple[int, ...]:
        return (info.st_dev, info.st_ino, info.st_mode, info.st_size,
                info.st_mtime_ns, info.st_ctime_ns,
                getattr(info, "st_file_attributes", 0))

    try:
        link = path.lstat()
    except FileNotFoundError:
        return _MISSING_CONFIG_SIGNATURE
    except (OSError, RuntimeError):
        return None
    try:
        redirected = stat.S_ISLNK(link.st_mode) or bool(
            getattr(link, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        )
        info = path.stat() if redirected else link
        if not link.st_ino or not info.st_ino:
            return None
        change_time = _config_file_change_time(path, info)
        if change_time is None:
            return None
        link_identity = identity(link)
        observed = identity(info) if redirected else link_identity
        if os.name == "nt" and stat.S_ISREG(info.st_mode):
            # Bind the native path observation to the same stat identity.
            if identity(path.stat() if redirected else path.lstat()) != observed:
                return None
        if redirected and identity(path.lstat()) != link_identity:
            return None
        return ("present", link_identity, observed, change_time)
    except (OSError, RuntimeError):
        # A dangling/unreadable redirect is not a confirmed missing layer.
        return None


_ConfigSnapshot = tuple[tuple[Path, _ConfigFileSignature | None], ...]


def _known_config_snapshot(snapshot: _ConfigSnapshot) -> bool:
    return bool(snapshot) and all(signature is not None for _, signature in snapshot)


@dataclass(frozen=True)
class ProjectContext:
    """Resolved project settings and repo-scoped hint access for adapters."""

    root: Path
    resolution: ProjectConfigResolution
    _hint_store: ProjectPathHintStore = field(repr=False, compare=False)
    _coordination_ready: bool = field(default=True, repr=False)
    _config_snapshot: _ConfigSnapshot = field(default=(), repr=False, compare=False)

    def config_is_current(self) -> bool:
        return _known_config_snapshot(self._config_snapshot) and all(
            _config_file_signature(path) == signature for path, signature in self._config_snapshot
        )

    @property
    def settings(self) -> ProjectSettings:
        return self.resolution.settings

    @property
    def config_digest(self) -> str:
        return self.resolution.config_digest

    @property
    def coordination_id(self) -> str | None:
        """Server-derived repository namespace; never a filesystem root.

        Reuse the existing git-common/namespace identity without opening a
        database. Invalid configuration must not silently join a default
        namespace when a caller expected a different scope.
        """
        if self.resolution.error_codes or not self._coordination_ready:
            return None
        return self._hint_store.project_id

    def path_hints(
        self, *, purpose: str, scope: str, repository_revision: str | Callable[[], str]
    ) -> tuple[PathHint, ...]:
        return self._hint_store.find(
            purpose=purpose,
            scope=scope,
            repository_revision=repository_revision,
            config_digest=self.config_digest,
        )

    def prioritize_paths(
        self,
        candidates: list[str] | tuple[str, ...],
        *,
        purpose: str,
        scope: str,
        repository_revision: str | Callable[[], str],
        path_hints: list[PathHint] | tuple[PathHint, ...] = (),
    ) -> PathHintUsage:
        """Rank candidates by curated purpose-specific, entrypoint, request, then learned hints."""
        configured_hints = tuple(
            PathHint(path=path, purpose=purpose, scope=scope)
            for path in self.settings.entry_points
        )
        shared_hints = tuple(
            PathHint(path=path, purpose=purpose, scope=scope)
            for path in self.settings.shared_path_hints.get(purpose, ())
        )
        request_hints = tuple(
            hint
            for hint in path_hints[:_MAX_REQUEST_PATH_HINTS]
            if isinstance(hint, PathHint)
        )
        if callable(repository_revision) and any(hint.repository_revision for hint in request_hints):
            repository_revision = repository_revision()
        saved_hints = self.path_hints(
            purpose=purpose,
            scope=scope,
            repository_revision=repository_revision,
        )
        if callable(repository_revision):
            repository_revision = (saved_hints[0].repository_revision or "") if saved_hints else ""
        ordered = tuple(candidates)
        hints_available = bool(shared_hints or configured_hints or request_hints or saved_hints)
        hint_used = False
        for hints, learned in (
            (saved_hints, True),
            (request_hints, False),
            (configured_hints, False),
            (shared_hints, False),
        ):
            if not hints:
                continue
            usage = prioritize_paths_with_hints(
                self.root,
                ordered,
                hints,
                purpose=purpose,
                scope=scope,
                repository_revision=repository_revision,
                config_digest=self.config_digest,
                learned=learned,
            )
            ordered = usage.paths
            hint_used = hint_used or usage.hint_used
        return PathHintUsage(
            paths=ordered,
            hint_used=hint_used,
            fallback_used=hints_available and not hint_used,
            hint_helped=None,
        )

    def save_path_hint(self, hint: PathHint) -> None:
        self._hint_store.add(hint)


@dataclass(frozen=True)
class PathHint:
    path: str
    purpose: str
    scope: str
    evidence_id: str | None = None
    provenance: str | None = None
    repository_revision: str | None = None
    config_digest: str | None = None
    expires_at: str | None = None


@dataclass(frozen=True)
class PathHintUsage:
    paths: tuple[str, ...]
    hint_used: bool
    fallback_used: bool
    hint_helped: None = None

    def telemetry_metadata(self) -> dict[str, bool | None]:
        """Return path-free fields safe for aggregate telemetry."""
        return {
            "hint_used": self.hint_used is True,
            "fallback_used": self.fallback_used is True,
            "hint_helped": None,
        }


def _is_redirecting_link(path: Path) -> bool:
    """Return whether a path is a symlink or another filesystem reparse point."""
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        # An inaccessible path is not safe for the metadata-only fast path.
        return True
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return stat.S_ISLNK(metadata.st_mode) or bool(
        getattr(metadata, "st_file_attributes", 0) & reparse_flag
    )


_MEMORY_LOOKUP_ROOT: ContextVar[Path | None] = ContextVar("memory_lookup_root", default=None)


@contextmanager
def memory_project_lookup(root: str) -> Iterator[None]:
    """Limit negative Git discovery to this memory lookup and its exact project."""
    token = _MEMORY_LOOKUP_ROOT.set(Path(root) if root else None)
    try:
        yield
    finally:
        _MEMORY_LOOKUP_ROOT.reset(token)


def _git_metadata_absent(root: Path) -> bool:
    # Git discovery also checks ancestors and bare repositories. Recheck on
    # every call so a newly initialized checkout is visible within the lookup.
    try:
        physical = root.resolve(strict=True)
        for directory in (physical, *physical.parents):
            for name in (".git", "HEAD"):
                try:
                    (directory / name).lstat()
                except FileNotFoundError:
                    continue
                return False
    except (OSError, RuntimeError):
        return False
    return True


def _git_common_dir(root: Path) -> Path | None:
    """Return the common directory, delegating unusual Git layouts to Git."""
    if root == _MEMORY_LOOKUP_ROOT.get() and _git_metadata_absent(root):
        return None
    marker = root / ".git"
    commondir = marker / "commondir"
    # Standard linked worktrees carry a gitdir pointer and a reciprocal
    # gitdir file. Validate both before using the common repository identity.
    # Unusual layouts continue through Git's authoritative resolver.
    if not _is_redirecting_link(marker) and marker.is_file():
        try:
            def read_pointer(path: Path) -> str:
                if _is_redirecting_link(path) or not path.is_file():
                    raise ValueError("invalid Git pointer")
                with path.open("rb") as stream:
                    raw = stream.read(4097)
                if len(raw) > 4096:
                    raise ValueError("oversized Git pointer")
                return raw.decode("utf-8").strip()

            pointer = read_pointer(marker)
            if not pointer.startswith("gitdir: ") or "\n" in pointer or "\r" in pointer:
                raise ValueError("invalid Git worktree pointer")
            git_dir = (root / pointer[8:]).resolve(strict=True)
            if git_dir.parent.name != "worktrees" or _is_redirecting_link(git_dir):
                raise ValueError("nonstandard Git worktree directory")
            common = (git_dir / read_pointer(git_dir / "commondir")).resolve(strict=True)
            backlink = (git_dir / read_pointer(git_dir / "gitdir")).resolve(strict=True)
            if (common == git_dir.parent.parent and common.name == ".git"
                    and backlink == marker.resolve(strict=True)
                    and _git_common_dir(common.parent) == common):
                return common
        except (OSError, RuntimeError, UnicodeError, ValueError):
            pass
    if (not _is_redirecting_link(marker) and marker.is_dir()
            and not commondir.exists() and not _is_redirecting_link(commondir)):
        # A normal repository's common directory is its real .git directory.
        # Resolve this without spawning Git: repeated identity checks during a
        # staged commit must not become unavailable under Windows process load.
        metadata = (
            marker / "HEAD", marker / "config", marker / "objects",
            marker / "refs", marker / "refs" / "heads",
        )
        if (all(not _is_redirecting_link(path) for path in metadata)
                and metadata[0].is_file() and metadata[1].is_file()
                and metadata[2].is_dir() and metadata[3].is_dir()
                and metadata[4].is_dir()):
            try:
                head = (
                    metadata[0].read_text(encoding="ascii").strip()
                    if metadata[0].stat().st_size <= _GIT_HEAD_MAX_BYTES
                    else ""
                )
                # Only skip Git for the two HEAD forms used by an ordinary
                # repository. Unusual or malformed metadata stays on the
                # authoritative rev-parse path.
                symbolic = re.fullmatch(r"ref: refs/heads/[A-Za-z0-9._/-]+", head)
                detached = re.fullmatch(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})", head)
                branch = head.removeprefix("ref: refs/heads/")
                valid_branch = bool(
                    symbolic
                    and all(
                        part and part not in {".", ".."} and not part.startswith(".")
                        and not part.endswith(".lock")
                        for part in branch.split("/")
                    )
                    and branch != "@"
                    and ".." not in branch
                    and "@{" not in branch
                    and not branch.endswith(("/", "."))
                )
                config = (metadata[1].read_text(encoding="utf-8")
                          if metadata[1].stat().st_size <= 64 * 1024 else "")
                config_lines = [line.strip() for line in config.splitlines()
                                if line.strip() and not line.lstrip().startswith(("#", ";"))]
                config_sections = {
                    line for line in config_lines
                    if re.fullmatch(
                        r'\[[A-Za-z][A-Za-z0-9-]*(?:\.[A-Za-z0-9][A-Za-z0-9.-]*)?'
                        r'(?:\s+"(?:[^"\\\r\n]|\\.)*")?\]',
                        line,
                    )
                }
                config_valid = bool(
                    "[core]" in config_sections
                    and all(
                        line in config_sections
                        or re.fullmatch(r"[A-Za-z][A-Za-z0-9.-]*(?:\s*=\s*.*)?", line)
                        for line in config_lines
                    )
                )
                if (valid_branch or detached) and config_valid:
                    return marker.resolve(strict=True)
            except (OSError, RuntimeError, UnicodeError):
                pass

    kwargs: dict[str, Any] = {
        "cwd": str(root),
        "env": clean_git_env(),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.DEVNULL,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": _GIT_TIMEOUT_SECONDS,
        "check": False,
        "max_output_bytes": 8_000,
        **hidden_run_kwargs(),
    }
    try:
        result = run_hidden(
            ["git", "rev-parse", "--git-common-dir"], **kwargs
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if (result.returncode != 0 or not result.stdout.strip()
            or getattr(result, "stdout_truncated", False)
            or getattr(result, "stderr_truncated", False)):
        return None
    candidate = Path(result.stdout.strip())
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        return candidate.resolve(strict=False)
    except (OSError, RuntimeError):
        return None


def _git_primary_worktree_root(root: Path, common_dir: Path | None) -> Path | None:
    """Find primary worktree without assuming the Git directory layout."""
    if common_dir is None:
        return None

    def _points_to_common_dir(worktree: Path) -> bool:
        git_marker = worktree / ".git"
        try:
            if git_marker.is_dir():
                return git_marker.resolve(strict=False) == common_dir
            if git_marker.is_file():
                marker = git_marker.read_text(encoding="utf-8", errors="replace")[:1024]
                prefix, separator, raw_path = marker.partition(":")
                if prefix.strip().lower() != "gitdir" or not separator:
                    return False
                git_dir = Path(raw_path.strip())
                if not git_dir.is_absolute():
                    git_dir = worktree / git_dir
                return git_dir.resolve(strict=False) == common_dir
        except (OSError, RuntimeError, ValueError):
            return False
        return False

    try:
        resolved_root = root.resolve(strict=True)
        if _points_to_common_dir(resolved_root):
            return resolved_root
    except (OSError, RuntimeError):
        return None

    if common_dir.name.lower() == ".git":
        candidate = common_dir.parent
        if _points_to_common_dir(candidate):
            return candidate

    kwargs: dict[str, Any] = {
        "cwd": str(root),
        "env": clean_git_env(),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.DEVNULL,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": _GIT_TIMEOUT_SECONDS,
        "check": False,
        "max_output_bytes": 1_000_000,
        **hidden_run_kwargs(),
    }
    try:
        result = run_hidden(["git", "worktree", "list", "--porcelain"], **kwargs)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if (result.returncode != 0 or getattr(result, "stdout_truncated", False)
            or getattr(result, "stderr_truncated", False)):
        return None
    for line in result.stdout.splitlines():
        if not line.startswith("worktree "):
            continue
        candidate = Path(line[len("worktree ") :].strip())
        if _points_to_common_dir(candidate):
            try:
                return candidate.resolve(strict=True)
            except (OSError, RuntimeError):
                continue
    return None


def _merge(base: dict[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), Mapping):
            merged[key] = _merge(dict(merged[key]), value)
        else:
            merged[key] = value
    return merged


def _canonicalize_path_override_keys(layer: dict[str, Any]) -> dict[str, Any]:
    overrides = layer.get("path_overrides")
    if not isinstance(overrides, dict):
        return layer
    canonical: dict[str, Any] = {}
    for pattern, action in overrides.items():
        _, key = _normalize_glob_values("", _relative_pattern(pattern))
        if key in canonical:
            raise ProjectConfigError("invalid_config")
        canonical[key] = action
    layer["path_overrides"] = canonical
    return layer


def _relative_pattern(value: Any) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > _MAX_RELATIVE_PATH
        or any(not character.isprintable() for character in value)
    ):
        raise ProjectConfigError("invalid_config")
    value = value.strip().replace("\\", "/")
    if value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        raise ProjectConfigError("invalid_config")
    parts = value.split("/")
    if any(part in {"..", "."} for part in parts):
        raise ProjectConfigError("invalid_config")
    return "/".join(part for part in parts if part)


def _string_list(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ProjectConfigError("invalid_config")
    return tuple(_relative_pattern(item) for item in value)


def _literal_path_list(value: Any) -> tuple[str, ...]:
    paths = _string_list(value)
    if any(any(character in path for character in "*?[]") for path in paths):
        raise ProjectConfigError("invalid_config")
    return paths


def _extensions(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ProjectConfigError("invalid_config")
    result: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ProjectConfigError("invalid_config")
        extension = item.lower()
        if not _EXTENSION.fullmatch(extension):
            raise ProjectConfigError("invalid_config")
        result.append(extension)
    if len(result) != len(set(result)):
        raise ProjectConfigError("invalid_config")
    return tuple(result)


def _has_extension(path: str | os.PathLike[str], extensions: tuple[str, ...]) -> bool:
    """Match configured extensions against full names, including compound suffixes."""
    name = Path(path).name.casefold()
    return any(name.endswith(extension.casefold()) for extension in extensions)


def custom_extension_kind(
    path: str | os.PathLike[str],
    settings: ProjectSettings,
    *,
    language: str | None = None,
) -> Literal["text", "binary"] | None:
    """Classify configured custom extensions for reader and indexer consumers."""
    if _has_extension(path, settings.binary_extensions):
        return "binary"
    text_extensions = list(settings.text_extensions)
    if language is not None:
        override = settings.language_overrides.get(language, {})
        override_extensions = override.get("text_extensions", ())
        if isinstance(override_extensions, (tuple, list)):
            text_extensions.extend(
                item for item in override_extensions if isinstance(item, str)
            )
    if _has_extension(path, tuple(text_extensions)):
        return "text"
    return None


def _validate_command(value: Any) -> str | CommandDefinition:
    if isinstance(value, str):
        if not value.strip() or len(value) > 4096:
            raise ProjectConfigError("invalid_config")
        return value
    if not isinstance(value, dict) or set(value) - {"argv", "description", "env"}:
        raise ProjectConfigError("invalid_config")
    argv = value.get("argv")
    if (
        not isinstance(argv, list)
        or not argv
        or any(not isinstance(arg, str) or len(arg) > 1024 for arg in argv)
    ):
        raise ProjectConfigError("invalid_config")
    description = value.get("description", "")
    if not isinstance(description, str) or len(description) > 500:
        raise ProjectConfigError("invalid_config")
    env = value.get("env", {})
    if not isinstance(env, dict):
        raise ProjectConfigError("invalid_config")
    checked_env = _env_references(env)
    return CommandDefinition(tuple(argv), description, checked_env)


def _env_references(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        raise ProjectConfigError("invalid_config")
    result: dict[str, str] = {}
    for key, item in value.items():
        match = _ENV_REFERENCE.fullmatch(item) if isinstance(item, str) else None
        if not isinstance(key, str) or not _KEY.fullmatch(key) or match is None:
            raise ProjectConfigError("invalid_config")
        result[key] = match.group(1)
    return result


def _environment_values(value: Any) -> tuple[dict[str, str], dict[str, str]]:
    if not isinstance(value, dict):
        raise ProjectConfigError("invalid_config")
    values: dict[str, str] = {}
    references: dict[str, str] = {}
    for key, item in value.items():
        if (
            not isinstance(key, str)
            or not _ENV_KEY.fullmatch(key)
            or not isinstance(item, str)
        ):
            raise ProjectConfigError("invalid_config")
        match = _ENV_REFERENCE.fullmatch(item)
        if match is not None:
            references[key] = match.group(1)
        elif "${" in item:
            raise ProjectConfigError("invalid_config")
        else:
            values[key] = item
    return values, references


def _normalize(
    data: dict[str, Any], *, require_verification_commands: bool = True
) -> ProjectSettings:
    if set(data) - _TOP_LEVEL:
        raise ProjectConfigError("invalid_config")
    workspace_data = data.get("workspace", {})
    if not isinstance(workspace_data, dict):
        raise ProjectConfigError("invalid_config")
    _ALLOWED_WORKSPACE = {"plans_dir", "specs_dir", "decisions_dir", "knowledge_dir", "local_dir", "intents_dir"}
    if set(workspace_data) - _ALLOWED_WORKSPACE:
        raise ProjectConfigError("invalid_config")
    ws_args: dict[str, str] = {}
    for k, v in workspace_data.items():
        ws_args[k] = _validate_workspace_relative_path(v)
    workspace_obj = WorkspaceSettings(**ws_args)

    preprocess = data.get("preprocess", {})
    extensions = data.get("custom_extensions", {})
    limits = data.get("file_limits", {})
    for name, value in (
        ("preprocess", preprocess),
        ("custom_extensions", extensions),
        ("file_limits", limits),
    ):
        if not isinstance(value, dict):
            raise ProjectConfigError("invalid_config")
    if set(preprocess) - {"exclude_paths", "document_languages"}:
        raise ProjectConfigError("invalid_config")
    if set(extensions) - {"text", "binary"} or set(limits) - {"max_file_size_bytes"}:
        raise ProjectConfigError("invalid_config")

    text_extensions = _extensions(extensions.get("text", []))
    binary_extensions = _extensions(extensions.get("binary", []))
    if set(text_extensions) & set(binary_extensions):
        raise ProjectConfigError("invalid_config")

    max_bytes = limits.get("max_file_size_bytes")
    if max_bytes is not None and (
        isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes <= 0
    ):
        raise ProjectConfigError("invalid_config")

    skip = data.get("skip_phases", [])
    if not isinstance(skip, list) or any(
        not isinstance(item, str) or item not in _PHASES for item in skip
    ):
        raise ProjectConfigError("invalid_config")

    commands_value = data.get("commands", {})
    if not isinstance(commands_value, dict):
        raise ProjectConfigError("invalid_config")
    commands: dict[str, Any] = {}
    for name, command in commands_value.items():
        if not isinstance(name, str) or not _KEY.fullmatch(name):
            raise ProjectConfigError("invalid_config")
        commands[name] = _validate_command(command)

    affected_value = data.get("affected_tests_mapping", {})
    if not isinstance(affected_value, dict):
        raise ProjectConfigError("invalid_config")
    affected: dict[str, tuple[str, ...]] = {}
    for source, tests in affected_value.items():
        source = _relative_pattern(source)
        if isinstance(tests, str):
            tests = [tests]
        affected[source] = _string_list(tests)

    execution_exclusions_value = data.get("verified_execution_exclusions", [])
    if not isinstance(execution_exclusions_value, list) or len(execution_exclusions_value) > 128:
        raise ProjectConfigError("invalid_config")
    execution_exclusions: list[dict[str, str]] = []
    execution_exclusion_paths: set[str] = set()
    for item in execution_exclusions_value:
        if not isinstance(item, dict) or set(item) != {"path", "reason", "approved_by", "signature"}:
            raise ProjectConfigError("invalid_config")
        raw_path = item["path"]
        if (not isinstance(raw_path, str) or raw_path != raw_path.strip() or "\\" in raw_path
                or len(raw_path) > 360):
            raise ProjectConfigError("invalid_config")
        path = _literal_path_list([raw_path])[0]
        if path != raw_path:
            raise ProjectConfigError("invalid_config")
        reason = item["reason"]
        if (not isinstance(reason, str) or not reason.strip() or reason != reason.strip()
                or len(reason) > 240 or any(not char.isprintable() for char in reason)):
            raise ProjectConfigError("invalid_config")
        reviewer = item["approved_by"]
        signature = item["signature"]
        if not isinstance(reviewer, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", reviewer):
            raise ProjectConfigError("invalid_config")
        if not isinstance(signature, str):
            raise ProjectConfigError("invalid_config")
        try:
            if len(base64.b64decode(signature, validate=True)) != 64:
                raise ProjectConfigError("invalid_config")
        except (ValueError, TypeError) as exc:
            raise ProjectConfigError("invalid_config") from exc
        if path in execution_exclusion_paths:
            raise ProjectConfigError("invalid_config")
        execution_exclusion_paths.add(path)
        execution_exclusions.append({
            "path": path, "reason": reason, "approved_by": reviewer, "signature": signature,
        })

    rules_value = data.get("verification_rules", {})
    if not isinstance(rules_value, dict):
        raise ProjectConfigError("invalid_config")
    rules: dict[str, Any] = {}
    for name, rule in rules_value.items():
        if not isinstance(name, str) or not _KEY.fullmatch(name):
            raise ProjectConfigError("invalid_config")
        if isinstance(rule, bool):
            if not rule:
                raise ProjectConfigError("invalid_config")
            rules[name] = True
        elif isinstance(rule, list) and rule and all(
            isinstance(item, str) and item.strip() for item in rule
        ):
            rules[name] = tuple(item.strip() for item in rule)
        else:
            raise ProjectConfigError("invalid_config")
    command_aliases = {
        alias
        for rule in rules.values()
        if isinstance(rule, tuple)
        for alias in rule
    }
    if require_verification_commands and not command_aliases.issubset(commands):
        raise ProjectConfigError("invalid_config")

    weights = data.get("retrieval_weights", {})
    if not isinstance(weights, dict):
        raise ProjectConfigError("invalid_config")
    normalized_weights: dict[str, float] = {}
    for name, weight in weights.items():
        if (
            not isinstance(name, str)
            or not _KEY.fullmatch(name)
            or isinstance(weight, bool)
            or not isinstance(weight, (int, float))
            or not math.isfinite(float(weight))
            or not 0.0 <= float(weight) <= 1.0
        ):
            raise ProjectConfigError("invalid_config")
        normalized_weights[name] = float(weight)

    language_overrides = data.get("language_overrides", {})
    if not isinstance(language_overrides, dict) or any(
        not isinstance(name, str)
        or not _KEY.fullmatch(name)
        or not isinstance(value, dict)
        for name, value in language_overrides.items()
    ):
        raise ProjectConfigError("invalid_config")
    normalized_language_overrides: dict[str, dict[str, Any]] = {}
    for name, value in language_overrides.items():
        if set(value) - {"text_extensions"}:
            raise ProjectConfigError("invalid_config")
        override = _json_compatible(value)
        if "text_extensions" in value:
            override_extensions = _extensions(value["text_extensions"])
            if set(override_extensions) & set(binary_extensions):
                raise ProjectConfigError("invalid_config")
            override["text_extensions"] = override_extensions
        normalized_language_overrides[name] = override
    language_overrides = normalized_language_overrides

    path_overrides_value = data.get("path_overrides", {})
    if (
        not isinstance(path_overrides_value, dict)
        or len(path_overrides_value) > _MAX_PATH_OVERRIDES
    ):
        raise ProjectConfigError("invalid_config")
    path_overrides: dict[str, str] = {}
    for pattern, action in path_overrides_value.items():
        if not isinstance(action, str) or action not in {
            "include",
            "exclude",
            "default",
        }:
            raise ProjectConfigError("invalid_config")
        normalized_pattern = _relative_pattern(pattern)
        if normalized_pattern in path_overrides:
            raise ProjectConfigError("invalid_config")
        path_overrides[normalized_pattern] = action

    profile = data.get("model_profile", "balanced")
    if not isinstance(profile, str) or profile not in _MODEL_PROFILES:
        raise ProjectConfigError("invalid_config")
    project_type = data.get("project_type")
    if project_type is not None and (
        not isinstance(project_type, str) or not project_type.strip() or len(project_type) > 100
    ):
        raise ProjectConfigError("invalid_config")
    solution = data.get("solution_path")
    if solution is not None:
        solution = _relative_pattern(solution)
        if any(char in solution for char in "*?[]"):
            raise ProjectConfigError("invalid_config")
    prefix = data.get("system_prompt_prefix")
    if prefix is not None and (not isinstance(prefix, str) or len(prefix) > 4000):
        raise ProjectConfigError("invalid_config")
    namespace = data.get("shared_namespace")
    if namespace is not None and (
        not isinstance(namespace, str) or not _KEY.fullmatch(namespace)
    ):
        raise ProjectConfigError("invalid_config")

    project_env, env_references = _environment_values(data.get("env", {}))

    shared_hints_raw = data.get("shared_path_hints", {})
    if not isinstance(shared_hints_raw, dict) or len(shared_hints_raw) > 64:
        raise ProjectConfigError("invalid_config")
    shared_hints: dict[str, tuple[str, ...]] = {}
    total_hints = 0
    for purpose, paths in shared_hints_raw.items():
        if not isinstance(purpose, str) or not _KEY.fullmatch(purpose):
            raise ProjectConfigError("invalid_config")
        if not isinstance(paths, list) or len(paths) > _MAX_HINTS_PER_SCOPE:
            raise ProjectConfigError("invalid_config")
        normalized = tuple(dict.fromkeys(_literal_path_list(paths)))
        total_hints += len(normalized)
        if total_hints > _MAX_HINTS_PER_SCOPE:
            raise ProjectConfigError("invalid_config")
        shared_hints[purpose] = normalized

    return ProjectSettings(
        exclude_paths=_string_list(data.get("exclude_paths", [])),
        force_include_paths=_string_list(data.get("force_include_paths", [])),
        path_overrides=path_overrides,
        preprocess_exclude_paths=_string_list(preprocess.get("exclude_paths", [])),
        preprocess_document_languages=_preprocess_document_languages(preprocess.get("document_languages", {})),
        text_extensions=text_extensions,
        binary_extensions=binary_extensions,
        max_file_size_bytes=max_bytes,
        skip_phases=tuple(skip),
        commands=commands,
        affected_tests_mapping=affected,
        verified_execution_exclusions=tuple(execution_exclusions),
        env=project_env,
        env_references=env_references,
        verification_rules=rules,
        pinned_context=_literal_path_list(data.get("pinned_context", [])),
        entry_points=_literal_path_list(data.get("entry_points", [])),
        shared_path_hints=shared_hints,
        retrieval_weights=normalized_weights,
        project_type=project_type,
        solution_path=solution,
        language_overrides=dict(language_overrides),
        model_profile=profile,
        system_prompt_prefix=prefix,
        shared_namespace=namespace,
        workspace=workspace_obj,
    )


def _read_layer(safe_file: tuple[Path, int, int]) -> dict[str, Any]:
    path, expected_device, expected_inode = safe_file
    descriptor = -1
    try:
        flags = (
            os.O_RDONLY
            | getattr(os, "O_BINARY", 0)
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_NONBLOCK", 0)
        )
        descriptor = os.open(path, flags)
        stream = os.fdopen(descriptor, "rb")
        descriptor = -1
        with stream:
            opened = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(opened.st_mode)
                or not expected_inode
                or not opened.st_ino
                or (opened.st_dev, opened.st_ino)
                != (expected_device, expected_inode)
            ):
                raise ProjectConfigError("unsafe_config_path")
            if opened.st_size > _MAX_CONFIG_BYTES:
                raise ProjectConfigError("config_too_large")
            raw = stream.read(_MAX_CONFIG_BYTES + 1)
        if len(raw) > _MAX_CONFIG_BYTES:
            raise ProjectConfigError("config_too_large")
        value = tomllib.loads(raw.decode("utf-8"))
    except ProjectConfigError:
        raise
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        raise ProjectConfigError("invalid_toml") from None
    finally:
        if descriptor >= 0:
            try:
                os.close(descriptor)
            except OSError:
                # Preserve the parser's safe fallback if descriptor cleanup itself
                # fails; do not replace the original bounded read error.
                pass
    if not isinstance(value, dict):
        raise ProjectConfigError("invalid_toml")
    return value


def _safe_config_file(path: Path, base: Path) -> tuple[Path, int, int] | None:
    try:
        resolved = path.resolve(strict=True)
        if not resolved.is_relative_to(base.resolve(strict=True)):
            return None
        identity = resolved.stat()
        if not identity.st_ino:
            return None
        if resolved.resolve(strict=True) != resolved:
            return None
        return resolved, identity.st_dev, identity.st_ino
    except (OSError, ValueError, RuntimeError):
        return None


def _digest(settings: ProjectSettings) -> str:
    canonical = _canonical(settings)
    if not settings.preprocess_document_languages:
        canonical.pop("preprocess_document_languages")
    payload = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _read_project_config_bytes(path: Path, root: Path) -> tuple[bytes, int | None]:
    try:
        identity = path.lstat()
    except FileNotFoundError:
        return b"", None
    if not stat.S_ISREG(identity.st_mode):
        raise ProjectConfigError("unsafe_config_path")
    safe_file = _safe_config_file(path, root)
    if safe_file is None:
        raise ProjectConfigError("unsafe_config_path")
    safe_path, device, inode = safe_file
    descriptor = -1
    try:
        descriptor = os.open(
            safe_path,
            os.O_RDONLY | getattr(os, "O_BINARY", 0)
            | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0),
        )
        with os.fdopen(descriptor, "rb") as stream:
            descriptor = -1
            opened = os.fstat(stream.fileno())
            if (not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (device, inode)):
                raise ProjectConfigError("unsafe_config_path")
            if opened.st_size > _MAX_CONFIG_BYTES:
                raise ProjectConfigError("config_too_large")
            raw = stream.read(_MAX_CONFIG_BYTES + 1)
            if len(raw) > _MAX_CONFIG_BYTES:
                raise ProjectConfigError("config_too_large")
            return raw, stat.S_IMODE(opened.st_mode)
    except ProjectConfigError:
        raise
    except OSError:
        raise ProjectConfigError("unsafe_config_path") from None
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _toml_literal(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float) and math.isfinite(value):
        return repr(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_literal(item) for item in value) + "]"
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        return "{ " + ", ".join(
            f"{key if _KEY.fullmatch(key) else json.dumps(key, separators=(',', ':'))} = {_toml_literal(item)}"
            for key, item in value.items()
        ) + " }"
    raise ProjectConfigError("invalid_config")


def _toml_value_end(text: str, start: int) -> tuple[int, list[str]]:
    quote = ""
    depth = 0
    index = start
    comments: list[str] = []
    while index < len(text):
        char = text[index]
        if quote:
            if quote in {"'''", '\"\"\"'}:
                if text.startswith(quote, index):
                    index += 3
                    quote = ""
                    continue
            elif char == quote:
                quote = ""
            elif char == "\\" and quote == '"':
                index += 1
        elif char == "#":
            if depth == 0:
                return index, comments
            line_start = text.rfind("\n", start, index) + 1
            prefix = text[line_start:index]
            indent = prefix[len(prefix.rstrip(" \t")):]
            line_end = text.find("\n", index)
            if line_end < 0:
                line_end = len(text)
            comments.append(indent + text[index:line_end])
            index = line_end
            continue
        elif char == "\n" and depth == 0:
            return index, comments
        elif char in "[{":
            depth += 1
        elif char in "]}" and depth:
            depth -= 1
        elif char in "\"'":
            if text.startswith(char * 3, index):
                quote = char * 3
                index += 2
            else:
                quote = char
        index += 1
    return len(text), comments


def _patch_toml_assignments(text: str, patch: dict[str, Any]) -> str:
    missing: list[str] = []
    for key, value in patch.items():
        match = re.search(rf"(?m)^[ \t]*{re.escape(key)}[ \t]*=[ \t]*", text)
        if match is None:
            if value is not None:
                missing.append(f"{key} = {_toml_literal(value)}\n")
            continue
        start = match.end()
        while start < len(text) and text[start] in " \t":
            start += 1
        end, comments = _toml_value_end(text, start)
        while end > start and text[end - 1] in " \t\r":
            end -= 1
        if value is None:
            line_end = text.find("\n", end)
            line_end = len(text) if line_end < 0 else line_end
            trailing = text[end:line_end].strip()
            if trailing.startswith("#"):
                comments.append(trailing)
            preserved = "".join(f"{comment}\n" for comment in comments)
            next_line = line_end + (line_end < len(text))
            text = text[:match.start()] + preserved + text[next_line:]
            continue
        comment_text = "".join(f"{comment}\n" for comment in comments)
        literal = _toml_literal(value)
        text = text[:match.start()] + comment_text + text[match.start():start] + literal + text[end:]
    if missing:
        prefix = "" if not text or text.endswith("\n") else "\n"
        text += prefix + "".join(missing)
    return text


def _patch_toml_source(raw: bytes, patch: dict[str, Any]) -> bytes:
    text = raw.decode("utf-8") if raw else ""
    root_patch: dict[str, Any] = {}
    missing_tables: dict[str, dict[str, Any]] = {}
    for key, value in patch.items():
        table = re.search(rf"(?m)^[ \t]*\[{re.escape(key)}\][ \t]*(?:#[^\r\n]*)?(?:\r?\n|$)", text)
        if value is None and table:
            next_table = re.search(r"(?m)^[ \t]*\[", text[table.end():])
            end = table.end() + next_table.start() if next_table else len(text)
            comments = "".join(
                line for line in text[table.start():end].splitlines(keepends=True)
                if line.lstrip().startswith("#")
            )
            text = text[:table.start()] + comments + text[end:]
            continue
        if not isinstance(value, dict):
            root_patch[key] = value
            continue
        if table:
            next_table = re.search(r"(?m)^[ \t]*\[", text[table.end():])
            end = table.end() + next_table.start() if next_table else len(text)
            section = _patch_toml_assignments(text[table.end():end], value)
            text = text[:table.end()] + section + text[end:]
        else:
            first_table = re.search(r"(?m)^[ \t]*\[", text)
            top_level_end = first_table.start() if first_table else len(text)
            assignment = re.search(rf"(?m)^[ \t]*{re.escape(key)}[ \t]*=", text[:top_level_end])
            if assignment:
                existing = tomllib.loads(text).get(key, {})
                root_patch[key] = _apply_project_config_patch(existing, value)
            else:
                missing_tables[key] = value
    first_table = re.search(r"(?m)^[ \t]*\[", text)
    top_level_end = first_table.start() if first_table else len(text)
    text = _patch_toml_assignments(text[:top_level_end], root_patch) + text[top_level_end:]
    for table_name, values in missing_tables.items():
        separator = "" if not text else ("" if text.endswith("\n\n") else "\n" if text.endswith("\n") else "\n\n")
        text += separator + f"[{table_name}]\n" + _patch_toml_assignments("", values)
    return text.encode("utf-8")


def _apply_project_config_patch(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in patch.items():
        if value is None:
            result.pop(key, None)
        elif isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _apply_project_config_patch(result[key], value)
        else:
            result[key] = value
    return result


def patch_project_config(
    root: str | os.PathLike[str], *, expected_revision: str, patch: dict[str, Any]
) -> dict[str, Any]:
    """Atomically patch editable project settings using the raw local-file SHA-256."""
    if (not isinstance(expected_revision, str)
            or (expected_revision != "missing" and not re.fullmatch(r"[0-9a-f]{64}", expected_revision))):
        raise ProjectConfigError("invalid_revision")
    if (not isinstance(patch, dict) or not patch
            or set(patch) - {
                "exclude_paths", "force_include_paths", "model_profile", "skip_phases",
                "custom_extensions", "file_limits", "entry_points", "pinned_context",
            }):
        raise ProjectConfigError("invalid_patch")
    try:
        project_root = Path(root).expanduser().resolve(strict=True)
        if not project_root.is_dir():
            raise ProjectConfigError("invalid_root")
    except (OSError, RuntimeError):
        raise ProjectConfigError("invalid_root") from None

    path = project_root / _PROJECT_CONFIG
    with _PROJECT_CONFIG_WRITE_LOCK:
        raw, mode = _read_project_config_bytes(path, project_root)
        current_revision = "missing" if mode is None else hashlib.sha256(raw).hexdigest()
        if expected_revision != current_revision:
            raise ProjectConfigError("revision_conflict")
        try:
            current = tomllib.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, tomllib.TOMLDecodeError):
            raise ProjectConfigError("invalid_toml") from None
        if not isinstance(current, dict):
            raise ProjectConfigError("invalid_toml")

        updated = _apply_project_config_patch(current, patch)
        _normalize(updated, require_verification_commands=False)
        common_dir = _git_common_dir(project_root)
        candidate = _resolve_project_config(
            project_root, common_dir, project_layer_override=updated
        )
        if candidate.error_codes:
            raise ProjectConfigError(candidate.error_codes[0])
        encoded = _patch_toml_source(raw, patch)
        try:
            if tomllib.loads(encoded.decode("utf-8")) != updated:
                raise ProjectConfigError("invalid_config")
        except (UnicodeDecodeError, tomllib.TOMLDecodeError):
            raise ProjectConfigError("invalid_config") from None
        if len(encoded) > _MAX_CONFIG_BYTES:
            raise ProjectConfigError("config_too_large")
        def check_revision() -> None:
            latest, latest_mode = _read_project_config_bytes(path, project_root)
            latest_revision = "missing" if latest_mode is None else hashlib.sha256(latest).hexdigest()
            if latest_revision != current_revision:
                raise ProjectConfigError("revision_conflict")

        if encoded == raw:
            check_revision()
            return {"success": True, "changed": False, "revision": current_revision}

        descriptor, temporary_name = tempfile.mkstemp(
            prefix=".local-ai.toml.", dir=str(project_root)
        )
        temporary = Path(temporary_name)
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(descriptor, mode if mode is not None else 0o600)
            with os.fdopen(descriptor, "wb") as stream:
                descriptor = -1
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            # A different process may have changed the file while the candidate
            # was prepared or flushed. Never publish over that observed revision.
            check_revision()
            os.replace(temporary, path)
            # Replacement has committed. A directory sync failure cannot undo it.
            durability_warning = False
            try:
                _sync_project_config_directory(project_root)
            except OSError:
                durability_warning = True
        except OSError:
            raise ProjectConfigError("config_write_failed") from None
        finally:
            if descriptor >= 0:
                os.close(descriptor)
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass
        invalidate_project_context_cache(project_root)
        return {
            "success": True,
            "changed": True,
            "revision": hashlib.sha256(encoded).hexdigest(),
            **({"durability_warning": "directory_sync_failed"} if durability_warning else {}),
        }


def _sync_project_config_directory(project_root: Path) -> None:
    if os.name != "nt" and hasattr(os, "O_DIRECTORY"):
        directory_fd = os.open(project_root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)


def project_config_metadata_preview(root: str) -> dict[str, Any]:
    """Observe two direct checkout-layer paths without opening TOML or invoking Git."""
    try:
        project_root = Path(root).resolve(strict=True)
        if str(project_root) != root:
            raise ProjectConfigError("root_identity_changed")
        before = project_root.stat()
        if not stat.S_ISDIR(before.st_mode) or not before.st_ino:
            raise ProjectConfigError("invalid_root")

        def layer_state(name: str) -> str:
            try:
                info = (project_root / name).lstat()
            except FileNotFoundError:
                return "missing"
            except (OSError, RuntimeError):
                return "unknown"
            if (not stat.S_ISREG(info.st_mode) or
                    getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)):
                return "nonregular"
            if info.st_size > _MAX_CONFIG_BYTES:
                return "over_limit"
            return "present"

        project_layer = layer_state(_PROJECT_CONFIG)
        worktree_layer = layer_state(".local-ai.worktree.toml")
        after = project_root.stat()
        if (project_root.resolve(strict=True) != project_root or not stat.S_ISDIR(after.st_mode)
                or (after.st_dev, after.st_ino) != (before.st_dev, before.st_ino)):
            raise ProjectConfigError("root_identity_changed")
    except ProjectConfigError:
        raise
    except (OSError, RuntimeError, ValueError):
        raise ProjectConfigError("invalid_root") from None
    return {
        "success": True, "scope": "checkout_config_metadata", "root": root,
        "project_layer": project_layer, "worktree_layer": worktree_layer,
        "effective_settings_checked": False,
    }


def project_config_file_revision(root: str | os.PathLike[str]) -> str:
    try:
        project_root = Path(root).expanduser().resolve(strict=True)
        if not project_root.is_dir():
            raise ProjectConfigError("invalid_root")
    except (OSError, RuntimeError):
        raise ProjectConfigError("invalid_root") from None
    raw, mode = _read_project_config_bytes(project_root / _PROJECT_CONFIG, project_root)
    return "missing" if mode is None else hashlib.sha256(raw).hexdigest()


def resolve_project_config(root: str | os.PathLike[str], *,
                           expected_canonical_root: Path | None = None) -> ProjectConfigResolution:
    """Load overlays, checking an authorized root before reading its layers."""
    try:
        project_root = Path(root).expanduser().resolve(strict=True)
        if expected_canonical_root is not None and project_root != expected_canonical_root:
            raise ProjectConfigError("root_identity_changed")
        if not project_root.is_dir():
            raise ProjectConfigError("invalid_root")
    except (OSError, RuntimeError, ProjectConfigError) as exc:
        if expected_canonical_root is not None:
            if isinstance(exc, ProjectConfigError):
                raise
            raise ProjectConfigError("invalid_root") from None
        settings = ProjectSettings()
        return ProjectConfigResolution(settings, ("defaults",), ("invalid_root",), _digest(settings))

    return _resolve_project_config(project_root, _git_common_dir(project_root))


def _resolve_project_config(
    project_root: Path, common_dir: Path | None, *,
    project_layer_override: dict[str, Any] | object = _PROJECT_LAYER_UNSET,
) -> ProjectConfigResolution:
    project_path = project_root / _PROJECT_CONFIG
    primary_root = _git_primary_worktree_root(project_root, common_dir)
    worktree_path = project_root / ".local-ai.worktree.toml"
    machine_path = common_dir / "info" / "local-ai.toml" if common_dir else None
    layers: list[tuple[str, Path, Path]] = []
    if primary_root is not None and primary_root != project_root:
        layers.append(
            ("primary_project", primary_root / _PROJECT_CONFIG, primary_root)
        )
    layers.append(("project", project_path, project_root))
    if machine_path is not None and common_dir is not None:
        layers.append(("git_common", machine_path, common_dir))
    layers.append(("worktree", worktree_path, project_root))

    combined: dict[str, Any] = {}
    active_sources = ["defaults"]
    try:
        for source, path, containment_root in layers:
            if source == "project" and project_layer_override is not _PROJECT_LAYER_UNSET:
                if not isinstance(project_layer_override, dict):
                    raise ValueError("invalid project layer override")
                layer = dict(project_layer_override)
                _normalize(layer, require_verification_commands=False)
                combined = _merge(combined, _canonicalize_path_override_keys(layer))
                active_sources.append(source)
                continue
            try:
                path.lstat()
            except FileNotFoundError:
                continue
            except (OSError, RuntimeError):
                raise ProjectConfigError("unsafe_config_path") from None
            safe_path = _safe_config_file(path, containment_root)
            if safe_path is None:
                raise ProjectConfigError("unsafe_config_path")
            layer = _canonicalize_path_override_keys(_read_layer(safe_path))
            _normalize(layer, require_verification_commands=False)
            combined = _merge(combined, layer)
            active_sources.append(source)
        settings = _normalize(combined)
        config_digest = _digest(settings)
    except ProjectConfigError as exc:
        settings = ProjectSettings()
        return ProjectConfigResolution(settings, ("defaults",), (exc.code,), _digest(settings))
    except (TypeError, ValueError, OverflowError, RecursionError):
        settings = ProjectSettings()
        return ProjectConfigResolution(
            settings, ("defaults",), ("invalid_config",), _digest(settings)
        )

    return ProjectConfigResolution(
        settings=settings,
        active_sources=tuple(active_sources),
        error_codes=(),
        config_digest=config_digest,
    )


_PROJECT_CONTEXT_CACHE_LOCK = threading.Lock()
_PROJECT_CONTEXT_CACHE: dict[tuple[str, str], ProjectContext] = {}


def invalidate_project_context_cache(root: str | os.PathLike[str] | None = None) -> None:
    with _PROJECT_CONTEXT_CACHE_LOCK:
        if root is None:
            _PROJECT_CONTEXT_CACHE.clear()
        else:
            try:
                resolved_root = str(Path(root).expanduser().resolve(strict=False))
                for key in list(_PROJECT_CONTEXT_CACHE.keys()):
                    if key[0] == resolved_root:
                        _PROJECT_CONTEXT_CACHE.pop(key, None)
            except Exception:
                _PROJECT_CONTEXT_CACHE.clear()


def resolve_project_context(
    root: str | os.PathLike[str], state_dir: str | os.PathLike[str]
) -> ProjectContext:
    try:
        project_root = Path(root).expanduser().resolve(strict=True)
        if not project_root.is_dir():
            raise ProjectConfigError("invalid_root")
    except (OSError, RuntimeError, ValueError):
        raise ProjectConfigError("invalid_root") from None

    state_path = Path(state_dir).expanduser().resolve(strict=False)
    cache_key = (str(project_root), str(state_path))

    git_marker = project_root / ".git"
    with _PROJECT_CONTEXT_CACHE_LOCK:
        cached = _PROJECT_CONTEXT_CACHE.get(cache_key)
    if cached is not None and cached.config_is_current():
        return cached

    git_signature = _config_file_signature(git_marker)
    common_dir = _git_common_dir(project_root)
    primary_root = _git_primary_worktree_root(project_root, common_dir)
    config_paths = [project_root / _PROJECT_CONFIG, project_root / _WORKTREE_OVERRIDE, git_marker]
    if primary_root is not None and primary_root != project_root:
        config_paths.append(primary_root / _PROJECT_CONFIG)
    if common_dir is not None:
        config_paths.append(common_dir / "info" / "local-ai.toml")
    config_snapshot = tuple((path, _config_file_signature(path)) for path in config_paths)
    git_stable = git_signature == config_snapshot[2][1]
    known_snapshot = git_stable and _known_config_snapshot(config_snapshot)

    with _PROJECT_CONTEXT_CACHE_LOCK:
        cached = _PROJECT_CONTEXT_CACHE.get(cache_key)
        if known_snapshot and cached is not None and cached._config_snapshot == config_snapshot:
            return cached

    resolution = _resolve_project_config(project_root, common_dir)
    after_snapshot = tuple((path, _config_file_signature(path)) for path in config_paths)
    unchanged = git_stable and after_snapshot == config_snapshot
    if not unchanged:
        # Never substitute permissive defaults for an unstable policy revision.
        raise ProjectConfigError("config_changed")
    verified = known_snapshot and unchanged
    hint_store = ProjectPathHintStore(
        state_dir,
        project_root,
        shared_namespace=resolution.settings.shared_namespace,
        git_common_dir=common_dir,
    )
    coordination_ready = common_dir is not None or git_signature == _MISSING_CONFIG_SIGNATURE
    context = ProjectContext(
        project_root, resolution, hint_store,
        _coordination_ready=coordination_ready, _config_snapshot=config_snapshot if verified else (),
    )

    # A failed Git probe or unknown change identity can't authorize cache reuse.
    if coordination_ready and verified:
        with _PROJECT_CONTEXT_CACHE_LOCK:
            _PROJECT_CONTEXT_CACHE[cache_key] = context

    return context


def validate_path_hint(
    root: str | os.PathLike[str],
    hint: PathHint,
    *,
    purpose: str,
    scope: str,
    repository_revision: str,
    config_digest: str,
    now: datetime | None = None,
    learned: bool = False,
) -> Path | None:
    """Return contained, existing path only when hint scope and freshness match."""
    try:
        if not isinstance(hint, PathHint):
            return None
        relative = _relative_pattern(hint.path)
        if any(char in relative for char in "*?[]"):
            return None
        if hint.purpose != purpose or hint.scope != scope:
            return None
        if learned and (
            not hint.evidence_id
            or not hint.provenance
            or not hint.repository_revision
            or not hint.config_digest
        ):
            return None
        if not _safe_label(hint.purpose, 128) or not _safe_label(hint.scope, 128):
            return None
        if hint.evidence_id is not None and not _safe_label(hint.evidence_id, 256):
            return None
        if hint.provenance is not None and not _safe_label(hint.provenance, 256):
            return None
        if hint.repository_revision is not None and not _safe_label(
            hint.repository_revision, 256
        ):
            return None
        if hint.config_digest is not None and not _safe_label(hint.config_digest, 128):
            return None
        if hint.expires_at is not None and not _safe_label(hint.expires_at, 64):
            return None
        if hint.repository_revision and hint.repository_revision != repository_revision:
            return None
        if hint.config_digest and hint.config_digest != config_digest:
            return None
        if hint.expires_at:
            expires = datetime.fromisoformat(hint.expires_at.replace("Z", "+00:00"))
            current = now or datetime.now(timezone.utc)
            if current.tzinfo is None:
                current = current.replace(tzinfo=timezone.utc)
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=timezone.utc)
            if current >= expires:
                return None
        project_root = Path(root).resolve(strict=True)
        candidate = (project_root / Path(relative)).resolve(strict=True)
        if not candidate.is_relative_to(project_root) or not candidate.exists():
            return None
        return candidate
    except (OSError, RuntimeError, ValueError, ProjectConfigError):
        return None


def prioritize_paths_with_hints(
    root: str | os.PathLike[str],
    candidates: list[str] | tuple[str, ...],
    hints: list[PathHint] | tuple[PathHint, ...],
    *,
    purpose: str,
    scope: str,
    repository_revision: str,
    config_digest: str,
    learned: bool = False,
) -> PathHintUsage:
    """Move matching candidates first while preserving every original candidate."""
    original = tuple(candidates)
    try:
        project_root = Path(root).resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return PathHintUsage(original, False, bool(hints), None)
    hinted_roots = [
        path
        for hint in hints
        if (
            path := validate_path_hint(
                project_root,
                hint,
                purpose=purpose,
                scope=scope,
                repository_revision=repository_revision,
                config_digest=config_digest,
                learned=learned,
            )
        )
    ]
    prioritized: list[str] = []
    remaining: list[str] = []
    for candidate in original:
        try:
            path = (project_root / Path(candidate)).resolve(strict=False)
            if not path.is_relative_to(project_root):
                remaining.append(candidate)
                continue
            if any(path == hint_root or hint_root in path.parents for hint_root in hinted_roots):
                prioritized.append(candidate)
            else:
                remaining.append(candidate)
        except (OSError, RuntimeError, ValueError):
            remaining.append(candidate)
    ordered = tuple(prioritized + remaining)
    used = bool(prioritized)
    return PathHintUsage(
        paths=ordered,
        hint_used=used,
        fallback_used=bool(hints) and not used,
        hint_helped=None,
    )


def phase_is_allowed(settings: ProjectSettings, phase: str) -> bool:
    """Return whether a known optional phase is enabled by project settings."""
    return isinstance(phase, str) and phase in _PHASES and phase not in settings.skip_phases


def _phase_is_skipped(settings: ProjectSettings, phase: str) -> bool:
    return isinstance(phase, str) and phase in _PHASES and phase in settings.skip_phases


def _path_policy_phase_is_allowed(phase: str) -> bool:
    return isinstance(phase, str) and phase in _PATH_POLICY_PHASES


class ProjectPathPolicy:
    """Apply one project's path rules while reusing its resolved root per batch."""

    def __init__(self, root: str | os.PathLike[str], settings: ProjectSettings) -> None:
        self.settings = settings
        try:
            self.project_root: Path | None = Path(root).resolve(strict=True)
        except (OSError, RuntimeError, ValueError):
            self.project_root = None

    def allows(
        self,
        path: str | os.PathLike[str],
        *,
        phase: str,
        soft_ignored: bool = False,
        hard_denied: bool = False,
        binary: bool = False,
        size_bytes: int | None = None,
        _resolved_candidate: Path | None = None,
        _lexical_relative: str | None = None,
    ) -> bool:
        settings = self.settings
        project_root = self.project_root
        if (
            project_root is None
            or not _path_policy_phase_is_allowed(phase)
            or _phase_is_skipped(settings, phase)
        ):
            return False
        try:
            candidate = Path(path)
            if not candidate.is_absolute():
                candidate = project_root / candidate
            if candidate.name in _LOCAL_CONFIG_FILES:
                return False
            if _lexical_relative is None:
                lexical_candidate = Path(os.path.abspath(candidate))
                lexical_relative = lexical_candidate.relative_to(project_root).as_posix()
            else:
                if type(_lexical_relative) is not str or not _lexical_relative:
                    return False
                lexical_candidate = Path(_lexical_relative)
                if lexical_candidate.is_absolute() or any(
                    part in {".", ".."} for part in lexical_candidate.parts
                ):
                    return False
                lexical_relative = lexical_candidate.as_posix()
            if _resolved_candidate is None:
                resolved = candidate.resolve(strict=True)
                resolved_relative_path = resolved.relative_to(project_root)
            else:
                resolved = Path(_resolved_candidate)
                if not resolved.is_absolute():
                    return False
                resolved_relative_path = resolved.relative_to(project_root)
                if os.path.normcase(os.path.normpath(str(resolved_relative_path))) != os.path.normcase(
                    os.path.normpath(str(Path(lexical_relative)))
                ):
                    return False
            resolved_relative = resolved_relative_path.as_posix()
        except (OSError, RuntimeError, ValueError):
            return False
        if resolved.name in _LOCAL_CONFIG_FILES:
            return False
        if hard_denied or binary:
            return False
        if custom_extension_kind(resolved.name, settings) == "binary":
            return False
        if settings.max_file_size_bytes is not None:
            if (
                isinstance(size_bytes, bool)
                or not isinstance(size_bytes, int)
                or size_bytes < 0
                or size_bytes > settings.max_file_size_bytes
            ):
                return False
        if phase == "preprocess" and (
            _matches_any(lexical_relative, settings.preprocess_exclude_paths)
            or _matches_any(resolved_relative, settings.preprocess_exclude_paths)
        ):
            return False
        if _matches_any(lexical_relative, settings.exclude_paths) or _matches_any(
            resolved_relative, settings.exclude_paths
        ):
            return False
        override = _path_override_for_candidates(
            (lexical_relative, resolved_relative), settings.path_overrides
        )
        if override == "exclude":
            return False
        if override == "include":
            return True
        if _matches_any(lexical_relative, settings.force_include_paths) or _matches_any(
            resolved_relative, settings.force_include_paths
        ):
            return True
        if soft_ignored:
            return False
        return True


def path_is_allowed(
    root: str | os.PathLike[str],
    path: str | os.PathLike[str],
    settings: ProjectSettings,
    *,
    phase: str,
    soft_ignored: bool = False,
    hard_denied: bool = False,
    binary: bool = False,
    size_bytes: int | None = None,
) -> bool:
    """Apply shared project path rules without granting force-include extra trust."""
    return ProjectPathPolicy(root, settings).allows(
        path,
        phase=phase,
        soft_ignored=soft_ignored,
        hard_denied=hard_denied,
        binary=binary,
        size_bytes=size_bytes,
    )


def resolve_pinned_context(
    root: str | os.PathLike[str],
    settings: ProjectSettings,
    *,
    phase: str = "search",
) -> tuple[Path, ...]:
    """Resolve pinned candidates; callers still enforce walker trust state before read."""
    try:
        project_root = Path(root).expanduser().resolve(strict=True)
        if not project_root.is_dir():
            return ()
    except (OSError, RuntimeError, ValueError):
        return ()

    resolved_paths: list[Path] = []
    seen: set[Path] = set()
    for configured_path in settings.pinned_context:
        try:
            relative = _relative_pattern(configured_path)
            if any(character in relative for character in "*?[]"):
                continue
            candidate = project_root / relative
            resolved = candidate.resolve(strict=True)
            if not resolved.is_relative_to(project_root) or not resolved.is_file():
                continue
            size_bytes = resolved.stat().st_size
            if not path_is_allowed(
                project_root,
                candidate,
                settings,
                phase=phase,
                size_bytes=size_bytes,
            ):
                continue
            if resolved not in seen:
                seen.add(resolved)
                resolved_paths.append(resolved)
        except (OSError, RuntimeError, ValueError, ProjectConfigError):
            continue
    return tuple(resolved_paths)


def resolve_entry_points(
    root: str | os.PathLike[str],
    settings: ProjectSettings,
    *,
    phase: str = "search",
) -> tuple[Path, ...]:
    """Resolve entry candidates; callers still enforce walker trust state on traversal."""
    try:
        project_root = Path(root).expanduser().resolve(strict=True)
        if not project_root.is_dir():
            return ()
    except (OSError, RuntimeError, ValueError):
        return ()

    resolved_paths: list[Path] = []
    seen: set[Path] = set()
    for configured_path in settings.entry_points:
        try:
            relative = _relative_pattern(configured_path)
            if any(character in relative for character in "*?[]"):
                continue
            candidate = project_root / relative
            resolved = candidate.resolve(strict=True)
            if not resolved.is_relative_to(project_root):
                continue
            if resolved.is_dir():
                allowed = may_descend(
                    project_root, candidate, settings, phase=phase
                )
            elif resolved.is_file():
                allowed = path_is_allowed(
                    project_root,
                    candidate,
                    settings,
                    phase=phase,
                    size_bytes=resolved.stat().st_size,
                )
            else:
                allowed = False
            if allowed and resolved not in seen:
                seen.add(resolved)
                resolved_paths.append(resolved)
        except (OSError, RuntimeError, ValueError, ProjectConfigError):
            continue
    return tuple(resolved_paths)


def may_descend(
    root: str | os.PathLike[str],
    directory: str | os.PathLike[str],
    settings: ProjectSettings,
    *,
    phase: str,
    soft_ignored: bool = False,
    hard_denied: bool = False,
) -> bool:
    """Keep traversal alive only when directory policy permits or forced path may be below."""
    if not _path_policy_phase_is_allowed(phase) or _phase_is_skipped(settings, phase):
        return False
    try:
        project_root = Path(root).resolve(strict=True)
        candidate = Path(directory)
        if not candidate.is_absolute():
            candidate = project_root / candidate
        if candidate.name in _LOCAL_CONFIG_FILES:
            return False
        lexical_candidate = Path(os.path.abspath(candidate))
        lexical_relative = lexical_candidate.relative_to(project_root).as_posix()
        resolved = candidate.resolve(strict=True)
        if not resolved.is_relative_to(project_root) or not resolved.is_dir():
            return False
        resolved_relative = resolved.relative_to(project_root).as_posix()
    except (OSError, RuntimeError, ValueError):
        return False
    if resolved.name in _LOCAL_CONFIG_FILES or hard_denied:
        return False
    if phase == "preprocess" and (
        _matches_any(lexical_relative, settings.preprocess_exclude_paths)
        or _matches_any(resolved_relative, settings.preprocess_exclude_paths)
    ):
        return False
    if _matches_any(lexical_relative, settings.exclude_paths) or _matches_any(
        resolved_relative, settings.exclude_paths
    ):
        return False
    override = _path_override_for_candidates(
        (lexical_relative, resolved_relative), settings.path_overrides
    )
    include_patterns = list(settings.force_include_paths) + [
        pattern
        for pattern, action in settings.path_overrides.items()
        if action in {"include", "default"}
    ]
    may_reach_included_descendant = any(
        _pattern_may_match_descendant(lexical_relative, pattern)
        or _pattern_may_match_descendant(resolved_relative, pattern)
        for pattern in include_patterns
    )
    if override == "exclude":
        return may_reach_included_descendant
    if override == "include":
        return True
    ignored = soft_ignored
    if not ignored:
        return True
    return may_reach_included_descendant


def phase_enabled(settings: ProjectSettings, phase: str) -> bool:
    """Return whether a known optional phase is enabled by project settings."""
    return phase_is_allowed(settings, phase)


def path_matches_pattern(path: str, pattern: str) -> bool:
    """Match a literal repo-relative path against a safe project glob."""
    try:
        relative_path = _relative_pattern(path)
        relative_pattern = _relative_pattern(pattern)
        if any(character in relative_path for character in "*?[]"):
            return False
        return _path_glob_matches(relative_path, relative_pattern)
    except ProjectConfigError:
        return False


def _matches_any(path: str, patterns: tuple[str, ...]) -> bool:
    return any(_path_glob_matches(path, pattern) for pattern in patterns)


def _path_override_for_candidates(
    paths: tuple[str, ...], overrides: Mapping[str, str]
) -> str | None:
    matched = [
        (_pattern_specificity(pattern), action)
        for path in paths
        for pattern, action in overrides.items()
        if _path_glob_matches(path, pattern)
    ]
    if not matched:
        return None
    best = max(rank for rank, _action in matched)
    actions = {action for rank, action in matched if rank == best}
    if len(actions) > 1 or "exclude" in actions:
        return "exclude"
    return "include" if "include" in actions else None


def _pattern_specificity(pattern: str) -> tuple[int, int, int, int, int]:
    _, pattern = _normalize_glob_values("", pattern)
    segments = pattern.split("/")
    literal_segments = sum(
        1
        for segment in segments
        if segment != "**" and not any(char in segment for char in "*?[")
    )
    literal_characters = sum(
        1 for char in pattern if char not in "*?[]"
    )
    recursive_segments = sum(segment == "**" for segment in segments)
    wildcard_cost = sum(
        100
        if segment == "**"
        else segment.count("*") * 10
        + segment.count("?") * 5
        + segment.count("[")
        for segment in segments
    )
    return (
        literal_segments,
        literal_characters,
        -recursive_segments,
        -wildcard_cost,
        len(segments),
    )


def _path_glob_matches(path: str, pattern: str) -> bool:
    path, pattern = _normalize_glob_values(path, pattern)
    path_segments = path.split("/") if path else []
    pattern_segments = pattern.split("/") if pattern else []
    states = _glob_epsilon_closure({0}, pattern_segments)
    for segment in path_segments:
        following: set[int] = set()
        for index in states:
            if index == len(pattern_segments):
                continue
            if pattern_segments[index] == "**":
                following.add(index)
            elif fnmatch.fnmatchcase(segment, pattern_segments[index]):
                following.add(index + 1)
        states = _glob_epsilon_closure(following, pattern_segments)
        if not states:
            return False
    return len(pattern_segments) in states


def _pattern_may_match_descendant(directory: str, pattern: str) -> bool:
    directory, pattern = _normalize_glob_values(directory, pattern)
    path_segments = directory.split("/") if directory else []
    pattern_segments = pattern.split("/") if pattern else []
    states = _glob_epsilon_closure({0}, pattern_segments)
    for segment in path_segments:
        following: set[int] = set()
        for index in states:
            if index == len(pattern_segments):
                continue
            if pattern_segments[index] == "**":
                following.add(index)
            elif fnmatch.fnmatchcase(segment, pattern_segments[index]):
                following.add(index + 1)
        states = _glob_epsilon_closure(following, pattern_segments)
        if not states:
            return False
    return any(index < len(pattern_segments) for index in states)


def _normalize_glob_values(path: str, pattern: str) -> tuple[str, str]:
    path = path.replace("\\", "/")
    pattern = pattern.replace("\\", "/")
    if os.name == "nt":
        path = path.lower()
        pattern = pattern.lower()
    return path, pattern


def _glob_epsilon_closure(states: set[int], pattern: list[str]) -> set[int]:
    closure = set(states)
    pending = list(states)
    while pending:
        index = pending.pop()
        if index < len(pattern) and pattern[index] == "**" and index + 1 not in closure:
            closure.add(index + 1)
            pending.append(index + 1)
    return closure


def _safe_label(value: str, maximum: int) -> bool:
    return (
        isinstance(value, str)
        and 0 < len(value) <= maximum
        and not any(ord(char) < 32 or ord(char) == 127 for char in value)
    )


class ProjectPathHintStore:
    """Persist repo-relative hints under a git-common-dir-scoped identity."""

    def __init__(
        self,
        state_dir: str | os.PathLike[str],
        root: str | os.PathLike[str],
        *,
        shared_namespace: str | None = None,
        git_common_dir: Path | None | object = _COMMON_DIR_UNSET,
    ) -> None:
        self.root = Path(root).expanduser().resolve(strict=True)
        common_dir = (
            _git_common_dir(self.root)
            if git_common_dir is _COMMON_DIR_UNSET
            else git_common_dir
        )
        identity = common_dir or self.root
        scope_value = f"{os.path.normcase(str(identity))}\0{shared_namespace or ''}"
        self.project_id = hashlib.sha256(scope_value.encode("utf-8")).hexdigest()
        self.database = Path(state_dir).expanduser() / "project-path-hints.sqlite3"

    def _connect(
        self, *, ensure_schema: bool = True, existing_only: bool = False
    ) -> sqlite3.Connection:
        if existing_only:
            connection = connect_sqlite(self.database, timeout_seconds=2.0, read_only=True)
        else:
            self.database.parent.mkdir(parents=True, exist_ok=True)
            connection = connect_sqlite(self.database, timeout_seconds=2.0, wal=True)
        connection.execute("PRAGMA busy_timeout = 2000")
        if ensure_schema:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS project_path_hints (
                    project_id TEXT NOT NULL,
                    path TEXT NOT NULL,
                    purpose TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    evidence_id TEXT NOT NULL,
                    provenance TEXT NOT NULL,
                    repository_revision TEXT NOT NULL,
                    config_digest TEXT NOT NULL,
                    expires_at TEXT,
                    PRIMARY KEY (project_id, path, purpose, scope, evidence_id)
                )"""
            )
            connection.commit()
        return connection

    def add(self, hint: PathHint) -> None:
        if validate_path_hint(
            self.root,
            hint,
            purpose=hint.purpose,
            scope=hint.scope,
            repository_revision=hint.repository_revision or "",
            config_digest=hint.config_digest or "",
            learned=True,
        ) is None:
            raise ProjectConfigError("invalid_path_hint")
        if not hint.repository_revision or not hint.config_digest:
            raise ProjectConfigError("invalid_path_hint")
        with closing(self._connect()) as connection:
            connection.execute(
                """INSERT OR REPLACE INTO project_path_hints
                (project_id, path, purpose, scope, evidence_id, provenance,
                 repository_revision, config_digest, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    self.project_id,
                    _relative_pattern(hint.path),
                    hint.purpose,
                    hint.scope,
                    hint.evidence_id,
                    hint.provenance,
                    hint.repository_revision,
                    hint.config_digest,
                    hint.expires_at,
                ),
            )
            connection.execute(
                """DELETE FROM project_path_hints
                   WHERE project_id = ? AND purpose = ? AND scope = ?
                     AND repository_revision = ? AND config_digest = ?
                     AND rowid NOT IN (
                         SELECT rowid FROM project_path_hints
                         WHERE project_id = ? AND purpose = ? AND scope = ?
                           AND repository_revision = ? AND config_digest = ?
                         ORDER BY rowid DESC LIMIT ?
                     )""",
                (
                    self.project_id,
                    hint.purpose,
                    hint.scope,
                    hint.repository_revision,
                    hint.config_digest,
                    self.project_id,
                    hint.purpose,
                    hint.scope,
                    hint.repository_revision,
                    hint.config_digest,
                    _MAX_HINTS_PER_SCOPE,
                ),
            )
            connection.execute(
                """DELETE FROM project_path_hints
                   WHERE project_id = ? AND rowid NOT IN (
                       SELECT rowid FROM project_path_hints
                       WHERE project_id = ? ORDER BY rowid DESC LIMIT ?
                   )""",
                (self.project_id, self.project_id, _MAX_HINTS_PER_PROJECT),
            )
            connection.commit()

    def find(
        self,
        *,
        purpose: str,
        scope: str,
        repository_revision: str | Callable[[], str],
        config_digest: str,
    ) -> tuple[PathHint, ...]:
        if not self.database.is_file():
            return ()
        try:
            with closing(
                self._connect(ensure_schema=False, existing_only=True)
            ) as connection:
                table_exists = connection.execute(
                    """SELECT 1 FROM sqlite_master
                       WHERE type = 'table' AND name = 'project_path_hints'"""
                ).fetchone()
                if table_exists is None:
                    return ()
                now = datetime.now(timezone.utc).isoformat()
                hint_scope = """FROM project_path_hints
                       WHERE project_id = ? AND purpose = ? AND scope = ?
                         AND config_digest = ?
                         AND (expires_at IS NULL OR julianday(expires_at) > julianday(?))"""
                parameters = (self.project_id, purpose, scope, config_digest, now)
                if callable(repository_revision):
                    found = connection.execute(
                        f"SELECT 1 {hint_scope} LIMIT 1", parameters,
                    ).fetchone()
                    if found is None:
                        return ()
                    repository_revision = repository_revision()
                rows = connection.execute(
                    f"""SELECT path, purpose, scope, evidence_id, provenance,
                               repository_revision, config_digest, expires_at
                        {hint_scope} AND repository_revision = ?
                        ORDER BY path LIMIT 256""",
                    (*parameters, repository_revision),
                ).fetchall()
        except sqlite3.OperationalError:
            if not self.database.is_file():
                return ()
            raise
        result: list[PathHint] = []
        for row in rows:
            hint = PathHint(*row)
            if validate_path_hint(
                self.root,
                hint,
                purpose=purpose,
                scope=scope,
                repository_revision=repository_revision,
                config_digest=config_digest,
                learned=True,
            ) is not None:
                result.append(hint)
        return tuple(result)
