"""Verify the current privately staged Nomic CPU runtime before owner review.

This is a read-only candidate snapshot under the normal install/state locks,
not publisher-attestation verification, canonical publication, qualification,
or activation. A candidate hardlink must be verified via its own path; a
replacement of the corresponding CAS alias does not repair that candidate.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import platform
import re
import stat
from typing import Any

from .install_identity import (StateDirectoryLease, _directory,
                               state_directory_lease, validate_runtime_identity)
from .install_update_guard import installation_update_lock
from .nomic_cpu_candidate_registration import _verified_manifest
from .nomic_cpu_runtime_provisioning import (
    NomicCpuProvisioningError, _RuntimeSpec, _canonical, _digest,
    _file_identity, _handle_identity, _same_file_identity_across_apis,
    _stock_spec, _verify_file,
)
from .nomic_retrieval_config import NOMIC_CPU_RUNTIME_ROSTER_SHA

_MAX_RECEIPT_BYTES = 64 * 1024
_MAX_MANIFEST_BYTES = 256 * 1024
_SHA = re.compile(r"[a-f0-9]{64}")


class NomicCpuPublicationReviewError(NomicCpuProvisioningError):
    """Candidate review could not establish the exact current stage."""


def _need(condition: bool, reason: str) -> None:
    if not condition:
        raise NomicCpuPublicationReviewError("nomic_cpu_stage_review_" + reason)


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        _need(key not in value, "receipt_duplicate_key")
        value[key] = item
    return value


def _read_receipt(raw: bytes, expected_sha256: str) -> dict[str, Any]:
    _need(type(expected_sha256) is str and _SHA.fullmatch(expected_sha256) is not None
          and type(raw) is bytes and 0 < len(raw) <= _MAX_RECEIPT_BYTES
          and hashlib.sha256(raw).hexdigest() == expected_sha256, "receipt_digest_mismatch")
    try:
        receipt = json.loads(raw, object_pairs_hook=_unique_pairs)
        _need(type(receipt) is dict, "receipt_invalid")
        # Reject nonstandard JSON values and preserve strict scalar types.
        _canonical(receipt)
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise NomicCpuPublicationReviewError("nomic_cpu_stage_review_receipt_invalid") from None
    return receipt


def _require_absent(path: Path) -> None:
    try:
        path.lstat()  # A dangling link is also an existing destination.
    except FileNotFoundError:
        return
    raise NomicCpuPublicationReviewError("nomic_cpu_stage_review_managed_target_exists")


def _directory_identity(path: Path) -> tuple:
    _need(_directory(path) == path, "directory_changed")
    info = path.lstat()
    _need(stat.S_ISDIR(info.st_mode)
          and not getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400),
          "directory_changed")
    return info.st_dev, info.st_ino


def _read_actual_manifest(path: Path) -> tuple[bytes, tuple]:
    before = _file_identity(path)
    _need(0 < before[2] <= _MAX_MANIFEST_BYTES, "manifest_size_invalid")
    with path.open("rb") as stream:
        handle_before = _handle_identity(stream)
        _need(_same_file_identity_across_apis(before, handle_before), "manifest_changed")
        raw = stream.read(_MAX_MANIFEST_BYTES + 1)
        handle_after = _handle_identity(stream)
    path_after = _file_identity(path)
    _need(len(raw) == before[2] and path_after == before and handle_after == handle_before
          and _same_file_identity_across_apis(path_after, handle_after), "manifest_changed")
    return raw, before


def _verify_under_lease(lease: StateDirectoryLease, install_root: Path,
                        spec: _RuntimeSpec, receipt: dict[str, Any],
                        receipt_sha256: str) -> dict[str, Any]:
    _need(isinstance(lease, StateDirectoryLease), "owner_lease_invalid")
    state = lease.require_active()
    owner = validate_runtime_identity(lease, install_root)
    _need(owner is not None, "state_unclaimed")
    runtime = state / "runtime"
    stage = runtime / ("nomic-cpu-candidate-" + spec.catalog_roster_sha256)
    managed = runtime / "llama.cpp-nomic-cpu"
    runtime_identity = _directory_identity(runtime)
    _require_absent(managed)
    stage_identity = _directory_identity(stage)
    _need(state.stat().st_dev == runtime_identity[0] == stage_identity[0],
          "candidate_volume_mismatch")
    members = tuple(sorted(spec.members, key=lambda member: member.name.casefold()))
    names = {member.name for member in members}
    _need(len(names) == len(members) and bool(members)
          and {p.name for p in stage.iterdir()} == names | {"runtime-manifest.json"},
          "candidate_roster_mismatch")

    # Read the actual committed manifest, not a reconstruction from the catalog.
    raw, manifest_identity = _read_actual_manifest(stage / "runtime-manifest.json")
    raw_sha = hashlib.sha256(raw).hexdigest()
    engine = next((member for member in members if member.name == "llama-server.exe"), None)
    _need(engine is not None, "candidate_engine_missing")
    profile = {"runtime": {"revision": spec.revision, "executable_sha256": engine.sha256},
               "runtime_files": [(m.name, m.size_bytes, m.sha256) for m in members]}
    manifest = _verified_manifest(raw, receipt.get("runtime_manifest_sha256"), profile)
    rows = [{"filename": m.name, "sha256": m.sha256} for m in members]
    _need(raw == _canonical(manifest) and manifest["modules"] == rows
          and manifest["build"] == spec.revision[:8], "candidate_manifest_mismatch")

    # Reconstruct only the expected receipt metadata for comparison with the
    # already-existing owner receipt. Never write/issue a replacement receipt.
    expected = {
        "schema": "hub-nomic-cpu-runtime-provisioning/1", "status": "staged_pending_independent_review",
        "install_id": owner.install_id, "install_root": str(owner.install_root),
        "state_dir": str(state), "candidate_dir": str(stage), "managed_runtime_path": str(managed),
        "source": dict(spec.sources[0]), "archive_sha256_verified": True,
        "publisher_attestation_independently_verified": False, "runtime_revision": spec.revision,
        "runtime_catalog_roster_sha256": spec.catalog_roster_sha256,
        "declared_portable_capability_roster_sha256": NOMIC_CPU_RUNTIME_ROSTER_SHA,
        "runtime_closure_sha256": _digest(rows), "runtime_manifest_sha256": raw_sha,
        "runtime_manifest_bytes": len(raw), "runtime_member_count": len(rows),
        "engine_sha256": engine.sha256, "build": manifest["build"],
        "new_provisioning_not_historical_reconstruction": True,
        "native_executed": False, "independently_reviewed": False, "runtime_active": False,
        "activation_allowed": False, "qualification_receipt_issued": False,
    }
    _need(_canonical(receipt) == _canonical(expected), "stage_receipt_mismatch")

    # Do NOT verify CAS alias paths. Existing candidate names can still refer
    # to an old inode after a replacement of the corresponding CAS name.
    observed = {m.name: _verify_file(stage / m.name, m.size_bytes, m.sha256) for m in members}
    _need(_directory_identity(runtime) == runtime_identity and _directory_identity(stage) == stage_identity
          and {p.name for p in stage.iterdir()} == names | {"runtime-manifest.json"}
          and _file_identity(stage / "runtime-manifest.json") == manifest_identity
          and all(_file_identity(stage / name) == ident for name, ident in observed.items())
          and validate_runtime_identity(lease, install_root) == owner,
          "candidate_or_owner_changed")
    _require_absent(managed)

    return {
        "schema": "hub-nomic-cpu-candidate-publication-review/1",
        "status": "candidate_verified_pending_independent_review",
        "stage_receipt_sha256": receipt_sha256, "install_id": owner.install_id,
        "candidate_dir": str(stage), "managed_runtime_path": str(managed),
        "managed_runtime_path_absent": True, "actual_candidate_member_count": len(observed),
        "actual_candidate_paths_verified": True, "runtime_manifest_sha256": raw_sha,
        "runtime_closure_sha256": expected["runtime_closure_sha256"],
        "runtime_catalog_roster_sha256": spec.catalog_roster_sha256,
        "snapshot_only_reverify_before_publication": True,
        "publisher_attestation_independently_verified": False,
        "publication_authorized": False, "publication_performed": False,
        "qualification_receipt_issued": False, "runtime_active": False,
        "activation_allowed": False,
    }


def verify_nomic_cpu_runtime_candidate(install_root: Path, state_dir: Path, *,
                                       stage_receipt: bytes, expected_stage_receipt_sha256: str,
                                       verification_authorized: bool = False) -> dict[str, Any]:
    """Explicit owner-maintenance check; no publish, rename, config or model load.

    Call only after the actual install owner confirms the manager is stopped.
    Both existing owner locks are held until the result is produced; the
    result remains a snapshot, not an authorization or future file guarantee.
    """
    _need(verification_authorized is True, "authorization_required")
    _need(os.name == "nt" and platform.machine().casefold() in {"amd64", "x86_64"},
          "windows_x64_required")
    _need(isinstance(install_root, Path) and isinstance(state_dir, Path)
          and _directory(install_root) == install_root and _directory(state_dir) == state_dir,
          "roots_invalid")
    receipt = _read_receipt(stage_receipt, expected_stage_receipt_sha256)
    with installation_update_lock(install_root, timeout=0):
        with state_directory_lease(state_dir, timeout=0) as lease:
            return _verify_under_lease(lease, install_root, _stock_spec(), receipt,
                                       expected_stage_receipt_sha256)
