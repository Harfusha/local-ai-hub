"""Durable write protocol, atomic replacement, and crash recovery for repo plans."""

from __future__ import annotations

import hashlib
import base64
import copy
import fnmatch
import functools
import json
import logging
import os
import re
import stat
import subprocess
import sys
import threading
import time
import uuid
from itertools import islice
from contextlib import ExitStack, contextmanager, nullcontext
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Concatenate, Iterator, ParamSpec, TypeVar, Iterable

from ..file_locks import exclusive_file_update, replace_with_windows_retry
from ..process_utils import GIT_METADATA_TIMEOUT_SECONDS, clean_git_env, hidden_run_kwargs
from ..repo_git_identity import cached_git_checkout_generation

from .schema_validation import (
    MAX_PLAN_FILE_BYTES,
    RepoPlanConflictError,
    RepoPlanError,
    RepoPlanValidationError,
    parse_plan_json,
    serialize_plan_json,
    validate_plan_dict,
    validate_repo_path,
)

logger = logging.getLogger(__name__)
MAX_JOURNAL_RECORDS = 65536
_P = ParamSpec("_P")
_R = TypeVar("_R")


@contextmanager
def _open_posix_plan_directory(root: Path, parent: Path, *, create: bool = True, root_fd: int | None = None) -> Iterator[int]:
    """Open each component without following links, relative to its parent fd."""
    try:
        parts = parent.relative_to(root).parts
    except ValueError as exc:
        raise RepoPlanValidationError("Write parent escapes repository root") from exc
    if any(part in ("", ".", "..") for part in parts):
        raise RepoPlanValidationError("Invalid plan directory component")
    if not hasattr(os, "O_DIRECTORY") or not hasattr(os, "O_NOFOLLOW"):
        raise RepoPlanValidationError("Secure directory operations unavailable")

    flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    descriptors = []
    try:
        descriptors.append(os.open(root, flags) if root_fd is None else os.dup(root_fd))
        for part in parts:
            if create:
                try:
                    os.mkdir(part, dir_fd=descriptors[-1])
                except FileExistsError:
                    pass
            descriptors.append(os.open(part, flags, dir_fd=descriptors[-1]))
        yield descriptors[-1]
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)


def _secure_read_flags() -> int:
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_NONBLOCK"):
        raise RepoPlanValidationError("Secure file reads are unavailable")
    return os.O_RDONLY | int(getattr(os, "O_NOFOLLOW")) | int(getattr(os, "O_NONBLOCK"))


def _atomic_write_posix(
    root: Path, target: Path, data: bytes, *, parent_fd: int | None = None, root_fd: int | None = None,
    temp_name: str | None = None,
) -> None:
    """Publish within an opened directory rather than re-resolving its pathname."""
    directory = (_open_posix_plan_directory(root, target.parent, root_fd=root_fd)
                 if parent_fd is None else nullcontext(parent_fd))
    with directory as parent_fd:
        try:
            target_info = os.stat(target.name, dir_fd=parent_fd, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            if stat.S_ISLNK(target_info.st_mode):
                raise RepoPlanValidationError(f"Plan write target is a symlink: {target}")
        temporary = temp_name or f".tmp_{target.name}_{uuid.uuid4().hex}"
        created = False
        try:
            descriptor = os.open(
                temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0),
                0o666,
                dir_fd=parent_fd,
            )
            created = True
            try:
                stream = os.fdopen(descriptor, "wb")
            except BaseException:
                os.close(descriptor)
                raise
            with stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target.name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
            created = False
        finally:
            if created:
                try:
                    os.unlink(temporary, dir_fd=parent_fd)
                except FileNotFoundError:
                    pass


@contextmanager
def _pin_windows_write_directories(root: Path, parent: Path, *, create: bool = True) -> Iterator[None]:
    """Prevent replacement of each directory while publishing a Windows target."""
    if sys.platform != "win32":
        yield
        return
    import ctypes
    from ctypes import wintypes

    try:
        parts = parent.relative_to(root).parts
    except ValueError as exc:
        raise RepoPlanValidationError("Write parent escapes repository root") from exc
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel.CreateFileW
    create_file.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create_file.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    get_info = kernel.GetFileInformationByHandleEx
    get_info.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
    get_info.restype = wintypes.BOOL
    final_path = kernel.GetFinalPathNameByHandleW
    final_path.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    final_path.restype = wintypes.DWORD

    class AttributeTag(ctypes.Structure):
        _fields_ = [("attributes", wintypes.DWORD), ("tag", wintypes.DWORD)]

    handles = []
    try:
        current = root
        for index in range(len(parts) + 1):
            if index:
                current = current / parts[index - 1]
                if create:
                    try:
                        os.mkdir(current)
                    except FileExistsError:
                        pass
            # Omit FILE_SHARE_DELETE: open directory handles then fence rename/delete.
            handle = create_file(str(current), 0x1 | 0x80, 0x1 | 0x2, None, 3, 0x02000000 | 0x00200000, None)
            if handle == wintypes.HANDLE(-1).value:
                raise ctypes.WinError(ctypes.get_last_error())
            handles.append(handle)
            info = AttributeTag()
            if not get_info(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
                raise ctypes.WinError(ctypes.get_last_error())
            if info.attributes & 0x400 or not info.attributes & 0x10:
                raise RepoPlanValidationError(f"Plan write directory is a reparse point or not a directory: {current}")
            if index == 0:
                buffer = ctypes.create_unicode_buffer(32768)
                length = final_path(handle, buffer, len(buffer), 0)
                if not length or length >= len(buffer):
                    raise ctypes.WinError(ctypes.get_last_error())
                actual = buffer.value
                if actual.startswith("\\\\?\\UNC\\"):
                    actual = "\\\\" + actual[8:]
                elif actual.startswith("\\\\?\\"):
                    actual = actual[4:]
                if os.path.normcase(os.path.normpath(actual)) != os.path.normcase(os.path.normpath(str(root))):
                    raise RepoPlanValidationError("Repository root changed during write")
        yield
    finally:
        for handle in reversed(handles):
            close(handle)


@contextmanager
def _guard_storage_paths(storage: RepoPlanStorage) -> Iterator[None]:
    if getattr(storage._storage_path_guard, "active", False):
        yield
        return
    if os.name != "nt":
        with _open_posix_plan_directory(storage.repo_root, storage.repo_root, create=False) as root_fd:
            with _open_posix_plan_directory(storage.repo_root, storage.intents_dir, root_fd=root_fd) as intents_fd:
                with _open_posix_plan_directory(storage.repo_root, storage._lock_path.parent, root_fd=root_fd) as lock_fd:
                    with ExitStack() as targets:
                        guard = storage._storage_path_guard
                        guard.active = True
                        guard.root_fd = root_fd
                        guard.intents_fd = intents_fd
                        guard.lock_fd = lock_fd
                        guard.target_stack = targets
                        guard.target_fds = {}
                        try:
                            yield
                        finally:
                            del guard.root_fd
                            del guard.intents_fd
                            del guard.lock_fd
                            del guard.target_stack
                            del guard.target_fds
                            guard.active = False
        return
    with _pin_windows_write_directories(storage.repo_root, storage.intents_dir):
        with _pin_windows_write_directories(storage.repo_root, storage._lock_path.parent):
            storage._storage_path_guard.active = True
            try:
                yield
            finally:
                storage._storage_path_guard.active = False


def _pin_windows_storage_paths(method: Callable[Concatenate[RepoPlanStorage, _P], _R]) -> Callable[Concatenate[RepoPlanStorage, _P], _R]:
    @functools.wraps(method)
    def wrapped(self: RepoPlanStorage, /, *args: _P.args, **kwargs: _P.kwargs) -> _R:
        if method.__name__ == "recover_pending_intents" and not self.intents_dir.exists():
            return method(self, *args, **kwargs)
        with _guard_storage_paths(self):
            return method(self, *args, **kwargs)
    return wrapped


def compute_bytes_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def compute_file_sha256(file_path: Path) -> str:
    if not file_path.exists() or not file_path.is_file():
        return ""
    digest = hashlib.sha256()
    with file_path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git_checkout_generation(root: Path) -> tuple[str, str, str, str] | None:
    """Read exact HEAD identity without treating a similarly named tag as HEAD."""
    if not (root / ".git").exists():
        return None
    git = ["git", "-C", str(root)]
    options = dict(capture_output=True, env=clean_git_env(), **hidden_run_kwargs(text=True))
    error = "Cannot verify repository checkout generation"
    probe = "symbolic-ref"
    try:
        symbolic = subprocess.run(
            [*git, "symbolic-ref", "--quiet", "HEAD"],
            timeout=GIT_METADATA_TIMEOUT_SECONDS, **options,
        )
        ref = symbolic.stdout.strip()
        if symbolic.returncode == 0 and ref.startswith("refs/heads/") and ref != "refs/heads/":
            branch = ref.removeprefix("refs/heads/")
        elif symbolic.returncode == 1 and not ref:
            ref, branch = "HEAD", ""
        else:
            raise RepoPlanValidationError(error)

        # Resolve the pinned full branch ref, not DWIM "HEAD". A symbolic tag
        # called HEAD otherwise makes an unborn checkout appear committed.
        # Full symbolic names also avoid "heads/main" for branch/tag collisions.
        # The final HEAD name detects switching branches (even at the same OID)
        # between the symbolic-ref observation and this metadata read.
        probe = "rev-parse"
        observed = subprocess.run(
            [*git, "-c", "core.warnAmbiguousRefs=false", "rev-parse", "--revs-only",
             "--show-toplevel", "--git-common-dir", ref, f"{ref}^{{commit}}",
             "--symbolic-full-name", ref, "HEAD"],
            timeout=GIT_METADATA_TIMEOUT_SECONDS, **options,
        )
        fields = observed.stdout.splitlines()
        if observed.returncode != 0 or len(fields) < 2 or not all(fields):
            raise RepoPlanValidationError(error)
        top, common = fields[:2]
        if len(fields) == 6 and fields[4:] == [ref, ref]:
            raw_oid, commit_oid = fields[2:4]
            if raw_oid == commit_oid and re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", commit_oid):
                return top, common, commit_oid, branch

        if branch:
            # rev-parse can also DWIM a missing full ref into another namespace.
            # Only exact absence establishes an unborn branch; corrupt refs and
            # missing objects must keep publication fenced.
            probe = "show-ref"
            existing = subprocess.run(
                [*git, "show-ref", "--verify", "--quiet", ref], timeout=GIT_METADATA_TIMEOUT_SECONDS, **options,
            )
            if existing.returncode == 1:
                probe = "symbolic-ref"
                current = subprocess.run(
                    [*git, "symbolic-ref", "--quiet", "HEAD"],
                    timeout=GIT_METADATA_TIMEOUT_SECONDS, **options,
                )
                if current.returncode == 0 and current.stdout.strip() == ref:
                    return top, common, "unborn", branch
        raise RepoPlanValidationError(error)
    except subprocess.TimeoutExpired as exc:
        raise RepoPlanValidationError(f"{error} ({probe} timed out)") from exc
    except OSError as exc:
        raise RepoPlanValidationError(f"{error} ({probe} unavailable)") from exc
    except subprocess.SubprocessError as exc:
        raise RepoPlanValidationError(f"{error} ({probe} failed)") from exc


def get_git_context(repo_root: Path) -> tuple[str | None, str | None]:
    """Return branch/commit, with an empty detached branch and ``unborn`` before a first commit."""
    try:
        identity = cached_git_checkout_generation(repo_root, _git_checkout_generation)
        if identity is None:
            return None, None
        _top, _common, head, branch = identity
        return branch, head
    except Exception as exc:
        logger.debug("Failed to read git context: %s", exc)
        return None, None


@dataclass
class IntentTarget:
    rel_path: str
    expected_sha256: str
    candidate_sha256: str
    status: str = "pending"  # pending, written, confirmed
    candidate_base64: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> IntentTarget:
        return cls(**data)


@dataclass
class OperationIntent:
    intent_id: str
    operation: str
    idempotency_key: str
    payload_sha256: str
    owner: str
    created_at: float
    status: str  # pending, completed, aborted, reconciled
    targets: list[IntentTarget] = field(default_factory=list)
    git_branch: str | None = None
    git_head: str | None = None
    context: dict[str, Any] | None = None
    result: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "intent_id": self.intent_id,
            "operation": self.operation,
            "idempotency_key": self.idempotency_key,
            "payload_sha256": self.payload_sha256,
            "owner": self.owner,
            "created_at": self.created_at,
            "status": self.status,
            "targets": [t.to_dict() for t in self.targets],
            "git_branch": self.git_branch,
            "git_head": self.git_head,
            "context": self.context,
            "result": self.result,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> OperationIntent:
        targets = [IntentTarget.from_dict(t) for t in data.get("targets", [])]
        return cls(
            intent_id=data.get("intent_id", ""),
            operation=data.get("operation", ""),
            idempotency_key=data.get("idempotency_key", ""),
            payload_sha256=data.get("payload_sha256", ""),
            owner=data.get("owner", ""),
            created_at=float(data.get("created_at", 0.0)),
            status=data.get("status", "pending"),
            targets=targets,
            git_branch=data.get("git_branch"),
            git_head=data.get("git_head"),
            context=data.get("context"),
            result=data.get("result"),
        )


class RepoPlanStorage:
    """Manages atomic, durable, revision-checked reads and writes for plan files."""

    def __init__(self, repo_root: str | Path, intents_dir: str | Path | None = None, *,
                 expected_canonical_root: Path | None = None) -> None:
        self.repo_root = Path(repo_root).resolve()
        if expected_canonical_root is not None and self.repo_root != expected_canonical_root:
            raise RepoPlanValidationError("Authorized repository root changed")
        self._storage_path_guard = threading.local()
        try:
            relative_intents_dir = (
                ".local-ai-hub/local/intents" if intents_dir is None else os.fspath(intents_dir)
            )
        except TypeError as exc:
            raise RepoPlanError("Intent directory must be a project-relative path") from exc
        if not isinstance(relative_intents_dir, str):
            raise RepoPlanError("Intent directory must be a project-relative path")
        requested_intents_dir = Path(relative_intents_dir)
        if requested_intents_dir.is_absolute():
            resolved_intents_dir = requested_intents_dir.resolve()
            try:
                relative_intents_dir = resolved_intents_dir.relative_to(self.repo_root).as_posix()
            except ValueError as exc:
                raise RepoPlanValidationError(
                    f"Intent directory escapes repository root '{self.repo_root}'"
                ) from exc
        validate_repo_path(relative_intents_dir, repo_root=self.repo_root)
        self.intents_dir_rel = relative_intents_dir
        self.intents_dir = self.repo_root / relative_intents_dir
        self._lock_path = self.repo_root / ".local-ai-hub" / "local" / "repo-plan-storage"

    def _ensure_intents_dir(self) -> None:
        validate_repo_path(self.intents_dir_rel, repo_root=self.repo_root)
        validate_repo_path(".local-ai-hub/local/repo-plan-storage", repo_root=self.repo_root)
        if os.name != "nt":
            if getattr(self._storage_path_guard, "active", False):
                return
            with _open_posix_plan_directory(self.repo_root, self.intents_dir):
                pass
            with _open_posix_plan_directory(self.repo_root, self._lock_path.parent):
                pass
            return
        self.intents_dir.mkdir(parents=True, exist_ok=True)
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def _lock_storage(self) -> Iterator[None]:
        if os.name == "nt":
            with exclusive_file_update(self._lock_path, reentrant=True):
                yield
            return
        pinned_fd = getattr(self._storage_path_guard, "lock_fd", None)
        if pinned_fd is not None:
            with exclusive_file_update(self._lock_path, reentrant=True, parent_fd=pinned_fd):
                yield
            return
        with _open_posix_plan_directory(self.repo_root, self._lock_path.parent, create=False) as parent_fd:
            with exclusive_file_update(self._lock_path, reentrant=True, parent_fd=parent_fd):
                yield

    def _intent_path(self, intent_id: str) -> Path:
        if not intent_id or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in intent_id):
            raise RepoPlanError("Invalid operation intent identity")
        return self.intents_dir / f"{intent_id}.intent.json"

    def _record_exists(self, path: Path) -> bool:
        pinned_fd = (getattr(self._storage_path_guard, "intents_fd", None)
                     if path.parent == self.intents_dir else None)
        if pinned_fd is None:
            if os.name == "nt":
                return path.exists()
            try:
                with _open_posix_plan_directory(self.repo_root, path.parent, create=False) as parent_fd:
                    os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False)
                return True
            except FileNotFoundError:
                return False
        try:
            os.stat(path.name, dir_fd=pinned_fd, follow_symlinks=False)
            return True
        except FileNotFoundError:
            return False

    def _record_paths(self, pattern: str) -> Iterator[Path]:
        pinned_fd = getattr(self._storage_path_guard, "intents_fd", None)
        if pinned_fd is None:
            yield from self.intents_dir.glob(pattern)
            return
        with os.scandir(pinned_fd) as entries:
            for entry in entries:
                if fnmatch.fnmatchcase(entry.name, pattern):
                    yield self.intents_dir / entry.name

    @_pin_windows_storage_paths
    def _save_intent(self, intent: OperationIntent) -> None:
        self._ensure_intents_dir()
        path = self._intent_path(intent.intent_id)
        raw = json.dumps(intent.to_dict(), indent=2, sort_keys=True)
        temp_name = f".tmp_{intent.intent_id}_{uuid.uuid4().hex[:6]}"
        if os.name != "nt":
            _atomic_write_posix(self.repo_root, path, raw.encode("utf-8"),
                                parent_fd=getattr(self._storage_path_guard, "intents_fd", None),
                                temp_name=temp_name)
            return
        temp_path = self.intents_dir / temp_name
        created = False
        try:
            with open(temp_path, "xb") as f:
                created = True
                f.write(raw.encode("utf-8"))
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_path, path)
        finally:
            if created and temp_path.exists():
                try:
                    temp_path.unlink()
                except OSError:
                    pass

    def _atomic_write_bytes(self, target_path: Path, data: bytes) -> None:
        try:
            relative = target_path.relative_to(self.repo_root).as_posix()
        except ValueError as exc:
            raise RepoPlanValidationError(f"Target path escapes repository root: {target_path}") from exc
        canonical = (relative == ".local-ai-hub/project.json"
                     or (relative.startswith(".local-ai-hub/agent-os/") and relative.endswith(".json")))
        if canonical:
            from ..repo_agent_state import invalidate_local_projection_write
            invalidate_local_projection_write(self.repo_root)
        try:
            self._write_target_bytes(target_path, data)
        finally:
            if canonical:
                # A reader may have scanned while the replacement was pending.
                invalidate_local_projection_write(self.repo_root)

    def _write_target_bytes(self, target_path: Path, data: bytes) -> None:
        if os.name != "nt":
            with self._target_directory(target_path.parent, create=True) as parent_fd:
                _atomic_write_posix(self.repo_root, target_path, data, parent_fd=parent_fd)
            return
        with _pin_windows_write_directories(self.repo_root, target_path.parent):
            self._atomic_write_bytes_pinned(target_path, data)

    @contextmanager
    def _target_directory(self, parent: Path, *, create: bool) -> Iterator[int]:
        stack = getattr(self._storage_path_guard, "target_stack", None)
        root_fd = getattr(self._storage_path_guard, "root_fd", None)
        if stack is None:
            with _open_posix_plan_directory(self.repo_root, parent, create=create, root_fd=root_fd) as fd:
                yield fd
            return
        opened = self._storage_path_guard.target_fds
        if parent not in opened:
            opened[parent] = stack.enter_context(
                _open_posix_plan_directory(self.repo_root, parent, create=create, root_fd=root_fd)
            )
        yield opened[parent]

    def _target_sha256(self, rel_path: str) -> str:
        """Read target bytes relative to the operation's opened repository root."""
        target = self.repo_root / rel_path
        if os.name == "nt":
            return compute_file_sha256(target)
        try:
            with self._target_directory(target.parent, create=False) as parent_fd:
                descriptor: int | None = os.open(target.name, _secure_read_flags(), dir_fd=parent_fd)
        except FileNotFoundError:
            return ""
        assert descriptor is not None
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise RepoPlanValidationError(f"Plan target is not a regular file: {rel_path}")
            digest = hashlib.sha256()
            with os.fdopen(descriptor, "rb") as stream:
                descriptor = None
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
            return digest.hexdigest()
        finally:
            if descriptor is not None:
                os.close(descriptor)

    def _atomic_write_bytes_pinned(self, target_path: Path, data: bytes) -> None:
        """Write bytes to target_path using atomic replacement with Windows file-sharing retries."""
        resolved_root = self.repo_root.resolve()
        resolved_target = target_path.resolve()
        resolved_parent = target_path.parent.resolve()
        try:
            resolved_parent.relative_to(resolved_root)
            resolved_target.relative_to(resolved_root)
        except ValueError as exc:
            raise RepoPlanValidationError(f"Target path escapes repository root: {target_path}") from exc
        current = resolved_root
        try:
            rel_parts = target_path.parent.relative_to(self.repo_root).parts
            for part in rel_parts:
                current = current / part
                if current.is_symlink():
                    raise RepoPlanValidationError(f"Plan write path component is a symlink: {current}")
        except ValueError:
            pass
        target_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = target_path.parent / f".tmp_{target_path.name}_{uuid.uuid4().hex[:8]}"
        temp_created = False

        try:
            with open(temp_path, "xb") as f:
                temp_created = True
                f.write(data)
                f.flush()
                os.fsync(f.fileno())

            replace_with_windows_retry(temp_path, target_path)
        finally:
            if temp_created and temp_path.exists():
                try:
                    temp_path.unlink()
                except OSError:
                    pass

    def read_plan_file(self, rel_path: str) -> tuple[dict[str, Any], str]:
        """Read plan file, returning (parsed_dict, content_sha256).

        Raises RepoPlanValidationError if invalid, FileNotFoundError if missing.
        """
        self._ensure_intents_dir()
        with self._lock_storage():
            return self._read_plan_file_unlocked(rel_path)

    def read_spec_and_plan(self, spec_rel_path: str, plan_rel_path: str) -> dict[str, Any]:
        """Read a specification and plan from one consistent storage snapshot."""
        self._ensure_intents_dir()
        with self._lock_storage():
            spec_content, spec_revision = self._read_spec_file_unlocked(spec_rel_path)
            plan, plan_revision = self._read_plan_file_unlocked(plan_rel_path)
        return {
            "spec_content": spec_content,
            "spec_revision": spec_revision,
            "plan": plan,
            "plan_revision": plan_revision,
        }

    def _read_spec_file_unlocked(self, rel_path: str) -> tuple[str, str]:
        validate_repo_path(rel_path, repo_root=self.repo_root)
        full_path = self.repo_root / rel_path
        if not full_path.exists():
            raise FileNotFoundError(f"Specification file not found: {rel_path}")

        if os.name != "nt":
            with self._target_directory(full_path.parent, create=False) as parent_fd:
                descriptor: int | None = os.open(
                    full_path.name, _secure_read_flags(), dir_fd=parent_fd
                )
            assert descriptor is not None
            try:
                if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                    raise RepoPlanValidationError("Specification file must be a regular file")
                with os.fdopen(descriptor, "rb") as stream:
                    descriptor = None
                    raw_bytes = stream.read(MAX_PLAN_FILE_BYTES + 1)
            finally:
                if descriptor is not None:
                    os.close(descriptor)
        else:
            with full_path.open("rb") as stream:
                raw_bytes = stream.read(MAX_PLAN_FILE_BYTES + 1)
        if len(raw_bytes) > MAX_PLAN_FILE_BYTES:
            raise RepoPlanValidationError("Specification file exceeds maximum size")
        try:
            content = raw_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise RepoPlanValidationError("Specification file must be valid UTF-8") from exc
        return content, compute_bytes_sha256(raw_bytes)

    def _read_plan_file_unlocked(self, rel_path: str) -> tuple[dict[str, Any], str]:
        validate_repo_path(rel_path, repo_root=self.repo_root)
        full_path = self.repo_root / rel_path
        if not full_path.exists():
            raise FileNotFoundError(f"Plan file not found: {rel_path}")

        # Bound the read itself and avoid following a swapped final symlink on POSIX.
        if os.name != "nt":
            with self._target_directory(full_path.parent, create=False) as parent_fd:
                descriptor: int | None = os.open(
                    full_path.name, _secure_read_flags(), dir_fd=parent_fd
                )
            assert descriptor is not None
            try:
                if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                    raise RepoPlanValidationError("Plan file must be a regular file")
                with os.fdopen(descriptor, "rb") as stream:
                    descriptor = None
                    raw_bytes = stream.read(MAX_PLAN_FILE_BYTES + 1)
            finally:
                if descriptor is not None:
                    os.close(descriptor)
        else:
            with full_path.open("rb") as stream:
                raw_bytes = stream.read(MAX_PLAN_FILE_BYTES + 1)
        data = parse_plan_json(raw_bytes)
        sha = compute_bytes_sha256(raw_bytes)
        validate_plan_dict(data, repo_root=self.repo_root)
        return data, sha

    def _context(self) -> dict[str, Any]:
        branch, head = get_git_context(self.repo_root)
        marker = self.repo_root / ".git"
        if marker.exists() and (branch is None or head is None):
            raise RepoPlanConflictError("Git context unavailable for repository write")
        identity = str(marker.resolve())
        if marker.is_file():
            identity += ":" + compute_file_sha256(marker)
        return {"root": str(self.repo_root), "git_identity": identity,
                "git_branch": branch, "git_head": head}

    def _check_fence(self, context: dict[str, Any], lease_check_fn: Callable[[], bool] | None) -> None:
        if lease_check_fn is not None and not lease_check_fn():
            raise RepoPlanConflictError("Writer lease expired or invalid during save fence")
        if self._context() != context:
            raise RepoPlanConflictError("Repository or Git context changed during save")

    def _request_path(self, key: str) -> Path:
        digest = compute_bytes_sha256(key.encode("utf-8"))
        return self.intents_dir / f"request_{digest}.json"

    @_pin_windows_storage_paths
    def _save_request(self, key: str, data: dict[str, Any]) -> None:
        if key:
            if not self._record_exists(self._request_path(key)) and len(list(islice(self._record_paths("request_*.json"), MAX_JOURNAL_RECORDS))) >= MAX_JOURNAL_RECORDS:
                raise RepoPlanError("Idempotency record capacity reached; explicit archival required")
            self._atomic_record(self._request_path(key), data)

    def _read_record_bytes(self, path: Path, *, max_record_bytes: int = 12 * 1024 * 1024) -> bytes:
        descriptor: int | None
        if sys.platform == "win32":
            import ctypes
            import msvcrt
            from ctypes import wintypes

            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            create = kernel.CreateFileW
            create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                               wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
            create.restype = wintypes.HANDLE
            close = kernel.CloseHandle
            close.argtypes = [wintypes.HANDLE]
            close.restype = wintypes.BOOL
            get_info = kernel.GetFileInformationByHandleEx
            get_info.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
            get_info.restype = wintypes.BOOL

            class AttributeTag(ctypes.Structure):
                _fields_ = [("attributes", wintypes.DWORD), ("tag", wintypes.DWORD)]

            handle = create(str(path), 0x80000000, 0x1 | 0x2, None, 3, 0x00200000, None)
            if handle == wintypes.HANDLE(-1).value:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                info = AttributeTag()
                if not get_info(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
                    raise ctypes.WinError(ctypes.get_last_error())
                if info.attributes & (0x400 | 0x10):
                    raise RepoPlanError("Operation record cannot be a reparse point or directory")
                descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
            except BaseException:
                close(handle)
                raise
        else:
            if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_NONBLOCK"):
                raise RepoPlanError("Secure operation record reads are unavailable")
            pinned_fd = (getattr(self._storage_path_guard, "intents_fd", None)
                         if path.parent == self.intents_dir else None)
            directory = (_open_posix_plan_directory(self.repo_root, path.parent, create=False)
                         if pinned_fd is None else nullcontext(pinned_fd))
            with directory as parent_fd:
                descriptor = os.open(path.name, _secure_read_flags(), dir_fd=parent_fd)
        try:
            file_info = os.fstat(descriptor)
            if not stat.S_ISREG(file_info.st_mode) or file_info.st_nlink != 1:
                raise RepoPlanError("Operation record must be a regular file with exactly one link")
            with os.fdopen(descriptor, "rb") as stream:
                descriptor = None
                raw = stream.read(max_record_bytes + 1)
        finally:
            if descriptor is not None:
                os.close(descriptor)
        if len(raw) > max_record_bytes:
            raise RepoPlanError("Operation record exceeds 12 MiB limit"
                                if max_record_bytes == 12 * 1024 * 1024 else "Record exceeds requested byte limit")
        return raw

    def _read_record(self, path: Path, *, max_record_bytes: int = 12 * 1024 * 1024) -> dict[str, Any]:
        raw = self._read_record_bytes(path, max_record_bytes=max_record_bytes)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise RepoPlanError("Operation record must be an object")
        return data

    def read_catalog_plan_bytes(self, rel_path: str) -> bytes:
        """Secure read-only plan snapshot; no journal, intent directory or full validation."""
        validate_repo_path(rel_path, repo_root=self.repo_root)
        path = self.repo_root / rel_path
        if os.name == "nt":
            with _pin_windows_write_directories(self.repo_root, path.parent, create=False):
                return self._read_record_bytes(path, max_record_bytes=MAX_PLAN_FILE_BYTES)
        return self._read_record_bytes(path, max_record_bytes=MAX_PLAN_FILE_BYTES)

    def catalog_plan_names(self, relative_directory: str, *, deadline: float,
                           scan_limit: int) -> tuple[list[str], bool]:
        """List a bounded exact existing directory without creating any workspace."""
        names, partial, _revision = self.catalog_plan_snapshot(relative_directory, deadline=deadline, scan_limit=scan_limit)
        return names, partial

    def catalog_plan_snapshot(self, relative_directory: str, *, deadline: float,
                              scan_limit: int | None) -> tuple[list[str], bool, str | None]:
        """Observe names and file metadata for a bounded continuation fence."""
        validate_repo_path(relative_directory, repo_root=self.repo_root)
        path = self.repo_root / relative_directory

        def collect(directory: Any) -> tuple[list[str], bool, str | None]:
            entries_seen: list[tuple[Any, ...]] = []
            with os.scandir(directory) as entries:
                for index, entry in enumerate(entries):
                    if (scan_limit is not None and index >= scan_limit) or time.monotonic() >= deadline:
                        return sorted(item[0] for item in entries_seen), True, None
                    if entry.name.endswith(".plan.json"):
                        info = entry.stat(follow_symlinks=False)
                        entries_seen.append((entry.name, info.st_dev, info.st_ino, info.st_mode,
                                             info.st_size, info.st_mtime_ns, info.st_ctime_ns))
            entries_seen.sort()
            revision = hashlib.sha256(repr(entries_seen).encode("utf-8")).hexdigest()
            return [item[0] for item in entries_seen], False, revision

        if os.name == "nt":
            with _pin_windows_write_directories(self.repo_root, path, create=False):
                return collect(path)
        with self._target_directory(path, create=False) as directory:
            return collect(directory)

    def _atomic_record(self, path: Path, data: dict[str, Any]) -> None:
        # Separate from target publication so tests/cancellation can interrupt targets only.
        raw = json.dumps(data, sort_keys=True).encode("utf-8")
        if len(raw) > 12 * 1024 * 1024:
            raise RepoPlanError("Operation record exceeds 12 MiB limit")
        temp_name = f".tmp_{uuid.uuid4().hex}"
        if os.name != "nt":
            pinned_fd = (getattr(self._storage_path_guard, "intents_fd", None)
                         if path.parent == self.intents_dir else None)
            _atomic_write_posix(self.repo_root, path, raw, parent_fd=pinned_fd, temp_name=temp_name)
            return
        temporary = path.with_name(temp_name)
        created = False
        try:
            with temporary.open("xb") as stream:
                created = True
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if created:
                temporary.unlink(missing_ok=True)

    def _request_replay(self, key: str, payload_sha: str) -> dict[str, Any] | None:
        if not key or not self._record_exists(self._request_path(key)):
            return None
        record = self._read_record(self._request_path(key))
        if record.get("payload_sha256") != payload_sha:
            raise RepoPlanConflictError(f"Idempotency key '{key}' reused with different payload")
        if record.get("status") == "pending" and record.get("intent_id"):
            intent_path = self._intent_path(record["intent_id"])
            if self._record_exists(intent_path):
                intent = OperationIntent.from_dict(self._read_record(intent_path))
                if (intent.status == "completed" and intent.payload_sha256 == payload_sha
                        and intent.idempotency_key == key and isinstance(intent.result, dict)):
                    record = {"payload_sha256": payload_sha, "status": "completed", "result": intent.result}
                    self._save_request(key, record)
            else:
                raise RepoPlanConflictError(
                    "Idempotent operation references a missing intent and requires reconciliation"
                )
        if record.get("status") != "completed" or not isinstance(record.get("result"), dict):
            raise RepoPlanConflictError("Idempotent operation remains pending or requires reconciliation")
        result = record.get("result")
        if not isinstance(result, dict):
            raise RepoPlanConflictError("Idempotent result is invalid")
        return result

    def save_plan_file(
        self, rel_path: str, plan_dict: dict[str, Any], *,
        expected_revision: str | None = None, owner: str = "agent",
        idempotency_key: str = "", lease_check_fn: Callable[[], bool] | None = None,
        client_request_fingerprint: str = "",
        client_response_data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        validate_plan_dict(plan_dict, repo_root=self.repo_root)
        return self._save_targets("save_plan", [(rel_path, serialize_plan_json(plan_dict).encode("utf-8"), expected_revision)],
                                  owner, idempotency_key, lease_check_fn,
                                  client_request_fingerprint=client_request_fingerprint,
                                  client_plan_snapshot=plan_dict if client_request_fingerprint else None,
                                  client_response_data=client_response_data)

    def save_project_attributes(
        self, manifest: bytes, manifest_revision: str, attributes: bytes, expected: str, *,
        owner: str, idempotency_key: str, lease_check_fn: Callable[[], bool],
    ) -> dict[str, Any]:
        from ..repo_knowledge import _MANIFEST, _PROJECT_ATTRIBUTES, validate_knowledge_file
        from ..repo_knowledge_portability import validate_attributes_candidate

        if not callable(lease_check_fn) or lease_check_fn() is not True:
            raise RepoPlanConflictError("Project attributes write is not authorized")
        if not idempotency_key or compute_bytes_sha256(manifest) != manifest_revision:
            raise RepoPlanValidationError("Project attributes require a current manifest and operation key")
        validate_knowledge_file(_MANIFEST, manifest)
        validate_attributes_candidate(attributes, expected)
        return self._save_targets(
            "save_knowledge", [(_MANIFEST, manifest, manifest_revision),
                               (_PROJECT_ATTRIBUTES, attributes, expected)],
            owner, idempotency_key, lease_check_fn,
        )

    def save_project_bootstrap(
        self, manifest: bytes, *, owner: str, idempotency_key: str,
        lease_check_fn: Callable[[], bool],
    ) -> dict[str, Any]:
        """Create project identity and portable Git attributes in one journaled operation."""
        from ..repo_knowledge import (
            _MANIFEST, _PROJECT_ATTRIBUTES, _PROJECT_ATTRIBUTES_DATA, validate_knowledge_file,
        )

        if not callable(lease_check_fn) or lease_check_fn() is not True:
            raise RepoPlanConflictError("Project bootstrap is not authorized")
        if not idempotency_key:
            raise RepoPlanValidationError("Project bootstrap requires an operation key")
        validate_knowledge_file(_MANIFEST, manifest)
        return self._save_targets(
            "save_knowledge", [(_MANIFEST, manifest, ""),
                               (_PROJECT_ATTRIBUTES, _PROJECT_ATTRIBUTES_DATA, "")],
            owner, idempotency_key, lease_check_fn,
        )

    def save_knowledge_file(
        self, rel_path: str, data: bytes, *, expected_revision: str,
        owner: str, idempotency_key: str, lease_check_fn: Callable[[], bool],
    ) -> dict[str, Any]:
        """Use the existing revision, journal and checkout fence for knowledge writes.

        Internal service boundary: the caller must provide a server-owned
        authorization/lease check, not a value taken from repository content.
        """
        from ..repo_knowledge import validate_knowledge_file

        if not callable(lease_check_fn) or lease_check_fn() is not True:
            raise RepoPlanConflictError("Knowledge write is not authorized")
        if not idempotency_key or not isinstance(expected_revision, str):
            raise RepoPlanValidationError("Knowledge writes require a revision and operation key")
        record = validate_knowledge_file(rel_path, data)
        self._validate_handoff_parent(record, expected_revision)
        return self._save_targets(
            "save_knowledge", [(rel_path, data, expected_revision)],
            owner, idempotency_key, lease_check_fn,
        )

    def _knowledge_batch_fence(self) -> dict[str, Any]:
        """Read the small durable local publication marker without creating files."""
        path = self.intents_dir / "knowledge-batch-fence.json"
        try:
            validate_repo_path(path.relative_to(self.repo_root).as_posix(), repo_root=self.repo_root)
            for candidate in (path, *path.parents):
                if candidate == self.repo_root:
                    break
                if candidate.is_symlink() or getattr(candidate, "is_junction", lambda: False)():
                    raise RepoPlanConflictError("Knowledge batch fence path contains a link")
            record = self._read_record(path, max_record_bytes=4096)
        except FileNotFoundError:
            return {"state": "idle", "epoch": ""}
        except (OSError, ValueError, RepoPlanError) as exc:
            raise RepoPlanConflictError("Knowledge batch fence unavailable") from exc
        if (
            set(record) != {"state", "epoch", "operation_digest"}
            or record["state"] not in ("pending", "idle")
            or not isinstance(record["epoch"], str)
            or len(record["epoch"]) != 32
            or any(c not in "0123456789abcdef" for c in record["epoch"])
            or not isinstance(record["operation_digest"], str)
            or len(record["operation_digest"]) != 64
            or any(c not in "0123456789abcdef" for c in record["operation_digest"])
        ):
            raise RepoPlanConflictError("Invalid knowledge batch fence")
        return record

    def knowledge_read_epoch(self) -> str:
        """Fail closed during a partial publication; no reader-side writes."""
        record = self._knowledge_batch_fence()
        if record["state"] != "idle":
            raise RepoPlanConflictError("Knowledge publication pending explicit recovery")
        return str(record["epoch"])

    def _begin_knowledge_batch(self, key: str) -> None:
        # Caller holds the existing physical-worktree storage lock.
        current = self._knowledge_batch_fence()
        digest = compute_bytes_sha256(key.encode("utf-8"))
        if current["state"] == "pending":
            if current["operation_digest"] != digest:
                raise RepoPlanConflictError("Another knowledge batch requires recovery")
            return
        self._atomic_record(self.intents_dir / "knowledge-batch-fence.json", {
            "state": "pending", "epoch": uuid.uuid4().hex, "operation_digest": digest,
        })

    def _finish_knowledge_batch(self, key: str) -> None:
        current = self._knowledge_batch_fence()
        if current["state"] != "pending" or current["operation_digest"] != compute_bytes_sha256(key.encode("utf-8")):
            raise RepoPlanConflictError("Knowledge batch fence identity changed")
        self._atomic_record(self.intents_dir / "knowledge-batch-fence.json", {
            **current, "state": "idle",
        })

    def save_knowledge_batch(
        self, candidates: list[tuple[str, bytes, str]], *, owner: str,
        idempotency_key: str, lease_check_fn: Callable[[], bool],
    ) -> dict[str, Any]:
        """Publish a reviewed bounded batch through the existing recovery journal.

        The first target is the exact, unchanged project manifest. Including
        it in the journal makes its revision a precondition during recovery too.
        Other targets are declarations or historical handoffs, not live tasks.
        """
        if not callable(lease_check_fn) or lease_check_fn() is not True:
            raise RepoPlanConflictError("Knowledge batch write is not authorized")
        if not idempotency_key:
            raise RepoPlanValidationError("Knowledge batch requires an operation key")
        self._validate_knowledge_batch(candidates)
        return self._save_targets("save_knowledge_batch", list(candidates), owner,
                                  idempotency_key, lease_check_fn)

    def withdraw_migration_knowledge_batch(
        self, key: str, expected_targets: dict[str, tuple[str, str]], *,
        authorize_write: Callable[[], bool],
    ) -> dict[str, Any]:
        """Withdraw only unchanged, newly created migration records.

        The original journal and withdrawn bytes remain in local storage.
        A pending fence covers every interruption until withdrawal is complete.
        """
        if not re.fullmatch(r"[0-9a-f]{64}", key) or authorize_write() is not True:
            raise RepoPlanConflictError("Migration withdrawal requires authorization")
        if not self.intents_dir.exists():
            self.knowledge_read_epoch()
            return {"status": "not_started"}
        with _guard_storage_paths(self), self._lock_storage():
            request_path = self._request_path(key)
            if not self._record_exists(request_path):
                self.knowledge_read_epoch()
                return {"status": "not_started"}
            request = self._read_record(request_path)
            intent_id = request.get("intent_id") or (request.get("result") or {}).get("intent_id")
            if not isinstance(intent_id, str) or not re.fullmatch(r"intent_[0-9a-f]{32}", intent_id):
                raise RepoPlanConflictError("Migration withdrawal has no valid intent")
            intent = OperationIntent.from_dict(self._read_record(self._intent_path(intent_id)))
            if (intent.operation != "save_knowledge_batch" or intent.owner != "local-operator"
                    or intent.idempotency_key != key or intent.payload_sha256 != request.get("payload_sha256")
                    or intent.status not in {"pending", "completed", "aborted"}
                    or intent.context != self._context()
                    or len(intent.targets) != len(expected_targets)
                    or any(expected_targets.get(t.rel_path) != (t.expected_sha256, t.candidate_sha256)
                           for t in intent.targets)):
                raise RepoPlanConflictError("Migration withdrawal identity changed")
            self._check_fence(intent.context, authorize_write)
            batch = [(t.rel_path, base64.b64decode(t.candidate_base64 or "", validate=True),
                      t.expected_sha256) for t in intent.targets]
            self._validate_knowledge_batch(batch)
            for target, (path, data, expected) in zip(intent.targets[1:], batch[1:]):
                if (expected or not path.startswith((".local-ai-hub/agent-os/tasks/",
                                                     ".local-ai-hub/agent-os/memory/",
                                                     ".local-ai-hub/agent-os/incidents/"))
                        or compute_bytes_sha256(data) != target.candidate_sha256):
                    raise RepoPlanConflictError("Only new migration records can be withdrawn")
            if self._target_sha256(intent.targets[0].rel_path) != intent.targets[0].expected_sha256:
                raise RepoPlanConflictError("Migration manifest changed")
            archive_rel = self.intents_dir.relative_to(self.repo_root).as_posix()
            moves = []
            for index, target in enumerate(intent.targets[1:], 1):
                archive = f"{archive_rel}/withdrawn_{intent_id}_{index}.json"
                current = self._target_sha256(target.rel_path)
                saved = self._target_sha256(archive)
                if current not in ("", target.candidate_sha256) or saved not in ("", target.candidate_sha256):
                    raise RepoPlanConflictError("Migration record changed before withdrawal")
                if current and saved:
                    raise RepoPlanConflictError("Migration record reappeared after withdrawal")
                moves.append((target, archive, current))
            if intent.status == "aborted":
                if any(current for _, _, current in moves):
                    raise RepoPlanConflictError("Withdrawn migration record reappeared")
                if request.get("status") != "aborted":
                    self._save_request(key, {"payload_sha256": intent.payload_sha256, "status": "aborted",
                                             "intent_id": intent.intent_id})
                fence = self._knowledge_batch_fence()
                if fence["state"] == "pending":
                    self._finish_knowledge_batch(key)
                return {"status": "withdrawn"}
            fence = self._knowledge_batch_fence()
            if fence["state"] == "idle" and any(current for _, _, current in moves):
                raise RepoPlanConflictError("Published migration records are already visible; withdrawal requires review")
            self._assert_request_owned(intent)
            self._begin_knowledge_batch(key)
            audit_path = self.intents_dir / f"withdrawal_{intent_id}.json"
            if not self._record_exists(audit_path):
                self._atomic_record(audit_path, {"schema_version": 1, "intent": intent.to_dict()})
            else:
                audit = self._read_record(audit_path)
                if audit.get("intent", {}).get("payload_sha256") != intent.payload_sha256:
                    raise RepoPlanConflictError("Migration withdrawal audit changed")
            for target, archive, current in moves:
                if not current:
                    continue
                self._check_fence(intent.context, authorize_write)
                validate_repo_path(target.rel_path, repo_root=self.repo_root)
                if self._target_sha256(target.rel_path) != target.candidate_sha256:
                    raise RepoPlanConflictError("Migration record changed during withdrawal")
                source, destination = self.repo_root / target.rel_path, self.repo_root / archive
                if os.name == "nt":
                    with _pin_windows_write_directories(self.repo_root, source.parent):
                        os.rename(source, destination)
                else:
                    with self._target_directory(source.parent, create=False) as parent_fd:
                        os.rename(source.name, destination.name, src_dir_fd=parent_fd,
                                  dst_dir_fd=self._storage_path_guard.intents_fd)
                        os.fsync(parent_fd)
                        os.fsync(self._storage_path_guard.intents_fd)
                if self._target_sha256(archive) != target.candidate_sha256:
                    raise RepoPlanConflictError("Withdrawn record changed; preserved in local journal")
            self._check_fence(intent.context, authorize_write)
            if any(self._target_sha256(t.rel_path) for t in intent.targets[1:]):
                raise RepoPlanConflictError("Migration records changed before withdrawal acknowledgement")
            intent.status = "aborted"
            self._save_intent(intent)
            self._save_request(key, {"payload_sha256": intent.payload_sha256, "status": "aborted",
                                     "intent_id": intent.intent_id})
            self._finish_knowledge_batch(key)
            return {"status": "withdrawn"}

    @staticmethod
    def _validate_handoff_parent(record: dict[str, Any], expected_revision: str) -> None:
        if record.get("kind") != "handoff":
            return
        previous = record["payload"].get("previous_attempt")
        if previous is not None and previous["parent_revision"] != expected_revision:
            raise RepoPlanConflictError("Handoff attempt parent must match the adopted record revision")

    def _reject_handoff_lineage_reset(self, path: str, data: bytes, actual: str) -> None:
        if not actual or not path.startswith(".local-ai-hub/agent-os/handoffs/"):
            return
        from ..repo_knowledge import _MAX_TASK_BYTES, validate_knowledge_file

        candidate = validate_knowledge_file(path, data)
        if candidate["payload"].get("previous_attempt") is not None:
            return
        previous = self._read_record(self.repo_root / path, max_record_bytes=_MAX_TASK_BYTES)
        if self._target_sha256(path) != actual:
            raise RepoPlanConflictError("Handoff changed during lineage check")
        if not isinstance(previous.get("payload"), dict) or previous["payload"].get("previous_attempt") is not None:
            raise RepoPlanConflictError("Cannot reset published handoff attempt ancestry")

    @staticmethod
    def _validate_knowledge_batch(candidates: list[tuple[str, bytes, str]]) -> None:
        from ..repo_knowledge import _MANIFEST, validate_knowledge_file

        if not 2 <= len(candidates) <= 17:
            raise RepoPlanValidationError("Knowledge batch must contain 1–16 records and a manifest fence")
        path, data, revision = candidates[0]
        if path != _MANIFEST or compute_bytes_sha256(data) != revision:
            raise RepoPlanValidationError("Knowledge batch requires an unchanged manifest fence")
        manifest = validate_knowledge_file(path, data)
        if manifest["mode"] == "read_only":
            raise RepoPlanConflictError("Knowledge project is read-only")
        seen = {path}
        for path, data, revision in candidates[1:]:
            if path in seen or not isinstance(revision, str) or (
                revision and (len(revision) != 64 or any(c not in "0123456789abcdef" for c in revision))
            ):
                raise RepoPlanValidationError("Invalid or duplicate knowledge batch target")
            seen.add(path)
            record = validate_knowledge_file(path, data)
            RepoPlanStorage._validate_handoff_parent(record, revision)
            if record["project_id"] != manifest["project_id"] or record.get("kind") in {None, "review", "finding"}:
                raise RepoPlanValidationError("Invalid knowledge batch project or record kind")

    def save_spec_and_plan(
        self, spec_rel_path: str, spec_content: str, plan_rel_path: str,
        plan_dict: dict[str, Any], *, expected_spec_rev: str | None = None,
        expected_plan_rev: str | None = None, owner: str = "agent",
        idempotency_key: str = "", lease_check_fn: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        validate_plan_dict(plan_dict, repo_root=self.repo_root)
        return self._save_targets("save_spec_and_plan", [
            (spec_rel_path, spec_content.encode("utf-8"), expected_spec_rev),
            (plan_rel_path, serialize_plan_json(plan_dict).encode("utf-8"), expected_plan_rev),
        ], owner, idempotency_key, lease_check_fn)

    def _save_targets(
        self, operation: str, candidates: list[tuple[str, bytes, str | None]],
        owner: str, key: str, lease_check_fn: Callable[[], bool] | None,
        *, client_request_fingerprint: str = "", client_plan_snapshot: dict[str, Any] | None = None,
        client_response_data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        paths = [path for path, _, _ in candidates]
        if not isinstance(owner, str) or not owner or len(owner) > 256:
            raise RepoPlanError("Operation owner must be a nonempty string of at most 256 characters")
        if not isinstance(key, str) or len(key) > 1024:
            raise RepoPlanError("Idempotency key must be a string of at most 1024 characters")
        for path in paths:
            validate_repo_path(path, repo_root=self.repo_root)
        if len({str((self.repo_root / path).resolve()).casefold() if os.name == "nt" else str((self.repo_root / path).resolve()) for path in paths}) != len(paths):
            raise RepoPlanConflictError("Operation targets must be distinct files")
        if sum(len(data) for _, data, _ in candidates) > 8 * 1024 * 1024:
            raise RepoPlanError("Recovery candidate exceeds 8 MiB operation limit")
        return self._save_targets_pinned(operation, candidates, owner, key, lease_check_fn,
                                         client_request_fingerprint=client_request_fingerprint,
                                         client_plan_snapshot=client_plan_snapshot,
                                         client_response_data=client_response_data)

    @_pin_windows_storage_paths
    def _save_targets_pinned(
        self, operation: str, candidates: list[tuple[str, bytes, str | None]],
        owner: str, key: str, lease_check_fn: Callable[[], bool] | None,
        *, client_request_fingerprint: str = "", client_plan_snapshot: dict[str, Any] | None = None,
        client_response_data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self._ensure_intents_dir()
        # One physical-worktree lock covers revision checks, request keys, both targets,
        # and recovery. A custom intents directory must not create another lock domain.
        with self._lock_storage():
            context = self._context()
            self._check_fence(context, lease_check_fn)
            fingerprint = {"operation": operation, "owner": owner, "context": context,
                           "targets": [{"path": path, "candidate": compute_bytes_sha256(data), "expected": expected}
                                       for path, data, expected in candidates]}
            payload_sha = compute_bytes_sha256(json.dumps(fingerprint, sort_keys=True).encode("utf-8"))
            batch_pending = False
            if operation in {"save_knowledge", "save_knowledge_batch"}:
                marker = self._knowledge_batch_fence()
                batch_pending = marker["state"] == "pending"
                if batch_pending and (operation != "save_knowledge_batch"
                                      or marker["operation_digest"] != compute_bytes_sha256(key.encode("utf-8"))):
                    raise RepoPlanConflictError("Knowledge publication pending explicit recovery")
            replay = self._request_replay(key, payload_sha)
            if replay is not None:
                if batch_pending:
                    # Crash after journal completion, before releasing readers.
                    if any(self._target_sha256(path) != compute_bytes_sha256(data) for path, data, _ in candidates):
                        raise RepoPlanConflictError("Completed knowledge batch changed before acknowledgement")
                    self._check_fence(context, lease_check_fn)
                    self._finish_knowledge_batch(key)
                return replay
            if batch_pending:
                raise RepoPlanConflictError("Knowledge batch requires explicit recovery")
            targets = []
            for path, data, expected in candidates:
                actual = self._target_sha256(path)
                # Bootstrap may encounter the identical managed attributes file
                # already present. Keep the request fingerprint stable on replay.
                identical_attributes = False
                if operation == "save_knowledge" and path == ".local-ai-hub/.gitattributes" and expected == "":
                    from ..repo_knowledge import _PROJECT_ATTRIBUTES_DATA
                    identical_attributes = data == _PROJECT_ATTRIBUTES_DATA and actual == compute_bytes_sha256(data)
                if expected is not None and expected != actual and not identical_attributes:
                    raise RepoPlanConflictError(f"Content revision conflict on {path}: expected {expected}, found {actual}")
                if operation in {"save_knowledge", "save_knowledge_batch"}:
                    self._reject_handoff_lineage_reset(path, data, actual)
                targets.append(IntentTarget(path, actual, compute_bytes_sha256(data),
                                            candidate_base64=base64.b64encode(data).decode("ascii")))
            changed = [target.rel_path for target in targets if target.expected_sha256 != target.candidate_sha256]
            result: dict[str, Any] = {"success": True, "saved": True, "no_op": not changed, "changed_paths": changed}
            if client_request_fingerprint:
                result["client_request_fingerprint"] = client_request_fingerprint
                if client_response_data is not None:
                    result["client_response_data"] = copy.deepcopy(client_response_data)
                if not changed:
                    result["client_plan_snapshot"] = copy.deepcopy(client_plan_snapshot)
            if operation in {"save_plan", "save_knowledge"}:
                result["file_revision"] = targets[0].candidate_sha256
            elif operation == "save_knowledge_batch":
                result["file_revisions"] = {target.rel_path: target.candidate_sha256 for target in targets[1:]}
            else:
                result.update(spec_revision=targets[0].candidate_sha256, plan_revision=targets[1].candidate_sha256)
            if not changed:
                self._save_request(key, {"payload_sha256": payload_sha, "status": "completed", "result": result})
                return result
            # No automatic retention eviction: retry keys never silently become reusable.
            # Capacity exhaustion is explicit; unresolved operations remain recoverable.
            if len(list(islice(self._record_paths("*.intent.json"), MAX_JOURNAL_RECORDS))) >= MAX_JOURNAL_RECORDS:
                raise RepoPlanError("Operation intent capacity reached; explicit archival required")
            intent_id = f"intent_{uuid.uuid4().hex}"
            result["intent_id"] = intent_id
            intent = OperationIntent(intent_id, operation, key, payload_sha, owner, time.time(), "pending", targets,
                                     context["git_branch"], context["git_head"], context, result)
            snapshot = intent.to_dict()
            snapshot_hash = compute_bytes_sha256(json.dumps(snapshot, sort_keys=True).encode("utf-8"))
            self._save_request(key, {"payload_sha256": payload_sha, "status": "pending", "intent_id": intent_id,
                                     "reserved_intent": snapshot, "reserved_intent_sha256": snapshot_hash,
                                     "fingerprint": fingerprint})
            self._save_intent(intent)
            if operation == "save_knowledge_batch":
                self._begin_knowledge_batch(key)
            for target, (_, data, _) in zip(targets, candidates):
                self._check_fence(context, lease_check_fn)
                validate_repo_path(target.rel_path, repo_root=self.repo_root)
                if self._target_sha256(target.rel_path) != target.expected_sha256:
                    raise RepoPlanConflictError(f"Content revision conflict before publish: {target.rel_path}")
                if target.expected_sha256 != target.candidate_sha256:
                    self._atomic_write_bytes(self.repo_root / target.rel_path, data)
                if self._target_sha256(target.rel_path) != target.candidate_sha256:
                    raise RepoPlanError(f"Stored byte verification failed: {target.rel_path}")
                target.status = "confirmed"
                self._save_intent(intent)
            self._check_fence(context, lease_check_fn)
            for target in targets:
                if self._target_sha256(target.rel_path) != target.candidate_sha256:
                    raise RepoPlanConflictError(f"Content changed before acknowledgement: {target.rel_path}")
            self._complete_intent(intent)
            if operation == "save_knowledge_batch":
                self._finish_knowledge_batch(key)
            return result

    def _assert_request_owned(self, intent: OperationIntent) -> None:
        # Recovery must not replace a request that belongs to another intent or
        # a different payload. A missing journal entry is not proof that an
        # older operation never published its targets.
        if intent.idempotency_key:
            request_path = self._request_path(intent.idempotency_key)
            if self._record_exists(request_path):
                record = self._read_record(request_path)
                if record.get("payload_sha256") != intent.payload_sha256:
                    raise RepoPlanConflictError("Idempotency key belongs to a different payload")
                if record.get("status") == "pending" and record.get("intent_id") != intent.intent_id:
                    raise RepoPlanConflictError("Idempotency key belongs to a different intent")
                if record.get("status") == "completed" and record.get("result") != intent.result:
                    raise RepoPlanConflictError("Idempotency key already has a different result")
                if record.get("status") not in ("pending", "completed"):
                    raise RepoPlanConflictError("Idempotency record requires reconciliation")
    def _complete_intent(self, intent: OperationIntent) -> None:
        self._assert_request_owned(intent)
        intent.status = "completed"
        self._save_intent(intent)
        if intent.result is not None:
            self._save_request(intent.idempotency_key, {"payload_sha256": intent.payload_sha256,
                                                       "status": "completed", "result": intent.result})

    def _validated_reserved_intent(self, key: str, request: dict[str, Any]) -> OperationIntent:
        """Validate a self-contained, fingerprint-bound reservation."""
        snapshot, fingerprint = request.get("reserved_intent"), request.get("fingerprint")
        if not isinstance(snapshot, dict) or not isinstance(fingerprint, dict):
            raise RepoPlanConflictError("Missing intent has no durable reservation snapshot")
        intent = OperationIntent.from_dict(snapshot)
        expected_hash = compute_bytes_sha256(json.dumps(fingerprint, sort_keys=True).encode("utf-8"))
        snapshot_hash = compute_bytes_sha256(json.dumps(snapshot, sort_keys=True).encode("utf-8"))
        targets = fingerprint.get("targets")
        if (request.get("reserved_intent_sha256") != snapshot_hash
                or request.get("status") != "pending" or request.get("intent_id") != intent.intent_id
                or request.get("payload_sha256") != expected_hash or intent.payload_sha256 != expected_hash
                or intent.idempotency_key != key or intent.status != "pending" or not intent.targets
                or fingerprint.get("operation") != intent.operation or fingerprint.get("owner") != intent.owner
                or fingerprint.get("context") != intent.context or not isinstance(intent.context, dict)
                or not isinstance(intent.result, dict) or not isinstance(targets, list)
                or len(targets) != len(intent.targets)):
            raise RepoPlanConflictError("Missing intent reservation identity mismatch")
        total = 0
        for recorded, target in zip(targets, intent.targets):
            if (not isinstance(recorded, dict) or recorded.get("path") != target.rel_path
                    or recorded.get("candidate") != target.candidate_sha256
                    or recorded.get("expected") not in (None, target.expected_sha256)
                    or not isinstance(target.candidate_base64, str)):
                raise RepoPlanConflictError("Missing intent reservation target mismatch")
            validate_repo_path(target.rel_path, repo_root=self.repo_root)
            data = base64.b64decode(target.candidate_base64, validate=True)
            total += len(data)
            if total > 8 * 1024 * 1024 or compute_bytes_sha256(data) != target.candidate_sha256:
                raise RepoPlanConflictError("Missing intent reservation candidate mismatch")
        return intent

    def _restore_reserved_intent(self, key: str, request: dict[str, Any]) -> None:
        """Restore only verified new reservations; legacy records stay blocked."""
        self._save_intent(self._validated_reserved_intent(key, request))

    @_pin_windows_storage_paths
    def recover_pending_intents(self, *, lease_check_fn: Callable[[], bool] | None = None,
                                only_key: str | None = None,
                                resume_unapplied: bool = False,
                                expected_targets: dict[str, tuple[str, str]] | None = None) -> list[dict[str, Any]]:
        """Recover only verified partial saves; retain ambiguity for explicit reconciliation."""
        if resume_unapplied and not only_key:
            raise ValueError("resuming unapplied operations requires an explicit key")
        if getattr(self._storage_path_guard, "intents_fd", None) is None and not self.intents_dir.exists():
            return []
        if not getattr(self._storage_path_guard, "active", False):
            # The intents directory can appear after the decorator's initial
            # absence check. Do not continue recovery without path guards.
            with _guard_storage_paths(self):
                return self.recover_pending_intents(
                    lease_check_fn=lease_check_fn,
                    only_key=only_key,
                    resume_unapplied=resume_unapplied,
                    expected_targets=expected_targets,
                )
        self._ensure_intents_dir()
        outcomes = []
        with self._lock_storage():
            if only_key:
                request = self._read_record(self._request_path(only_key))
                if request.get("status") != "pending":
                    return []
                intent_path = self._intent_path(request["intent_id"])
                paths: Iterable[Path] = [intent_path]
                if not self._record_exists(intent_path):
                    self._restore_reserved_intent(only_key, request)
            else:
                paths = islice(self._record_paths("*.intent.json"), MAX_JOURNAL_RECORDS)
            for path in paths:
                try:
                    intent = OperationIntent.from_dict(self._read_record(path))
                    if only_key and (intent.idempotency_key != only_key or intent.payload_sha256 != request.get("payload_sha256")):
                        raise RepoPlanError("Recovery request identity mismatch")
                    if expected_targets is not None and (len(intent.targets) != len(expected_targets) or any(
                            expected_targets.get(t.rel_path) != (t.expected_sha256, t.candidate_sha256)
                            for t in intent.targets)):
                        raise RepoPlanError("Recovery targets do not match the steering request")
                    if intent.status != "pending" and not (only_key and intent.status == "completed"):
                        continue
                    self._assert_request_owned(intent)
                    if path != self._intent_path(intent.intent_id) or not intent.targets:
                        raise RepoPlanError("Invalid pending intent identity or targets")
                    for target in intent.targets:
                        validate_repo_path(target.rel_path, repo_root=self.repo_root)
                    current = [self._target_sha256(target.rel_path) for target in intent.targets]
                    if intent.operation == "save_knowledge_batch":
                        # An unattended plan recovery must not publish a
                        # knowledge batch. Require its exact reviewed targets
                        # and fresh local operator authorization.
                        if not only_key or expected_targets is None or lease_check_fn is None:
                            raise RepoPlanConflictError("Knowledge batch recovery requires explicit reviewed authorization")
                        self._check_fence(intent.context or self._context(), lease_check_fn)
                        batch = [(t.rel_path, base64.b64decode(t.candidate_base64 or "", validate=True),
                                  t.expected_sha256) for t in intent.targets]
                        if any(compute_bytes_sha256(data) != t.candidate_sha256
                               for t, (_, data, _) in zip(intent.targets, batch)):
                            raise RepoPlanConflictError("Knowledge batch recovery candidate hash mismatch")
                        self._validate_knowledge_batch(batch)
                        if current[0] != intent.targets[0].expected_sha256:
                            raise RepoPlanConflictError("Knowledge batch manifest changed")
                    if intent.operation == "save_knowledge":
                        self.knowledge_read_epoch()
                    if intent.operation == "save_knowledge_batch":
                        if intent.context != self._context():
                            raise RepoPlanConflictError("Knowledge batch checkout changed")
                        if any(actual not in (target.expected_sha256, target.candidate_sha256)
                               for target, actual in zip(intent.targets, current)):
                            raise RepoPlanConflictError("Knowledge batch target diverged")
                        self._begin_knowledge_batch(intent.idempotency_key)
                    if intent.status == "completed":
                        if (intent.context != self._context() or not isinstance(intent.result, dict)
                                or any(actual != target.candidate_sha256 for target, actual in zip(intent.targets, current))):
                            raise RepoPlanConflictError("Completed intent cannot be acknowledged safely")
                        self._check_fence(intent.context, lease_check_fn)
                        self._save_request(intent.idempotency_key, {"payload_sha256": intent.payload_sha256,
                                                      "status": "completed", "result": intent.result})
                        if intent.operation == "save_knowledge_batch":
                            self._finish_knowledge_batch(intent.idempotency_key)
                        outcomes.append({"intent_id": intent.intent_id, "resolution": "acknowledged", "status": "completed"})
                        continue
                    if intent.context is not None and intent.context != self._context():
                        resolution, status = "context_changed", "reconciled"
                    elif all(actual == target.candidate_sha256 for target, actual in zip(intent.targets, current)):
                        self._check_fence(intent.context or self._context(), lease_check_fn)
                        for target in intent.targets:
                            target.status = "confirmed"
                        self._complete_intent(intent)
                        resolution, status = "already_applied", "completed"
                    elif any(actual not in (target.expected_sha256, target.candidate_sha256)
                             for target, actual in zip(intent.targets, current)):
                        resolution, status = "diverged", "reconciled"
                    elif not resume_unapplied and all(actual == target.expected_sha256 for target, actual in zip(intent.targets, current)):
                        resolution, status = "unapplied_discarded", "aborted"
                    elif intent.context is None or any(target.candidate_base64 is None for target in intent.targets):
                        resolution, status = "recovery_material_missing", "pending"
                    else:
                        # Verify every recovery candidate before publishing any remaining file.
                        payloads = []
                        for target in intent.targets:
                            if target.candidate_base64 is None:
                                raise RepoPlanError("Recovery material missing")
                            payloads.append(base64.b64decode(target.candidate_base64, validate=True))
                        if sum(map(len, payloads)) > 8 * 1024 * 1024:
                            raise RepoPlanError("Recovery candidate exceeds operation limit")
                        for target, data in zip(intent.targets, payloads):
                            if compute_bytes_sha256(data) != target.candidate_sha256:
                                raise RepoPlanError("Recovery candidate hash mismatch")
                            if target.rel_path.endswith(".plan.json"):
                                validate_plan_dict(parse_plan_json(data), repo_root=self.repo_root)
                            if intent.operation == "save_knowledge":
                                from ..repo_knowledge import (
                                    _MANIFEST, _PROJECT_ATTRIBUTES, validate_knowledge_file,
                                )
                                if target.rel_path == _PROJECT_ATTRIBUTES:
                                    from ..repo_knowledge_portability import validate_attributes_candidate
                                    if len(intent.targets) != 2 or intent.targets[0].rel_path != _MANIFEST:
                                        raise RepoPlanConflictError("Invalid project attributes recovery target")
                                    validate_attributes_candidate(data, target.expected_sha256)
                                else:
                                    record = validate_knowledge_file(target.rel_path, data)
                                    self._validate_handoff_parent(record, target.expected_sha256)
                        for target, actual, data in zip(intent.targets, current, payloads):
                            self._check_fence(intent.context, lease_check_fn)
                            validate_repo_path(target.rel_path, repo_root=self.repo_root)
                            if self._target_sha256(target.rel_path) != actual:
                                raise RepoPlanConflictError("Recovery target changed during reconciliation")
                            if actual != target.candidate_sha256:
                                if intent.operation in {"save_knowledge", "save_knowledge_batch"}:
                                    self._reject_handoff_lineage_reset(target.rel_path, data, actual)
                                self._atomic_write_bytes(self.repo_root / target.rel_path, data)
                            target.status = "confirmed"
                            self._save_intent(intent)
                        self._check_fence(intent.context, lease_check_fn)
                        if not all(self._target_sha256(t.rel_path) == t.candidate_sha256 for t in intent.targets):
                            raise RepoPlanConflictError("Recovery bytes changed before acknowledgement")
                        self._complete_intent(intent)
                        resolution, status = "forward_recovered", "completed"
                    intent.status = status
                    self._save_intent(intent)
                    if intent.operation == "save_knowledge_batch" and status == "completed":
                        self._finish_knowledge_batch(intent.idempotency_key)
                    outcomes.append({"intent_id": intent.intent_id, "resolution": resolution, "status": status})
                except Exception as exc:
                    # Corrupt records or lost fences never become completion evidence.
                    logger.warning("Pending intent recovery stopped for %s: %s", path, exc)
                    outcomes.append({"intent_id": path.name, "resolution": "recovery_blocked", "status": "pending"})
        return outcomes
