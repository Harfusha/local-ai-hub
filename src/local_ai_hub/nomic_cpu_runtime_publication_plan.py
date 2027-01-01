"""Read-only planning and recovery observation for a Nomic CPU runtime candidate.

A plan is a byte- and identity-bound snapshot, not an authorization to publish.
Even an exact canonical-path observation does not establish who moved it or
whether a publisher attestation or publication approval was verified.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import platform
import re
from typing import Any

from .install_identity import (StateDirectoryLease, _directory,
                               state_directory_lease, validate_runtime_identity)
from .install_update_guard import installation_update_lock
from .nomic_cpu_candidate_registration import _verified_manifest
from .nomic_cpu_runtime_provisioning import (
    _RuntimeSpec, _canonical, _digest, _file_identity,
    _stock_spec, _verify_file,
)
from .nomic_cpu_runtime_publication import (
    _directory_identity, _need, _read_actual_manifest, _read_receipt, _verify_under_lease,
)

_PLAN_SCHEMA = "hub-nomic-cpu-candidate-publication-plan/1"
_RECOVERY_SCHEMA = "hub-nomic-cpu-publication-recovery-observation/1"
_SHA = re.compile(r"[a-f0-9]{64}")


def _sha(value: Any) -> bool:
    return type(value) is str and _SHA.fullmatch(value) is not None


def _identity_valid(value: Any) -> bool:
    return (type(value) is list and len(value) == 2
            and all(type(item) is int for item in value)
            and value[0] >= 0 and value[1] > 0)


def _identity(path: Path) -> list[int]:
    value = list(_directory_identity(path))
    _need(_identity_valid(value), "publication_plan_directory_identity_unavailable")
    return value


def _exists(path: Path) -> bool:
    try:
        path.lstat()  # Dangling links count as occupied, not absent.
    except FileNotFoundError:
        return False
    return True


def _authorize(install_root: Path, state_dir: Path, authorized: bool) -> None:
    _need(authorized is True, "publication_observation_authorization_required")
    _need(os.name == "nt" and platform.machine().casefold() in {"amd64", "x86_64"},
          "windows_x64_required")
    _need(isinstance(install_root, Path) and isinstance(state_dir, Path)
          and _directory(install_root) == install_root and _directory(state_dir) == state_dir,
          "roots_invalid")


def _scope(lease: StateDirectoryLease, install_root: Path, spec: _RuntimeSpec):
    _need(isinstance(lease, StateDirectoryLease), "owner_lease_invalid")
    state = lease.require_active()
    owner = validate_runtime_identity(lease, install_root)
    _need(owner is not None, "state_unclaimed")
    runtime = state / "runtime"
    candidate = runtime / ("nomic-cpu-candidate-" + spec.catalog_roster_sha256)
    managed = runtime / "llama.cpp-nomic-cpu"
    return owner, state, runtime, candidate, managed


def _plan_value(owner, state: Path, candidate: Path, managed: Path, spec: _RuntimeSpec, *,
                stage_sha: str, review_sha: str, manifest_sha: str,
                runtime_identity: list[int], candidate_identity: list[int]) -> dict[str, Any]:
    _need(all(_sha(value) for value in (stage_sha, review_sha, manifest_sha))
          and _identity_valid(runtime_identity) and _identity_valid(candidate_identity),
          "publication_plan_invalid")
    members = tuple(sorted(spec.members, key=lambda member: member.name.casefold()))
    rows = [{"filename": member.name, "sha256": member.sha256} for member in members]
    return {
        "schema": _PLAN_SCHEMA, "status": "publication_plan_pending_separate_authorization",
        "install_id": owner.install_id, "install_root": str(owner.install_root),
        "state_dir": str(state), "candidate_dir": str(candidate), "managed_runtime_path": str(managed),
        "stage_receipt_sha256": stage_sha, "review_receipt_sha256": review_sha,
        "runtime_manifest_sha256": manifest_sha, "runtime_closure_sha256": _digest(rows),
        "runtime_catalog_roster_sha256": spec.catalog_roster_sha256,
        "archive_sha256": spec.sources[0]["sha256"], "runtime_member_count": len(members),
        "runtime_directory_identity": runtime_identity, "candidate_directory_identity": candidate_identity,
        "snapshot_only_reverify_before_publication": True,
        "publisher_attestation_independently_verified": False, "publication_authorized": False,
        "publication_performed": False, "qualification_receipt_issued": False,
        "runtime_active": False, "activation_allowed": False,
    }


def plan_nomic_cpu_runtime_publication(install_root: Path, state_dir: Path, *,
                                       stage_receipt: bytes, expected_stage_receipt_sha256: str,
                                       review_receipt: bytes, expected_review_receipt_sha256: str,
                                       planning_authorized: bool = False) -> dict[str, Any]:
    """Bind a fresh candidate snapshot to the retained stage/review receipts.

    The installation owner must keep the manager stopped. This creates no
    directory, publisher proof, publication permission, or runtime selection.
    """
    _authorize(install_root, state_dir, planning_authorized)
    stage = _read_receipt(stage_receipt, expected_stage_receipt_sha256)
    prior_review = _read_receipt(review_receipt, expected_review_receipt_sha256)
    spec = _stock_spec()
    with installation_update_lock(install_root, timeout=0):
        with state_directory_lease(state_dir, timeout=0) as lease:
            owner, state, runtime, candidate, managed = _scope(lease, install_root, spec)
            runtime_id = _identity(runtime)
            candidate_id = _identity(candidate)
            fresh = _verify_under_lease(lease, install_root, spec, stage,
                                        expected_stage_receipt_sha256)
            _need(_canonical(fresh) == _canonical(prior_review), "publication_plan_review_changed")
            _need(_identity(runtime) == runtime_id and _identity(candidate) == candidate_id
                  and not _exists(managed) and validate_runtime_identity(lease, install_root) == owner,
                  "publication_plan_candidate_changed")
            return _plan_value(
                owner, state, candidate, managed, spec,
                stage_sha=expected_stage_receipt_sha256, review_sha=expected_review_receipt_sha256,
                manifest_sha=fresh["runtime_manifest_sha256"],
                runtime_identity=runtime_id, candidate_identity=candidate_id,
            )


def _location(candidate: Path, managed: Path) -> str:
    seen_candidate = _exists(candidate)
    seen_managed = _exists(managed)
    if seen_candidate and seen_managed:
        return "both"
    if seen_candidate:
        return "candidate"
    if seen_managed:
        return "canonical"
    return "neither"


def _observe_recovery(lease: StateDirectoryLease, install_root: Path, spec: _RuntimeSpec,
                      plan: dict[str, Any], digest: str) -> dict[str, Any]:
    owner, state, runtime, candidate, managed = _scope(lease, install_root, spec)
    expected = _plan_value(
        owner, state, candidate, managed, spec, stage_sha=plan.get("stage_receipt_sha256"),
        review_sha=plan.get("review_receipt_sha256"), manifest_sha=plan.get("runtime_manifest_sha256"),
        runtime_identity=plan.get("runtime_directory_identity"),
        candidate_identity=plan.get("candidate_directory_identity"),
    )
    _need(_canonical(plan) == _canonical(expected), "publication_plan_mismatch")
    result: dict[str, Any] = {
        "schema": _RECOVERY_SCHEMA, "status": "publication_recovery_hold",
        "plan_sha256": digest, "observed_location": "unknown", "reason": "unverified",
        "actual_runtime_member_count": None, "actual_paths_verified": False,
        "publication_proof_verified": False, "publisher_attestation_independently_verified": False,
        "publication_authorized": False, "qualification_receipt_issued": False,
        "runtime_namespace_mutated": False, "manager_resume_authorized": False,
        "activation_allowed": False,
    }
    try:
        runtime_id = _identity(runtime)
        _need(runtime_id == plan["runtime_directory_identity"], "publication_recovery_parent_changed")
        location = _location(candidate, managed)
        result["observed_location"] = location
        if location in {"both", "neither"}:
            result["reason"] = "publication_names_" + location
            return result
        observed_path = candidate if location == "candidate" else managed
        candidate_id = _identity(observed_path)
        _need(candidate_id == plan["candidate_directory_identity"]
              and state.stat().st_dev == runtime_id[0] == candidate_id[0],
              "publication_recovery_directory_changed")
        members = tuple(sorted(spec.members, key=lambda member: member.name.casefold()))
        names = {member.name for member in members}
        _need(len(names) == len(members) and bool(members)
              and {p.name for p in observed_path.iterdir()} == names | {"runtime-manifest.json"},
              "publication_recovery_roster_mismatch")
        raw, manifest_identity = _read_actual_manifest(observed_path / "runtime-manifest.json")
        raw_sha = hashlib.sha256(raw).hexdigest()
        _need(raw_sha == plan["runtime_manifest_sha256"], "publication_recovery_manifest_mismatch")
        engine = next((member for member in members if member.name == "llama-server.exe"), None)
        _need(engine is not None, "candidate_engine_missing")
        profile = {"runtime": {"revision": spec.revision, "executable_sha256": engine.sha256},
                   "runtime_files": [(m.name, m.size_bytes, m.sha256) for m in members]}
        manifest = _verified_manifest(raw, raw_sha, profile)
        rows = [{"filename": m.name, "sha256": m.sha256} for m in members]
        _need(raw == _canonical(manifest) and manifest["modules"] == rows
              and _digest(rows) == plan["runtime_closure_sha256"],
              "publication_recovery_manifest_mismatch")
        observed = {m.name: _verify_file(observed_path / m.name, m.size_bytes, m.sha256) for m in members}
        _need(_identity(runtime) == runtime_id and _identity(observed_path) == candidate_id
              and {p.name for p in observed_path.iterdir()} == names | {"runtime-manifest.json"}
              and _file_identity(observed_path / "runtime-manifest.json") == manifest_identity
              and all(_file_identity(observed_path / name) == ident for name, ident in observed.items())
              and _location(candidate, managed) == location
              and validate_runtime_identity(lease, install_root) == owner,
              "publication_recovery_identity_changed")
    except (ValueError, OSError, RuntimeError) as exc:
        # Fixed diagnostic: neither foreign paths nor uncertain OS errors imply a transition.
        code = str(exc)
        result["reason"] = (code if re.fullmatch(r"nomic_cpu_[a-z0-9_]{1,96}", code) else
                            "publication_recovery_identity_unverified")
        return result
    result.update(status=location + "_path_matches_plan", reason=None, actual_paths_verified=True,
                  actual_runtime_member_count=len(observed), runtime_manifest_sha256=raw_sha)
    return result


def inspect_nomic_cpu_publication_recovery(install_root: Path, state_dir: Path, *,
                                           plan_receipt: bytes, expected_plan_receipt_sha256: str,
                                           inspection_authorized: bool = False) -> dict[str, Any]:
    """Observe a pinned directory plan after a separate possible move.

    A matching canonical path is only a comparison with an independently
    retained plan, never proof that publication occurred or was authorized.
    No move, repair, deletion, reload, or manager resume is performed.
    """
    _authorize(install_root, state_dir, inspection_authorized)
    plan = _read_receipt(plan_receipt, expected_plan_receipt_sha256)
    spec = _stock_spec()
    with installation_update_lock(install_root, timeout=0):
        with state_directory_lease(state_dir, timeout=0) as lease:
            return _observe_recovery(lease, install_root, spec, plan, expected_plan_receipt_sha256)
