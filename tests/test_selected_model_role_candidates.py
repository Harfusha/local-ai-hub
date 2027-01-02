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


def test_recipe_discovery_includes_pinned_role_backend_evidence_gaps():
    from local_ai_hub.recipe_discovery import build_recipe_discovery_plan

    cases = (
        ("fast_code", "fast", MINICPM_MODEL, "basalt", set()),
        ("primary", "main", STQ3_REFERENCE["logical_model"], "basalt", {
            "context_tokens", "kv", "spec", "resident_budget_gib", "ram_cap_bytes", "vram_cap_bytes",
        }),
        ("max", "max", MAX_MODEL_ID, "magnitude", {"context_tokens"}),
    )
    for role, tier_id, model_id, backend_family, observed_controls in cases:
        plan = build_recipe_discovery_plan(
            hardware={}, candidates=[], role=role, include_discovery_next_steps=True,
        )

        reference = plan["selected_role_candidate_reference"]
        assert reference["model_id"] == model_id
        assert reference["execution_authorized"] is False
        gaps = plan["discovery_next_steps"]["backend_evidence_gaps"]
        gap = next(row for row in gaps if row["candidate_id"] == f"selected-role:{tier_id}")
        assert gap["role"] == role
        assert gap["model_id"] == model_id
        assert gap["model_revision"] == reference["revision"]
        assert gap["artifact_sha256"] == reference["artifact_sha256"]
        assert gap["backend_family"] == backend_family
        assert {row["name"] for row in gap["observed_controls"]} == observed_controls
        assert gap["supported_runtime_parameters"] == []
        assert gap["command_templates"] == []
        assert gap["missing_evidence"]
        assert gap["execution_authorized"] is False
        assert gap["installation_authorized"] is False
        assert gap["activation_authorized"] is False
        assert plan["discovery_next_steps"]["execution_authorized"] is False
        assert plan["discovery_next_steps"]["installation_authorized"] is False
        assert plan["discovery_next_steps"]["activation_authorized"] is False


def test_other_backend_identity_does_not_hide_selected_role_backend_gap():
    from local_ai_hub.recipe_discovery import build_recipe_discovery_plan

    same_model_other_backend = {
        "id": "llama-cpp-fast", "model_id": MINICPM_MODEL,
        "revision": MINICPM_REVISION, "artifact_sha256": MINICPM_PACK_SHA,
        "backend_id": "llama_cpp:existing", "qualification_status": "candidate",
    }
    plan = build_recipe_discovery_plan(
        hardware={}, candidates=[same_model_other_backend], role="fast_code",
        include_discovery_next_steps=True,
    )

    gaps = plan["discovery_next_steps"]["backend_evidence_gaps"]
    fast_gap = next(row for row in gaps if row["candidate_id"] == "selected-role:fast")
    assert fast_gap["model_id"] == MINICPM_MODEL
    assert fast_gap["backend_family"] == "basalt"
    assert fast_gap["execution_authorized"] is False

