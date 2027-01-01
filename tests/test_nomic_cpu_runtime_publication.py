"""Inert candidate-publication review; no real runtime or publication."""
import hashlib
import os
from pathlib import Path

import pytest

from local_ai_hub import nomic_cpu_runtime_publication as review
from local_ai_hub import nomic_cpu_runtime_provisioning as writer
from local_ai_hub.install_identity import InstallIdentityError
from tests.test_nomic_cpu_runtime_provisioning import _fixture, _install, _lease


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _staged(tmp_path):
    install, state, store, spec = _fixture(tmp_path)
    with _lease(state) as lease:
        receipt = writer._stage_under_lease(lease, install, store, spec)
    return install, state, store, spec, receipt


def _check(install, state, spec, receipt):
    raw = writer._canonical(receipt)
    digest = _sha(raw)
    parsed = review._read_receipt(raw, digest)
    with _lease(state) as lease:
        return review._verify_under_lease(lease, install, spec, parsed, digest)


@pytest.mark.skipif(os.name != "nt", reason="Windows lstat/fstat ctime semantics")
def test_actual_manifest_accepts_windows_cross_api_ctime_delta(tmp_path, monkeypatch):
    path = tmp_path / "runtime-manifest.json"
    raw = b'{"synthetic":"manifest"}'
    path.write_bytes(raw)
    get_identity = writer._handle_identity

    def shifted_ctime(stream):
        identity = get_identity(stream)
        return identity[:4] + (identity[4] + 1,)

    monkeypatch.setattr(review, "_handle_identity", shifted_ctime)
    assert review._read_actual_manifest(path) == (raw, writer._file_identity(path))


def test_actual_manifest_rejects_path_replacement(tmp_path, monkeypatch):
    path = tmp_path / "runtime-manifest.json"
    replacement = tmp_path / "replacement.json"
    path.write_bytes(b'{"synthetic":"manifest"}')
    get_identity = review._file_identity
    calls = 0

    def replace_before_final_path_check(candidate):
        nonlocal calls
        calls += 1
        if calls == 2:
            replacement.write_bytes(b'{"different":"manifest"}')
            os.replace(replacement, candidate)
        return get_identity(candidate)

    monkeypatch.setattr(review, "_file_identity", replace_before_final_path_check)
    with pytest.raises(review.NomicCpuPublicationReviewError, match="manifest_changed"):
        review._read_actual_manifest(path)
    assert calls == 2


def test_current_actual_candidate_path_only_review(tmp_path):
    install, state, _, spec, receipt = _staged(tmp_path)
    stage, managed = map(Path, (receipt["candidate_dir"], receipt["managed_runtime_path"]))
    result = _check(install, state, spec, receipt)
    assert result["status"] == "candidate_verified_pending_independent_review"
    assert result["actual_candidate_member_count"] == len(spec.members)
    assert result["runtime_manifest_sha256"] == _sha((stage / "runtime-manifest.json").read_bytes())
    assert result["actual_candidate_paths_verified"] is True
    assert result["managed_runtime_path_absent"] is True
    assert result["snapshot_only_reverify_before_publication"] is True
    assert all(result[key] is False for key in ("publisher_attestation_independently_verified",
        "publication_authorized", "publication_performed", "qualification_receipt_issued",
        "runtime_active", "activation_allowed"))
    assert stage.is_dir() and not managed.exists()


@pytest.mark.parametrize("repair_aliases", [False, True])
def test_existing_candidate_hardlink_reverified_even_if_cas_alias_repaired(tmp_path, repair_aliases):
    install, state, store, spec, receipt = _staged(tmp_path)
    member = spec.members[0]
    alias = store.find_verified_artifact(member.name, expected_sha256=member.sha256,
                                         size_bytes=member.size_bytes).path
    candidate = Path(receipt["candidate_dir"]) / member.name
    original = candidate.read_bytes()
    assert os.path.samefile(alias, candidate)
    alias.write_bytes(b"x" * len(original))
    if repair_aliases:
        # Only the synthetic CAS is repaired at new inode. The already linked
        # candidate still refers to the old, damaged inode.
        blob = store._blob_path(member.sha256)
        replacement = blob.with_name("fixture-repair")
        replacement.write_bytes(original)
        os.replace(replacement, blob)
        alias.unlink()
        os.link(blob, alias)
        assert store.find_verified_artifact(member.name, expected_sha256=member.sha256,
                                            size_bytes=member.size_bytes).path.read_bytes() == original
        assert not os.path.samefile(alias, candidate)
    assert candidate.read_bytes() != original
    with pytest.raises(writer.NomicCpuProvisioningError):
        _check(install, state, spec, receipt)
    assert not Path(receipt["managed_runtime_path"]).exists()


@pytest.mark.parametrize("kind,reason", [
    ("missing_member", "candidate_roster_mismatch"),
    ("extra_member", "candidate_roster_mismatch"),
    ("raw_manifest_change", "manifest_digest_mismatch"),
    ("existing_target", "managed_target_exists"),
    ("dangling_target", "managed_target_exists"),
    ("changed_candidate_link", "linked_path"),
])
def test_candidate_actual_layout_or_manifest_change_holds(tmp_path, kind, reason):
    install, state, _, spec, receipt = _staged(tmp_path)
    candidate, managed = map(Path, (receipt["candidate_dir"], receipt["managed_runtime_path"]))
    member = candidate / spec.members[0].name
    if kind == "missing_member":
        member.unlink()
    elif kind == "extra_member":
        (candidate / "unexpected.dll").write_bytes(b"fixture extra")
    elif kind == "raw_manifest_change":
        manifest = candidate / "runtime-manifest.json"
        manifest.write_bytes(manifest.read_bytes() + b"\n")
    elif kind == "existing_target":
        managed.mkdir()
    elif kind == "dangling_target":
        try:
            managed.symlink_to(tmp_path / "nonexistent", target_is_directory=True)
        except (OSError, NotImplementedError):
            pytest.skip("fixture symlink unavailable")
    else:
        member.unlink()
        try:
            member.symlink_to(tmp_path / "some-other.dll")
        except (OSError, NotImplementedError):
            pytest.skip("fixture symlink unavailable")
    with pytest.raises((writer.NomicCpuProvisioningError, ValueError), match=reason):
        _check(install, state, spec, receipt)
    assert candidate.is_dir()


def test_wrong_owner_and_unpinned_receipt_hold(tmp_path):
    install, state, _, spec, receipt = _staged(tmp_path)
    other = tmp_path / "other-install"
    _install(other, "different-owner")
    with pytest.raises((writer.NomicCpuProvisioningError, InstallIdentityError)):
        _check(other, state, spec, receipt)
    raw = writer._canonical(receipt)
    with pytest.raises(review.NomicCpuPublicationReviewError, match="receipt_digest_mismatch"):
        review._read_receipt(raw, "0" * 64)


@pytest.mark.parametrize("key,value", [
    ("candidate_dir", "/unrelated"), ("install_id", "other-owner"),
    ("runtime_closure_sha256", "0" * 64), ("publisher_attestation_independently_verified", True),
    ("independently_reviewed", True), ("activation_allowed", True), ("runtime_member_count", True),
])
def test_mismatched_stage_receipt_is_not_owner_proof(tmp_path, key, value):
    install, state, _, spec, receipt = _staged(tmp_path)
    bad = {**receipt, key: value}
    with pytest.raises(review.NomicCpuPublicationReviewError, match="stage_receipt_mismatch"):
        _check(install, state, spec, bad)
    assert not Path(receipt["managed_runtime_path"]).exists()


def test_candidate_change_during_complete_read_holds(tmp_path, monkeypatch):
    install, state, _, spec, receipt = _staged(tmp_path)
    original = review._verify_file
    changed = False
    def verify(path, size, digest):
        nonlocal changed
        identity = original(path, size, digest)
        if not changed:
            changed = True
            path.write_bytes(b"z" * size)
            after = path.stat()
            os.utime(path, ns=(after.st_atime_ns, after.st_mtime_ns + 2_000_000_000))
        return identity
    monkeypatch.setattr(review, "_verify_file", verify)
    with pytest.raises(review.NomicCpuPublicationReviewError, match="candidate_or_owner_changed"):
        _check(install, state, spec, receipt)
    assert not Path(receipt["managed_runtime_path"]).exists()


def test_public_review_is_explicit_and_never_implicitly_selects(tmp_path):
    with pytest.raises(review.NomicCpuPublicationReviewError, match="authorization_required"):
        review.verify_nomic_cpu_runtime_candidate(tmp_path / "install", tmp_path / "state",
            stage_receipt=b"{}", expected_stage_receipt_sha256=_sha(b"{}"))
