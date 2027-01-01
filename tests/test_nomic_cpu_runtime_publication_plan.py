"""Inert read-only Nomic CPU canonical-publication plan and recovery checks."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
from types import SimpleNamespace

import pytest

from local_ai_hub import nomic_cpu_runtime_provisioning as writer
from local_ai_hub import nomic_cpu_runtime_publication as review
from local_ai_hub import nomic_cpu_runtime_publication_plan as planner
from tests.test_nomic_cpu_runtime_provisioning import _fixture, _lease


def _sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _prepare(tmp_path, monkeypatch):
    install, state, store, spec = _fixture(tmp_path)
    # This fixture intentionally contains only synthetic ZIP members.
    with _lease(state) as lease:
        staged = writer._stage_under_lease(lease, install, store, spec)
        stage_raw = writer._canonical(staged)
        reviewed = review._verify_under_lease(lease, install, spec, staged, _sha(stage_raw))
    review_raw = writer._canonical(reviewed)
    monkeypatch.delenv("LOCAL_AI_INSTALL_ROOT", raising=False)
    monkeypatch.setattr(planner, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(planner, "platform", SimpleNamespace(machine=lambda: "AMD64"))
    monkeypatch.setattr(planner, "_stock_spec", lambda: spec)
    candidate = Path(staged["candidate_dir"])
    managed = Path(staged["managed_runtime_path"])
    return install, state, spec, candidate, managed, stage_raw, review_raw


def _plan(prepared, *, review_raw=None, authorized=True):
    install, state, _, _, _, stage_raw, original_review = prepared
    raw = original_review if review_raw is None else review_raw
    return planner.plan_nomic_cpu_runtime_publication(
        install, state, stage_receipt=stage_raw, expected_stage_receipt_sha256=_sha(stage_raw),
        review_receipt=raw, expected_review_receipt_sha256=_sha(raw), planning_authorized=authorized)


def _observe(prepared, raw, *, authorized=True, digest=None):
    install, state, *_ = prepared
    return planner.inspect_nomic_cpu_publication_recovery(
        install, state, plan_receipt=raw, expected_plan_receipt_sha256=digest or _sha(raw),
        inspection_authorized=authorized)


def _assert_no_authority(value):
    assert all(value[key] is False for key in (
        "publisher_attestation_independently_verified", "publication_authorized",
        "qualification_receipt_issued", "activation_allowed"))
    if value["schema"] == planner._RECOVERY_SCHEMA:
        assert all(value[key] is False for key in (
            "publication_proof_verified", "runtime_namespace_mutated", "manager_resume_authorized"))


def test_plan_and_recovery_only_observe_exact_candidate_or_canonical_identity(tmp_path, monkeypatch):
    prepared = _prepare(tmp_path, monkeypatch)
    _, _, spec, candidate, managed, stage_raw, review_raw = prepared
    plan = _plan(prepared)
    assert plan["status"] == "publication_plan_pending_separate_authorization"
    assert plan["stage_receipt_sha256"] == _sha(stage_raw)
    assert plan["review_receipt_sha256"] == _sha(review_raw)
    assert plan["runtime_member_count"] == len(spec.members)
    assert plan["snapshot_only_reverify_before_publication"] is True
    assert plan["publication_performed"] is False
    _assert_no_authority(plan)
    raw = writer._canonical(plan)
    result = _observe(prepared, raw)
    assert result["status"] == "candidate_path_matches_plan"
    assert result["actual_paths_verified"] is True
    assert candidate.is_dir() and not managed.exists()
    _assert_no_authority(result)

    # Simulate a future owner move of this inert fixture. The planner and
    # recovery callable themselves never move, remove, or publish a path.
    candidate.rename(managed)
    result = _observe(prepared, raw)
    assert result["status"] == "canonical_path_matches_plan"
    assert result["actual_runtime_member_count"] == len(spec.members)
    assert result["runtime_manifest_sha256"] == plan["runtime_manifest_sha256"]
    assert managed.is_dir() and not candidate.exists()
    _assert_no_authority(result)


def test_plan_rejects_missing_authorization_and_mismatched_review(tmp_path, monkeypatch):
    prepared = _prepare(tmp_path, monkeypatch)
    with pytest.raises(review.NomicCpuPublicationReviewError, match="authorization_required"):
        _plan(prepared, authorized=False)
    import json
    changed = json.loads(prepared[-1])
    changed["publication_authorized"] = True
    with pytest.raises(review.NomicCpuPublicationReviewError, match="publication_plan_review_changed"):
        _plan(prepared, review_raw=writer._canonical(changed))
    plan_raw = writer._canonical(_plan(prepared))
    with pytest.raises(review.NomicCpuPublicationReviewError, match="authorization_required"):
        _observe(prepared, plan_raw, authorized=False)
    with pytest.raises(review.NomicCpuPublicationReviewError, match="receipt_digest_mismatch"):
        _observe(prepared, plan_raw, digest="0" * 64)


@pytest.mark.parametrize("kind", ["both", "neither", "replacement", "changed_member", "changed_manifest", "changed_parent"])
def test_recovery_holds_uncertain_or_changed_names_and_preserves_everything(tmp_path, monkeypatch, kind):
    prepared = _prepare(tmp_path, monkeypatch)
    _, _, spec, candidate, managed, *_ = prepared
    raw = writer._canonical(_plan(prepared))
    if kind == "both":
        managed.mkdir()
    elif kind == "neither":
        candidate.rename(candidate.with_name("fixture-held"))
    elif kind == "replacement":
        # Identical member bytes at the wrong directory identity are not the
        # exact directory recorded in the plan.
        shutil.copytree(candidate, managed)
        candidate.rename(candidate.with_name("fixture-held"))
    elif kind == "changed_parent":
        runtime = managed.parent
        runtime.rename(runtime.with_name("fixture-held-runtime"))
        runtime.mkdir()
    elif kind == "changed_member":
        candidate.rename(managed)
        path = managed / spec.members[0].name
        path.write_bytes(b"x" * spec.members[0].size_bytes)
    else:
        candidate.rename(managed)
        with (managed / "runtime-manifest.json").open("ab") as stream:
            stream.write(b"\n")
    before = tuple(sorted(p.name for p in managed.parent.iterdir()))
    result = _observe(prepared, raw)
    assert result["status"] == "publication_recovery_hold"
    assert result["actual_paths_verified"] is False
    assert tuple(sorted(p.name for p in managed.parent.iterdir())) == before
    _assert_no_authority(result)


def test_recovery_rejects_relabelled_plan_and_does_not_follow_dangling_target(tmp_path, monkeypatch):
    prepared = _prepare(tmp_path, monkeypatch)
    _, _, _, candidate, managed, *_ = prepared
    plan = _plan(prepared)
    with pytest.raises(review.NomicCpuPublicationReviewError, match="publication_plan_mismatch"):
        _observe(prepared, writer._canonical({**plan, "publication_authorized": True}))
    try:
        managed.symlink_to(tmp_path / "nonexistent", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("fixture symlink unavailable")
    result = _observe(prepared, writer._canonical(plan))
    assert result["observed_location"] == "both" and result["status"] == "publication_recovery_hold"
    assert candidate.is_dir() and managed.is_symlink()
    _assert_no_authority(result)


def test_recovery_concurrent_candidate_change_is_hold(tmp_path, monkeypatch):
    prepared = _prepare(tmp_path, monkeypatch)
    raw = writer._canonical(_plan(prepared))
    original = planner._verify_file
    changed = False

    def change_after_read(path, size, digest):
        nonlocal changed
        result = original(path, size, digest)
        if not changed:
            changed = True
            path.write_bytes(b"z" * size)
            after = path.stat()
            os.utime(path, ns=(after.st_atime_ns, after.st_mtime_ns + 2_000_000_000))
        return result

    # This injected writer represents a concurrent change, not the observer.
    monkeypatch.setattr(planner, "_verify_file", change_after_read)
    result = _observe(prepared, raw)
    assert changed and result["status"] == "publication_recovery_hold"
    assert result["actual_paths_verified"] is False
    _assert_no_authority(result)
