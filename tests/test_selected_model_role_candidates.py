from local_ai_hub.basalt_distribution import STQ3_REFERENCE
from local_ai_hub.basalt_profiles import MINICPM_MODEL, MINICPM_PACK_SHA, MINICPM_REVISION
from local_ai_hub.model_tiers import (
    FAST_TIER,
    MAIN_TIER,
    MAX_MODEL_ID,
    MAX_MODEL_REVISION,
    MAX_MODEL_SHA256,
    MAX_TIER,
    SELECTED_ROLE_CANDIDATES,
)


def test_selected_role_candidates_reuse_exact_existing_model_identities():
    assert FAST_TIER.model_id == MINICPM_MODEL
    assert FAST_TIER.model_revision == MINICPM_REVISION
    assert FAST_TIER.artifact_kind == "basalt_pack"
    assert FAST_TIER.artifact_sha256 == MINICPM_PACK_SHA
    assert MAIN_TIER.model_id == STQ3_REFERENCE["logical_model"]
    assert MAIN_TIER.model_revision == STQ3_REFERENCE["revision"]
    assert MAIN_TIER.artifact_kind == "basalt_model_pack"
    assert MAIN_TIER.artifact_sha256 == STQ3_REFERENCE["sha256"]
    assert MAX_TIER.model_id == MAX_MODEL_ID
    assert MAX_TIER.model_revision == MAX_MODEL_REVISION
    assert MAX_TIER.artifact_kind == "gguf"
    assert MAX_TIER.artifact_sha256 == MAX_MODEL_SHA256
    assert SELECTED_ROLE_CANDIDATES == {
        "fast_code": FAST_TIER,
        "primary": MAIN_TIER,
        "max": MAX_TIER,
    }


def test_selected_role_candidates_do_not_bind_or_activate_a_hardware_profile():
    assert {candidate.model_role for candidate in SELECTED_ROLE_CANDIDATES.values()} == {
        "fast_code", "primary", "max",
    }
    assert all(candidate.provider in {"basalt", "magnitude"}
               and candidate.hardware_profile is None
               and candidate.is_default is False
               and candidate.qualification_required is True
               for candidate in SELECTED_ROLE_CANDIDATES.values())


def test_role_reference_stays_unqualified_and_non_executable():
    from local_ai_hub.model_tiers import selected_role_candidate_reference

    reference = selected_role_candidate_reference("fast_code")
    assert reference is not None
    assert reference["qualification_status"] == "candidate"
    assert reference["compatibility_status"] == "not_evaluated"
    assert reference["hardware_profile"] is None
    assert reference["artifact_kind"] == "basalt_pack"
    assert reference["execution_authorized"] is False
    assert reference["installation_authorized"] is False
    assert reference["activation_authorized"] is False
    assert selected_role_candidate_reference("embedding") is None

