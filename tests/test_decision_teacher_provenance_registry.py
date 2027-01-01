"""Registry admission checks for reviewed classical evidence; synthetic hashes only."""
from local_ai_hub.decision_artifacts import _valid_qualification_provenance
from local_ai_hub.teacher_evidence_identity import teacher_evidence_identity


def test_classical_provenance_requires_teacher_identity_for_new_activation():
    provenance = {key: "a" * 64 for key in (
        "training_run_sha256", "candidate_artifact_bundle_sha256", "baseline_report_sha256",
        "candidate_report_sha256", "dataset_manifest_sha256")}
    provenance.update(trainer="decision_classical", evidence_class="operator-reviewed-local")
    assert not _valid_qualification_provenance(provenance)
    assert _valid_qualification_provenance(provenance, allow_legacy=True)
    quality = {"teacher_model": "fixture/teacher", "teacher_revision": "fixture-r1",
               **{key: "b" * 64 for key in ("gold_sha256", "policy_sha256", "evaluation_sha256", "review_sha256")}}
    identity = teacher_evidence_identity(quality, "operator-reviewed-local")
    bound = {**provenance, "teacher_evidence_identity": identity}
    assert _valid_qualification_provenance(bound)
    for invalid in (None, {}, {**identity, "teacher_model": "C:/private/model"},
                    {**identity, "review_sha256": "bad"}, {**identity, "database_path": "private"}):
        assert not _valid_qualification_provenance({**bound, "teacher_evidence_identity": invalid}, allow_legacy=True)
