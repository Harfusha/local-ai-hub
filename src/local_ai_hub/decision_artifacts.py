"""Pinned, locally activated artifacts for compact decision classifiers."""

from __future__ import annotations

from contextlib import contextmanager
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import tempfile
import time
from typing import Any, Iterator, Mapping

from .classical_decisions import LinearDecisionModel
from .laya_decisions import DecisionCategory, allowed_decision_options

_FORMAT = "local-ai-hub-decision-activation-v1"
_SHA = re.compile(r"[0-9a-f]{64}\Z")
_ACTIVE = Path("models/decision_ml/active.json")
_HISTORY = Path("models/decision_ml/history")
_ROLE_FIELDS = {"artifact_path", "artifact_sha256", "contract_version", "qualification_path",
                "qualification_sha256", "qualification_id", "legal_options", "activated_revision",
                "operator_reason"}


@lru_cache(maxsize=8)
def _cached_model(path: str, artifact_sha256: str) -> LinearDecisionModel:
    # Digest participates in the key, so replacing bytes never reuses an older
    # parsed model. Runtime still verifies the file before reaching this cache.
    return LinearDecisionModel.load(path)


def clear_decision_model_cache() -> None:
    """Release parsed CPU artifacts after an operator reset or maintenance."""
    _cached_model.cache_clear()


def activate_candidate(state_dir: str | Path, *, role: str, artifact_path: str | Path,
                       qualification_path: str | Path, contract_version: str,
                       operator_reason: str, operator_approved: bool,
                       expected_revision: int) -> dict[str, Any]:
    """Activate a passing, paired-qualified artifact after local operator approval."""
    options = _registered_options(role)
    if operator_approved is not True or not isinstance(operator_reason, str) or not operator_reason.strip():
        raise PermissionError("explicit operator approval and a reason are required")
    if not isinstance(contract_version, str) or not contract_version.strip() or len(contract_version) > 128:
        raise ValueError("contract_version must be non-empty")
    if type(expected_revision) is not int or expected_revision < 0:
        raise ValueError("expected_revision must be a non-negative integer")
    root = _root(state_dir)
    artifact = _file(root, artifact_path, 4 * 1024 * 1024)
    qualification = _file(root, qualification_path, 2 * 1024 * 1024)
    artifact_sha, qualification_sha = _digest(artifact), _digest(qualification)
    model = LinearDecisionModel.load(artifact)
    if model.role != role or set(model.options) != set(options):
        raise ValueError("artifact role or options do not match registered contract")
    report = _json(qualification, 2 * 1024 * 1024)
    _qualified(report, role, artifact_sha)
    target = root / _ACTIVE
    target.parent.mkdir(parents=True, exist_ok=True)
    _no_links(root, target.parent)
    with _lock(root):
        current = _manifest(root)
        if current["revision"] != expected_revision:
            raise ValueError("active decision manifest revision changed")
        _archive(root, current)
        revision = current["revision"] + 1
        reason = operator_reason.strip()[:1000]
        roles = dict(current["roles"])
        roles[role] = {
            "artifact_path": artifact.relative_to(root).as_posix(), "artifact_sha256": artifact_sha,
            "contract_version": contract_version,
            "qualification_path": qualification.relative_to(root).as_posix(),
            "qualification_sha256": qualification_sha, "qualification_id": qualification_sha,
            "legal_options": list(options), "activated_revision": revision, "operator_reason": reason,
        }
        active = {"format": _FORMAT, "revision": revision, "roles": roles,
                  "last_change": {"kind": "activate", "role": role, "reason": reason, "at": time.time()}}
        _atomic(target, active)
    return {"revision": revision, "role": role, "artifact_sha256": artifact_sha,
            "qualification_id": qualification_sha}


def resolve_active_decision(state_dir: str | Path, *, role: str, contract_version: str,
                            legal_options: list[str] | tuple[str, ...]) -> tuple[LinearDecisionModel, int] | None:
    """Resolve an active model only when pinned files and contracts still match."""
    registered = _registered_options(role)
    if (not isinstance(contract_version, str) or not contract_version.strip()
            or type(legal_options) not in (list, tuple) or not legal_options
            or any(not isinstance(item, str) or item not in registered for item in legal_options)
            or len(set(legal_options)) != len(legal_options)):
        raise ValueError("runtime decision contract or legal options are invalid")
    root = _root(state_dir)
    path = root / _ACTIVE
    _no_links(root, path)
    if not path.exists():
        return None
    manifest = _manifest(root)
    record = manifest["roles"].get(role)
    if record is None:
        return None
    _validate_record(record)
    if record["contract_version"] != contract_version or record["legal_options"] != list(registered):
        return None
    artifact = _relative_file(root, record["artifact_path"], 4 * 1024 * 1024)
    qualification = _relative_file(root, record["qualification_path"], 2 * 1024 * 1024)
    if (_digest(artifact) != record["artifact_sha256"] or _digest(qualification) != record["qualification_sha256"]
            or record["qualification_id"] != record["qualification_sha256"]):
        raise ValueError("active decision digest changed")
    _qualified(_json(qualification, 2 * 1024 * 1024), role, record["artifact_sha256"])
    model = _cached_model(str(artifact), record["artifact_sha256"])
    if model.role != role or set(model.options) != set(registered):
        raise ValueError("active decision artifact no longer matches registered contract")
    return model, manifest["revision"]


def active_manifest_revision(state_dir: str | Path) -> int:
    """Return the validated global revision for short-lived cache identity."""
    return _manifest(_root(state_dir))["revision"]


def rollback_role(state_dir: str | Path, *, role: str, target_revision: int,
                  expected_revision: int, operator_reason: str) -> dict[str, Any]:
    """Restore one prior role as a new manifest revision; keep history immutable."""
    _registered_options(role)
    if any(type(n) is not int or n < 0 for n in (target_revision, expected_revision)):
        raise ValueError("manifest revisions must be non-negative integers")
    if not isinstance(operator_reason, str) or not operator_reason.strip():
        raise ValueError("rollback reason is required")
    root = _root(state_dir)
    with _lock(root):
        current = _manifest(root)
        if current["revision"] != expected_revision:
            raise ValueError("active decision manifest revision changed")
        if target_revision >= current["revision"]:
            raise ValueError("rollback target must be an earlier revision")
        prior_path = root / _HISTORY / f"{target_revision:08d}.json"
        if not prior_path.exists():
            raise ValueError("rollback target is not retained")
        _no_links(root, prior_path)
        prior = _json(prior_path, 1024 * 1024)
        _validate_manifest(prior)
        roles = dict(current["roles"])
        previous = prior["roles"].get(role)
        if previous is None:
            roles.pop(role, None)
        else:
            roles[role] = previous
        _archive(root, current)
        revision = current["revision"] + 1
        reason = operator_reason.strip()[:1000]
        _atomic(root / _ACTIVE, {"format": _FORMAT, "revision": revision, "roles": roles,
                                 "last_change": {"kind": "rollback", "role": role,
                                                 "reason": reason, "at": time.time()}})
    return {"revision": revision, "role": role, "restored_revision": target_revision,
            "active": previous is not None}


def _registered_options(role: str) -> tuple[str, ...]:
    try:
        return tuple(sorted(allowed_decision_options(DecisionCategory(role))))
    except (TypeError, ValueError) as exc:
        raise ValueError("unsupported decision role") from exc


def _root(value: str | Path) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError("state_dir must be absolute")
    _no_links(path, path)
    root = path.resolve(strict=True)
    if not root.is_dir():
        raise NotADirectoryError("state_dir must be a directory")
    return root


def _no_links(root: Path, target: Path) -> None:
    root = root.resolve(strict=True)
    try:
        target.absolute().relative_to(root)
    except ValueError as exc:
        raise ValueError("decision path escapes state_dir") from exc
    current = Path(target.anchor)
    for part in target.parts[1:] if target.anchor else target.parts:
        current /= part
        if current.exists() or current.is_symlink():
            if current.is_symlink() or getattr(current, "is_junction", lambda: False)():
                raise ValueError("decision paths cannot contain symlinks or junctions")


def _relative(value: str | Path) -> str:
    raw = str(value)
    path = Path(raw)
    if (not raw or "\x00" in raw or path.is_absolute() or PureWindowsPath(raw).drive
            or ".." in path.parts or ".." in PureWindowsPath(raw).parts):
        raise ValueError("decision file path must be confined within state_dir")
    return path.as_posix()


def _file(root: Path, value: str | Path, max_bytes: int) -> Path:
    supplied = Path(value).expanduser()
    if supplied.is_absolute():
        _no_links(root, supplied)
        try:
            relative = supplied.resolve(strict=True).relative_to(root).as_posix()
        except (OSError, ValueError) as exc:
            raise ValueError("decision file escapes state_dir") from exc
    else:
        relative = _relative(supplied)
    return _relative_file(root, relative, max_bytes)


def _relative_file(root: Path, value: str, max_bytes: int) -> Path:
    path = root / _relative(value)
    _no_links(root, path)
    resolved = path.resolve(strict=True)
    if not resolved.is_file() or resolved.stat().st_size > max_bytes:
        raise ValueError("decision file is missing or exceeds its size limit")
    return resolved


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _json(path: Path, max_bytes: int) -> dict[str, Any]:
    if path.stat().st_size > max_bytes:
        raise ValueError("decision JSON exceeds its size limit")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("decision JSON must be an object")
    return value


def _qualified(report: Mapping[str, Any], role: str, artifact_sha: str) -> None:
    candidate = report.get("candidate")
    model = candidate.get("model") if isinstance(candidate, Mapping) else None
    checks, dataset = report.get("checks"), report.get("dataset")
    if (report.get("schema_version") != 1 or report.get("role") != role
            or report.get("recommendation") != "shadow_candidate"
            or report.get("activation") != "not_performed"
            or not isinstance(checks, Mapping) or not checks or any(value is not True for value in checks.values())
            or not isinstance(dataset, Mapping) or not isinstance(dataset.get("sha256"), str)
            or _SHA.fullmatch(dataset["sha256"]) is None
            or not isinstance(model, Mapping) or model.get("artifact_sha256") != artifact_sha):
        raise ValueError("qualification report does not verify this artifact")


def _validate_record(record: Any) -> None:
    if not isinstance(record, dict) or set(record) != _ROLE_FIELDS:
        raise ValueError("active decision role record has invalid fields")
    for key in ("artifact_sha256", "qualification_sha256", "qualification_id"):
        if not isinstance(record[key], str) or _SHA.fullmatch(record[key]) is None:
            raise ValueError("active decision digest is invalid")
    for key in ("artifact_path", "qualification_path"):
        _relative(record[key])
    options = record["legal_options"]
    if (not isinstance(options, list) or len(options) < 2
            or any(not isinstance(item, str) or not item for item in options)
            or len(set(options)) != len(options)
            or not isinstance(record["contract_version"], str) or not record["contract_version"]
            or type(record["activated_revision"]) is not int or record["activated_revision"] < 1
            or not isinstance(record["operator_reason"], str) or not record["operator_reason"].strip()):
        raise ValueError("active decision role record is invalid")


def _validate_manifest(value: Any) -> None:
    if (not isinstance(value, dict) or set(value) != {"format", "revision", "roles", "last_change"}
            or value["format"] != _FORMAT or type(value["revision"]) is not int
            or value["revision"] < 0 or not isinstance(value["roles"], dict)):
        raise ValueError("active decision manifest is invalid")
    for role, record in value["roles"].items():
        _registered_options(role)
        _validate_record(record)
    change = value["last_change"]
    if (not isinstance(change, dict) or set(change) != {"kind", "role", "reason", "at"}
            or change["kind"] not in {"activate", "rollback"}
            or not isinstance(change["reason"], str) or not change["reason"].strip()
            or isinstance(change["at"], bool) or not isinstance(change["at"], (int, float))):
        raise ValueError("active decision change record is invalid")


def _manifest(root: Path) -> dict[str, Any]:
    path = root / _ACTIVE
    _no_links(root, path)
    if not path.exists():
        return {"format": _FORMAT, "revision": 0, "roles": {},
                "last_change": {"kind": "activate", "role": "bootstrap", "reason": "empty", "at": 0.0}}
    _no_links(root, path)
    value = _json(path, 1024 * 1024)
    _validate_manifest(value)
    return value


def _encoded(value: Mapping[str, Any]) -> bytes:
    return (json.dumps(dict(value), ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")


def _archive(root: Path, manifest: Mapping[str, Any]) -> None:
    history = root / _HISTORY
    history.mkdir(parents=True, exist_ok=True)
    _no_links(root, history)
    target = history / f"{manifest['revision']:08d}.json"
    data = _encoded(manifest)
    if target.exists():
        _no_links(root, target)
        if target.read_bytes() != data:
            raise ValueError("retained activation revision conflicts with current state")
        return
    _atomic_create(target, data)


@contextmanager
def _lock(root: Path) -> Iterator[None]:
    target = root / "models/decision_ml/active.lock"
    target.parent.mkdir(parents=True, exist_ok=True)
    _no_links(root, target.parent)
    try:
        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise RuntimeError("decision activation is in progress or needs lock recovery") from exc
    try:
        os.write(fd, f"{os.getpid()}\n".encode("ascii"))
        os.fsync(fd)
        yield
    finally:
        os.close(fd)
        try:
            _no_links(root, target)
            target.unlink()
        except FileNotFoundError:
            pass


def _atomic_create(target: Path, data: bytes) -> None:
    fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, target)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def _atomic(target: Path, value: Mapping[str, Any]) -> None:
    fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(_encoded(value))
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
