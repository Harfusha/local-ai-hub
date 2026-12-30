"""Identity and lock primitives for transactional install state handoffs.

Runtime callers must pass the install root explicitly. Editable and wheel
installations do not share a reliable filesystem layout, so this module never
guesses the root from ``__file__`` or ``sys.prefix``.

These primitives do not fence a service manager from restarting an older
supervisor after the lease is released. Install transactions must disable the
verified old manager and prove its supervisor stopped before changing state.
Keep the manager disabled between state mutation windows; hold the lease across
each state migration or restoration. Enable a manager only after transaction
commit or verified rollback.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
import os
from pathlib import Path
import stat
import sys
import tempfile
import time

from .file_locks import _open_lock_file, replace_with_windows_retry


INSTALL_MANIFEST_NAME = ".local-ai-hub-install-ownership.json"
STATE_OWNER_MANIFEST_NAME = ".local-ai-hub-state-owner.json"
STATE_OWNER_SCHEMA_VERSION = 1
STATE_GUARD_NAME = "supervisor.lock.guard"
RUNTIME_INSTALL_ROOT_ENV = "LOCAL_AI_INSTALL_ROOT"
_MAX_MANIFEST_BYTES = 64 * 1024
_REPARSE_POINT = 0x400


class InstallIdentityError(ValueError):
    """Install or state identity is absent, malformed, or inconsistent."""


@dataclass(frozen=True, slots=True)
class InstallIdentity:
    install_id: str
    install_root: Path


@dataclass(frozen=True, slots=True)
class StateOwnerTransfer:
    """Receipt for one owner-marker replacement, not a backup of state data.

    Install orchestration must restore its state/config/payload snapshots before
    calling ``restore_state_owner`` while retaining the same lease.
    """

    state_dir: Path
    previous_bytes: bytes | None
    written_bytes: bytes
    previous_owner: InstallIdentity | None
    new_owner: InstallIdentity


def _is_reparse_point(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    attributes = int(getattr(info, "st_file_attributes", 0))
    return stat.S_ISLNK(info.st_mode) or bool(attributes & _REPARSE_POINT)


def _has_reparse_component(path: Path) -> bool:
    absolute = Path(os.path.abspath(path))
    cursor = Path(absolute.anchor)
    for component in absolute.parts[1:]:
        cursor = cursor / component
        if _is_reparse_point(cursor):
            return True
    return False


def _directory(path: Path | str, *, create: bool = False) -> Path:
    raw = Path(path).expanduser()
    if not raw.is_absolute():
        raw = raw.absolute()
    raw = Path(os.path.abspath(raw))
    if _has_reparse_component(raw):
        raise InstallIdentityError(f"directory contains a link or reparse point: {raw}")
    if create:
        try:
            raw.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise InstallIdentityError(f"directory is unavailable: {raw}") from exc
    try:
        resolved = raw.resolve(strict=True)
    except OSError as exc:
        raise InstallIdentityError(f"directory is unavailable: {raw}") from exc
    if resolved == Path(resolved.anchor) or not resolved.is_dir():
        raise InstallIdentityError(f"invalid directory: {resolved}")
    return resolved


def _read_regular_bytes(path: Path) -> bytes | None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if (stat.S_ISLNK(info.st_mode)
            or int(getattr(info, "st_file_attributes", 0)) & _REPARSE_POINT
            or not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_size > _MAX_MANIFEST_BYTES):
        raise InstallIdentityError(f"manifest is not a bounded regular file: {path}")
    try:
        payload = path.read_bytes()
    except OSError as exc:
        raise InstallIdentityError(f"manifest is unreadable or invalid: {path}") from exc
    if len(payload) > _MAX_MANIFEST_BYTES:
        raise InstallIdentityError(f"manifest is not a bounded regular file: {path}")
    return payload


def _decode_manifest(path: Path, payload: bytes | None) -> dict[str, object] | None:
    if payload is None:
        return None
    try:
        data = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InstallIdentityError(f"manifest is unreadable or invalid: {path}") from exc
    if not isinstance(data, dict):
        raise InstallIdentityError(f"manifest must contain a JSON object: {path}")
    return data


def _read_regular_json(path: Path) -> dict[str, object] | None:
    return _decode_manifest(path, _read_regular_bytes(path))



def _windows_unprefixed_alias(value: str) -> str | None:
    """Recognize only the standard extended DOS drive and UNC spellings."""
    unc = "\\\\?\\UNC\\"
    extended = "\\\\?\\"
    if value.startswith(unc):
        remainder = value[len(unc):]
        parts = remainder.split("\\")
        if (len(parts) < 2 or not parts[0] or not parts[1]
                or parts[0] in {"?", ".", ".."} or parts[1] in {".", ".."}
                or any(part in {".", ".."} for part in parts[2:])):
            return None
        return "\\\\" + remainder
    if value.startswith(extended):
        tail = value[len(extended):]
        if (len(tail) >= 3 and tail[0] in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
                and tail[1:3] == ":\\" and not any(part in {".", ".."} for part in tail[3:].split("\\"))):
            return tail
    return None


def _windows_extended_alias_spelling(left: str, right: str) -> bool:
    """Do not widen case, relative components, or any device namespace."""
    return os.name == "nt" and (
        _windows_unprefixed_alias(left) == right or _windows_unprefixed_alias(right) == left
    )


def _install_marker_root(root: Path, recorded: object) -> Path:
    if recorded == str(root):
        return root
    # A Windows launcher may use an extended path even when the installer
    # recorded its ordinary spelling. Only try that exact, known alias;
    # never let a marker redirect the runtime to a different directory.
    if not isinstance(recorded, str) or not _windows_extended_alias_spelling(str(root), recorded):
        raise InstallIdentityError("install ownership root differs")
    marked = _directory(recorded)
    observed = _directory(root)
    if str(marked) != recorded or str(observed) != str(root):
        raise InstallIdentityError("install ownership root is not canonical")
    try:
        actual, expected = observed.stat(), marked.stat()
        if (not stat.S_ISDIR(actual.st_mode) or not stat.S_ISDIR(expected.st_mode)
                or actual.st_ino <= 0 or expected.st_ino <= 0
                or not os.path.samestat(actual, expected)):
            raise InstallIdentityError("install ownership alias does not identify the same directory")
    except OSError as exc:
        raise InstallIdentityError("install ownership alias is unavailable") from exc
    # Keep the canonical spelling already recorded by the verified installer,
    # including a historically recorded extended spelling.
    return marked


def read_install_identity(install_root: Path | str) -> InstallIdentity:
    """Read verified root and install ID from a supported install manifest."""
    root = _directory(install_root)
    data = _read_regular_json(root / INSTALL_MANIFEST_NAME)
    if data is None:
        raise InstallIdentityError(f"install ownership manifest is missing: {root}")
    install_id = data.get("install_id")
    if (type(data.get("schema_version")) is not int
            or data.get("schema_version") not in {1, 2}
            or data.get("product") != "local-ai-hub"
            or not isinstance(install_id, str)
            or not install_id.strip()
            or not isinstance(data.get("managed_paths"), list)):
        raise InstallIdentityError(f"install ownership identity is invalid: {root}")
    return InstallIdentity(install_id=install_id, install_root=_install_marker_root(root, data.get("install_root")))


def _state_owner_record(state_root: Path, owner: InstallIdentity) -> dict[str, object]:
    return {
        "schema_version": STATE_OWNER_SCHEMA_VERSION,
        "product": "local-ai-hub",
        "state_dir": str(state_root),
        "install_id": owner.install_id,
        "install_root": str(owner.install_root),
    }


def _read_state_owner(state_root: Path, raw: bytes | None = None) -> InstallIdentity | None:
    marker = state_root / STATE_OWNER_MANIFEST_NAME
    data = _decode_manifest(marker, _read_regular_bytes(marker) if raw is None else raw)
    if data is None:
        return None
    expected_fields = {"schema_version", "product", "state_dir", "install_id", "install_root"}
    if (set(data) != expected_fields
            or type(data.get("schema_version")) is not int
            or data.get("schema_version") != STATE_OWNER_SCHEMA_VERSION
            or data.get("product") != "local-ai-hub"
            or data.get("state_dir") != str(state_root)):
        raise InstallIdentityError("state owner manifest fields are invalid")
    install_root_value = data.get("install_root")
    install_id = data.get("install_id")
    if not isinstance(install_root_value, str) or not install_root_value:
        raise InstallIdentityError("state owner install root is invalid")
    if not isinstance(install_id, str) or not install_id.strip():
        raise InstallIdentityError("state owner install ID is invalid")
    owner_root = _directory(install_root_value)
    if str(owner_root) != install_root_value:
        raise InstallIdentityError("state owner install root is not canonical")
    install = read_install_identity(owner_root)
    if install.install_id != install_id:
        raise InstallIdentityError("state owner does not match install ownership manifest")
    return install


def read_state_owner_identity(state_dir: Path | str) -> InstallIdentity | None:
    """Read one owner snapshot; missing marker remains explicitly unclaimed.

    Transactional writers must call under ``state_directory_lease``.
    """
    state_root = _directory(state_dir)
    return _read_state_owner(state_root)


def runtime_install_root(
    explicit_root: Path | str | None = None,
    *,
    environ: dict[str, str] | None = None,
) -> Path | None:
    """Resolve identity root only from an explicit argument or launcher value."""
    env = os.environ if environ is None else environ
    env_root = env.get(RUNTIME_INSTALL_ROOT_ENV)
    if explicit_root is not None and env_root and Path(explicit_root) != Path(env_root):
        raise InstallIdentityError("explicit and launcher install roots differ")
    candidate = explicit_root if explicit_root is not None else env_root
    if candidate is None or not str(candidate).strip():
        return None
    root = _directory(candidate)
    return root


class StateDirectoryLease:
    """Exclusive owner of existing supervisor guard for one state directory."""

    def __init__(self, state_dir: Path | str, *, timeout: float = 30.0):
        if not math.isfinite(timeout) or timeout < 0:
            raise ValueError("timeout must be a finite nonnegative number")
        self._requested_state_dir = Path(state_dir)
        self.timeout = timeout
        self.state_dir: Path | None = None
        self.empty_at_acquire = False
        self._fd: int | None = None

    @property
    def active(self) -> bool:
        return self._fd is not None and self.state_dir is not None

    def __enter__(self) -> StateDirectoryLease:
        if self.active:
            raise RuntimeError("state directory lease is already active")
        state_root = _directory(self._requested_state_dir, create=True)
        try:
            # The persistent guard is not user state. Recheck under the lock below.
            initially_empty = all(entry.name == STATE_GUARD_NAME for entry in state_root.iterdir())
        except OSError as exc:
            raise InstallIdentityError("state directory contents are unavailable") from exc
        lock_path = state_root / STATE_GUARD_NAME
        fd = _open_lock_file(lock_path)
        try:
            if os.fstat(fd).st_size == 0:
                os.write(fd, b"\0")
                os.fsync(fd)
            deadline = time.monotonic() + self.timeout
            while True:
                os.lseek(fd, 0, os.SEEK_SET)
                try:
                    if sys.platform == "win32":
                        import msvcrt

                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except (OSError, ImportError) as exc:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("timed out acquiring state directory lease") from exc
                    time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
            try:
                no_concurrent_state = all(entry.name == STATE_GUARD_NAME for entry in state_root.iterdir())
            except OSError as exc:
                raise InstallIdentityError("state directory contents are unavailable") from exc
            self.state_dir = state_root
            self.empty_at_acquire = initially_empty and no_concurrent_state
            self._fd = fd
            return self
        except BaseException:
            os.close(fd)
            raise

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        fd = self._fd
        self._fd = None
        self.state_dir = None
        if fd is None:
            return
        try:
            if sys.platform == "win32":
                import msvcrt

                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    def require_active(self, state_dir: Path | None = None) -> Path:
        if not self.active or self.state_dir is None:
            raise RuntimeError("state directory lease is not active")
        if state_dir is not None and self.state_dir != state_dir:
            # Windows runners may pass TEMP using an 8.3 user name. Acquisition
            # resolves it. Revalidate only that original spelling, including
            # the directory's link/reparse checks, before accepting it again.
            if not (os.name == "nt" and state_dir == self._requested_state_dir
                    and state_dir.is_absolute() and ".." not in state_dir.parts
                    and "~" in str(state_dir) and _directory(state_dir) == self.state_dir):
                raise RuntimeError("state directory lease does not cover this path")
        return self.state_dir


def state_directory_lease(state_dir: Path | str, *, timeout: float = 30.0) -> StateDirectoryLease:
    """Return lease using same guard path and OS byte lock as the supervisor."""
    return StateDirectoryLease(state_dir, timeout=timeout)


def validate_runtime_identity(
    lease: StateDirectoryLease,
    install_root: Path | str | None = None,
) -> InstallIdentity | None:
    """Validate claimed state against an explicitly supplied runtime install root.

    A missing marker returns ``None`` for legacy/unclaimed startup. A present
    marker requires an explicit root; callers must not infer one from package
    location because editable and wheel installs have different layouts.
    """
    state_root = lease.require_active()
    owner = _read_state_owner(state_root)
    if owner is None:
        return None
    resolved_root = runtime_install_root(install_root)
    if resolved_root is None:
        raise InstallIdentityError("claimed state requires explicit LOCAL_AI_INSTALL_ROOT")
    runtime = read_install_identity(resolved_root)
    if runtime != owner:
        raise InstallIdentityError("runtime install identity does not own this state directory")
    return runtime


def _read_marker_bytes(state_root: Path) -> bytes | None:
    marker = state_root / STATE_OWNER_MANIFEST_NAME
    payload = _read_regular_bytes(marker)
    _decode_manifest(marker, payload)
    return payload


def _atomic_write(path: Path, payload: bytes) -> None:
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        replace_with_windows_retry(temp_path, path)
    finally:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass


def transfer_state_owner(
    lease: StateDirectoryLease,
    *,
    expected_owner: InstallIdentity | None,
    new_owner: InstallIdentity,
    legacy_adoption_owner: InstallIdentity | None = None,
) -> StateOwnerTransfer:
    """Atomically compare-and-swap owner marker while caller holds state lease.

    Unclaimed state can be claimed only when the directory was empty before the
    lease created its guard file, unless a one-time migration supplies the
    verified identity of the same legacy install. That migration identity must
    still match its install manifest and the new owner. The caller must verify
    the exact configured state path, a state backup, and the old service
    manager's disable/stop before supplying it. Keep the manager disabled
    between lease windows and retain each lease through migration or restoration.
    """
    state_root = lease.require_active()
    previous_bytes = _read_marker_bytes(state_root)
    previous_owner = _read_state_owner(state_root, previous_bytes)
    if previous_owner != expected_owner:
        raise InstallIdentityError("state owner changed from expected identity")
    verified_new_owner = read_install_identity(new_owner.install_root)
    if verified_new_owner != new_owner:
        raise InstallIdentityError("new state owner does not match install manifest")
    if legacy_adoption_owner is not None:
        verified_legacy_owner = read_install_identity(legacy_adoption_owner.install_root)
        if verified_legacy_owner != legacy_adoption_owner:
            raise InstallIdentityError("legacy state owner does not match install manifest")
        if legacy_adoption_owner != verified_new_owner:
            raise InstallIdentityError("legacy state migration must retain the install identity")
    if (
        previous_owner is None
        and not lease.empty_at_acquire
        and legacy_adoption_owner is None
    ):
        raise InstallIdentityError("unclaimed state is not empty; automatic adoption refused")

    record = _state_owner_record(state_root, new_owner)
    payload = (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    _atomic_write(state_root / STATE_OWNER_MANIFEST_NAME, payload)
    return StateOwnerTransfer(
        state_dir=state_root,
        previous_bytes=previous_bytes,
        written_bytes=payload,
        previous_owner=previous_owner,
        new_owner=new_owner,
    )


def restore_state_owner(lease: StateDirectoryLease, transfer: StateOwnerTransfer) -> None:
    """CAS-restore exact prior bytes; refuse to overwrite a later owner change."""
    state_root = lease.require_active(transfer.state_dir)
    current = _read_marker_bytes(state_root)
    if current != transfer.written_bytes:
        raise InstallIdentityError("state owner changed after transfer; rollback refused")
    marker = state_root / STATE_OWNER_MANIFEST_NAME
    if transfer.previous_bytes is None:
        marker.unlink()
    else:
        _atomic_write(marker, transfer.previous_bytes)
