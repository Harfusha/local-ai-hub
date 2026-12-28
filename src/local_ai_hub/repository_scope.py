"""Repository confinement for the single local owner.

Credentials authorize operations; repository roots delimit filesystem access.
Neither agents nor repositories introduce a separate owner identity.
"""

import os
import stat
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any

_ALLOWED_ROOT_CACHE: ContextVar[dict[str, Path | None] | None] = ContextVar("allowed_root_cache", default=None)


@contextmanager
def repository_authorization_scope() -> Iterator[None]:
    """Reuse allowlist validation only within one read-only inventory request."""
    token = _ALLOWED_ROOT_CACHE.set({})
    try:
        yield
    finally:
        _ALLOWED_ROOT_CACHE.reset(token)


def _is_junction(path: Path) -> bool:
    if os.name != "nt":
        return False
    try:
        if hasattr(path, "is_junction") and path.is_junction():
            return True
        info = path.lstat()
    except OSError:
        return False
    reparse_attribute = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
    mount_point_tag = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
    return (
        bool(int(getattr(info, "st_file_attributes", 0) or 0) & reparse_attribute)
        and int(getattr(info, "st_reparse_tag", 0) or 0) == mount_point_tag
    )


def _is_redirecting_link(path: Path) -> bool:
    return path.is_symlink() or _is_junction(path)


class RepositoryScopeError(ValueError):
    def __init__(self, message: str, code: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def canonical_repository_root(raw: Any) -> Path:
    if not isinstance(raw, str) or not raw.strip() or len(raw.strip()) > 4096:
        raise RepositoryScopeError("root must be an absolute repository directory", "invalid_root")
    candidate = Path(raw.strip()).expanduser()
    try:
        if not candidate.is_absolute() or any(
            _is_redirecting_link(item) for item in (candidate, *candidate.parents)
        ):
            raise RepositoryScopeError("root must be absolute and contain no symlinks or junctions", "invalid_root")
        resolved = candidate.resolve(strict=True)
        if not resolved.is_dir():
            raise RepositoryScopeError("root must be a directory", "invalid_root")
        return resolved
    except RepositoryScopeError:
        raise
    except (OSError, RuntimeError, ValueError) as exc:
        raise RepositoryScopeError("root is unavailable", "invalid_root") from exc


def confine_child_path(root: Path | str, relative_child: Path | str) -> Path:
    """Resolve and confine a child path strictly within canonical root."""
    canonical_root = canonical_repository_root(root) if not isinstance(root, Path) else root
    child_str = os.fspath(relative_child)
    if not child_str or "\x00" in child_str:
        raise RepositoryScopeError("path is invalid or contains null bytes", "invalid_path", 400)
    child_path = Path(child_str)
    if child_path.is_absolute():
        resolved = child_path.resolve(strict=False)
    else:
        resolved = (canonical_root / child_path).resolve(strict=False)
    try:
        resolved.relative_to(canonical_root)
    except (ValueError, OSError) as exc:
        raise RepositoryScopeError(f"path {child_str} escapes repository root", "path_escape", 403) from exc
    curr = resolved
    while curr != canonical_root and curr != curr.parent:
        if _is_redirecting_link(curr):
            try:
                target = curr.resolve(strict=True)
                target.relative_to(canonical_root)
            except (ValueError, OSError) as exc:
                raise RepositoryScopeError(f"link component {curr} escapes repository root", "link_escape", 403) from exc
        curr = curr.parent
    return resolved


def authorized_repository_root(config: Mapping[str, Any], raw: Any) -> str:
    root = canonical_repository_root(raw)
    security = config.get("security", {})
    if not isinstance(security, Mapping):
        raise RepositoryScopeError("invalid security configuration", "invalid_security", 403)
    allowed = security.get("allowed_roots", [])
    if not isinstance(allowed, list):
        raise RepositoryScopeError("invalid root authorization configuration", "invalid_security", 403)
    # A missing allowlist retains the historical local-owner policy. An
    # explicitly configured empty allowlist is a deny-all, not an override
    # permitting every readable directory.
    if "allowed_roots" in security and not allowed:
        raise RepositoryScopeError("no repository roots are allowed", "root_not_allowed", 403)
    if allowed:
        for entry in allowed:
            try:
                cache = _ALLOWED_ROOT_CACHE.get()
                if cache is not None and isinstance(entry, str) and entry in cache:
                    allowed_root = cache[entry]
                else:
                    try:
                        allowed_root = canonical_repository_root(entry)
                    except (ValueError, OSError):
                        if cache is not None and isinstance(entry, str):
                            cache[entry] = None
                        raise
                    if cache is not None and isinstance(entry, str):
                        cache[entry] = allowed_root
                if allowed_root is None:
                    continue
                root.relative_to(allowed_root)
                return str(root)
            except (ValueError, OSError):
                continue
        raise RepositoryScopeError("root is outside allowed_roots", "root_not_allowed", 403)
    return str(root)


def authorized_missing_registration(config: Mapping[str, Any], raw: Any) -> str | None:
    """Authorize display of a missing registration, never repository operations."""
    if not isinstance(raw, str) or not raw or len(raw) > 4096 or raw != raw.strip() or "\0" in raw:
        return None
    path = Path(raw)
    if not path.is_absolute() or ".." in path.parts or os.path.normcase(os.path.normpath(raw)) != os.path.normcase(raw):
        return None
    ancestor = path
    while True:
        try:
            ancestor.lstat()
            break
        except FileNotFoundError:
            if ancestor == ancestor.parent:
                return None
            ancestor = ancestor.parent
        except OSError:
            return None
    if ancestor == path:
        # A registered directory can be replaced by a regular file. It is
        # unavailable as a repository, but its registration can still be
        # displayed when the parent is authorized. Never follow a redirect.
        try:
            if _is_redirecting_link(path) or not stat.S_ISREG(path.lstat().st_mode):
                return None
        except OSError:
            return None
        ancestor = path.parent
    try:
        # Normal authorization also rejects symlinks and junctions in the
        # existing components. No operation is authorized on the missing path.
        allowed = Path(authorized_repository_root(config, str(ancestor)))
        if allowed != ancestor:
            return None
    except (RepositoryScopeError, OSError):
        return None
    return str(path)


def authorize_async_repository_payload(config: Mapping[str, Any], action: str,
                                       payload: Mapping[str, Any]) -> dict[str, Any]:
    """Bind every repository used by an async job before admission or execution."""
    result = dict(payload)
    supplied_diff = action == "review_diff" and isinstance(result.get("diff"), str) and bool(result["diff"].strip())
    needs_root = (bool(result.get("root")) or bool(result.get("cwd")) or bool(result.get("path")) and not supplied_diff
                  or action in {"rag_index", "speculative_lint"}
                  or action == "review_diff" and not supplied_diff)
    if needs_root:
        result["root"] = authorized_repository_root(config, result.get("root") or result.get("cwd"))
    if result.get("cwd"):
        result["cwd"] = authorized_repository_root(config, result["cwd"])
    if action == "batch" and isinstance(result.get("tasks"), list):
        if len(result["tasks"]) > 16:
            raise RepositoryScopeError("batch exceeds the maximum of 16 tasks", "invalid_batch")
        children = []
        for item in result["tasks"]:
            if isinstance(item, dict):
                child = dict(item)
                for key in ("root", "cwd"):
                    if child.get(key):
                        child[key] = authorized_repository_root(config, child[key])
                children.append(child)
            else:
                children.append(item)
        result["tasks"] = children
    return result


def reject_retired_tenancy_fields(payload: Mapping[str, Any]) -> None:
    if not isinstance(payload, Mapping):
        raise RepositoryScopeError("payload must be an object", "invalid_payload")
    containers: list[tuple[str, Mapping[str, Any]]] = [("", payload)]
    record = payload.get("record")
    if isinstance(record, Mapping):
        containers.append(("record.", record))
    for label, container in tuple(containers):
        for name in ("provenance", "metadata"):
            value = container.get(name)
            if isinstance(value, Mapping):
                containers.append((f"{label}{name}.", value))
    for label, container in containers:
        for name in ("tenant", "tenant_key", "tenant_id", "tenant_scope", "tenant_identity", "tenant_partition"):
            if name in container:
                raise RepositoryScopeError(
                    f"retired tenancy field: {label}{name}", "retired_tenancy_field"
                )
