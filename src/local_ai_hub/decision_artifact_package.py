"""Pinned, offline staging for locally qualified classical decision candidates."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
from typing import Any

from .classical_decisions import LinearDecisionModel
from .decision_artifacts import _model_store_root, _qualified
from .laya_decisions import DecisionCategory, allowed_decision_options


_SCHEMA = "local-ai-hub-decision-candidate-package"
_MAX_PACKAGE = 8 * 1024 * 1024
_MAX_ARTIFACT = 4 * 1024 * 1024
_MAX_QUALIFICATION = 2 * 1024 * 1024
_TARGET = Path("model_training/decision-candidates")
_MODEL_TARGET = Path("decision_ml/candidates")


def build_decision_candidate_package(candidate: bytes, qualification: bytes) -> tuple[bytes, str]:
    """Bundle existing model and qualification bytes for offline transport.

    This validates binding and format. It does not create measurements, attest a
    producer, train a model, or authorize activation.
    """
    if not isinstance(candidate, bytes) or not 0 < len(candidate) <= _MAX_ARTIFACT:
        raise ValueError("candidate artifact size is invalid")
    if not isinstance(qualification, bytes) or not 0 < len(qualification) <= _MAX_QUALIFICATION:
        raise ValueError("qualification evidence size is invalid")
    model = LinearDecisionModel(_json_bytes(candidate, _MAX_ARTIFACT))
    role = model.role
    options = tuple(sorted(allowed_decision_options(DecisionCategory(role))))
    if tuple(sorted(model.options)) != options:
        raise ValueError("candidate artifact role or legal options mismatch")
    report = _json_bytes(qualification, _MAX_QUALIFICATION)
    contract = report.get("decision_contract")
    contract_version = contract.get("version") if isinstance(contract, dict) else None
    if not isinstance(contract_version, str) or not contract_version.strip():
        raise ValueError("qualification decision contract is invalid")
    artifact_sha256 = hashlib.sha256(candidate).hexdigest()
    _qualified(report, role, artifact_sha256, contract_version)
    members = []
    for name, content in (("candidate.json", candidate), ("qualification.json", qualification)):
        members.append({
            "name": name,
            "sha256": hashlib.sha256(content).hexdigest(),
            "size_bytes": len(content),
            "content_base64": base64.b64encode(content).decode("ascii"),
        })
    manifest = {
        "schema": _SCHEMA,
        "schema_version": 1,
        "role": role,
        "contract_version": contract_version,
        "legal_options": list(options),
        "members": members,
    }
    package = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(package) > _MAX_PACKAGE:
        raise ValueError("candidate package exceeds its size limit")
    return package, hashlib.sha256(package).hexdigest()


def stage_decision_candidate(state_dir: str | Path, package: bytes, *, expected_sha256: str,
                             model_store_dir: str | Path | None = None) -> dict[str, Any]:
    """Stage candidate weights in model store and package evidence under state."""
    if (not isinstance(package, bytes) or not 0 < len(package) <= _MAX_PACKAGE
            or not isinstance(expected_sha256, str) or len(expected_sha256) != 64
            or any(char not in "0123456789abcdef" for char in expected_sha256)
            or hashlib.sha256(package).hexdigest() != expected_sha256):
        raise ValueError("candidate package digest or size is invalid")
    manifest = _decode_package(package)
    role = manifest["role"]
    options = tuple(sorted(allowed_decision_options(DecisionCategory(role))))
    if manifest["legal_options"] != list(options):
        raise ValueError("candidate package decision contract is stale")
    members = {member["name"]: member for member in manifest["members"]}
    if set(members) != {"candidate.json", "qualification.json"}:
        raise ValueError("candidate package member allowlist mismatch")
    decoded: dict[str, bytes] = {}
    for name, member in members.items():
        limit = _MAX_ARTIFACT if name == "candidate.json" else _MAX_QUALIFICATION
        content = _decode_member(member, limit)
        decoded[name] = content
    model_data = _json_bytes(decoded["candidate.json"], _MAX_ARTIFACT)
    model = LinearDecisionModel(model_data)
    if model.role != role or tuple(sorted(model.options)) != options:
        raise ValueError("candidate artifact role or legal options mismatch")
    qualification = _json_bytes(decoded["qualification.json"], _MAX_QUALIFICATION)
    try:
        _qualified(qualification, role, members["candidate.json"]["sha256"],
                   manifest["contract_version"])
    except ValueError as exc:
        raise ValueError("qualification evidence does not verify candidate quality, contract, and bytes") from exc

    root = _state_root(state_dir)
    model_store = _model_store_root(model_store_dir)
    parent = _ensure_parent(root)
    model_parent = _ensure_parent(model_store, _MODEL_TARGET)
    candidate_id = expected_sha256
    target = parent / candidate_id
    model_target = model_parent / candidate_id
    metadata = {"qualification.json": decoded["qualification.json"], "package.json": package}
    state_exists = target.exists() or target.is_symlink()
    model_exists = model_target.exists() or model_target.is_symlink()
    if state_exists:
        _verify_existing(root, target, metadata)
    if model_exists:
        _verify_existing(model_store, model_target, {"candidate.json": decoded["candidate.json"]})
    if state_exists and model_exists:
        return {"status": "candidate_staged", "candidate_id": candidate_id,
                "role": role, "reused": True, "artifact_path": str(model_target / "candidate.json"),
                "qualification_path": str(target / "qualification.json")}
    if not model_exists:
        _write_staged_directory(
            model_store, model_parent, model_target,
            {"candidate.json": decoded["candidate.json"]}, ".decision-model-",
        )
    if not state_exists:
        _write_staged_directory(root, parent, target, metadata, ".decision-candidate-")
    return {"status": "candidate_staged", "candidate_id": candidate_id,
            "role": role, "reused": False, "artifact_path": str(model_target / "candidate.json"),
            "qualification_path": str(target / "qualification.json")}


def _write_staged_directory(root: Path, parent: Path, target: Path,
                            files: dict[str, bytes], prefix: str) -> None:
    temporary = Path(tempfile.mkdtemp(prefix=prefix, dir=parent))
    try:
        _check_no_links(root, temporary)
        for name, content in files.items():
            path = temporary / name
            with path.open("xb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
        _check_no_links(root, target)
        os.replace(temporary, target)
    finally:
        shutil.rmtree(temporary, ignore_errors=True)


def _decode_package(raw: bytes) -> dict[str, Any]:
    def unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("candidate package has duplicate fields")
            result[key] = value
        return result

    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_pairs)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("candidate package is not valid JSON") from exc
    if (not isinstance(value, dict)
            or set(value) != {"schema", "schema_version", "role", "contract_version", "legal_options", "members"}
            or value.get("schema") != _SCHEMA or value.get("schema_version") != 1
            or not isinstance(value.get("contract_version"), str) or not value["contract_version"].strip()
            or not isinstance(value.get("role"), str)
            or not isinstance(value.get("legal_options"), list)
            or not isinstance(value.get("members"), list) or len(value["members"]) != 2):
        raise ValueError("candidate package manifest fields are invalid")
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    if canonical != raw:
        raise ValueError("candidate package manifest is not canonical")
    return value


def _decode_member(member: Any, maximum: int) -> bytes:
    if (not isinstance(member, dict) or set(member) != {"name", "sha256", "size_bytes", "content_base64"}
            or not isinstance(member.get("name"), str)
            or not isinstance(member.get("sha256"), str)
            or len(member["sha256"]) != 64
            or any(char not in "0123456789abcdef" for char in member["sha256"])
            or type(member.get("size_bytes")) is not int or not 0 < member["size_bytes"] <= maximum
            or not isinstance(member.get("content_base64"), str)):
        raise ValueError("candidate package member fields are invalid")
    try:
        content = base64.b64decode(member["content_base64"], validate=True)
    except (ValueError, base64.binascii.Error) as exc:
        raise ValueError("candidate package member encoding is invalid") from exc
    if len(content) != member["size_bytes"] or hashlib.sha256(content).hexdigest() != member["sha256"]:
        raise ValueError("candidate package member identity mismatch")
    return content


def _json_bytes(raw: bytes, maximum: int) -> dict[str, Any]:
    if len(raw) > maximum:
        raise ValueError("candidate package JSON exceeds its size limit")
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("candidate package member is not valid JSON") from exc
    if not isinstance(value, dict):
        raise ValueError("candidate package member must be a JSON object")
    return value


def _state_root(state_dir: str | Path) -> Path:
    root = Path(state_dir).expanduser()
    if not root.is_absolute() or not root.is_dir():
        raise ValueError("state_dir must be an existing absolute directory")
    current = Path(root.anchor)
    for part in root.parts[1:]:
        current /= part
        if current.exists() or current.is_symlink():
            info = current.lstat()
            if (current.is_symlink() or getattr(current, "is_junction", lambda: False)()
                    or getattr(info, "st_file_attributes", 0) & 0x400):
                raise ValueError("state_dir cannot contain links or junctions")
    resolved = root.resolve(strict=True)
    return resolved


def _check_no_links(root: Path, target: Path) -> None:
    try:
        target.absolute().relative_to(root)
    except ValueError as exc:
        raise ValueError("candidate staging path escapes state_dir") from exc
    current = Path(target.anchor)
    for part in target.parts[1:]:
        current /= part
        if current.exists() or current.is_symlink():
            info = current.lstat()
            if (current.is_symlink() or getattr(current, "is_junction", lambda: False)()
                    or getattr(info, "st_file_attributes", 0) & 0x400):
                raise ValueError("candidate staging path cannot contain links or junctions")


def _ensure_parent(root: Path, relative: Path = _TARGET) -> Path:
    current = root
    for part in relative.parts:
        current /= part
        _check_no_links(root, current)
        current.mkdir(exist_ok=True)
        _check_no_links(root, current)
        if not current.is_dir():
            raise ValueError("candidate staging parent is not a directory")
    return current


def _verify_existing(root: Path, target: Path, expected: dict[str, bytes]) -> None:
    _check_no_links(root, target)
    if not target.is_dir() or {path.name for path in target.iterdir()} != set(expected):
        raise FileExistsError("candidate package ID already has conflicting files")
    for name, content in expected.items():
        path = target / name
        _check_no_links(root, path)
        if not path.is_file() or path.read_bytes() != content:
            raise FileExistsError("candidate package ID already has conflicting files")
