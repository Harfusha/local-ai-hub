"""Internal stopped-manager transaction for the owner-approved Nomic CPU plan.

Not an HTTP/MCP/CLI surface. Only the installed owner's trusted maintenance
entry point may call this *after* separate external operator consent to the exact
plan digest. A digest binds that consent to a plan; it is not proof of consent.
No model execution, qualification, config write, or manager resume here.
"""
from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path
import platform
from typing import Any

from .install_identity import _directory, state_directory_lease, validate_runtime_identity
from .install_update_guard import installation_update_lock
from .nomic_cpu_runtime_provisioning import (
    NomicCpuProvisioningError, _canonical, _stock_spec, _verify_file,
)
from .nomic_cpu_runtime_publication import _read_receipt
from .nomic_cpu_runtime_publication_plan import _scope, _identity, _exists, _location, _observe_recovery
from .nomic_cpu_runtime_publisher import NomicCpuPublisherVerification, _verify_publisher_under_lease
from .nomic_cpu_runtime_maintenance import _require_stopped_manager

# One transaction namespace for this one canonical path. A partial write or
# dangling name also fences every later attempted publication (no auto-retry).
_OUTPUT = "nomic-cpu-publication.publisher-output.json"
_INTENT = "nomic-cpu-publication.intent.json"
_TERMINAL = "nomic-cpu-publication.terminal.json"


class NomicCpuCanonicalPublicationError(NomicCpuProvisioningError):
    """No successful publication receipt; preserve original namespace/journal."""


def _need(condition: bool, code: str) -> None:
    if not condition:
        raise NomicCpuCanonicalPublicationError("nomic_cpu_canonical_publication_" + code)


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _write_new(path: Path, raw: bytes) -> str:
    """Exclusive ordinary file creation, flush and actual pinned readback.

    Existing or partial names must survive failure. Never replace or delete.
    Fsync is the file durability boundary, not a guarantee of filesystem
    metadata survival across catastrophic power loss.
    """
    digest = _sha(raw)
    with path.open("xb") as stream:
        _need(stream.write(raw) == len(raw), "journal_short_write")
        stream.flush()
        os.fsync(stream.fileno())
    _verify_file(path, len(raw), digest)
    return digest


def _matches(observation: dict[str, Any], location: str, plan: dict[str, Any]) -> bool:
    return (observation.get("status") == location + "_path_matches_plan"
            and observation.get("actual_paths_verified") is True
            and type(observation.get("actual_runtime_member_count")) is int
            and observation["actual_runtime_member_count"] == plan["runtime_member_count"]
            and observation.get("runtime_manifest_sha256") == plan["runtime_manifest_sha256"])


def _publisher_matches(publisher: NomicCpuPublisherVerification, plan: dict[str, Any]) -> bool:
    if not isinstance(publisher, NomicCpuPublisherVerification):
        return False
    value = publisher.receipt
    expected = {
        "schema": "hub-nomic-cpu-stock-publisher-observation/1",
        "status": "archive_publisher_verified_candidate_reviewed",
        "install_id": plan["install_id"], "stage_receipt_sha256": plan["stage_receipt_sha256"],
        "candidate_review_receipt_sha256": plan["review_receipt_sha256"],
        "runtime_manifest_sha256": plan["runtime_manifest_sha256"],
        "runtime_closure_sha256": plan["runtime_closure_sha256"],
        "runtime_catalog_roster_sha256": plan["runtime_catalog_roster_sha256"],
        "actual_candidate_member_count": plan["runtime_member_count"],
        "archive_sha256": plan["archive_sha256"],
        "snapshot_only_reverify_before_publication": True,
        "archive_publisher_verified": True, "publication_authorized": False,
        "publication_performed": False, "runtime_active": False,
        "qualification_receipt_issued": False, "activation_allowed": False,
    }
    return (type(value) is dict and all(type(value.get(k)) is type(v) and value.get(k) == v
                                       for k, v in expected.items())
            and type(publisher.verified_stdout) is bytes and bool(publisher.verified_stdout)
            and value.get("verified_stdout_sha256") == _sha(publisher.verified_stdout)
            and value.get("verified_stdout_bytes") == len(publisher.verified_stdout))


def _terminal(plan: dict[str, Any], plan_sha: str, intent_sha: str, output_sha: str, *,
              rename_attempted: bool, rename_returned: bool,
              observation: dict[str, Any] | None, success: bool,
              failure_phase: str | None = None) -> dict[str, Any]:
    return {
        "schema": "hub-nomic-cpu-canonical-publication-terminal/1",
        "status": "canonical_published_pending_qualification" if success else "publication_hold",
        "plan_sha256": plan_sha, "intent_sha256": intent_sha,
        "verified_publisher_stdout_sha256": output_sha, "install_id": plan["install_id"],
        "runtime_manifest_sha256": plan["runtime_manifest_sha256"],
        "runtime_closure_sha256": plan["runtime_closure_sha256"],
        "candidate_directory_identity": plan["candidate_directory_identity"],
        "managed_runtime_path": plan["managed_runtime_path"],
        "rename_attempted": rename_attempted, "rename_returned": rename_returned,
        "failure_phase": failure_phase, "post_observation": observation,
        # No completed/absent claim for an uncertain attempted mutation.
        "publication_performed": True if success else (None if rename_attempted else False),
        "external_approval_cryptographically_verified_here": False,
        "qualification_receipt_issued": False, "runtime_active": False,
        "activation_allowed": False, "manager_resume_authorized": False,
    }


def _execute_owner_approved_nomic_cpu_runtime_publication(
    install_root: Path, state_dir: Path, *,
    plan_receipt: bytes, expected_plan_receipt_sha256: str, owner_approved_plan_sha256: str,
    stage_receipt: bytes, expected_stage_receipt_sha256: str,
    review_receipt: bytes, expected_review_receipt_sha256: str,
    gh: Path, archive: Path, bundle: Path, scratch_root: Path,
) -> dict[str, Any]:
    """Internal owner-maintenance transaction, not a self-authorizing API.

    The caller must be the trusted installed owner, with actual external
    operator consent for the exact plan digest, manager stopped, no competing
    writers, and approval for official trust-metadata retrieval. Supplying
    a digest alone is NOT user authority. Never expose this callable to
    untrusted inputs or a service route. Successful namespace publication is
    distinct from qualification. On any failure keep the manager stopped;
    the fixed journal names fence repeat attempts for manual read-only recovery.
    """
    _need(os.name == "nt" and platform.machine().casefold() in {"amd64", "x86_64"},
          "windows_x64_required")
    _need(isinstance(install_root, Path) and isinstance(state_dir, Path)
          and _directory(install_root) == install_root and _directory(state_dir) == state_dir,
          "roots_invalid")
    _need(type(owner_approved_plan_sha256) is str
          and owner_approved_plan_sha256 == expected_plan_receipt_sha256,
          "external_approved_plan_binding_required")
    plan = _read_receipt(plan_receipt, expected_plan_receipt_sha256)
    stage = _read_receipt(stage_receipt, expected_stage_receipt_sha256)
    review = _read_receipt(review_receipt, expected_review_receipt_sha256)
    _need(plan.get("stage_receipt_sha256") == expected_stage_receipt_sha256
          and plan.get("review_receipt_sha256") == expected_review_receipt_sha256
          and plan.get("runtime_manifest_sha256") == stage.get("runtime_manifest_sha256")
          and plan.get("runtime_manifest_sha256") == review.get("runtime_manifest_sha256"),
          "approved_plan_receipts_mismatch")
    spec = _stock_spec()
    with installation_update_lock(install_root, timeout=0):
        with state_directory_lease(state_dir, timeout=0) as lease:
            owner, state, runtime, candidate, managed = _scope(lease, install_root, spec)
            stopped = _require_stopped_manager(lease, install_root, owner, state)
            output_path, intent_path, terminal_path = (state / name for name in (_OUTPUT, _INTENT, _TERMINAL))
            _need(not any(_exists(path) for path in (output_path, intent_path, terminal_path)),
                  "previous_transaction_recovery_required")
            observed = _observe_recovery(lease, install_root, spec, plan, expected_plan_receipt_sha256)
            _need(_matches(observed, "candidate", plan), "candidate_preobservation_hold")
            # No caller-supplied result or prior receipt is accepted as publisher proof.
            publisher = _verify_publisher_under_lease(
                lease, install_root, gh=gh, archive=archive, bundle=bundle, scratch_root=scratch_root,
                stage=stage, stage_sha=expected_stage_receipt_sha256,
                prior_review=review, review_sha=expected_review_receipt_sha256)
            _need(_publisher_matches(publisher, plan), "fresh_publisher_binding_mismatch")
            observed = _observe_recovery(lease, install_root, spec, plan, expected_plan_receipt_sha256)
            _need(_matches(observed, "candidate", plan), "candidate_changed_after_publisher_verification")

            _need(_require_stopped_manager(lease, install_root, owner, state) == stopped,
                  "manager_stop_observation_changed")
            raw_output = publisher.verified_stdout
            output_sha = _sha(raw_output)
            # Retain exact live verification bytes and the approved plan, not a
            # reconstructed old receipt. Any partial name is an explicit HOLD.
            intent = {
                "schema": "hub-nomic-cpu-canonical-publication-intent/1",
                "status": "intent_before_rename",
                "plan_sha256": expected_plan_receipt_sha256,
                "owner_approved_plan_sha256": owner_approved_plan_sha256,
                "external_approval_cryptographically_verified_here": False,
                "plan_receipt_base64": base64.b64encode(plan_receipt).decode("ascii"),
                "publisher_receipt": publisher.receipt,
                "publisher_receipt_sha256": _sha(_canonical(publisher.receipt)),
                "verified_publisher_stdout_sha256": output_sha,
                "verified_publisher_stdout_bytes": len(raw_output),
                "publication_performed": False, "runtime_active": False,
                "qualification_receipt_issued": False, "activation_allowed": False,
            }
            intent_raw = _canonical(intent)
            try:
                _need(_write_new(output_path, raw_output) == output_sha, "output_journal_digest")
                intent_sha = _write_new(intent_path, intent_raw)
                _need(intent_sha == _sha(intent_raw), "intent_journal_digest")
            except Exception:
                # The durable intent may be incomplete. Never move or overwrite.
                raise NomicCpuCanonicalPublicationError(
                    "nomic_cpu_canonical_publication_precommit_journal_hold") from None

            rename_attempted = rename_returned = False
            post = None
            failure_phase = "pre_rename_recheck"
            try:
                # All names are derived from exact owner scope. Re-check the
                # durable journal and namespace immediately before Windows rename.
                _verify_file(output_path, len(raw_output), output_sha)
                _verify_file(intent_path, len(intent_raw), intent_sha)
                _need(_require_stopped_manager(lease, install_root, owner, state) == stopped,
                      "manager_stop_observation_changed")
                _need(not _exists(terminal_path) and _location(candidate, managed) == "candidate"
                      and _identity(runtime) == plan["runtime_directory_identity"]
                      and _identity(candidate) == plan["candidate_directory_identity"]
                      and state.stat().st_dev == plan["runtime_directory_identity"][0]
                      and validate_runtime_identity(lease, install_root) == owner,
                      "last_namespace_or_owner_check")
                failure_phase = "rename"
                rename_attempted = True
                # Python Windows os.rename is no-clobber: existing destination
                # raises FileExistsError. No POSIX fallback, replace, copy or merge.
                os.rename(candidate, managed)
                rename_returned = True
                failure_phase = "canonical_postobservation"
                post = _observe_recovery(lease, install_root, spec, plan, expected_plan_receipt_sha256)
                _need(_matches(post, "canonical", plan), "canonical_postobservation_hold")
                # The success terminal must bind the current journal bytes,
                # not only their pre-rename snapshot.
                failure_phase = "post_rename_journal_recheck"
                _need(_require_stopped_manager(lease, install_root, owner, state) == stopped,
                      "manager_stop_observation_changed")
                _verify_file(output_path, len(raw_output), output_sha)
                _verify_file(intent_path, len(intent_raw), intent_sha)
            except BaseException:
                if post is None:
                    try:
                        post = _observe_recovery(lease, install_root, spec, plan, expected_plan_receipt_sha256)
                    except BaseException:
                        post = None
                hold = _terminal(plan, expected_plan_receipt_sha256, intent_sha, output_sha,
                                 rename_attempted=rename_attempted, rename_returned=rename_returned,
                                 observation=post, success=False, failure_phase=failure_phase)
                try:
                    _write_new(terminal_path, _canonical(hold))
                except BaseException:
                    pass  # The existing intent already fences repeats. Preserve uncertainty.
                raise NomicCpuCanonicalPublicationError(
                    "nomic_cpu_canonical_publication_attempt_hold_keep_manager_stopped") from None

            terminal = _terminal(plan, expected_plan_receipt_sha256, intent_sha, output_sha,
                                 rename_attempted=True, rename_returned=True, observation=post, success=True)
            try:
                terminal_raw = _canonical(terminal)
                terminal_sha = _write_new(terminal_path, terminal_raw)
                _need(terminal_sha == _sha(terminal_raw), "terminal_journal_digest")
            except BaseException:
                # The rename can have occurred. Never report success, retry, or
                # reverse the rename based on a missing/partial terminal record.
                raise NomicCpuCanonicalPublicationError(
                    "nomic_cpu_canonical_publication_terminal_uncommitted_hold") from None
            return terminal
